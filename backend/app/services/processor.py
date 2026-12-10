import asyncio
from datetime import datetime, timezone
import json
import uuid
import openai
from openai import AsyncOpenAI
from sqlalchemy import func, or_, text
from sqlalchemy.orm import Session
from ..config import settings
from ..db import SessionLocal
from ..models import UserApiKey, ValidationJob, ValidationResult
from ..security import decrypt_secret
from .classifier import classify_company
from .research import GENERIC_DOMAINS, fetch_company_text


class FatalOpenAIError(Exception):
    pass


def _fatal_error_message(exc: Exception) -> str | None:
    if isinstance(exc, openai.AuthenticationError):
        return "The AI API key was rejected or is invalid. Update the key in Settings, then click Retry."
    if isinstance(exc, openai.PermissionDeniedError):
        return "The AI API key lacks permission for this model or endpoint. Update the key in Settings, then click Retry."
    if isinstance(exc, openai.RateLimitError):
        code = getattr(exc, "code", None)
        if not code and isinstance(getattr(exc, "body", None), dict):
            code = exc.body.get("code")
        if code == "insufficient_quota":
            return "The AI API account has insufficient quota. Add credits or update the key in Settings, then click Retry."
    return None


def _refresh_job_counts(db: Session, job_uuid: uuid.UUID) -> int:
    rows = (
        db.query(ValidationResult.result_status, func.count(ValidationResult.id))
        .filter(ValidationResult.job_id == job_uuid)
        .group_by(ValidationResult.result_status)
        .all()
    )
    counts = {status: count for status, count in rows}
    matching = counts.get("matching", 0)
    non_matching = counts.get("non_matching", 0)
    review = counts.get("needs_review", 0)
    processed = matching + non_matching + review

    db.query(ValidationJob).filter(ValidationJob.id == job_uuid).update(
        {
            "matching_count": matching,
            "non_matching_count": non_matching,
            "review_count": review,
            "processed_count": processed,
        },
        synchronize_session=False,
    )
    return processed


def _prepare_job(job_uuid: uuid.UUID, user_uuid: uuid.UUID) -> dict | None:
    db = SessionLocal()
    try:
        job = db.query(ValidationJob).filter(ValidationJob.id == job_uuid).first()
        if not job:
            return None
        if job.user_id != user_uuid:
            job.status = "failed"
            job.stage = "stopped"
            job.error_message = "Job owner mismatch."
            job.completed_at = datetime.now(timezone.utc)
            db.commit()
            return None

        now = datetime.now(timezone.utc)
        job.status = "processing"
        job.stage = "preparing"
        job.error_message = None
        if not job.started_at:
            job.started_at = now
        job.completed_at = None
        db.commit()

        key_row = db.query(UserApiKey).filter(UserApiKey.user_id == job.user_id).first()
        if not key_row:
            processed = _refresh_job_counts(db, job_uuid)
            job.status = "partial" if processed > 0 else "failed"
            job.stage = "stopped"
            job.error_message = "No AI API key configured for this user. Save your key in Settings, then click Retry."
            job.completed_at = datetime.now(timezone.utc)
            db.commit()
            return None

        try:
            api_key = decrypt_secret(key_row.encrypted_key)
        except Exception:
            processed = _refresh_job_counts(db, job_uuid)
            job.status = "partial" if processed > 0 else "failed"
            job.stage = "stopped"
            job.error_message = "Stored AI API key could not be decrypted. Re-save your key in Settings, then click Retry."
            job.completed_at = datetime.now(timezone.utc)
            db.commit()
            return None

        domain_rows = (
            db.query(ValidationResult.domain)
            .filter(
                ValidationResult.job_id == job_uuid,
                or_(
                    ValidationResult.result_status == "pending",
                    ValidationResult.research_status == "error",
                ),
            )
            .distinct()
            .all()
        )
        unfinished_domains = [r.domain for r in domain_rows if r.domain]
        return {
            "api_key": api_key,
            "unfinished_domains": unfinished_domains,
            "batch_size": job.batch_size or settings.batch_size,
            "total_batches": job.total_batches or 0,
        }
    finally:
        db.close()


