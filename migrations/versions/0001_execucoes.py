"""Cria Execucao, ExecucaoItem, ExecucaoRecusada e enums.

Revision ID: 0001_execucoes
Revises:
Create Date: 2026-12-10
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001_execucoes"
down_revision = None
branch_labels = None
depends_on = None

_EM_ANDAMENTO = sa.text("\"Status\" = 'EM_ANDAMENTO'")


def _enum(nome: str, *valores: str) -> sa.types.TypeEngine:
    # No PostgreSQL o tipo nativo é criado explicitamente (uma única vez) no upgrade, pois
    # OrigemExecucao é usado por duas tabelas; daí create_type=False na coluna.
    return sa.Enum(*valores, name=nome).with_variant(
        postgresql.ENUM(*valores, name=nome, create_type=False), "postgresql"
    )


def _tipos_pg() -> list[postgresql.ENUM]:
    return [
        postgresql.ENUM("MANUAL", "AGENDADA", name="OrigemExecucao"),
        postgresql.ENUM("EM_ANDAMENTO", "SUCESSO", "SUCESSO_PARCIAL", "FALHA", name="StatusExecucao"),
        postgresql.ENUM("SUCESSO", "FALHA", "IGNORADO", name="StatusItem"),
    ]


ORIGEM = _enum("OrigemExecucao", "MANUAL", "AGENDADA")
STATUS_EXECUCAO = _enum("StatusExecucao", "EM_ANDAMENTO", "SUCESSO", "SUCESSO_PARCIAL", "FALHA")
STATUS_ITEM = _enum("StatusItem", "SUCESSO", "FALHA", "IGNORADO")


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        for tipo in _tipos_pg():
            tipo.create(bind, checkfirst=True)

    op.create_table(
        "Execucao",
        sa.Column("IDExecucao", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("Origem", ORIGEM, nullable=False),
        sa.Column("Status", STATUS_EXECUCAO, nullable=False),
        sa.Column("IniciadoEm", sa.DateTime(timezone=True), nullable=False),
        sa.Column("FinalizadoEm", sa.DateTime(timezone=True)),
        sa.Column("DuracaoSegundos", sa.Float()),
        sa.Column("TotalItens", sa.Integer(), nullable=False),
        sa.Column("TotalSucesso", sa.Integer(), nullable=False),
        sa.Column("TotalFalha", sa.Integer(), nullable=False),
        sa.Column("MensagemErro", sa.Text()),
    )
    op.create_index(
        "UX_Execucao_EmAndamento",
        "Execucao",
        ["Status"],
        unique=True,
        postgresql_where=_EM_ANDAMENTO,
        sqlite_where=_EM_ANDAMENTO,
    )
    op.create_index("IX_Execucao_IniciadoEm", "Execucao", ["IniciadoEm"])

    op.create_table(
        "ExecucaoItem",
        sa.Column("IDExecucaoItem", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "IDExecucao",
            sa.Integer(),
            sa.ForeignKey("Execucao.IDExecucao", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("Ordem", sa.Integer(), nullable=False),
        sa.Column("Paciente", sa.String(120), nullable=False),
        sa.Column("Status", STATUS_ITEM, nullable=False),
        sa.Column("Tentativas", sa.Integer(), nullable=False),
        sa.Column("MensagemErro", sa.Text()),
        sa.Column("EvidenciaCaminho", sa.String(500)),
        sa.Column("ProcessadoEm", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("IDExecucao", "Ordem", name="UQ_ExecucaoItem_Execucao_Ordem"),
    )
    op.create_index("ix_ExecucaoItem_IDExecucao", "ExecucaoItem", ["IDExecucao"])

    op.create_table(
        "ExecucaoRecusada",
        sa.Column("IDExecucaoRecusada", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("Origem", ORIGEM, nullable=False),
        sa.Column("RecusadoEm", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "IDExecucaoEmAndamento",
            sa.Integer(),
            sa.ForeignKey("Execucao.IDExecucao", ondelete="SET NULL"),
        ),
        sa.Column("Motivo", sa.Text(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("ExecucaoRecusada")
    op.drop_index("ix_ExecucaoItem_IDExecucao", table_name="ExecucaoItem")
    op.drop_table("ExecucaoItem")
    op.drop_index("IX_Execucao_IniciadoEm", table_name="Execucao")
    op.drop_index("UX_Execucao_EmAndamento", table_name="Execucao")
    op.drop_table("Execucao")
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        for tipo in reversed(_tipos_pg()):
            tipo.drop(bind, checkfirst=True)
