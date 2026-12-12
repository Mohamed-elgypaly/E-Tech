import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.security import create_access_token
from app.db.session import get_db
from app.main import app
from app.models.base import Base
from app.repositories.user_repository import UserRepository


@pytest_asyncio.fixture
async def db_session(tmp_path):
    db_file = tmp_path / "test_etech.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(bind=engine, expire_on_commit=False)

    async def _override_get_db():
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = _override_get_db
    try:
        async with session_factory() as session:
            yield session
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()


@pytest_asyncio.fixture
async def client(db_session):
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
        yield ac


async def _register_and_login(client: AsyncClient, email: str, password: str = "StrongPass123!") -> str:
    reg = await client.post(
        "/api/v1/users/register",
        json={"email": email, "password": password, "full_name": "Test Customer"},
    )
    assert reg.status_code == 201
    tok = await client.post(
        "/api/v1/login/access-token",
        data={"username": email, "password": password},
    )
    assert tok.status_code == 200
    return tok.json()["access_token"]


@pytest.mark.asyncio
async def test_health_and_auth_lifecycle(client: AsyncClient):
    health = await client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    token = await _register_and_login(client, "alice@example.com")
    dup = await client.post(
        "/api/v1/users/register",
        json={"email": "alice@example.com", "password": "StrongPass123!"},
    )
    assert dup.status_code == 409

    me = await client.get("/api/v1/users/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    assert me.json()["email"] == "alice@example.com"


@pytest.mark.asyncio
async def test_malformed_jwt_subject_returns_401_not_500(client: AsyncClient):
    bad_token = create_access_token({"sub": "not-an-integer"})
    res = await client.get("/api/v1/users/me", headers={"Authorization": f"Bearer {bad_token}"})
    assert res.status_code == 401


@pytest.mark.asyncio
async def test_idempotent_checkout_and_conflict_guards(client: AsyncClient):
    alice_tok = await _register_and_login(client, "alice@example.com")
    bob_tok = await _register_and_login(client, "bob@example.com")

    headers_alice = {"Authorization": f"Bearer {alice_tok}", "Idempotency-Key": "idem-order-0001"}
    first = await client.post("/api/v1/orders", json={"total_amount": 249.50}, headers=headers_alice)
    assert first.status_code == 201
    order_id = first.json()["id"]

    # Identical retry returns 200 with the exact same order ID (no duplicate charge/order)
    replay = await client.post("/api/v1/orders", json={"total_amount": 249.50}, headers=headers_alice)
    assert replay.status_code == 200
    assert replay.json()["id"] == order_id

    # Same user mutating payload under the same Idempotency-Key is rejected with 409
    mutated = await client.post("/api/v1/orders", json={"total_amount": 999.99}, headers=headers_alice)
    assert mutated.status_code == 409

    # Cross-user reuse of an existing Idempotency-Key is rejected with 409
    cross_user = await client.post(
        "/api/v1/orders",
        json={"total_amount": 249.50},
        headers={"Authorization": f"Bearer {bob_tok}", "Idempotency-Key": "idem-order-0001"},
    )
    assert cross_user.status_code == 409


@pytest.mark.asyncio
async def test_bola_isolation_and_admin_rbac(client: AsyncClient, db_session):
    alice_tok = await _register_and_login(client, "alice@example.com")
    bob_tok = await _register_and_login(client, "bob@example.com")

    created = await client.post(
        "/api/v1/orders",
        json={"total_amount": 120.00},
        headers={"Authorization": f"Bearer {alice_tok}", "Idempotency-Key": "idem-alice-only-1"},
    )
    order_id = created.json()["id"]

    # Bob cannot read Alice's order (BOLA/IDOR guard) and cannot access admin endpoint
    bob_get = await client.get(f"/api/v1/orders/{order_id}", headers={"Authorization": f"Bearer {bob_tok}"})
    assert bob_get.status_code == 404

    bob_admin = await client.get("/api/v1/admin/orders", headers={"Authorization": f"Bearer {bob_tok}"})
    assert bob_admin.status_code == 403

    # Admin role user can list all orders
    user_repo = UserRepository(db_session)
    admin_user = await user_repo.create(
        obj_in={"email": "admin@example.com", "password": "AdminPassword123!", "role": "admin"}
    )
    admin_tok = create_access_token({"sub": str(admin_user.id), "role": "admin"})
    admin_list = await client.get("/api/v1/admin/orders", headers={"Authorization": f"Bearer {admin_tok}"})
    assert admin_list.status_code == 200
    assert any(o["id"] == order_id for o in admin_list.json())
