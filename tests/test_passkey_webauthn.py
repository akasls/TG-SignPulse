from __future__ import annotations

import hashlib
import json
import struct
from typing import Any
from unittest.mock import AsyncMock, patch

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, padding, rsa
from fastapi.testclient import TestClient

from backend.core.auth import create_access_token
from backend.core.database import Base, get_db, get_engine, get_session_local, init_engine
from backend.core.security import hash_password
from backend.main import app
from backend.models.login_log import LoginLog
from backend.models.passkey_credential import PasskeyCredential
from backend.models.user import User
from backend.services.config import get_config_service
from backend.services.passkey import (
    COSE_ALG_EDDSA,
    COSE_ALG_ES256,
    COSE_ALG_RS256,
    b64url_encode,
    get_passkey_service,
)


def _cbor_uint(major: int, value: int) -> bytes:
    prefix = major << 5
    if value < 24:
        return bytes([prefix | value])
    if value <= 0xFF:
        return bytes([prefix | 24, value])
    if value <= 0xFFFF:
        return bytes([prefix | 25]) + struct.pack(">H", value)
    return bytes([prefix | 26]) + struct.pack(">I", value)


def _cbor_encode(obj: Any) -> bytes:
    if isinstance(obj, bool):
        return bytes([0xF5 if obj else 0xF4])
    if isinstance(obj, int):
        if obj >= 0:
            return _cbor_uint(0, obj)
        return _cbor_uint(1, -1 - obj)
    if isinstance(obj, bytes):
        return _cbor_uint(2, len(obj)) + obj
    if isinstance(obj, str):
        raw = obj.encode("utf-8")
        return _cbor_uint(3, len(raw)) + raw
    if isinstance(obj, list):
        return _cbor_uint(4, len(obj)) + b"".join(_cbor_encode(i) for i in obj)
    if isinstance(obj, dict):
        return _cbor_uint(5, len(obj)) + b"".join(
            _cbor_encode(k) + _cbor_encode(v) for k, v in obj.items()
        )
    raise TypeError(f"Unsupported type: {type(obj)}")


def _make_keypair_and_cose(alg: int):
    if alg == COSE_ALG_ES256:
        priv = ec.generate_private_key(ec.SECP256R1())
        nums = priv.public_key().public_numbers()
        cose = {
            1: 2,
            3: COSE_ALG_ES256,
            -1: 1,
            -2: nums.x.to_bytes(32, "big"),
            -3: nums.y.to_bytes(32, "big"),
        }
        return priv, cose
    if alg == COSE_ALG_RS256:
        priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        nums = priv.public_key().public_numbers()
        n_len = (nums.n.bit_length() + 7) // 8
        e_len = (nums.e.bit_length() + 7) // 8
        cose = {
            1: 3,
            3: COSE_ALG_RS256,
            -1: nums.n.to_bytes(n_len, "big"),
            -2: nums.e.to_bytes(e_len, "big"),
        }
        return priv, cose
    if alg == COSE_ALG_EDDSA:
        priv = ed25519.Ed25519PrivateKey.generate()
        raw_pub = priv.public_key().public_bytes_raw()
        cose = {1: 1, 3: COSE_ALG_EDDSA, -1: 6, -2: raw_pub}
        return priv, cose
    raise ValueError(alg)


def _sign_data(priv: Any, alg: int, data: bytes) -> bytes:
    if alg == COSE_ALG_ES256:
        return priv.sign(data, ec.ECDSA(hashes.SHA256()))
    if alg == COSE_ALG_RS256:
        return priv.sign(data, padding.PKCS1v15(), hashes.SHA256())
    if alg == COSE_ALG_EDDSA:
        return priv.sign(data)
    raise ValueError(alg)


def _build_attestation(rp_id: str, cred_id: bytes, cose_key: dict, sign_count: int = 0) -> bytes:
    rp_hash = hashlib.sha256(rp_id.encode("utf-8")).digest()
    flags = bytes([0x41])  # UP | AT
    cnt = struct.pack(">I", sign_count)
    aaguid = b"\x00" * 16
    cid_len = struct.pack(">H", len(cred_id))
    auth_data = rp_hash + flags + cnt + aaguid + cid_len + cred_id + _cbor_encode(cose_key)
    return _cbor_encode({"fmt": "none", "attStmt": {}, "authData": auth_data})


def _build_assertion_auth_data(rp_id: str, sign_count: int, flags: int = 0x01) -> bytes:
    return hashlib.sha256(rp_id.encode("utf-8")).digest() + bytes([flags]) + struct.pack(">I", sign_count)


def _make_user(db, username: str) -> User:
    u = db.query(User).filter(User.username == username).first()
    if u is None:
        u = User(username=username, password_hash=hash_password("StrongPass!123"))
        db.add(u)
        db.commit()
        db.refresh(u)
    return u