def _mark_generic_domains(job_uuid: uuid.UUID, generic_domains: list[str]) -> None:
    if not generic_domains:
        return
    db = SessionLocal()
    try:
        now = datetime.now(timezone.utc)
        db.query(ValidationResult).filter(
            ValidationResult.job_id == job_uuid,
            ValidationResult.domain.in_(generic_domains),
            or_(
                ValidationResult.result_status == "pending",
                ValidationResult.research_status == "error",
            ),
        ).update(
            {
                "company_name": None,
                "industry": None,
                "result_status": "needs_review",
                "matched_keywords": [],
                "reason": "Generic email provider; the company cannot be identified from this email domain.",
                "confidence": 0.0,
                "website_url": None,
                "research_status": "generic_email_provider",
                "processed_at": now,
            },
            synchronize_session=False,
        )
        _refresh_job_counts(db, job_uuid)
        db.commit()
    finally:
        db.close()


def _update_job_stage(job_uuid: uuid.UUID, stage: str, total_batches: int | None = None) -> None:
    db = SessionLocal()
    try:
        values: dict = {"stage": stage}
        if total_batches is not None:
            values["total_batches"] = total_batches
        db.query(ValidationJob).filter(ValidationJob.id == job_uuid).update(values, synchronize_session=False)
        db.commit()
    finally:
        db.close()


def _persist_batch_and_refresh(
    job_uuid: uuid.UUID,
    domain_updates: list[tuple[str, dict]],
    completed_batches: int,
) -> None:
    db = SessionLocal()
    try:
        if domain_updates:
            payload = [
                {
                    "domain": domain,
                    "company_name": fields["company_name"],
                    "industry": fields["industry"],
                    "result_status": fields["result_status"],
                    "matched_keywords": fields["matched_keywords"] or [],
                    "reason": fields["reason"],
                    "confidence": float(fields["confidence"] or 0),
                    "website_url": fields["website_url"],
                    "research_status": fields["research_status"],
                    "processed_at": fields["processed_at"].isoformat(),
                }
                for domain, fields in domain_updates
            ]
            db.execute(
                text(
                    """
                    UPDATE validation_results AS vr
                    SET
                        company_name = v.company_name,
                        industry = v.industry,
                        result_status = v.result_status,
                        matched_keywords = v.matched_keywords,
                        reason = v.reason,
                        confidence = v.confidence,
                        website_url = v.website_url,
                        research_status = v.research_status,
                        processed_at = v.processed_at
                    FROM jsonb_to_recordset(CAST(:payload AS jsonb)) AS v(
                        domain text,
                        company_name text,
                        industry text,
                        result_status text,
                        matched_keywords jsonb,
                        reason text,
                        confidence numeric,
                        website_url text,
                        research_status text,
                        processed_at timestamptz
                    )
                    WHERE vr.job_id = :job_id
                      AND vr.domain = v.domain
                      AND (vr.result_status = 'pending' OR vr.research_status = 'error')
                    """
                ),
                {"payload": json.dumps(payload), "job_id": job_uuid},
            )
        _refresh_job_counts(db, job_uuid)
        db.query(ValidationJob).filter(ValidationJob.id == job_uuid).update(
            {"completed_batches": completed_batches},
            synchronize_session=False,
        )
        db.commit()
    finally:
        db.close()


def _mark_job_stopped(job_uuid: uuid.UUID, error_message: str) -> None:
    db = SessionLocal()
    try:
        processed = _refresh_job_counts(db, job_uuid)
        db.query(ValidationJob).filter(ValidationJob.id == job_uuid).update(
            {
                "status": "partial" if processed > 0 else "failed",
                "stage": "stopped",
                "error_message": error_message[:1000],
                "completed_at": datetime.now(timezone.utc),
            },
            synchronize_session=False,
        )
        db.commit()
    finally:
        db.close()


def _finalize_job(job_uuid: uuid.UUID) -> None:
    db = SessionLocal()
    try:
        _refresh_job_counts(db, job_uuid)
        db.query(ValidationJob).filter(ValidationJob.id == job_uuid).update(
            {
                "status": "completed",
                "stage": "done",
                "completed_at": datetime.now(timezone.utc),
            },
            synchronize_session=False,
        )
        db.commit()
    finally:
        db.close()


