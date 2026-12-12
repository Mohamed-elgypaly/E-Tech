# E-Tech Order & Checkout API

Async **FastAPI + SQLAlchemy 2.0** backend service implementing Argon2id password hashing, JWT bearer authentication, role-based access control (`customer` / `admin`), object-level authorization (BOLA/IDOR isolation), and RFC-style `Idempotency-Key` checkout protection.

## Key Security & Engineering Controls
- **Authentication:** Argon2id (`passlib[argon2]`) password hashing + signed `HS256` JWT access tokens with strict subject claim parsing.
- **Idempotent Checkout (`Idempotency-Key`):** Prevents duplicate order creation on network retries while returning `409 Conflict` if a key is replayed across different users or with mutated order amounts.
- **BOLA / IDOR & RBAC Enforcement:** Customers can list and fetch only their own orders (`/api/v1/orders`); global order listing (`/api/v1/admin/orders`) requires `admin` role or superuser privileges.

## Local Quickstart

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Run locally with SQLite (or set DATABASE_URL=postgresql+asyncpg://...)
DATABASE_URL="sqlite+aiosqlite:///./etech.db" uvicorn app.main:app --reload
```

Interactive OpenAPI docs: `http://127.0.0.1:8000/docs`

## Running Tests

```bash
python -m pytest -v
```
