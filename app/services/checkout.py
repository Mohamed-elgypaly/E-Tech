from decimal import Decimal
from sqlalchemy.ext.asyncio import AsyncSession
from app.models.order import Order
from app.repositories.order_repository import OrderRepository
from app.schemas.order import OrderCreate
from app.core.exceptions import IdempotencyConflictException


class CheckoutService:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.order_repo = OrderRepository(db)

    async def create_order(self, order_in: OrderCreate, user_id: int, idempotency_key: str) -> tuple[Order, bool]:
        """Create an order or return the existing order for an identical idempotent retry.

        Returns `(order, created)` where `created` is False on idempotent replay.
        Raises `IdempotencyConflictException` if the key belongs to another user or the
        request payload differs from the original order.
        """
        existing_order = await self.order_repo.get_by_idempotency_key(idempotency_key)
        if existing_order:
            if existing_order.user_id != user_id:
                raise IdempotencyConflictException("Idempotency key already used by another user")
            existing_total = Decimal(str(existing_order.total_amount)).quantize(Decimal("0.01"))
            incoming_total = Decimal(str(order_in.total_amount)).quantize(Decimal("0.01"))
            if existing_total != incoming_total:
                raise IdempotencyConflictException("Idempotency key reused with different order amount")
            return existing_order, False

        order_data = order_in.model_dump()
        order_data["user_id"] = user_id
        order_data["idempotency_key"] = idempotency_key
        new_order = await self.order_repo.create(obj_in=order_data)
        return new_order, True
