import asyncio
import io
import json
import re
import uuid
from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import StreamingResponse
from openpyxl import Workbook
from sqlalchemy import insert, update
from sqlalchemy.orm import Session
from ..config import settings
from ..db import get_db
from ..models import UserApiKey, ValidationJob, ValidationResult
from ..security import decrypt_secret, get_current_user
from ..services.file_validation import analyze_upload
from ..services.processor import process_job_sync

router = APIRouter(prefix="/validation", tags=["Validation"])

CLASSIFICATION_LABELS = {
    "matching": "Matching",
    "non_matching": "Non-matching",
    "needs_review": "Uncertain",
    "pending": "Pending",
}

RESULT_HEADERS = [
    "Email",
    "Domain",
    "Company",
    "Industry",
    "Website/Source URL",
    "Matched Keywords",
    "Classification",
    "Reason",
    "Confidence",
    "Research status",
]


def _safe_excel_cell(value):
    if isinstance(value, str) and value.startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def _parse_keywords(raw: str) -> list[str]:
    text = (raw or "").strip()
    if not text:
        raise HTTPException(400, "Enter at least one industry keyword or service")

    candidates: list[str]
    try:
        parsed = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        candidates = re.split(r"[,;\r\n]+", text)
    else:
        if isinstance(parsed, list):
            candidates = [str(item) for item in parsed]
        elif isinstance(parsed, str):
            candidates = re.split(r"[,;\r\n]+", parsed)
        else:
            raise HTTPException(400, "Keywords must be a JSON array or separated text")

    cleaned: list[str] = []
    seen_lower: set[str] = set()
    for item in candidates:
        term = item.strip()[:100].strip()
        if not term:
            continue
        key = term.lower()
        if key in seen_lower:
            continue
        seen_lower.add(key)
        cleaned.append(term)
        if len(cleaned) >= 50:
            break

    if not cleaned:
        raise HTTPException(400, "Enter at least one industry keyword or service")
    return cleaned


def _has_usable_api_key(db: Session, user_uuid: uuid.UUID) -> bool:
    record = db.query(UserApiKey).filter(UserApiKey.user_id == user_uuid).first()
    if not record:
        return False
    try:
        decrypt_secret(record.encrypted_key)
        return True
    except HTTPException:
        return False


def _get_owned_job(db: Session, job_id: str, user_uuid: uuid.UUID) -> ValidationJob:
    try:
        job_uuid = uuid.UUID(job_id)
    except ValueError:
        raise HTTPException(404, "Validation job not found")
    job = db.query(ValidationJob).filter(ValidationJob.id == job_uuid, ValidationJob.user_id == user_uuid).first()
    if not job:
        raise HTTPException(404, "Validation job not found")
    return job


def serialize_job(job: ValidationJob) -> dict:
    total = job.total_count or 0
    processed = job.processed_count or 0
    percent = round((processed / total) * 100, 1) if total > 0 else 0.0
    return {
        "id": str(job.id),
        "user_id": str(job.user_id),
        "keywords": job.keywords,
        "status": job.status,
        "source_filename": job.source_filename,
        "email_column": job.email_column,
        "stage": job.stage,
        "total_rows": job.total_rows,
        "total_count": total,
        "blank_count": job.blank_count,
        "invalid_count": job.invalid_count,
        "duplicate_count": job.duplicate_count,
        "generic_count": job.generic_count,
        "unique_domains": job.unique_domains,
        "batch_size": job.batch_size,
        "total_batches": job.total_batches,
        "completed_batches": job.completed_batches,
        "processed_count": processed,
        "pending_count": max(0, total - processed),
        "percent": percent,
        "matching_count": job.matching_count,
        "non_matching_count": job.non_matching_count,
        "review_count": job.review_count,
        "error_message": job.error_message,
        "created_at": job.created_at,
        "started_at": job.started_at,
        "completed_at": job.completed_at,
    }


def serialize_result(result: ValidationResult) -> dict:
    return {
        "id": str(result.id),
        "job_id": str(result.job_id),
        "user_id": str(result.user_id),
        "email": result.email,
        "domain": result.domain,
        "company_name": result.company_name,
        "industry": result.industry,
        "result_status": result.result_status,
        "matched_keywords": result.matched_keywords or [],
        "reason": result.reason,
        "confidence": float(result.confidence or 0),
        "website_url": result.website_url,
        "research_status": result.research_status,
        "processed_at": result.processed_at,
        "created_at": result.created_at,
    }