def _make_client(db) -> TestClient:
    def _override_db():
        yield db

    app.dependency_overrides[get_db] = _override_db
    return TestClient(app)


def test_passkey_es256_rs256_eddsa_and_security_guards():
    init_engine()
    Base.metadata.create_all(bind=get_engine())
    db = get_session_local()()
    svc = get_passkey_service()
    svc.reset_for_tests()
    db.query(PasskeyCredential).delete()
    db.commit()
    _make_user(db, "pkadmin")

    cfg_svc = get_config_service()
    orig_get = cfg_svc.get_global_settings
    orig_save = cfg_svc.save_global_settings
    store = {
        "telegram_bot_token": "123456789:ABCDEFGHijklmnopQRSTUVwxyz123456",
        "telegram_bot_chat_id": "987654321",
        "telegram_bot_notify_enabled": True,
        "telegram_bot_login_notify_enabled": True,
        "telegram_login_enabled": False,
        "telegram_login_temp_minutes": 40,
        "preferred_login_method": "password",
        "notify_channel": "telegram",
    }
    cfg_svc.get_global_settings = lambda include_secrets=True: dict(store)
    cfg_svc.save_global_settings = lambda data: store.update(data) or True

    client = _make_client(db)
    hdrs_origin = {"Origin": "http://localhost:8080", "Host": "localhost:8080"}
    admin_tok = create_access_token(data={"sub": "pkadmin"})
    auth_hdrs = {**hdrs_origin, "Authorization": f"Bearer {admin_tok}"}

    try:
        # Initially disabled
        lm = client.get("/api/auth/login-methods")
        assert lm.status_code == 200
        assert lm.json()["passkey_enabled"] is False

        # Cannot set preferred_login_method=passkey before binding one
        assert (
            client.post(
                "/api/config/settings",
                json={"preferred_login_method": "passkey"},
                headers={"Authorization": f"Bearer {admin_tok}"},
            ).status_code
            == 400
        )

        created_ids = []
        primary_priv = None
        primary_cid_b64 = ""

        for idx, alg in enumerate((COSE_ALG_ES256, COSE_ALG_RS256, COSE_ALG_EDDSA)):
            opt_r = client.post("/api/auth/passkey/register/options", headers=auth_hdrs)
            assert opt_r.status_code == 200
            opts = opt_r.json()
            challenge = opts["publicKey"]["challenge"]
            priv, cose = _make_keypair_and_cose(alg)
            cred_id = f"cred_id_{idx}_{alg}".encode("utf-8")
            cid_b64 = b64url_encode(cred_id)
            att = _build_attestation("localhost", cred_id, cose, sign_count=1)
            client_data = json.dumps(
                {
                    "type": "webauthn.create",
                    "challenge": challenge,
                    "origin": "http://localhost:8080",
                }
            ).encode("utf-8")

            reg_r = client.post(
                "/api/auth/passkey/register/verify",
                headers=auth_hdrs,
                json={
                    "challenge_id": opts["challenge_id"],
                    "name": f"Key-{alg}",
                    "id": cid_b64,
                    "clientDataJSON": b64url_encode(client_data),
                    "attestationObject": b64url_encode(att),
                    "transports": ["internal"],
                },
            )
            assert reg_r.status_code == 200, reg_r.text
            created_ids.append(reg_r.json()["id"])

            # Duplicate credential_id rejected
            opt_dup = client.post("/api/auth/passkey/register/options", headers=auth_hdrs).json()
            cd_dup = json.dumps(
                {
                    "type": "webauthn.create",
                    "challenge": opt_dup["publicKey"]["challenge"],
                    "origin": "http://localhost:8080",
                }
            ).encode("utf-8")
            assert (
                client.post(
                    "/api/auth/passkey/register/verify",
                    headers=auth_hdrs,
                    json={
                        "challenge_id": opt_dup["challenge_id"],
                        "id": cid_b64,
                        "clientDataJSON": b64url_encode(cd_dup),
                        "attestationObject": b64url_encode(att),
                    },
                ).status_code
                == 400
            )

            # Login round-trip for this alg
            lopt = client.post(
                "/api/auth/passkey/login/options",
                headers=hdrs_origin,
                json={"username": "pkadmin"},
            ).json()
            l_cd = json.dumps(
                {
                    "type": "webauthn.get",
                    "challenge": lopt["publicKey"]["challenge"],
                    "origin": "http://localhost:8080",
                }
            ).encode("utf-8")
            l_ad = _build_assertion_auth_data("localhost", sign_count=2)
            l_sig = _sign_data(priv, alg, l_ad + hashlib.sha256(l_cd).digest())
            with patch("backend.services.push_notifications.send_telegram_bot_message", AsyncMock()):
                lr = client.post(
                    "/api/auth/passkey/login/verify",
                    headers=hdrs_origin,
                    json={
                        "challenge_id": lopt["challenge_id"],
                        "id": cid_b64,
                        "clientDataJSON": b64url_encode(l_cd),
                        "authenticatorData": b64url_encode(l_ad),
                        "signature": b64url_encode(l_sig),
                        "temporary": idx == 0,
                    },
                )
            assert lr.status_code == 200, lr.text
            assert lr.json()["access_token"]
            if idx == 0:
                primary_priv = priv
                primary_cid_b64 = cid_b64

        # Security: signCount regression (cloned key) rejected with 401
        lopt_clone = client.post("/api/auth/passkey/login/options", headers=hdrs_origin, json={}).json()
        cd_clone = json.dumps(
            {
                "type": "webauthn.get",
                "challenge": lopt_clone["publicKey"]["challenge"],
                "origin": "http://localhost:8080",
            }
        ).encode("utf-8")
        ad_clone = _build_assertion_auth_data("localhost", sign_count=2)  # <= stored 2
        sig_clone = _sign_data(primary_priv, COSE_ALG_ES256, ad_clone + hashlib.sha256(cd_clone).digest())
        assert (
            client.post(
                "/api/auth/passkey/login/verify",
                headers=hdrs_origin,
                json={
                    "challenge_id": lopt_clone["challenge_id"],
                    "id": primary_cid_b64,
                    "clientDataJSON": b64url_encode(cd_clone),
                    "authenticatorData": b64url_encode(ad_clone),
                    "signature": b64url_encode(sig_clone),
                },
            ).status_code
            == 401
        )

        # Security: replayed challenge rejected with 401
        assert (
            client.post(
                "/api/auth/passkey/login/verify",
                headers=hdrs_origin,
                json={
                    "challenge_id": lopt_clone["challenge_id"],
                    "id": primary_cid_b64,
                    "clientDataJSON": b64url_encode(cd_clone),
                    "authenticatorData": b64url_encode(ad_clone),
                    "signature": b64url_encode(sig_clone),
                },
            ).status_code
            == 401
        )

        # Security: tampered signature rejected
        lopt_bad = client.post("/api/auth/passkey/login/options", headers=hdrs_origin, json={}).json()
        cd_bad = json.dumps(
            {
                "type": "webauthn.get",
                "challenge": lopt_bad["publicKey"]["challenge"],
                "origin": "http://localhost:8080",
            }
        ).encode("utf-8")
        ad_bad = _build_assertion_auth_data("localhost", sign_count=5)
        assert (
            client.post(
                "/api/auth/passkey/login/verify",
                headers=hdrs_origin,
                json={
                    "challenge_id": lopt_bad["challenge_id"],
                    "id": primary_cid_b64,
                    "clientDataJSON": b64url_encode(cd_bad),
                    "authenticatorData": b64url_encode(ad_bad),
                    "signature": b64url_encode(b"tampered-signature"),
                },
            ).status_code
            == 401
        )

        # Security: non-HTTPS remote origin rejected
        assert (
            client.post(
                "/api/auth/passkey/register/options",
                headers={"Origin": "http://evil.example.com", "Host": "evil.example.com", "Authorization": f"Bearer {admin_tok}"},
            ).status_code
            == 400
        )

        # Set preferred_login_method=passkey works once bound
        assert (
            client.post(
                "/api/config/settings",
                json={"preferred_login_method": "passkey"},
                headers={"Authorization": f"Bearer {admin_tok}"},
            ).status_code
            == 200
        )
        assert client.get("/api/auth/login-methods").json() == {
            "telegram_login_enabled": False,
            "passkey_enabled": True,
            "preferred_login_method": "passkey",
        }

        # LoginLog recorded
        assert (
            db.query(LoginLog)
            .filter(LoginLog.detail.in_(["PASSKEY_LOGIN_SUCCESS", "PASSKEY_LOGIN_SUCCESS_TEMP"]))
            .count()
            >= 3
        )

        # Deleting all passkeys auto-resets preferred_login_method to password
        for pk_id in created_ids:
            assert client.delete(f"/api/auth/passkeys/{pk_id}", headers={"Authorization": f"Bearer {admin_tok}"}).status_code == 200
        assert store["preferred_login_method"] == "password"
        assert client.get("/api/auth/login-methods").json()["passkey_enabled"] is False
    finally:
        app.dependency_overrides.clear()
        cfg_svc.get_global_settings = orig_get
        cfg_svc.save_global_settings = orig_save
        svc.reset_for_tests()
        db.close()
