from pathlib import Path
from urllib.parse import quote_plus
from pydantic_settings import BaseSettings, SettingsConfigDict

_ENV_PATH = Path(__file__).resolve().parents[1] / ".env"


class Settings(BaseSettings):
    database_url: str | None = None
    postgres_user: str = "postgres"
    postgres_password: str = "postgres"
    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_db: str = "industry_validation"
    jwt_secret: str
    jwt_expire_minutes: int = 720
    fernet_key: str
    bootstrap_admin_email: str
    bootstrap_admin_password: str
    frontend_origins: str = "http://localhost:5173"
    openai_model: str = "gpt-6-luna"
    max_upload_bytes: int = 10 * 1024 * 1024
    max_rows: int = 50000
    batch_size: int = 25
    ai_concurrency: int = 5
    model_config = SettingsConfigDict(env_file=str(_ENV_PATH), extra="ignore")

    @property
    def sqlalchemy_database_url(self) -> str:
        if self.database_url and self.database_url.strip():
            url = self.database_url.strip()
            if url.startswith("postgres://"):
                return "postgresql+psycopg2://" + url[len("postgres://"):]
            if url.startswith("postgresql://"):
                return "postgresql+psycopg2://" + url[len("postgresql://"):]
            return url
        user = quote_plus(self.postgres_user)
        password = quote_plus(self.postgres_password)
        return (
            f"postgresql+psycopg2://{user}:{password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )


settings = Settings()

