from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from .bootstrap import ensure_admin
from .config import settings
from .db import Base, engine
from .migrations import run_migrations
from .routes import admin, auth, validation
from .services.processor import recover_interrupted_jobs


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
    run_migrations(engine)
    ensure_admin()
    recover_interrupted_jobs()
    yield


app = FastAPI(title="Industry Validation Dashboard API", version="1.0.0", lifespan=lifespan)
origins = [x.strip() for x in settings.frontend_origins.split(",") if x.strip()]
app.add_middleware(CORSMiddleware, allow_origins=origins, allow_credentials=True, allow_methods=["*"], allow_headers=["*"])


@app.get("/health")
def health():
    return {"status": "ok"}


app.include_router(auth.router, prefix="/api")
app.include_router(admin.router, prefix="/api")
app.include_router(validation.router, prefix="/api")
