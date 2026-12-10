"""Datas sempre em UTC com timezone (evita mistura naive/aware entre PostgreSQL e SQLite)."""

from __future__ import annotations

from datetime import UTC, datetime


def agora_utc() -> datetime:
    return datetime.now(UTC)


def garantir_utc(momento: datetime) -> datetime:
    """SQLite devolve datetimes sem tzinfo; tudo que gravamos é UTC, então reanexamos o UTC."""
    return momento.replace(tzinfo=UTC) if momento.tzinfo is None else momento.astimezone(UTC)
