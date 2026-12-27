from typing import Annotated

from fastapi import APIRouter, Depends, Path

from app.dependencies import AdminUser, ChatServiceDep, get_order_service
from app.schemas import DecisionIn, DecisionOut, ReturnRequestOut
from app.services.order_service import OrderService

router = APIRouter(prefix="/admin", tags=["admin"])

OrderServiceDep = Annotated[OrderService, Depends(get_order_service)]
RequestId = Annotated[int, Path(gt=0)]


@router.get("/returns", response_model=list[ReturnRequestOut])
def pending_returns(_admin: AdminUser, orders: OrderServiceDep):
    return orders.list_return_requests("pending")


@router.post("/returns/{request_id}/decision", response_model=DecisionOut)
def decide(request_id: RequestId, body: DecisionIn, admin: AdminUser, chat: ChatServiceDep):
    turn = chat.decide_return(admin, request_id, body.approved)
    return DecisionOut(
        request_id=request_id,
        status="approved" if body.approved else "rejected",
        customer_reply=turn.reply if turn else None,
    )
