from sqlalchemy import text
from sqlalchemy.engine import Engine


def run_migrations(engine: Engine) -> None:
    """Idempotently migrate existing tables to the current schema."""
    alter_statements = [
        "ALTER TABLE validation_jobs ADD COLUMN IF NOT EXISTS source_filename TEXT",
        "ALTER TABLE validation_jobs ADD COLUMN IF NOT EXISTS email_column TEXT",
        "ALTER TABLE validation_jobs ADD COLUMN IF NOT EXISTS stage TEXT",
        "ALTER TABLE validation_jobs ADD COLUMN IF NOT EXISTS total_rows INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE validation_jobs ADD COLUMN IF NOT EXISTS blank_count INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE validation_jobs ADD COLUMN IF NOT EXISTS invalid_count INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE validation_jobs ADD COLUMN IF NOT EXISTS duplicate_count INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE validation_jobs ADD COLUMN IF NOT EXISTS generic_count INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE validation_jobs ADD COLUMN IF NOT EXISTS unique_domains INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE validation_jobs ADD COLUMN IF NOT EXISTS batch_size INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE validation_jobs ADD COLUMN IF NOT EXISTS total_batches INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE validation_jobs ADD COLUMN IF NOT EXISTS completed_batches INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE validation_jobs ADD COLUMN IF NOT EXISTS issues JSONB NOT NULL DEFAULT '[]'::jsonb",
    ]

    status_constraint_do = """
    DO $$
    DECLARE
        r RECORD;
    BEGIN
        IF NOT EXISTS (
            SELECT 1
            FROM pg_constraint
            WHERE conrelid = 'validation_jobs'::regclass
              AND contype = 'c'
              AND pg_get_constraintdef(oid) LIKE '%partial%'
        ) THEN
            FOR r IN
                SELECT conname
                FROM pg_constraint
                WHERE conrelid = 'validation_jobs'::regclass
                  AND contype = 'c'
                  AND pg_get_constraintdef(oid) LIKE '%queued%'
            LOOP
                EXECUTE format('ALTER TABLE validation_jobs DROP CONSTRAINT %I', r.conname);
            END LOOP;
            ALTER TABLE validation_jobs
                ADD CONSTRAINT ck_validation_jobs_status
                CHECK (status IN ('queued', 'validating', 'processing', 'completed', 'partial', 'failed'));
        END IF;
    END $$;
    """

    index_sql = "CREATE INDEX IF NOT EXISTS idx_results_job_domain ON validation_results(job_id, domain)"

    with engine.begin() as conn:
        for stmt in alter_statements:
            conn.execute(text(stmt))
        conn.execute(text(status_constraint_do))
        conn.execute(text(index_sql))
