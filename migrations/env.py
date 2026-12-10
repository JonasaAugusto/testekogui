"""Ambiente Alembic: usa DATABASE_URL (ambiente ou .env) e o metadata dos modelos."""

from __future__ import annotations

from alembic import context
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import engine_from_config, pool

import app.models.execucao  # noqa: F401  (registra as tabelas no metadata)
from app.db.session import Base


class _ConfigMigracao(BaseSettings):
    """Só o necessário para migrar: não exige protocolo/URLs da plataforma."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")
    DATABASE_URL: str


config = context.config
url = context.get_x_argument(as_dictionary=True).get("url") or _ConfigMigracao().DATABASE_URL  # type: ignore[call-arg]
config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(url=url, target_metadata=target_metadata, literal_binds=True, render_as_batch=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    conectavel = config.attributes.get("connection")
    if conectavel is not None:  # conexão injetada (testes)
        context.configure(connection=conectavel, target_metadata=target_metadata, render_as_batch=True)
        with context.begin_transaction():
            context.run_migrations()
        return

    engine = engine_from_config(
        config.get_section(config.config_ini_section, {}), prefix="sqlalchemy.", poolclass=pool.NullPool
    )
    with engine.connect() as conexao:
        context.configure(connection=conexao, target_metadata=target_metadata, render_as_batch=True)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
