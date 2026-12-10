import uuid
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from ..db import get_db
from ..models import User, ValidationJob
from ..schemas import UserCreate
from ..security import require_admin, hash_password
from .validation import serialize_job

router = APIRouter(prefix="/admin", tags=["Admin"])


@router.get("/users")
def list_users(admin=Depends(require_admin), db: Session = Depends(get_db)):
    users = db.query(User).order_by(User.created_at.desc()).all()
    return [
        {
            "id": str(u.id),
            "email": u.email,
            "full_name": u.full_name,
            "role": u.role,
            "is_active": u.is_active,
            "created_at": u.created_at,
        }
        for u in users
    ]


@router.post("/users")
def create_user(payload: UserCreate, admin=Depends(require_admin), db: Session = Depends(get_db)):
    if payload.role not in ("user", "admin"):
        raise HTTPException(400, "Role must be user or admin")
    email = payload.email.lower()
    if db.query(User).filter(User.email == email).first():
        raise HTTPException(409, "An account with this email already exists")

    new_user = User(
        email=email,
        full_name=payload.full_name,
        password_hash=hash_password(payload.password),
        role=payload.role,
        is_active=True,
    )
    db.add(new_user)
    db.commit()
    db.refresh(new_user)
    return {
        "success": True,
        "user": {
            "id": str(new_user.id),
            "email": new_user.email,
            "full_name": new_user.full_name,
            "role": new_user.role,
            "is_active": new_user.is_active,
        },
    }


@router.patch("/users/{user_id}/status")
def update_user_status(user_id: str, is_active: bool, admin=Depends(require_admin), db: Session = Depends(get_db)):
    try:
        user_uuid = uuid.UUID(user_id)
    except ValueError:
        raise HTTPException(404, "User not found")
    if str(user_uuid) == admin["id"] and not is_active:
        raise HTTPException(400, "You cannot deactivate your own account")
    user = db.query(User).filter(User.id == user_uuid).first()
    if not user:
        raise HTTPException(404, "User not found")
    user.is_active = is_active
    db.commit()
    return {"success": True}


@router.get("/jobs")
def all_jobs(admin=Depends(require_admin), db: Session = Depends(get_db)):
    jobs = db.query(ValidationJob).order_by(ValidationJob.created_at.desc()).all()
    return [serialize_job(job) for job in jobs]

