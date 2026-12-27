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