@router.post("/analyze")
async def analyze_file(
    file: UploadFile = File(...),
    email_column: str | None = Form(None),
    user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    content = await file.read()
    if len(content) > settings.max_upload_bytes:
        raise HTTPException(413, "File exceeds configured upload size limit")

    analysis = await asyncio.to_thread(analyze_upload, file.filename, content, email_column)
    user_uuid = uuid.UUID(user["id"])
    return {
        "summary": analysis["summary"],
        "issues": analysis["issues"],
        "issues_truncated": analysis["issues_truncated"],
        "api_key_configured": _has_usable_api_key(db, user_uuid),
    }


@router.post("/jobs")
async def create_job(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    keywords: str = Form(...),
    email_column: str | None = Form(None),
    user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    content = await file.read()
    if len(content) > settings.max_upload_bytes:
        raise HTTPException(413, "File exceeds configured upload size limit")

    keyword_list = _parse_keywords(keywords)
    user_uuid = uuid.UUID(user["id"])
    if not _has_usable_api_key(db, user_uuid):
        raise HTTPException(400, "Save your individual AI API key in Settings before validation")

    analysis = await asyncio.to_thread(analyze_upload, file.filename, content, email_column)
    summary = analysis["summary"]
    rows = analysis["rows"]

    job = ValidationJob(
        user_id=user_uuid,
        keywords=keyword_list,
        status="queued",
        stage="preparing",
        source_filename=summary["filename"],
        email_column=summary["email_column"],
        total_rows=summary["total_rows"],
        total_count=summary["valid_unique"],
        blank_count=summary["blank_count"],
        invalid_count=summary["invalid_count"],
        duplicate_count=summary["duplicate_count"],
        generic_count=summary["generic_count"],
        unique_domains=summary["unique_domains"],
        batch_size=summary["batch_size"],
        total_batches=summary["estimated_batches"],
        completed_batches=0,
        processed_count=0,
        issues=analysis["issues"],
    )
    db.add(job)
    db.flush()

    for start in range(0, len(rows), 1000):
        chunk = [
            {
                "id": uuid.uuid4(),
                "job_id": job.id,
                "user_id": user_uuid,
                "email": r["email"],
                "domain": r["domain"],
                "result_status": "pending",
                "matched_keywords": [],
                "confidence": 0,
            }
            for r in rows[start : start + 1000]
        ]
        db.execute(insert(ValidationResult), chunk)
    db.commit()
    db.refresh(job)

    background_tasks.add_task(process_job_sync, str(job.id), user["id"], keyword_list)
    return {
        "job_id": str(job.id),
        "status": "queued",
        "total_count": job.total_count,
        "summary": summary,
    }


@router.get("/jobs")
def my_jobs(user=Depends(get_current_user), db: Session = Depends(get_db)):
    user_uuid = uuid.UUID(user["id"])
    jobs = (
        db.query(ValidationJob)
        .filter(ValidationJob.user_id == user_uuid)
        .order_by(ValidationJob.created_at.desc())
        .all()
    )
    return [serialize_job(j) for j in jobs]


@router.get("/jobs/{job_id}")
def get_job(job_id: str, user=Depends(get_current_user), db: Session = Depends(get_db)):
    user_uuid = uuid.UUID(user["id"])
    job = _get_owned_job(db, job_id, user_uuid)
    return serialize_job(job)


@router.post("/jobs/{job_id}/retry")
def retry_job(
    job_id: str,
    background_tasks: BackgroundTasks,
    user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    user_uuid = uuid.UUID(user["id"])
    job = _get_owned_job(db, job_id, user_uuid)
    if job.status in ("queued", "validating", "processing"):
        raise HTTPException(409, "Validation job is currently running.")
    if not _has_usable_api_key(db, user_uuid):
        raise HTTPException(400, "Save your individual AI API key in Settings before retrying")

    updated = db.execute(
        update(ValidationJob)
        .where(
            ValidationJob.id == job.id,
            ValidationJob.user_id == user_uuid,
            ValidationJob.status.notin_(("queued", "validating", "processing")),
        )
        .values(
            status="queued",
            stage="preparing",
            error_message=None,
            completed_at=None,
        )
    )
    if updated.rowcount == 0:
        db.rollback()
        raise HTTPException(409, "Validation job is currently running.")
    db.commit()
    db.refresh(job)

    background_tasks.add_task(process_job_sync, str(job.id), user["id"], list(job.keywords or []))
    return serialize_job(job)


@router.get("/jobs/{job_id}/issues")
def get_job_issues(job_id: str, user=Depends(get_current_user), db: Session = Depends(get_db)):
    user_uuid = uuid.UUID(user["id"])
    job = _get_owned_job(db, job_id, user_uuid)
    return {
        "job_id": str(job.id),
        "issues": job.issues or [],
        "blank_count": job.blank_count,
        "invalid_count": job.invalid_count,
        "duplicate_count": job.duplicate_count,
    }


@router.get("/jobs/{job_id}/results")
def get_results(
    job_id: str,
    result_status: str = "all",
    limit: int | None = Query(default=None, ge=1, le=50000),
    offset: int = Query(default=0, ge=0),
    user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    user_uuid = uuid.UUID(user["id"])
    job = _get_owned_job(db, job_id, user_uuid)

    query = db.query(ValidationResult).filter(ValidationResult.job_id == job.id)
    if result_status in ("matching", "non_matching", "needs_review", "pending"):
        query = query.filter(ValidationResult.result_status == result_status)
    elif result_status != "all":
        raise HTTPException(400, "Invalid result status")

    query = query.order_by(ValidationResult.email)
    if offset:
        query = query.offset(offset)
    if limit is not None:
        query = query.limit(limit)
    results = query.all()
    return [serialize_result(r) for r in results]


@router.get("/jobs/{job_id}/export")
def export_results(
    job_id: str,
    result_status: str = "all",
    user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if result_status not in ("all", "matching", "non_matching", "needs_review", "pending"):
        raise HTTPException(400, "Invalid result status")

    user_uuid = uuid.UUID(user["id"])
    job = _get_owned_job(db, job_id, user_uuid)
    results = (
        db.query(ValidationResult)
        .filter(ValidationResult.job_id == job.id)
        .order_by(ValidationResult.email)
        .all()
    )

    wb = Workbook()
    ws_all = wb.active
    ws_all.title = "All"
    ws_matching = wb.create_sheet("Matching")
    ws_non_matching = wb.create_sheet("Non-matching")
    ws_uncertain = wb.create_sheet("Uncertain")
    ws_issues = wb.create_sheet("Sheet issues")

    for sheet in (ws_all, ws_matching, ws_non_matching, ws_uncertain):
        sheet.append(RESULT_HEADERS)

    for r in results:
        if result_status != "all" and r.result_status != result_status:
            continue
        row_values = [
            _safe_excel_cell(r.email),
            _safe_excel_cell(r.domain),
            _safe_excel_cell(r.company_name or ""),
            _safe_excel_cell(r.industry or ""),
            _safe_excel_cell(r.website_url or ""),
            _safe_excel_cell(", ".join(r.matched_keywords or [])),
            CLASSIFICATION_LABELS.get(r.result_status, r.result_status),
            _safe_excel_cell(r.reason or ""),
            round(float(r.confidence or 0), 3),
            _safe_excel_cell(r.research_status or ""),
        ]
        ws_all.append(row_values)
        if r.result_status == "matching":
            ws_matching.append(row_values)
        elif r.result_status == "non_matching":
            ws_non_matching.append(row_values)
        elif r.result_status == "needs_review":
            ws_uncertain.append(row_values)

    ws_issues.append(["Row", "Type", "Value", "Reason"])
    for issue in job.issues or []:
        ws_issues.append(
            [
                issue.get("row", ""),
                _safe_excel_cell(str(issue.get("type", ""))),
                _safe_excel_cell(str(issue.get("value", ""))),
                _safe_excel_cell(str(issue.get("reason", ""))),
            ]
        )

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)

    filename = f"validation-results-{job.id}.xlsx"
    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
