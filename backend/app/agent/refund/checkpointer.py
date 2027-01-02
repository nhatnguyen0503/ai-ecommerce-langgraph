from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.store.base import BaseStore
from langgraph.store.postgres import PostgresStore
from langgraph.store.sqlite import SqliteStore
from psycopg import Connection
from psycopg.rows import DictRow, dict_row
from psycopg_pool import ConnectionPool

from app.config import get_settings

SQLALCHEMY_PSYCOPG_PREFIX = "postgresql+psycopg://"


def to_psycopg_conninfo(url: str) -> str:
    """SQLAlchemy URL -> plain libpq URL that psycopg understands."""
    return url.replace(SQLALCHEMY_PSYCOPG_PREFIX, "postgresql://", 1)


@dataclass(frozen=True)
class Persistence:
    saver: BaseCheckpointSaver  # one thread's state, saved after every node
    store: BaseStore  # long-term memory, shared by all threads of a user


@contextmanager
def open_persistence() -> Iterator[Persistence]:
    settings = get_settings()
    if settings.database_url.startswith("sqlite"):
        with (
            SqliteSaver.from_conn_string(settings.checkpoint_db_path) as saver,
            SqliteStore.from_conn_string(settings.checkpoint_db_path) as sqlite_store,
        ):
            saver.setup()
            sqlite_store.setup()
            yield Persistence(saver, sqlite_store)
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
            pg_store = PostgresStore(pool)  # same pool: no extra connections
            pg_store.setup()  # creates the "store" table
            yield Persistence(pg_saver, pg_store)