def recover_interrupted_jobs() -> int:
    db = SessionLocal()
    try:
        stuck_jobs = (
            db.query(ValidationJob)
            .filter(ValidationJob.status.in_(["queued", "validating", "processing"]))
            .all()
        )
        now = datetime.now(timezone.utc)
        for job in stuck_jobs:
            processed = _refresh_job_counts(db, job.id)
            job.status = "partial" if processed > 0 else "failed"
            job.stage = "interrupted"
            job.error_message = "Processing was interrupted by a server restart. Click Retry to continue."
            job.completed_at = now
        db.commit()
        return len(stuck_jobs)
    finally:
        db.close()


async def run_job(job_id: str, user_id: str, keywords: list[str]) -> None:
    job_uuid = uuid.UUID(job_id)
    user_uuid = uuid.UUID(user_id)

    try:
        prep = await asyncio.to_thread(_prepare_job, job_uuid, user_uuid)
        if not prep:
            return
    except Exception as exc:
        await asyncio.to_thread(_mark_job_stopped, job_uuid, str(exc))
        return

    api_key = prep["api_key"]
    unfinished_domains = prep["unfinished_domains"]
    batch_size = max(1, prep["batch_size"])
    stored_total_batches = prep["total_batches"]

    generic_domains = [d for d in unfinished_domains if d.lower() in GENERIC_DOMAINS]
    research_domains = sorted([d for d in unfinished_domains if d.lower() not in GENERIC_DOMAINS])

    try:
        if generic_domains:
            await asyncio.to_thread(_mark_generic_domains, job_uuid, generic_domains)

        batches = [
            research_domains[i : i + batch_size]
            for i in range(0, len(research_domains), batch_size)
        ]
        effective_total_batches = max(stored_total_batches, len(batches))
        already_done_batches = max(0, effective_total_batches - len(batches))

        if not batches:
            await asyncio.to_thread(_finalize_job, job_uuid)
            return

        client = AsyncOpenAI(api_key=api_key, max_retries=5, timeout=60)
        ai_semaphore = asyncio.Semaphore(max(1, settings.ai_concurrency))

        async def process_domain(domain: str) -> tuple[str, dict]:
            async with ai_semaphore:
                try:
                    website = await fetch_company_text(domain)
                    result = await classify_company(client, settings.openai_model, domain, website, keywords)
                except Exception as exc:
                    fatal_msg = _fatal_error_message(exc)
                    if fatal_msg:
                        raise FatalOpenAIError(fatal_msg) from exc
                    return domain, {
                        "company_name": None,
                        "industry": None,
                        "result_status": "needs_review",
                        "matched_keywords": [],
                        "reason": f"Processing error: {str(exc)[:500]}",
                        "confidence": 0.0,
                        "website_url": None,
                        "research_status": "error",
                        "processed_at": datetime.now(timezone.utc),
                    }

                status = (
                    "matching"
                    if result["match"] is True
                    else ("non_matching" if result["match"] is False else "needs_review")
                )
                return domain, {
                    "company_name": result["company_name"],
                    "industry": result["industry"],
                    "result_status": status,
                    "matched_keywords": result["matched_keywords"],
                    "reason": result["reason"],
                    "confidence": result["confidence"],
                    "website_url": website.get("url"),
                    "research_status": website["status"],
                    "processed_at": datetime.now(timezone.utc),
                }

        try:
            for batch_idx, batch_domains in enumerate(batches, start=1):
                current_batch_num = already_done_batches + batch_idx
                await asyncio.to_thread(
                    _update_job_stage,
                    job_uuid,
                    f"batch {current_batch_num}/{effective_total_batches}",
                    effective_total_batches if stored_total_batches != effective_total_batches else None,
                )

                tasks = [asyncio.create_task(process_domain(domain)) for domain in batch_domains]
                try:
                    batch_results = await asyncio.gather(*tasks)
                except FatalOpenAIError as fatal_exc:
                    for task in tasks:
                        if not task.done():
                            task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
                    await asyncio.to_thread(_mark_job_stopped, job_uuid, str(fatal_exc))
                    return

                await asyncio.to_thread(
                    _persist_batch_and_refresh,
                    job_uuid,
                    list(batch_results),
                    current_batch_num,
                )
        finally:
            await client.close()

        await asyncio.to_thread(_finalize_job, job_uuid)
    except Exception as exc:
        await asyncio.to_thread(_mark_job_stopped, job_uuid, str(exc))


def process_job_sync(job_id: str, user_id: str, keywords: list[str]) -> None:
    asyncio.run(run_job(job_id, user_id, keywords))
