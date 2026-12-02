from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from src.enums import OrderState


class WorkReportInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False, strict=True)
    quantity: float = Field(gt=0, le=10, description="Finished clean-out work, in basin-stops.")
    note: str | None = Field(None, max_length=300)


class OrderItem(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: UUID
    basin_id: str
    street_segment: str
    chainage_m: float
    basin_profile: str
    reference_basin_id: str
    state: OrderState
    planned_quantity: float
    settled_quantity: float
    settleable_quantity: float
    computed_settleable_quantity: float
    pause_reason: str | None
    basis: dict[str, Any]


class ConfirmationItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: UUID
    quantity: float
    note: str | None
    action_seq: int
    confirmed_at: datetime


class OrderDetail(OrderItem):
    confirmations: list[ConfirmationItem]
    history: list[dict[str, Any]]


class OrderReadback(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run_id: UUID
    orders: list[OrderItem]
    order_count: int
    settleable_total: float
    last_calibration: dict[str, Any] | None


class CalibrationItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: UUID
    dataset_id: UUID
    gauge_id: str
    previous_offset_mm: float
    corrected_offset_mm: float
    note: str
    state: str
    action_seq: int | None
    created_at: datetime
    confirmed_at: datetime | None
    impacts: list[dict[str, Any]]
