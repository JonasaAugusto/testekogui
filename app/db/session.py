"""Engine e fábrica de sessões SQLAlchemy 2.0 (síncrono).

Síncrono de propósito: o trabalho pesado é o Selenium, que é bloqueante e roda em uma thread
dedicada. As rotas FastAPI são ``def`` (executadas no threadpool), então um driver async não
traria ganho real e adicionaria complexidade.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker


class Base(DeclarativeBase):
    pass


def criar_engine(url: str) -> Engine:
    if url.startswith("sqlite"):
        engine = create_engine(url, connect_args={"check_same_thread": False})

        @event.listens_for(engine, "connect")
        def _fk_sqlite(conexao, _registro):  # type: ignore[no-untyped-def]
            conexao.execute("PRAGMA foreign_keys=ON")

        return engine
    return create_engine(url, pool_pre_ping=True)


def criar_fabrica_sessoes(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False)


@contextmanager
def sessao_transacional(fabrica: sessionmaker[Session]) -> Iterator[Session]:
    """Uma unidade de trabalho: commit no sucesso, rollback em qualquer erro."""
    sessao = fabrica()
    try:
        yield sessao
        sessao.commit()
    except Exception:
        sessao.rollback()
        raise
    finally:
        sessao.close()
