import itertools
import json
import logging
from collections.abc import Iterator
from typing import Annotated

from fastapi import APIRouter, Depends, Path
from fastapi.responses import StreamingResponse

from app.dependencies import ChatServiceDep, CurrentUser, limit_chat
from app.schemas import ChatIn, ChatOut, ConfirmIn, HistoryOut, ThreadOut

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/chat", tags=["chat"])
# Only turns that run the graph (and the LLM) count against the chat limit.
ChatLimit = Depends(limit_chat)

ThreadId = Annotated[str, Path(pattern=r"^[0-9a-f-]{36}$")]


def _sse(events: Iterator[tuple[str, dict]]) -> Iterator[str]:
    try:
        for name, data in events:
            yield f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
    except Exception:  # headers are already sent: report in the stream, not as a 500
        logger.exception("chat stream failed")
        yield 'event: error\ndata: {"detail": "The assistant failed. Please try again."}\n\n'


@router.post("", response_model=ChatOut, dependencies=[ChatLimit])
def send_message(body: ChatIn, user: CurrentUser, chat: ChatServiceDep):
    return chat.send(user, body.message, body.thread_id)


@router.post("/{thread_id}/confirm", response_model=ChatOut, dependencies=[ChatLimit])
def confirm(thread_id: ThreadId, body: ConfirmIn, user: CurrentUser, chat: ChatServiceDep):
    return chat.confirm(user, thread_id, body.confirmed)


@router.post("/stream", dependencies=[ChatLimit])
def stream_message(body: ChatIn, user: CurrentUser, chat: ChatServiceDep):
    events = chat.stream_send(user, body.message, body.thread_id)
    first = next(events)  # runs the ownership check now, so a wrong thread is still a 404
    return StreamingResponse(
        _sse(itertools.chain([first], events)),
        media_type="text/event-stream",
        headers={"X-Accel-Buffering": "no"},  # tell nginx not to buffer the stream
    )


@router.get("/threads", response_model=list[ThreadOut])
def list_threads(user: CurrentUser, chat: ChatServiceDep):
    return chat.list_threads(user)


@router.get("/{thread_id}/messages", response_model=HistoryOut)
def history(thread_id: ThreadId, user: CurrentUser, chat: ChatServiceDep):
    return chat.history(user, thread_id)
