from collections.abc import Iterator
from contextlib import contextmanager

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.checkpoint.sqlite import SqliteSaver

from app.config import get_settings

SQLALCHEMY_PSYCOPG_PREFIX = "postgresql+psycopg://"


def to_psycopg_conninfo(url: str) -> str:
    """SQLAlchemy URL -> plain libpq URL that psycopg understands."""
    return url.replace(SQLALCHEMY_PSYCOPG_PREFIX, "postgresql://", 1)


@contextmanager
def open_checkpointer() -> Iterator[BaseCheckpointSaver]:
    settings = get_settings()
    if settings.database_url.startswith("sqlite"):
        with SqliteSaver.from_conn_string(settings.checkpoint_db_path) as saver:
            saver.setup()
            yield saver
    else:
        with PostgresSaver.from_conn_string(to_psycopg_conninfo(settings.database_url)) as saver:
            saver.setup()
            yield saver
