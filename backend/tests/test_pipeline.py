from unittest.mock import AsyncMock
import httpx
import openai
from app.config import settings
from tests.conftest import auth_headers_for


def _build_700_row_csv(domain_count: int = 120) -> bytes:
    lines = ["Email"]
    for i in range(700):
        d = i % domain_count
        lines.append(f"contact{i}@company{d}.example")
    return "\n".join(lines).encode("utf-8")


def _configure_dummy_key(client, headers, monkeypatch):
    class _FakeModels:
        list = AsyncMock(return_value=[])

    class _FakeOpenAIClient:
        models = _FakeModels()

        async def close(self):
            return None

    monkeypatch.setattr("app.routes.auth.AsyncOpenAI", lambda api_key: _FakeOpenAIClient())
    resp = client.put("/api/auth/api-key", headers=headers, json={"api_key": "sk-test-pipeline-key-1234567890ABCD"})
    assert resp.status_code == 200


def test_pipeline_batches_unique_domains_and_counts(client, monkeypatch):
    headers = auth_headers_for(client, settings.bootstrap_admin_email, settings.bootstrap_admin_password)
    _configure_dummy_key(client, headers, monkeypatch)

    called_domains: list[str] = []

    async def fake_fetch(domain: str) -> dict:
        return {"url": f"https://{domain}", "text": f"Welcome to {domain} CRM platform", "status": "fetched"}

    async def fake_classify(ai_client, model: str, domain: str, website: dict, keywords: list[str]) -> dict:
        called_domains.append(domain)
        idx = int(domain.replace("company", "").replace(".example", ""))
        if idx % 3 == 0:
            return {
                "company_name": domain,
                "industry": "Software",
                "match": True,
                "matched_keywords": ["CRM"],
                "reason": "Provides CRM software",
                "confidence": 0.9,
            }
        if idx % 3 == 1:
            return {
                "company_name": domain,
                "industry": "Retail",
                "match": False,
                "matched_keywords": [],
                "reason": "Retail store",
                "confidence": 0.85,
            }
        return {
            "company_name": domain,
            "industry": None,
            "match": None,
            "matched_keywords": [],
            "reason": "Insufficient details",
            "confidence": 0.2,
        }

    monkeypatch.setattr("app.services.processor.fetch_company_text", fake_fetch)
    monkeypatch.setattr("app.services.processor.classify_company", fake_classify)

    csv_bytes = _build_700_row_csv(120)
    create_resp = client.post(
        "/api/validation/jobs",
        headers=headers,
        files={"file": ("leads700.csv", csv_bytes, "text/csv")},
        data={"keywords": "CRM"},
    )
    assert create_resp.status_code == 200, create_resp.text
    job_id = create_resp.json()["job_id"]

    job_resp = client.get(f"/api/validation/jobs/{job_id}", headers=headers)
    assert job_resp.status_code == 200
    job = job_resp.json()

    assert len(called_domains) == 120
    assert len(set(called_domains)) == 120
    assert job["status"] == "completed"
    assert job["stage"] == "done"
    assert job["total_batches"] == 5
    assert job["completed_batches"] == 5
    assert job["processed_count"] == 700
    assert job["pending_count"] == 0
    assert job["matching_count"] + job["non_matching_count"] + job["review_count"] == 700


def test_pipeline_fatal_auth_error_pauses_partial_and_retry_resumes_unfinished(client, monkeypatch):
    headers = auth_headers_for(client, settings.bootstrap_admin_email, settings.bootstrap_admin_password)
    _configure_dummy_key(client, headers, monkeypatch)

    async def fake_fetch(domain: str) -> dict:
        return {"url": f"https://{domain}", "text": f"About {domain} CRM tools", "status": "fetched"}

    first_pass_calls: list[str] = []

    async def fail_on_batch_3(ai_client, model: str, domain: str, website: dict, keywords: list[str]) -> dict:
        first_pass_calls.append(domain)
        # Batch size is 25, so batches 1 & 2 cover 50 calls. Fail on batch 3.
        if len(first_pass_calls) > 50:
            req = httpx.Request("POST", "https://api.openai.com/v1/chat/completions")
            resp = httpx.Response(401, request=req)
            raise openai.AuthenticationError("Invalid API key", response=resp, body=None)
        return {
            "company_name": domain,
            "industry": "Software",
            "match": True,
            "matched_keywords": ["CRM"],
            "reason": "Matches CRM",
            "confidence": 0.92,
        }

    monkeypatch.setattr("app.services.processor.fetch_company_text", fake_fetch)
    monkeypatch.setattr("app.services.processor.classify_company", fail_on_batch_3)

    csv_bytes = _build_700_row_csv(120)
    create_resp = client.post(
        "/api/validation/jobs",
        headers=headers,
        files={"file": ("leads700.csv", csv_bytes, "text/csv")},
        data={"keywords": '["CRM"]'},
    )
    assert create_resp.status_code == 200, create_resp.text
    job_id = create_resp.json()["job_id"]

    partial_job = client.get(f"/api/validation/jobs/{job_id}", headers=headers).json()
    assert partial_job["status"] == "partial"
    assert partial_job["completed_batches"] == 2
    assert partial_job["total_batches"] == 5
    assert partial_job["processed_count"] < 700
    assert partial_job["pending_count"] > 0
    assert "Retry" in partial_job["error_message"]

    pending_rows = client.get(
        f"/api/validation/jobs/{job_id}/results",
        headers=headers,
        params={"result_status": "pending"},
    ).json()
    expected_unfinished_domains = {r["domain"] for r in pending_rows}
    assert len(expected_unfinished_domains) == 70

    # Now fix classifier and retry
    retry_calls: list[str] = []

    async def succeed_on_retry(ai_client, model: str, domain: str, website: dict, keywords: list[str]) -> dict:
        retry_calls.append(domain)
        return {
            "company_name": domain,
            "industry": "Software",
            "match": True,
            "matched_keywords": ["CRM"],
            "reason": "Matches CRM on retry",
            "confidence": 0.95,
        }

    monkeypatch.setattr("app.services.processor.classify_company", succeed_on_retry)
    retry_resp = client.post(f"/api/validation/jobs/{job_id}/retry", headers=headers)
    assert retry_resp.status_code == 200, retry_resp.text

    done_job = client.get(f"/api/validation/jobs/{job_id}", headers=headers).json()
    assert done_job["status"] == "completed"
    assert done_job["stage"] == "done"
    assert done_job["completed_batches"] == 5
    assert done_job["total_batches"] == 5
    assert done_job["processed_count"] == 700
    assert set(retry_calls) == expected_unfinished_domains
    assert len(retry_calls) == 70
