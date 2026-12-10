import uuid
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.sql import func
from .db import Base


class User(Base):
    __tablename__ = "app_users"
    __table_args__ = (
        CheckConstraint("role IN ('admin', 'user')", name="ck_app_users_role"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email = Column(Text, unique=True, nullable=False)
    full_name = Column(Text, nullable=False)
    password_hash = Column(Text, nullable=False)
    role = Column(Text, nullable=False, default="user", server_default=text("'user'"))
    is_active = Column(Boolean, nullable=False, default=True, server_default=text("true"))
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class UserApiKey(Base):
    __tablename__ = "user_api_keys"

    user_id = Column(UUID(as_uuid=True), ForeignKey("app_users.id", ondelete="CASCADE"), primary_key=True)
    encrypted_key = Column(Text, nullable=False)
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())


class ValidationJob(Base):
    __tablename__ = "validation_jobs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued', 'validating', 'processing', 'completed', 'partial', 'failed')",
            name="ck_validation_jobs_status",
        ),
        Index("idx_jobs_user_created", "user_id", "created_at"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("app_users.id", ondelete="CASCADE"), nullable=False)
    keywords = Column(JSONB, nullable=False)
    status = Column(Text, nullable=False, default="queued", server_default=text("'queued'"))
    source_filename = Column(Text)
    email_column = Column(Text)
    stage = Column(Text)
    total_rows = Column(Integer, nullable=False, default=0, server_default=text("0"))
    total_count = Column(Integer, nullable=False, default=0, server_default=text("0"))
    blank_count = Column(Integer, nullable=False, default=0, server_default=text("0"))
    invalid_count = Column(Integer, nullable=False, default=0, server_default=text("0"))
    duplicate_count = Column(Integer, nullable=False, default=0, server_default=text("0"))
    generic_count = Column(Integer, nullable=False, default=0, server_default=text("0"))
    unique_domains = Column(Integer, nullable=False, default=0, server_default=text("0"))
    batch_size = Column(Integer, nullable=False, default=0, server_default=text("0"))
    total_batches = Column(Integer, nullable=False, default=0, server_default=text("0"))
    completed_batches = Column(Integer, nullable=False, default=0, server_default=text("0"))
    processed_count = Column(Integer, nullable=False, default=0, server_default=text("0"))
    matching_count = Column(Integer, nullable=False, default=0, server_default=text("0"))
    non_matching_count = Column(Integer, nullable=False, default=0, server_default=text("0"))
    review_count = Column(Integer, nullable=False, default=0, server_default=text("0"))
    issues = Column(JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb"))
    error_message = Column(Text)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    started_at = Column(DateTime(timezone=True))
    completed_at = Column(DateTime(timezone=True))


class ValidationResult(Base):
    __tablename__ = "validation_results"
    __table_args__ = (
        CheckConstraint(
            "result_status IN ('pending', 'matching', 'non_matching', 'needs_review')",
            name="ck_validation_results_status",
        ),
        UniqueConstraint("job_id", "email", name="uq_validation_results_job_email"),
        Index("idx_results_job_status", "job_id", "result_status"),
        Index("idx_results_job_domain", "job_id", "domain"),
        Index("idx_results_user", "user_id"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    job_id = Column(UUID(as_uuid=True), ForeignKey("validation_jobs.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(UUID(as_uuid=True), ForeignKey("app_users.id", ondelete="CASCADE"), nullable=False)
    email = Column(Text, nullable=False)
    domain = Column(Text, nullable=False)
    company_name = Column(Text)
    industry = Column(Text)
    result_status = Column(Text, nullable=False, default="pending", server_default=text("'pending'"))
    matched_keywords = Column(JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb"))
    reason = Column(Text)
    confidence = Column(Numeric(4, 3), default=0, server_default=text("0"))
    website_url = Column(Text)
    research_status = Column(Text)
    processed_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

