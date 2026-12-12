from pydantic import BaseModel, ConfigDict, Field


class OrderBase(BaseModel):
    total_amount: float = Field(..., gt=0)


class OrderCreate(OrderBase):
    pass


class OrderResponse(OrderBase):
    id: int
    user_id: int
    status: str
    idempotency_key: str

    model_config = ConfigDict(from_attributes=True)
