"""Zero-dependency WebAuthn / Passkey verification service using `cryptography`."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import struct
import threading
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, padding, rsa
from fastapi import Request
from sqlalchemy.orm import Session

from backend.core.config import get_settings
from backend.models.passkey_credential import PasskeyCredential
from backend.models.user import User
from backend.utils.time import utc_now_naive

PASSKEY_CHALLENGE_TTL_SECONDS = 180.0
MAX_PASSKEY_CHALLENGES = 500
MAX_PASSKEYS_PER_USER = 10
MAX_CBOR_BYTES = 65536
MAX_CBOR_DEPTH = 12

COSE_ALG_ES256 = -7
COSE_ALG_RS256 = -257
COSE_ALG_EDDSA = -8
_SUPPORTED_ALGS = frozenset({COSE_ALG_ES256, COSE_ALG_RS256, COSE_ALG_EDDSA})


def b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64url_decode(raw: str) -> bytes:
    cleaned = str(raw or "").strip()
    if not cleaned:
        raise ValueError("Empty base64url input")
    pad = "=" * ((4 - (len(cleaned) % 4)) % 4)
    try:
        return base64.urlsafe_b64decode(cleaned + pad)
    except Exception as exc:
        raise ValueError("Invalid base64url encoding") from exc


def _read_cbor_uint(data: bytes, offset: int, addl: int) -> Tuple[int, int]:
    if addl < 24:
        return addl, offset
    if addl == 24:
        if offset + 1 > len(data):
            raise ValueError("Truncated CBOR uint8")
        return data[offset], offset + 1
    if addl == 25:
        if offset + 2 > len(data):
            raise ValueError("Truncated CBOR uint16")
        return struct.unpack(">H", data[offset : offset + 2])[0], offset + 2
    if addl == 26:
        if offset + 4 > len(data):
            raise ValueError("Truncated CBOR uint32")
        return struct.unpack(">I", data[offset : offset + 4])[0], offset + 4
    if addl == 27:
        if offset + 8 > len(data):
            raise ValueError("Truncated CBOR uint64")
        return struct.unpack(">Q", data[offset : offset + 8])[0], offset + 8
    raise ValueError(f"Unsupported CBOR additional info: {addl}")


def _decode_cbor_item(data: bytes, offset: int, depth: int) -> Tuple[Any, int]:
    if depth > MAX_CBOR_DEPTH:
        raise ValueError("CBOR nesting depth exceeded")
    if offset >= len(data):
        raise ValueError("Unexpected end of CBOR data")
    initial = data[offset]
    offset += 1
    major = initial >> 5
    addl = initial & 0x1F

    if major == 0:  # unsigned int
        return _read_cbor_uint(data, offset, addl)
    if major == 1:  # negative int
        val, offset = _read_cbor_uint(data, offset, addl)
        return -1 - val, offset
    if major == 2:  # byte string
        length, offset = _read_cbor_uint(data, offset, addl)
        if length > MAX_CBOR_BYTES or offset + length > len(data):
            raise ValueError("Invalid CBOR byte string length")
        return data[offset : offset + length], offset + length
    if major == 3:  # text string
        length, offset = _read_cbor_uint(data, offset, addl)
        if length > MAX_CBOR_BYTES or offset + length > len(data):
            raise ValueError("Invalid CBOR text string length")
        try:
            text = data[offset : offset + length].decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError("Invalid UTF-8 in CBOR text string") from exc
        return text, offset + length
    if major == 4:  # array
        count, offset = _read_cbor_uint(data, offset, addl)
        if count > 256:
            raise ValueError("CBOR array too large")
        items = []
        for _ in range(count):
            item, offset = _decode_cbor_item(data, offset, depth + 1)
            items.append(item)
        return items, offset
    if major == 5:  # map
        count, offset = _read_cbor_uint(data, offset, addl)
        if count > 256:
            raise ValueError("CBOR map too large")
        mapping: Dict[Any, Any] = {}
        for _ in range(count):
            k, offset = _decode_cbor_item(data, offset, depth + 1)
            v, offset = _decode_cbor_item(data, offset, depth + 1)
            if not isinstance(k, (int, str, bytes)):
                raise ValueError("Unsupported CBOR map key type")
            mapping[k] = v
        return mapping, offset
    if major == 7:  # simple / bool / null
        if addl == 20:
            return False, offset
        if addl == 21:
            return True, offset
        if addl in (22, 23):
            return None, offset
        raise ValueError(f"Unsupported CBOR simple value: {addl}")
    raise ValueError(f"Unsupported CBOR major type: {major}")


def decode_cbor(data: bytes) -> Any:
    if not isinstance(data, (bytes, bytearray)) or not data or len(data) > MAX_CBOR_BYTES:
        raise ValueError("Invalid CBOR payload size")
    obj, _end = _decode_cbor_item(bytes(data), 0, 0)
    return obj


def _cose_key_to_public_key_pem(cose_key: Dict[Any, Any]) -> Tuple[int, str]:
    if not isinstance(cose_key, dict):
        raise ValueError("COSE key must be a CBOR map")
    kty = cose_key.get(1)
    alg = cose_key.get(3)
    if alg not in _SUPPORTED_ALGS:
        raise ValueError(f"不支持的 Passkey 签名算法: {alg}")

    if alg == COSE_ALG_ES256:
        if kty != 2 or cose_key.get(-1) != 1:
            raise ValueError("无效的 ES256 公钥曲线（仅支持 P-256）")
        x_bytes = cose_key.get(-2)
        y_bytes = cose_key.get(-3)
        if not isinstance(x_bytes, bytes) or not isinstance(y_bytes, bytes):
            raise ValueError("ES256 公钥坐标缺失")
        x = int.from_bytes(x_bytes, "big")
        y = int.from_bytes(y_bytes, "big")
        pub = ec.EllipticCurvePublicNumbers(x, y, ec.SECP256R1()).public_key()
    elif alg == COSE_ALG_RS256:
        if kty != 3:
            raise ValueError("无效的 RS256 公钥类型")
        n_bytes = cose_key.get(-1)
        e_bytes = cose_key.get(-2)
        if not isinstance(n_bytes, bytes) or not isinstance(e_bytes, bytes):
            raise ValueError("RS256 公钥参数缺失")
        n = int.from_bytes(n_bytes, "big")
        e = int.from_bytes(e_bytes, "big")
        pub = rsa.RSAPublicNumbers(e, n).public_key()
    elif alg == COSE_ALG_EDDSA:
        if kty != 1 or cose_key.get(-1) != 6:
            raise ValueError("无效的 EdDSA 公钥曲线（仅支持 Ed25519）")
        x_bytes = cose_key.get(-2)
        if not isinstance(x_bytes, bytes) or len(x_bytes) != 32:
            raise ValueError("Ed25519 公钥长度无效")
        pub = ed25519.Ed25519PublicKey.from_public_bytes(x_bytes)
    else:
        raise ValueError(f"不支持的 Passkey 签名算法: {alg}")

    pem = pub.public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("ascii")
    return int(alg), pem


def _verify_signature(
    public_key_pem: str,
    alg: int,
    signature: bytes,
    signed_data: bytes,
) -> bool:
    try:
        pub = serialization.load_pem_public_key(public_key_pem.encode("ascii"))
        if alg == COSE_ALG_ES256 and isinstance(pub, ec.EllipticCurvePublicKey):
            pub.verify(signature, signed_data, ec.ECDSA(hashes.SHA256()))
            return True
        if alg == COSE_ALG_RS256 and isinstance(pub, rsa.RSAPublicKey):
            pub.verify(signature, signed_data, padding.PKCS1v15(), hashes.SHA256())
            return True
        if alg == COSE_ALG_EDDSA and isinstance(pub, ed25519.Ed25519PublicKey):
            pub.verify(signature, signed_data)
            return True
    except (InvalidSignature, ValueError, TypeError):
        return False
    return False


def _is_secure_webauthn_origin(scheme: str, host: str) -> bool:
    if scheme == "https" and bool(host):
        return True
    if scheme == "http" and host in ("localhost", "127.0.0.1", "[::1]", "::1"):
        return True
    return False


def resolve_webauthn_origin_and_rp_id(request: Request) -> Tuple[str, str]:
    settings = get_settings()
    trust_proxy = bool(getattr(settings, "trust_proxy_headers", False))

    eff_host_raw = ""
    if trust_proxy:
        xfh = (request.headers.get("x-forwarded-host") or "").split(",", 1)[0].strip()
        if xfh:
            eff_host_raw = xfh
    if not eff_host_raw:
        eff_host_raw = (request.headers.get("host") or "").strip()
    if not eff_host_raw:
        eff_host_raw = request.url.netloc

    eff_scheme = request.url.scheme.lower()
    if trust_proxy:
        xfp = (request.headers.get("x-forwarded-proto") or "").split(",", 1)[0].strip().lower()
        if xfp in ("http", "https"):
            eff_scheme = xfp

    origin_hdr = (request.headers.get("origin") or "").strip().rstrip("/")
    candidate_origin = origin_hdr or f"{eff_scheme}://{eff_host_raw}"
    parsed = urlsplit(candidate_origin)
    scheme = (parsed.scheme or "").lower()
    hostname = (parsed.hostname or "").lower()
    if not scheme or not hostname:
        raise ValueError("无法解析有效的 WebAuthn Origin")
    if not _is_secure_webauthn_origin(scheme, hostname):
        raise ValueError("Passkey 仅支持 HTTPS 或 localhost/127.0.0.1 本地环境")

    norm_origin = f"{scheme}://{parsed.netloc.lower()}"

    eff_parsed = urlsplit(f"{eff_scheme}://{eff_host_raw}")
    eff_hostname = (eff_parsed.hostname or "").lower()
    allowed_cors = {
        str(o).strip().rstrip("/").lower()
        for o in (getattr(settings, "cors_allow_origins", None) or [])
        if str(o).strip()
    }
    if hostname != eff_hostname and norm_origin not in allowed_cors:
        raise ValueError("Origin 与当前服务域名不匹配")

    return norm_origin, hostname


def _parse_client_data(client_data_b64: str, *, expected_type: str, expected_challenge: str, expected_origin: str) -> bytes:
    raw_bytes = b64url_decode(client_data_b64)
    try:
        data = json.loads(raw_bytes.decode("utf-8"))
    except Exception as exc:
        raise ValueError("clientDataJSON 格式无效") from exc
    if not isinstance(data, dict):
        raise ValueError("clientDataJSON 结构无效")
    if data.get("type") != expected_type:
        raise ValueError("WebAuthn 验证类型不匹配")
    got_challenge = str(data.get("challenge") or "")
    if not got_challenge or not hmac.compare_digest(got_challenge, expected_challenge):
        raise ValueError("WebAuthn 质询码无效或已过期")
    got_origin = str(data.get("origin") or "").strip().rstrip("/").lower()
    if not got_origin or got_origin != expected_origin.lower():
        raise ValueError("WebAuthn Origin 校验失败")
    return raw_bytes


class PasskeyService:
    """Manage WebAuthn Passkey challenges, registration, and assertion verification."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._challenges: Dict[str, Dict[str, Any]] = {}

    def _prune_unlocked(self, now: float) -> None:
        expired = [cid for cid, rec in self._challenges.items() if rec["expires_at"] <= now]
        for cid in expired:
            self._challenges.pop(cid, None)
        while len(self._challenges) >= MAX_PASSKEY_CHALLENGES:
            self._challenges.pop(next(iter(self._challenges)), None)

    def _issue_challenge(
        self,
        *,
        kind: str,
        origin: str,
        rp_id: str,
        user_id: Optional[int] = None,
    ) -> Tuple[str, str]:
        now = time.monotonic()
        challenge_id = secrets.token_hex(16)
        challenge_b64 = b64url_encode(secrets.token_bytes(32))
        with self._lock:
            self._prune_unlocked(now)
            self._challenges[challenge_id] = {
                "kind": kind,
                "challenge_b64": challenge_b64,
                "origin": origin,
                "rp_id": rp_id,
                "user_id": user_id,
                "expires_at": now + PASSKEY_CHALLENGE_TTL_SECONDS,
            }
        return challenge_id, challenge_b64

    def _consume_challenge(
        self,
        challenge_id: str,
        *,
        kind: str,
        user_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        cid = str(challenge_id or "").strip().lower()
        now = time.monotonic()
        with self._lock:
            rec = self._challenges.pop(cid, None)
        if not rec or rec["expires_at"] <= now or rec["kind"] != kind:
            raise ValueError("Passkey 验证会话已过期，请重试")
        if user_id is not None and rec.get("user_id") != user_id:
            raise ValueError("Passkey 验证会话不匹配")
        return rec

    def list_credentials(self, db: Session, user_id: int) -> List[PasskeyCredential]:
        return (
            db.query(PasskeyCredential)
            .filter(PasskeyCredential.user_id == int(user_id))
            .order_by(PasskeyCredential.created_at.desc())
            .all()
        )

    def create_registration_options(
        self,
        db: Session,
        user: User,
        *,
        origin: str,
        rp_id: str,
    ) -> Dict[str, Any]:
        existing = self.list_credentials(db, int(user.id))
        if len(existing) >= MAX_PASSKEYS_PER_USER:
            raise ValueError(f"每个账号最多绑定 {MAX_PASSKEYS_PER_USER} 个 Passkey")
        challenge_id, challenge_b64 = self._issue_challenge(
            kind="register",
            origin=origin,
            rp_id=rp_id,
            user_id=int(user.id),
        )
        exclude = []
        for cred in existing:
            item: Dict[str, Any] = {"type": "public-key", "id": cred.credential_id}
            if cred.transports:
                item["transports"] = [t for t in cred.transports.split(",") if t]
            exclude.append(item)

        return {
            "challenge_id": challenge_id,
            "publicKey": {
                "challenge": challenge_b64,
                "rp": {"name": "TG-SignPulse", "id": rp_id},
                "user": {
                    "id": b64url_encode(str(user.id).encode("utf-8")),
                    "name": user.username,
                    "displayName": user.username,
                },
                "pubKeyCredParams": [
                    {"type": "public-key", "alg": COSE_ALG_ES256},
                    {"type": "public-key", "alg": COSE_ALG_RS256},
                    {"type": "public-key", "alg": COSE_ALG_EDDSA},
                ],
                "timeout": 120000,
                "attestation": "none",
                "excludeCredentials": exclude,
                "authenticatorSelection": {
                    "residentKey": "preferred",
                    "userVerification": "preferred",
                },
            },
        }

    def verify_and_save_registration(
        self,
        db: Session,
        user: User,
        *,
        challenge_id: str,
        name: str,
        device_name: str,
        credential_id: str,
        client_data_b64: str,
        attestation_obj_b64: str,
        transports: Optional[List[str]] = None,
    ) -> PasskeyCredential:
        chal = self._consume_challenge(challenge_id, kind="register", user_id=int(user.id))
        _parse_client_data(
            client_data_b64,
            expected_type="webauthn.create",
            expected_challenge=chal["challenge_b64"],
            expected_origin=chal["origin"],
        )

        att_bytes = b64url_decode(attestation_obj_b64)
        att_obj = decode_cbor(att_bytes)
        if not isinstance(att_obj, dict) or not isinstance(att_obj.get("authData"), bytes):
            raise ValueError("attestationObject 格式无效")
        auth_data: bytes = att_obj["authData"]
        if len(auth_data) < 55:
            raise ValueError("authenticatorData 长度不足")

        expected_rp_hash = hashlib.sha256(str(chal["rp_id"]).encode("utf-8")).digest()
        if not hmac.compare_digest(auth_data[0:32], expected_rp_hash):
            raise ValueError("rpIdHash 校验失败")

        flags = auth_data[32]
        if not (flags & 0x01):
            raise ValueError("未检测到用户确认（UP flag 缺失）")
        if not (flags & 0x40):
            raise ValueError("attestation 凭据数据缺失（AT flag 缺失）")

        sign_count = struct.unpack(">I", auth_data[33:37])[0]
        cred_id_len = struct.unpack(">H", auth_data[53:55])[0]
        if cred_id_len <= 0 or 55 + cred_id_len > len(auth_data):
            raise ValueError("credentialId 长度无效")

        cred_id_bytes = auth_data[55 : 55 + cred_id_len]
        parsed_cred_id = b64url_encode(cred_id_bytes)
        clean_cred_id = str(credential_id or "").strip()
        if not clean_cred_id or not hmac.compare_digest(parsed_cred_id, clean_cred_id):
            raise ValueError("credentialId 不匹配")

        cose_key = decode_cbor(auth_data[55 + cred_id_len :])
        alg, pem = _cose_key_to_public_key_pem(cose_key)

        dup = db.query(PasskeyCredential).filter(PasskeyCredential.credential_id == parsed_cred_id).first()
        if dup is not None:
            raise ValueError("该 Passkey 密钥已绑定")

        clean_name = (str(name or "").strip() or str(device_name or "").strip() or "Passkey 密钥")[:80]
        clean_device = (str(device_name or "").strip() or "未知设备")[:80]
        allowed_transports = {"usb", "nfc", "ble", "internal", "hybrid"}
        clean_transports = ",".join(
            sorted({str(t).strip().lower() for t in (transports or []) if str(t).strip().lower() in allowed_transports})
        )[:128]

        row = PasskeyCredential(
            user_id=int(user.id),
            credential_id=parsed_cred_id,
            public_key_pem=pem,
            alg=alg,
            sign_count=int(sign_count),
            name=clean_name,
            device_name=clean_device,
            transports=clean_transports,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return row

    def create_authentication_options(
        self,
        db: Session,
        *,
        username: Optional[str],
        origin: str,
        rp_id: str,
    ) -> Dict[str, Any]:
        clean_user = str(username or "").strip()
        query = db.query(PasskeyCredential)
        if clean_user:
            user = db.query(User).filter(User.username == clean_user).first()
            if user is not None:
                query = query.filter(PasskeyCredential.user_id == int(user.id))
            else:
                query = query.filter(PasskeyCredential.id == -1)
        creds = query.all()
        challenge_id, challenge_b64 = self._issue_challenge(
            kind="login",
            origin=origin,
            rp_id=rp_id,
        )
        allow_creds = []
        for cred in creds:
            item: Dict[str, Any] = {"type": "public-key", "id": cred.credential_id}
            if cred.transports:
                item["transports"] = [t for t in cred.transports.split(",") if t]
            allow_creds.append(item)

        return {
            "challenge_id": challenge_id,
            "publicKey": {
                "challenge": challenge_b64,
                "rpId": rp_id,
                "timeout": 120000,
                "userVerification": "preferred",
                "allowCredentials": allow_creds,
            },
        }

    def verify_authentication(
        self,
        db: Session,
        *,
        challenge_id: str,
        credential_id: str,
        client_data_b64: str,
        authenticator_data_b64: str,
        signature_b64: str,
    ) -> Tuple[User, PasskeyCredential]:
        chal = self._consume_challenge(challenge_id, kind="login")
        client_data_bytes = _parse_client_data(
            client_data_b64,
            expected_type="webauthn.get",
            expected_challenge=chal["challenge_b64"],
            expected_origin=chal["origin"],
        )

        clean_cred_id = str(credential_id or "").strip()
        cred = (
            db.query(PasskeyCredential)
            .filter(PasskeyCredential.credential_id == clean_cred_id)
            .first()
        )
        if cred is None:
            raise ValueError("未找到匹配的 Passkey 密钥")
        user = db.query(User).filter(User.id == int(cred.user_id)).first()
        if user is None:
            raise ValueError("关联用户不存在")

        auth_data = b64url_decode(authenticator_data_b64)
        if len(auth_data) < 37:
            raise ValueError("authenticatorData 长度不足")
        expected_rp_hash = hashlib.sha256(str(chal["rp_id"]).encode("utf-8")).digest()
        if not hmac.compare_digest(auth_data[0:32], expected_rp_hash):
            raise ValueError("rpIdHash 校验失败")
        if not (auth_data[32] & 0x01):
            raise ValueError("未检测到用户确认（UP flag 缺失）")

        new_sign_count = struct.unpack(">I", auth_data[33:37])[0]
        if cred.sign_count > 0 and new_sign_count <= cred.sign_count:
            raise ValueError("Passkey 签名计数异常，已拦截疑似复制密钥")

        sig_bytes = b64url_decode(signature_b64)
        signed_data = auth_data + hashlib.sha256(client_data_bytes).digest()
        if not _verify_signature(cred.public_key_pem, int(cred.alg), sig_bytes, signed_data):
            raise ValueError("Passkey 签名校验失败")

        cred.sign_count = int(new_sign_count)
        cred.last_used_at = utc_now_naive()
        db.commit()
        db.refresh(cred)
        return user, cred

    def reset_for_tests(self) -> None:
        with self._lock:
            self._challenges.clear()


_passkey_service: Optional[PasskeyService] = None


def get_passkey_service() -> PasskeyService:
    global _passkey_service
    if _passkey_service is None:
        _passkey_service = PasskeyService()
    return _passkey_service
