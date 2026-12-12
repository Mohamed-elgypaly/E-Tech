from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Response, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import RoleChecker, get_current_active_user
from app.core.config import settings
from app.core.exceptions import IdempotencyConflictException
from app.core.security import create_access_token, verify_password
from app.db.session import get_db, get_engine
from app.models.base import Base
from app.models.user import User
from app.repositories.order_repository import OrderRepository
from app.repositories.user_repository import UserRepository
from app.schemas.order import OrderCreate, OrderResponse
from app.schemas.user import TokenResponse, UserCreate, UserResponse
from app.services.checkout import CheckoutService


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if settings.DATABASE_URL and settings.DATABASE_URL.startswith("sqlite"):
        async with get_engine().begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
    yield


app = FastAPI(
    title=settings.PROJECT_NAME,
    version=settings.VERSION,
    lifespan=lifespan,
)


@app.get("/health", tags=["system"])
async def health_check() -> dict[str, str]:
    return {"status": "ok", "version": settings.VERSION}


@app.post(
    f"{settings.API_V1_STR}/users/register",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["auth"],
)
async def register_user(
    user_in: UserCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> User:
    user_repo = UserRepository(db)
    existing = await user_repo.get_by_email(user_in.email)
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email address is already registered",
        )
    return await user_repo.create(obj_in=user_in.model_dump())


@app.post(
    f"{settings.API_V1_STR}/login/access-token",
    response_model=TokenResponse,
    tags=["auth"],
)
async def login_access_token(
    form_data: Annotated[OAuth2PasswordRequestForm, Depends()],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> TokenResponse:
    user_repo = UserRepository(db)
    user = await user_repo.get_by_email(form_data.username)
    if user is None or not verify_password(form_data.password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Inactive user")
    token = create_access_token({"sub": str(user.id), "role": user.role})
    return TokenResponse(access_token=token)


@app.get(
    f"{settings.API_V1_STR}/users/me",
    response_model=UserResponse,
    tags=["users"],
)
async def read_current_user(
    current_user: Annotated[User, Depends(get_current_active_user)],
) -> User:
    return current_user


@app.post(
    f"{settings.API_V1_STR}/orders",
    response_model=OrderResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["orders"],
)
async def create_order(
    order_in: OrderCreate,
    response: Response,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=255)],
):
    checkout = CheckoutService(db)
    try:
        order, created = await checkout.create_order(
            order_in=order_in,
            user_id=current_user.id,
            idempotency_key=idempotency_key.strip(),
        )
    except IdempotencyConflictException as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=exc.message) from exc
    if not created:
        response.status_code = status.HTTP_200_OK
    return order


@app.get(
    f"{settings.API_V1_STR}/orders",
    response_model=list[OrderResponse],
    tags=["orders"],
)
async def list_my_orders(
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    skip: int = 0,
    limit: int = 50,
):
    repo = OrderRepository(db)
    return await repo.list_by_user(current_user.id, skip=max(0, skip), limit=min(100, max(1, limit)))


@app.get(
    f"{settings.API_V1_STR}/orders/{{order_id}}",
    response_model=OrderResponse,
    tags=["orders"],
)
async def get_my_order(
    order_id: int,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    repo = OrderRepository(db)
    order = await repo.get(order_id)
    if order is None or (order.user_id != current_user.id and not current_user.is_superuser and current_user.role != "admin"):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found")
    return order


@app.get(
    f"{settings.API_V1_STR}/admin/orders",
    response_model=list[OrderResponse],
    tags=["admin"],
)
async def list_all_orders(
    _admin: Annotated[User, Depends(RoleChecker(["admin"]))],
    db: Annotated[AsyncSession, Depends(get_db)],
    skip: int = 0,
    limit: int = 100,
):
    repo = OrderRepository(db)
    return await repo.get_multi(skip=max(0, skip), limit=min(100, max(1, limit)))
