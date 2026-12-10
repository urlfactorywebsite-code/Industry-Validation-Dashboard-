from datetime import datetime, timezone
import uuid
from fastapi import APIRouter, Depends, HTTPException
from openai import AsyncOpenAI
from sqlalchemy.orm import Session
from ..db import get_db
from ..models import User, UserApiKey
from ..schemas import ApiKeyRequest, LoginRequest
from ..security import create_access_token, decrypt_secret, encrypt_secret, get_current_user, verify_password

router = APIRouter(prefix="/auth", tags=["Authentication"])


def _mask_key(api_key: str) -> str:
    tail = api_key[-4:] if len(api_key) >= 4 else api_key
    return f"{'•' * 8}{tail}"


@router.post("/login")
def login(payload: LoginRequest, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.email == payload.email.lower()).first()
    if not user or not verify_password(payload.password, user.password_hash):
        raise HTTPException(401, "Incorrect email or password")
    if not user.is_active:
        raise HTTPException(403, "Account is inactive")
    return {
        "access_token": create_access_token(str(user.id), user.role),
        "token_type": "bearer",
        "user": {
            "id": str(user.id),
            "email": user.email,
            "full_name": user.full_name,
            "role": user.role,
        },
    }


@router.get("/me")
def me(user=Depends(get_current_user)):
    return user


@router.put("/api-key")
async def save_api_key(payload: ApiKeyRequest, user=Depends(get_current_user), db: Session = Depends(get_db)):
    cleaned_key = payload.api_key.strip()
    client = AsyncOpenAI(api_key=cleaned_key)
    try:
        await client.models.list()
    except Exception:
        raise HTTPException(400, "API key validation failed. Check the key and API account access.")
    finally:
        await client.close()

    user_uuid = uuid.UUID(user["id"])
    now = datetime.now(timezone.utc)
    api_key_record = db.query(UserApiKey).filter(UserApiKey.user_id == user_uuid).first()
    if api_key_record:
        api_key_record.encrypted_key = encrypt_secret(cleaned_key)
        api_key_record.updated_at = now
    else:
        api_key_record = UserApiKey(
            user_id=user_uuid,
            encrypted_key=encrypt_secret(cleaned_key),
            updated_at=now,
        )
        db.add(api_key_record)
    db.commit()
    db.refresh(api_key_record)
    return {
        "configured": True,
        "masked": _mask_key(cleaned_key),
        "updated_at": api_key_record.updated_at,
    }


@router.get("/api-key/status")
def api_key_status(user=Depends(get_current_user), db: Session = Depends(get_db)):
    user_uuid = uuid.UUID(user["id"])
    record = db.query(UserApiKey).filter(UserApiKey.user_id == user_uuid).first()
    if not record:
        return {"configured": False, "masked": None, "updated_at": None}
    try:
        decrypted = decrypt_secret(record.encrypted_key)
    except HTTPException:
        return {"configured": False, "needs_resave": True}
    return {
        "configured": True,
        "masked": _mask_key(decrypted),
        "updated_at": record.updated_at,
    }


@router.delete("/api-key")
def delete_api_key(user=Depends(get_current_user), db: Session = Depends(get_db)):
    user_uuid = uuid.UUID(user["id"])
    record = db.query(UserApiKey).filter(UserApiKey.user_id == user_uuid).first()
    if record:
        db.delete(record)
        db.commit()
    return {"configured": False, "masked": None, "updated_at": None}
