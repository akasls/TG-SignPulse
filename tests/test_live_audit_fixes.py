from __future__ import annotations

import json
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.core.auth import get_current_user
from backend.core.logging_utils import redact_sensitive_text
from backend.core.rate_limit import _is_trusted_proxy_peer
from backend.services.workflow_modules.recipes import (
    decode_workflow_recipe,
    encode_workflow_recipe,
)
from backend.utils.tg_session import (
    get_account_profile,
    get_account_session_string,
    set_account_profile,
    set_account_session_string,
)
from backend.utils.url_safety import _resolve_strict_private, validate_safe_regex


def test_settings_contract_has_no_nonexistent_calls():
    import ast

    from backend.core.config import Settings

    valid = (
        set(dir(Settings))
        | set(Settings.model_fields.keys())
        | {"model_dump", "model_validate", "model_fields", "database_url", "cors_allow_origins"}
    )

    def _is_get_settings(node):
        if not isinstance(node, ast.Call):
            return False
        fn = node.func
        return (isinstance(fn, ast.Name) and fn.id == "get_settings") or (
            isinstance(fn, ast.Attribute) and fn.attr == "get_settings"
        )

    violations = []
    for root in ("backend", "tg_signer"):
        for path in Path(root).rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"), str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Attribute) and _is_get_settings(node.value):
                    if node.attr not in valid:
                        violations.append(f"{path}:{node.lineno}:{node.attr}")
    assert violations == []


