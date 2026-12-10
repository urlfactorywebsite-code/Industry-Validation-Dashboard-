from fastapi.testclient import TestClient
from sqlalchemy import text
import app.main as main_mod


OLD_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS app_users (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  email TEXT UNIQUE NOT NULL,
  full_name TEXT NOT NULL,
  password_hash TEXT NOT NULL,
  role TEXT NOT NULL DEFAULT 'user' CHECK (role IN ('admin', 'user')),
  is_active BOOLEAN NOT NULL DEFAULT TRUE,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS user_api_keys (
  user_id UUID PRIMARY KEY REFERENCES app_users(id) ON DELETE CASCADE,
  encrypted_key TEXT NOT NULL,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS validation_jobs (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id UUID NOT NULL REFERENCES app_users(id) ON DELETE CASCADE,
  keywords JSONB NOT NULL,
  status TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'processing', 'completed', 'failed')),
  total_count INTEGER NOT NULL DEFAULT 0,
  processed_count INTEGER NOT NULL DEFAULT 0,
  matching_count INTEGER NOT NULL DEFAULT 0,
  non_matching_count INTEGER NOT NULL DEFAULT 0,
  review_count INTEGER NOT NULL DEFAULT 0,
  error_message TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  started_at TIMESTAMPTZ,
  completed_at TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS validation_results (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  job_id UUID NOT NULL REFERENCES validation_jobs(id) ON DELETE CASCADE,
  user_id UUID NOT NULL REFERENCES app_users(id) ON DELETE CASCADE,
  email TEXT NOT NULL,
  domain TEXT NOT NULL,
  company_name TEXT,
  industry TEXT,
  result_status TEXT NOT NULL DEFAULT 'pending' CHECK (result_status IN ('pending', 'matching', 'non_matching', 'needs_review')),
  matched_keywords JSONB NOT NULL DEFAULT '[]'::jsonb,
  reason TEXT,
  confidence NUMERIC(4, 3) DEFAULT 0,
  website_url TEXT,
  research_status TEXT,
  processed_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE(job_id, email)
);
"""


def test_migration_from_old_schema_and_startup_recovery(isolated_db):
    engine = isolated_db["engine"]

    with engine.begin() as conn:
        conn.execute(text(OLD_SCHEMA_SQL))
        user_id = conn.execute(
            text(
                "INSERT INTO app_users (email, full_name, password_hash, role) "
                "VALUES ('stuck@example.com', 'Stuck User', 'hash', 'user') RETURNING id"
            )
        ).scalar_one()
        stuck_job_id = conn.execute(
            text(
                "INSERT INTO validation_jobs (user_id, keywords, status, total_count, processed_count) "
                "VALUES (:uid, '[\"CRM\"]'::jsonb, 'processing', 10, 5) RETURNING id"
            ),
            {"uid": user_id},
        ).scalar_one()
        conn.execute(
            text(
                "INSERT INTO validation_results (job_id, user_id, email, domain, result_status) "
                "VALUES (:jid, :uid, 'a@acme.example', 'acme.example', 'matching')"
            ),
            {"jid": stuck_job_id, "uid": user_id},
        )

    # Start app lifespan against the old-schema database
    with TestClient(main_mod.app):
        pass

    with engine.connect() as conn:
        cols = {
            row[0]
            for row in conn.execute(
                text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = current_schema() AND table_name = 'validation_jobs'"
                )
            )
        }
        for expected in (
            "source_filename",
            "email_column",
            "stage",
            "total_rows",
            "blank_count",
            "invalid_count",
            "duplicate_count",
            "generic_count",
            "unique_domains",
            "batch_size",
            "total_batches",
            "completed_batches",
            "issues",
        ):
            assert expected in cols

        constraints = [
            row[0]
            for row in conn.execute(
                text(
                    "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                    "WHERE conrelid = 'validation_jobs'::regclass AND contype = 'c'"
                )
            )
        ]
        assert any("partial" in c and "validating" in c for c in constraints)

        idx = conn.execute(
            text(
                "SELECT 1 FROM pg_indexes WHERE schemaname = current_schema() AND indexname = 'idx_results_job_domain'"
            )
        ).scalar()
        assert idx == 1

        job_row = conn.execute(
            text("SELECT status, stage, error_message FROM validation_jobs WHERE id = :jid"),
            {"jid": stuck_job_id},
        ).fetchone()
        assert job_row.status == "partial"
        assert job_row.stage == "interrupted"
        assert "Retry" in job_row.error_message
