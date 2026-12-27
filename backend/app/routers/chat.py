from typing import Annotated

from fastapi import APIRouter, Path

from app.dependencies import ChatServiceDep, CurrentUser
from app.schemas import ChatIn, ChatOut, ConfirmIn

router = APIRouter(prefix="/chat", tags=["chat"])

ThreadId = Annotated[str, Path(pattern=r"^[0-9a-f-]{36}$")]


@router.post("", response_model=ChatOut)
def send_message(body: ChatIn, user: CurrentUser, chat: ChatServiceDep):
    return chat.send(user, body.message, body.thread_id)


@router.post("/{thread_id}/confirm", response_model=ChatOut)
def confirm(thread_id: ThreadId, body: ConfirmIn, user: CurrentUser, chat: ChatServiceDep):
    return chat.confirm(user, thread_id, body.confirmed)
