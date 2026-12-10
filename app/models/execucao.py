"""Modelo de dados (seção 06 do teste) — entidades, atributos e enums em PascalCase.

Extensões ao UML (documentadas no README):
- ``ExecucaoRecusada``: registro persistido de disparos recusados por já haver execução em
  andamento (409 na API ou job agendado ignorado), exigido por RF03 "com registro".
- Índice único parcial ``UX_Execucao_EmAndamento``: garante no banco que só existe uma
  ``Execucao`` com Status ``EM_ANDAMENTO`` — é o lock de concorrência do sistema.
- Unicidade ``(IDExecucao, Ordem)``: um item por paciente da fila dentro de cada execução.
"""

from __future__ import annotations

import enum
from datetime import datetime

from sqlalchemy import DateTime, Enum, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.session import Base


class OrigemExecucao(enum.StrEnum):
    MANUAL = "MANUAL"  # POST /execucoes
    AGENDADA = "AGENDADA"  # APScheduler


class StatusExecucao(enum.StrEnum):
    EM_ANDAMENTO = "EM_ANDAMENTO"
    SUCESSO = "SUCESSO"
    SUCESSO_PARCIAL = "SUCESSO_PARCIAL"
    FALHA = "FALHA"


class StatusItem(enum.StrEnum):
    SUCESSO = "SUCESSO"
    FALHA = "FALHA"
    IGNORADO = "IGNORADO"


def _enum(tipo: type[enum.Enum]) -> Enum:
    return Enum(tipo, name=tipo.__name__, native_enum=True, validate_strings=True)


_FILTRO_EM_ANDAMENTO = text("\"Status\" = 'EM_ANDAMENTO'")


class Execucao(Base):
    __tablename__ = "Execucao"

    IDExecucao: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    Origem: Mapped[OrigemExecucao] = mapped_column(_enum(OrigemExecucao), nullable=False)
    Status: Mapped[StatusExecucao] = mapped_column(_enum(StatusExecucao), nullable=False)
    IniciadoEm: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    FinalizadoEm: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    DuracaoSegundos: Mapped[float | None] = mapped_column(Float)
    TotalItens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    TotalSucesso: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    TotalFalha: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    MensagemErro: Mapped[str | None] = mapped_column(Text)

    Itens: Mapped[list[ExecucaoItem]] = relationship(
        back_populates="Execucao",
        cascade="all, delete-orphan",
        order_by="ExecucaoItem.Ordem",
    )

    __table_args__ = (
        Index(
            "UX_Execucao_EmAndamento",
            "Status",
            unique=True,
            postgresql_where=_FILTRO_EM_ANDAMENTO,
            sqlite_where=_FILTRO_EM_ANDAMENTO,
        ),
        Index("IX_Execucao_IniciadoEm", "IniciadoEm"),
    )


class ExecucaoItem(Base):
    __tablename__ = "ExecucaoItem"

    IDExecucaoItem: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    IDExecucao: Mapped[int] = mapped_column(
        ForeignKey("Execucao.IDExecucao", ondelete="CASCADE"), nullable=False, index=True
    )
    Ordem: Mapped[int] = mapped_column(Integer, nullable=False)
    Paciente: Mapped[str] = mapped_column(String(120), nullable=False)
    Status: Mapped[StatusItem] = mapped_column(_enum(StatusItem), nullable=False)
    Tentativas: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    MensagemErro: Mapped[str | None] = mapped_column(Text)
    EvidenciaCaminho: Mapped[str | None] = mapped_column(String(500))
    ProcessadoEm: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    Execucao: Mapped[Execucao] = relationship(back_populates="Itens")

    __table_args__ = (UniqueConstraint("IDExecucao", "Ordem", name="UQ_ExecucaoItem_Execucao_Ordem"),)


class ExecucaoRecusada(Base):
    __tablename__ = "ExecucaoRecusada"

    IDExecucaoRecusada: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    Origem: Mapped[OrigemExecucao] = mapped_column(_enum(OrigemExecucao), nullable=False)
    RecusadoEm: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    IDExecucaoEmAndamento: Mapped[int | None] = mapped_column(
        ForeignKey("Execucao.IDExecucao", ondelete="SET NULL")
    )
    Motivo: Mapped[str] = mapped_column(Text, nullable=False)
