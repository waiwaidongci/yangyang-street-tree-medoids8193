from uuid import UUID

from fastapi import APIRouter, Depends

from src.cache import write_allowed
from src.domain.contract import CalibrationInput
from src.enums import Role
from src.errors import Problem
from src.schemas.cleanout import (
    CalibrationItem, OrderDetail, OrderReadback, WorkReportInput,
)
from src.security import current_user, require
from src.services import calibration, cleanout


router = APIRouter(tags=["Clean-out orders and calibration"])


@router.post("/runs/{run_id}/cleanout-orders", response_model=OrderReadback, status_code=201)
def open_orders(run_id: UUID, user=Depends(require(Role.REVIEWER))):
    """Open the clean-out orders for an approved run whose every offset scenario qualifies."""
    return cleanout.create_orders(run_id, user["id"])


@router.get("/runs/{run_id}/cleanout-orders", response_model=OrderReadback)
def list_orders(run_id: UUID, _user=Depends(current_user)):
    return cleanout.read(run_id)


@router.get("/cleanout-orders/{order_id}", response_model=OrderDetail)
def order_detail(order_id: UUID, _user=Depends(current_user)):
    return cleanout.read_order(order_id)


@router.post("/cleanout-orders/{order_id}/work-reports", response_model=OrderDetail, status_code=201)
def report_work(order_id: UUID, data: WorkReportInput, user=Depends(require(Role.ANALYST))):
    """Confirm finished work. Confirmed in the shared clock so concurrent reports settle in order."""
    if not write_allowed(f"work:{user['id']}", 30):
        raise Problem(429, "work_report_limited", "Work reporting quota reached.")
    return cleanout.confirm_work(order_id, data, user["id"])


@router.post("/tree-basin-drainage-checks/{dataset_id}/calibrations",
             response_model=CalibrationItem, status_code=201)
def record_calibration(dataset_id: UUID, data: CalibrationInput, user=Depends(require(Role.REVIEWER))):
    """Record a late staff-gauge correction; it stays pending until confirmed."""
    return calibration.record_correction(dataset_id, data, user["id"])


@router.post("/calibrations/{correction_id}/confirm", response_model=CalibrationItem)
def confirm_calibration(correction_id: UUID, user=Depends(require(Role.REVIEWER))):
    """Confirm the correction: pin the gauge, pause open orders, recompute, resume only if qualified."""
    return calibration.confirm_correction(correction_id, user["id"])


@router.get("/runs/{run_id}/calibration")
def run_calibration(run_id: UUID, _user=Depends(current_user)):
    return calibration.latest(run_id)