def test_disaster_backup_handles_dict_workflows_and_manifest(tmp_path: Path, monkeypatch):
    import sqlite3

    from backend.api.routes import config as config_route

    db_file = tmp_path / "db.sqlite"
    con = sqlite3.connect(str(db_file))
    con.execute("CREATE TABLE t (id INTEGER PRIMARY KEY)")
    con.commit()
    con.close()

    wf_dir = tmp_path / "workflows"
    wf_dir.mkdir(parents=True)
    wf_file = wf_dir / "workflows.json"
    wf_file.write_text(
        json.dumps(
            {
                "workflows": [
                    {
                        "id": "wf1",
                        "name": "Demo",
                        "webhook_secret": "TOP_SECRET_WEBHOOK",
                        "steps": [{"id": "s1", "type": "send_message", "text": "/sign"}],
                    }
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    fake_settings = SimpleNamespace(
        resolve_db_path=lambda: db_file,
        resolve_workdir=lambda: tmp_path,
        resolve_base_dir=lambda: tmp_path,
    )
    monkeypatch.setattr("backend.core.config.get_settings", lambda: fake_settings)
    monkeypatch.setattr(
        "backend.services.config.get_config_service",
        lambda: SimpleNamespace(export_all_configs=lambda include_secrets=False: "{}"),
    )

    _name, raw_zip = config_route._build_disaster_backup_zip_bytes()
    import io

    with zipfile.ZipFile(io.BytesIO(raw_zip), "r") as zf:
        names = set(zf.namelist())
        assert {"db.sqlite", "workflows.json", "config_export.json", "manifest.json"} <= names
        wf_data = json.loads(zf.read("workflows.json").decode("utf-8"))
        assert isinstance(wf_data, dict)
        assert "webhook_secret" not in wf_data["workflows"][0]
        assert "TOP_SECRET_WEBHOOK" not in zf.read("workflows.json").decode("utf-8")
        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        assert manifest["redacted"] is False
        assert manifest["contains_db_snapshot"] is True
        assert manifest["workflows_redacted"] is True


def test_url_safety_defaults_block_private_and_catches_redos(monkeypatch):
    monkeypatch.delenv("APP_BLOCK_PRIVATE_WEBHOOKS", raising=False)
    assert _resolve_strict_private(None) is True
    monkeypatch.setenv("APP_BLOCK_PRIVATE_WEBHOOKS", "false")
    assert _resolve_strict_private(None) is False
    monkeypatch.delenv("APP_BLOCK_PRIVATE_WEBHOOKS", raising=False)

    for bad_pat in (r"(a+)+$", r"(a|aa)+", r"(\d{1,9}){1,9}"):
        with pytest.raises(ValueError):
            validate_safe_regex(bad_pat)
    assert validate_safe_regex(r"points:\s*(\d+)") == r"points:\s*(\d+)"


def test_accounts_json_encrypts_session_string_and_proxy(tmp_path: Path, monkeypatch):
    fake_settings = SimpleNamespace(
        resolve_session_dir=lambda: tmp_path,
        resolve_base_dir=lambda: tmp_path,
        resolve_workdir=lambda: tmp_path,
        secret_key="test-secret-key-for-encryption",
    )
    monkeypatch.setattr("backend.utils.tg_session.get_settings", lambda: fake_settings)
    monkeypatch.setattr("backend.utils.secret_box.get_settings", lambda: fake_settings)
    monkeypatch.setattr("backend.utils.tg_session._ACCOUNT_STORE_CACHE", None)

    set_account_session_string("enc_acc", "MY_PLAIN_SESSION_STRING")
    set_account_profile("enc_acc", proxy="socks5://u:secretpass@1.2.3.4:1080")

    raw_text = (tmp_path / "accounts.json").read_text(encoding="utf-8")
    assert "MY_PLAIN_SESSION_STRING" not in raw_text
    assert "secretpass" not in raw_text
    raw_obj = json.loads(raw_text)
    assert raw_obj["accounts"]["enc_acc"]["session_string"].startswith("enc:v1:")
    assert raw_obj["accounts"]["enc_acc"]["proxy"].startswith("enc:v1:")

    assert get_account_session_string("enc_acc") == "MY_PLAIN_SESSION_STRING"
    assert get_account_profile("enc_acc")["proxy"] == "socks5://u:secretpass@1.2.3.4:1080"


def test_recipes_preserve_tags_redact_extra_headers_and_validate_depth():
    wf = {
        "name": "Tagged Flow",
        "tags": ["#机场", "主力"],
        "steps": [
            {
                "id": "h1",
                "type": "http_request",
                "method": "POST",
                "url": "https://example.com/api",
                "headers": "Proxy-Authorization: secret123\nX-CSRF-Token: csrf456\nX-Telegram-Bot-Api-Secret-Token: tg789\nContent-Type: application/json",
            }
        ],
    }
    encoded = encode_workflow_recipe(wf)
    assert "secret123" not in encoded["recipe"]
    assert "csrf456" not in encoded["recipe"]
    assert "tg789" not in encoded["recipe"]
    decoded = decode_workflow_recipe(encoded["recipe"])
    assert decoded["tags"] == ["机场", "主力"]

    import base64
    import zlib

    nested: object = {"a": 1}
    for _ in range(15):
        nested = {"wrap": nested}
    payload = {"name": "Deep", "steps": [{"id": "s1", "type": "send_message"}], "meta": nested}
    raw = "tgsp-recipe:v1:" + base64.urlsafe_b64encode(
        zlib.compress(json.dumps(payload).encode("utf-8"))
    ).rstrip(b"=").decode("ascii")
    with pytest.raises(ValueError, match="嵌套过深"):
        decode_workflow_recipe(raw)


def test_list_workflows_supports_tag_query_param(monkeypatch):
    from backend.api.routes import workflows as wf_route

    sample = [
        {"id": "1", "name": "A", "tags": ["实机测试", "批量"]},
        {"id": "2", "name": "B", "tags": ["日常"]},
    ]
    monkeypatch.setattr(
        wf_route,
        "get_workflow_service",
        lambda: SimpleNamespace(list_workflows=lambda: sample),
    )
    app = FastAPI()
    app.include_router(wf_route.router, prefix="/api/workflows")
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=1, username="admin")
    client = TestClient(app)

    r_all = client.get("/api/workflows")
    assert r_all.status_code == 200
    assert len(r_all.json()) == 2

    r_tag = client.get("/api/workflows", params={"tag": "#实机测试"})
    assert r_tag.status_code == 200
    assert [w["id"] for w in r_tag.json()] == ["1"]


def test_logging_redaction_and_empty_peer_fail_closed(monkeypatch):
    txt = "Authorization: Basic dXNlcjpwYXNz Cookie: sid=abcdef {'api_key': 'supersecret123'}"
    red = redact_sensitive_text(txt)
    assert "dXNlcjpwYXNz" not in red
    assert "sid=abcdef" not in red
    assert "supersecret123" not in red

    monkeypatch.setenv("APP_TRUST_PROXY_HEADERS", "true")
    assert _is_trusted_proxy_peer("") is False


def test_proxy_pool_blocks_metadata_and_redacts_error():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from backend.core.database import Base
    from backend.services.proxy_pool import add_proxy_node, serialize_proxy_node

    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    db = sessionmaker(bind=engine)()
    try:
        with pytest.raises(ValueError):
            add_proxy_node(db, url="http://169.254.169.254:80", name="meta")
        with pytest.raises(ValueError):
            add_proxy_node(db, url="http://203.0.113.10:8080", name="testnet")
        node = add_proxy_node(db, url="http://8.8.8.8:8080", name="pub")
        assert node.id is not None
        node.last_error = "Failed via http://user:topsecret@8.8.8.8:8080"
        ser = serialize_proxy_node(node, assigned_map={})
        assert "topsecret" not in ser["last_error"]
    finally:
        db.close()


def test_all_builtin_templates_have_bilingual_fields_and_tags():
    from backend.services.workflow_modules.templates import get_builtin_templates

    templates = get_builtin_templates()
    assert len(templates) >= 21
    for tpl in templates:
        for field in ("name_zh", "name_en", "description_zh", "description_en"):
            val = str(tpl.get(field) or "").strip()
            assert val, f"template {tpl.get('id')} missing {field}"
        tags = tpl.get("tags")
        assert isinstance(tags, list) and len(tags) > 0, f"template {tpl.get('id')} missing tags"


def test_import_workflows_batch_preserves_tags_and_bulk_proxy_blocks_metadata(tmp_path: Path, monkeypatch):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from backend.core.database import Base
    from backend.services.proxy_pool import bulk_import_proxies
    from backend.services.workflows import WorkflowService

    fake_settings = SimpleNamespace(
        resolve_base_dir=lambda: tmp_path,
        resolve_workdir=lambda: tmp_path,
        resolve_session_dir=lambda: tmp_path / "sessions",
    )
    monkeypatch.setattr("backend.services.workflows.get_settings", lambda: fake_settings)
    svc = WorkflowService()
    res = svc.import_workflows_batch(
        [
            {
                "name": "RecipeTagFlow",
                "tags": ["#机场", "批量"],
                "steps": [{"id": "s1", "type": "send_message", "text": "/hi"}],
            }
        ],
        conflict_mode="rename",
    )
    assert len(res["created_ids"]) == 1
    created = svc.get_workflow(res["created_ids"][0])
    assert created is not None
    assert created["tags"] == ["机场", "批量"]

    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    db = sessionmaker(bind=engine)()
    try:
        imp = bulk_import_proxies(db, "http://169.254.169.254:80\nhttp://8.8.8.8:8080")
        assert imp["added"] == 1
        assert len(imp["errors"]) == 1
    finally:
        db.close()
