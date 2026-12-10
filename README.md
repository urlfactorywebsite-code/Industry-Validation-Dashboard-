# Industry Validation Dashboard (MVP)

Internal multi-user application: React + FastAPI + PostgreSQL + individual OpenAI API keys.

## Features
- Admin and normal-user roles
- Admin can create/deactivate users and inspect all jobs
- User saves their own OpenAI key (encrypted at rest with Fernet in PostgreSQL; never returned to browser)
- CSV/TXT/XLS/XLSM/XLSX upload supporting flexible row counts (up to `MAX_ROWS`), headerless sheets, column selection, and non-fatal per-row issue reporting
- Website homepage research and AI classification against user-entered keywords
- Matching, non-matching and needs-review result categories
- Per-user job visibility and detailed result records

## Important limitations
- A domain name alone cannot reliably identify an industry's company. This MVP attempts to read the public homepage. Generic mailbox domains, blocked sites and insufficient evidence are classified as `needs_review`.
- Website fetching is best-effort. Respect website terms, robots policies, rate limits and company policy. For production-grade enrichment, use an approved company-data provider.
- This MVP runs processing as a FastAPI background task. For production, move jobs to Celery/RQ/a durable queue with retries, idempotency, monitoring and cancellation.
- OpenAI API usage is billed separately from ChatGPT subscriptions.
- Admin bootstrap credentials and all secrets must be changed before deployment. Use HTTPS and a restricted CORS origin.

## Setup
### 1. PostgreSQL Database
1. Install PostgreSQL 14+ (or run a PostgreSQL container/managed instance).
2. Create a database and user (example using `psql`):
   ```sql
   CREATE USER ivd_user WITH PASSWORD 'your_strong_password';
   CREATE DATABASE industry_validation OWNER ivd_user;
   ```
3. Apply the schema migration script:
   ```bash
   psql -h localhost -p 5432 -U ivd_user -d industry_validation -f postgresql/schema.sql
   ```
   > Note: The backend also runs `Base.metadata.create_all(bind=engine)` on startup to ensure tables exist if the database is empty.

### 2. Backend
```bash
cd backend
python -m venv .venv
# Windows PowerShell: .venv\Scripts\Activate.ps1
# Windows CMD: .venv\Scripts\activate.bat
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
copy .env.example .env   # macOS/Linux: cp .env.example .env
```
Generate a Fernet key:
```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```
Fill in `backend/.env` with your PostgreSQL connection settings (either `DATABASE_URL` or the individual `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_DB` variables), a long random `JWT_SECRET`, `FERNET_KEY`, and `BOOTSTRAP_ADMIN_EMAIL` / `BOOTSTRAP_ADMIN_PASSWORD`.

Run the backend server:
```bash
uvicorn app.main:app --reload
```
API docs: http://127.0.0.1:8000/docs

### 3. Frontend
In another terminal (requires Node.js 18+ and npm):
```bash
cd frontend
npm install
copy .env.example .env   # macOS/Linux: cp .env.example .env
npm run dev
```
Open the Vite URL (normally http://localhost:5173). Set `VITE_API_URL=http://127.0.0.1:8000/api` in `frontend/.env`.

### 4. First login
Use the bootstrap admin email/password from `backend/.env`. The admin creates user accounts. Each user signs in and saves their own OpenAI API key in API Settings.

## Spreadsheet format
The backend automatically detects headers and email columns (or accepts an explicit `email_column` override). Any row count up to `MAX_ROWS` (default 50,000) is accepted, and blank, invalid, or duplicate rows are reported as issues without rejecting valid rows.

## Production checklist
- Use HTTPS; set `FRONTEND_ORIGINS` to exact trusted origins.
- Rotate bootstrap password; use a secrets manager for JWT/Fernet/PostgreSQL credentials.
- Add durable task queue, retries, per-user quotas, request throttling, audit logs, monitoring and backups.
- Decide retention/deletion policy for uploaded data and results.
- Add tests and security review.
- Consider domain allow/deny lists and safe outbound HTTP controls to mitigate SSRF before enabling arbitrary domain fetching in production.

