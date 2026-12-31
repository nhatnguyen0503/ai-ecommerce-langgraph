import itertools
import json
import logging
from collections.abc import Iterator
from typing import Annotated

from fastapi import APIRouter, Depends, Path
from fastapi.responses import StreamingResponse

from app.dependencies import ChatServiceDep, CurrentUser, limit_chat
from app.schemas import ChatIn, ChatOut, ConfirmIn

logger = logging.getLogger(__name__)

# Every chat endpoint counts against the same per-user limit.
router = APIRouter(prefix="/chat", tags=["chat"], dependencies=[Depends(limit_chat)])

ThreadId = Annotated[str, Path(pattern=r"^[0-9a-f-]{36}$")]


def _sse(events: Iterator[tuple[str, dict]]) -> Iterator[str]:
    try:
        for name, data in events:
            yield f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
    except Exception:  # headers are already sent: report in the stream, not as a 500
        logger.exception("chat stream failed")
        yield 'event: error\ndata: {"detail": "The assistant failed. Please try again."}\n\n'


@router.post("", response_model=ChatOut)
def send_message(body: ChatIn, user: CurrentUser, chat: ChatServiceDep):
    return chat.send(user, body.message, body.thread_id)


@router.post("/{thread_id}/confirm", response_model=ChatOut)
def confirm(thread_id: ThreadId, body: ConfirmIn, user: CurrentUser, chat: ChatServiceDep):
    return chat.confirm(user, thread_id, body.confirmed)


@router.post("/stream")
def stream_message(body: ChatIn, user: CurrentUser, chat: ChatServiceDep):
    events = chat.stream_send(user, body.message, body.thread_id)
    first = next(events)  # runs the ownership check now, so a wrong thread is still a 404
    return StreamingResponse(
        _sse(itertools.chain([first], events)),
        media_type="text/event-stream",
        headers={"X-Accel-Buffering": "no"},  # tell nginx not to buffer the stream
    )
