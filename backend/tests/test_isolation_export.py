import io
from unittest.mock import AsyncMock
from openpyxl import load_workbook
from app.config import settings
from tests.conftest import auth_headers_for


def test_user_isolation_missing_key_and_xlsx_export(client, monkeypatch):
    admin_headers = auth_headers_for(client, settings.bootstrap_admin_email, settings.bootstrap_admin_password)

    # Create a second normal user B
    user_b_resp = client.post(
        "/api/admin/users",
        headers=admin_headers,
        json={
            "email": "userb@example.com",
            "full_name": "User B",
            "password": "StrongPassword123!",
            "role": "user",
        },
    )
    assert user_b_resp.status_code == 200, user_b_resp.text
    user_b_headers = auth_headers_for(client, "userb@example.com", "StrongPassword123!")

    csv_bytes = (
        "Email\n"
        "alice@acme.example\n"
        "\n"
        "bad-email\n"
        "bob@gmail.com\n"
    ).encode("utf-8")

    # Analyze works without an API key and reports api_key_configured=False
    analyze_resp = client.post(
        "/api/validation/analyze",
        headers=admin_headers,
        files={"file": ("small.csv", csv_bytes, "text/csv")},
    )
    assert analyze_resp.status_code == 200, analyze_resp.text
    analyze_body = analyze_resp.json()
    assert analyze_body["api_key_configured"] is False
    assert analyze_body["summary"]["valid_unique"] == 2
    assert analyze_body["summary"]["blank_count"] == 1
    assert analyze_body["summary"]["invalid_count"] == 1

    # Creating a job without a saved API key returns 400
    no_key_resp = client.post(
        "/api/validation/jobs",
        headers=admin_headers,
        files={"file": ("small.csv", csv_bytes, "text/csv")},
        data={"keywords": "CRM"},
    )
    assert no_key_resp.status_code == 400

    # Save admin key and mock website/classifier
    class _FakeModels:
        list = AsyncMock(return_value=[])

    class _FakeOpenAIClient:
        models = _FakeModels()

        async def close(self):
            return None

    monkeypatch.setattr("app.routes.auth.AsyncOpenAI", lambda api_key: _FakeOpenAIClient())
    assert (
        client.put("/api/auth/api-key", headers=admin_headers, json={"api_key": "sk-admin-key-1234567890WXYZ"}).status_code
        == 200
    )

    async def fake_fetch(domain: str) -> dict:
        return {"url": f"https://{domain}", "text": "=HYPERLINK(\"http://evil\") CRM tool", "status": "fetched"}

    async def fake_classify(ai_client, model: str, domain: str, website: dict, keywords: list[str]) -> dict:
        return {
            "company_name": "=CMD()",
            "industry": "CRM Software",
            "match": True,
            "matched_keywords": ["CRM"],
            "reason": "+Formula test reason",
            "confidence": 0.88,
        }

    monkeypatch.setattr("app.services.processor.fetch_company_text", fake_fetch)
    monkeypatch.setattr("app.services.processor.classify_company", fake_classify)

    create_resp = client.post(
        "/api/validation/jobs",
        headers=admin_headers,
        files={"file": ("small.csv", csv_bytes, "text/csv")},
        data={"keywords": "CRM"},
    )
    assert create_resp.status_code == 200, create_resp.text
    job_id = create_resp.json()["job_id"]

    # User B gets 404 on User A's job, results, issues, retry, and export
    assert client.get(f"/api/validation/jobs/{job_id}", headers=user_b_headers).status_code == 404
    assert client.get(f"/api/validation/jobs/{job_id}/results", headers=user_b_headers).status_code == 404
    assert client.get(f"/api/validation/jobs/{job_id}/issues", headers=user_b_headers).status_code == 404
    assert client.post(f"/api/validation/jobs/{job_id}/retry", headers=user_b_headers).status_code == 404
    assert client.get(f"/api/validation/jobs/{job_id}/export", headers=user_b_headers).status_code == 404

    job = client.get(f"/api/validation/jobs/{job_id}", headers=admin_headers).json()
    assert job["processed_count"] == 2  # 1 company email + 1 gmail generic

    # Results pagination limit/offset
    paged = client.get(
        f"/api/validation/jobs/{job_id}/results",
        headers=admin_headers,
        params={"limit": 1, "offset": 1},
    )
    assert paged.status_code == 200
    assert len(paged.json()) == 1

    # Export workbook
    export_resp = client.get(f"/api/validation/jobs/{job_id}/export", headers=admin_headers)
    assert export_resp.status_code == 200
    wb = load_workbook(io.BytesIO(export_resp.content))
    assert wb.sheetnames == ["All", "Matching", "Non-matching", "Uncertain", "Sheet issues"]

    ws_all = wb["All"]
    # 1 header row + processed_count data rows
    assert ws_all.max_row == 1 + job["processed_count"]
    # Formula injection cells are prefixed with '
    all_rows = list(ws_all.iter_rows(min_row=2, values_only=True))
    acme_row = next(r for r in all_rows if r[0] == "alice@acme.example")
    assert acme_row[2] == "'=CMD()"
    assert acme_row[7] == "'+Formula test reason"

    ws_issues = wb["Sheet issues"]
    assert ws_issues.max_row == 3  # header + 1 invalid + 1 blank

    # Matching-only export excludes non-matching and uncertain rows
    matching_export = client.get(
        f"/api/validation/jobs/{job_id}/export",
        headers=admin_headers,
        params={"result_status": "matching"},
    )
    assert matching_export.status_code == 200
    wb_match = load_workbook(io.BytesIO(matching_export.content))
    assert wb_match["All"].max_row == 2  # header + alice@acme.example only
    assert wb_match["Matching"].max_row == 2
    assert wb_match["Non-matching"].max_row == 1  # header only
    assert wb_match["Uncertain"].max_row == 1  # header only
