from unittest.mock import AsyncMock
from app.config import settings
from tests.conftest import auth_headers_for


def test_api_key_persists_masked_across_sessions_and_never_exposes_raw(client, monkeypatch):
    monkeypatch.setattr("app.routes.auth.AsyncOpenAI", lambda api_key: _FakeOpenAIClient())

    headers = auth_headers_for(client, settings.bootstrap_admin_email, settings.bootstrap_admin_password)
    raw_key = "sk-test-super-secret-value-987654321WXYZ"

    # Save key with surrounding whitespace/newline to verify stripping
    put_resp = client.put("/api/auth/api-key", headers=headers, json={"api_key": f"  {raw_key}\n"})
    assert put_resp.status_code == 200, put_resp.text
    put_body = put_resp.json()
    assert put_body["configured"] is True
    assert put_body["masked"] == "••••••••WXYZ"
    assert put_body["updated_at"] is not None
    assert raw_key not in put_resp.text

    # Re-login as a brand new session
    new_headers = auth_headers_for(client, settings.bootstrap_admin_email, settings.bootstrap_admin_password)
    status_resp = client.get("/api/auth/api-key/status", headers=new_headers)
    assert status_resp.status_code == 200
    status_body = status_resp.json()
    assert status_body["configured"] is True
    assert status_body["masked"] == "••••••••WXYZ"
    assert status_body["updated_at"] is not None
    assert raw_key not in status_resp.text

    # Delete key
    del_resp = client.delete("/api/auth/api-key", headers=new_headers)
    assert del_resp.status_code == 200
    assert del_resp.json()["configured"] is False

    status_after_del = client.get("/api/auth/api-key/status", headers=new_headers)
    assert status_after_del.status_code == 200
    assert status_after_del.json()["configured"] is False
    assert status_after_del.json()["masked"] is None


class _FakeModels:
    list = AsyncMock(return_value=[])


class _FakeOpenAIClient:
    models = _FakeModels()

    async def close(self):
        return None
