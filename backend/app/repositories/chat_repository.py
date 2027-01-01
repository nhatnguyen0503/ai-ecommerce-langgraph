from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import ChatThread


class ChatRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get_thread(self, thread_id: str) -> ChatThread | None:
        return self.session.get(ChatThread, thread_id)

    def add_thread(self, thread: ChatThread) -> None:
        self.session.add(thread)

    def commit(self) -> None:
        self.session.commit()

    def list_threads(self, user_id: int, limit: int = 20) -> Sequence[ChatThread]:
        stmt = (
            select(ChatThread)
            .where(ChatThread.user_id == user_id)
            .order_by(ChatThread.created_at.desc())
            .limit(limit)
        )
        return self.session.scalars(stmt).all()
