from .config import settings
from .db import SessionLocal
from .models import User
from .security import hash_password


def ensure_admin():
    email = settings.bootstrap_admin_email.lower().strip()
    db = SessionLocal()
    try:
        existing = db.query(User).filter(User.email == email).first()
        if not existing:
            db.add(
                User(
                    email=email,
                    full_name="System Administrator",
                    password_hash=hash_password(settings.bootstrap_admin_password),
                    role="admin",
                    is_active=True,
                )
            )
            db.commit()
    finally:
        db.close()

