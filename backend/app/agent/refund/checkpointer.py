from collections.abc import Iterator
from contextlib import contextmanager

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.checkpoint.sqlite import SqliteSaver
from psycopg import Connection
from psycopg.rows import DictRow, dict_row
from psycopg_pool import ConnectionPool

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
        with ConnectionPool[Connection[DictRow]](
            conninfo=to_psycopg_conninfo(settings.database_url),
            min_size=1,
            max_size=4,
            kwargs={
                "autocommit": True,
                "prepare_threshold": 0,
                "row_factory": dict_row,
            },
            check=ConnectionPool.check_connection,
        ) as pool:
            pg_saver = PostgresSaver(pool)
            pg_saver.setup()
            yield pg_saver
