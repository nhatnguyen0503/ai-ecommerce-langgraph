"""to_psycopg_conninfo: turns the SQLAlchemy DATABASE_URL into a URL psycopg accepts."""

from app.agent.refund.checkpointer import to_psycopg_conninfo


def test_sqlalchemy_postgres_url_becomes_a_plain_libpq_url():
    assert to_psycopg_conninfo("postgresql+psycopg://user:pw@localhost:5432/shop") == (
        "postgresql://user:pw@localhost:5432/shop"
    )


def test_url_without_a_driver_suffix_is_unchanged():
    url = "postgresql://user:pw@localhost:5432/shop"
    assert to_psycopg_conninfo(url) == url
