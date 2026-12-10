"""Contratos da API de orquestração — campos em PascalCase, como o modelo (seção 06)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from app.core.tempo import garantir_utc
from app.models.execucao import OrigemExecucao, StatusExecucao, StatusItem

DataHoraUtc = Annotated[datetime, AfterValidator(garantir_utc)]


class _Base(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class Erro(_Base):
    Mensagem: str


class ErroCampo(_Base):
    Campo: str
    Mensagem: str


class ErroValidacao(_Base):
    Mensagem: str
    Erros: list[ErroCampo]


class ErroConflito(_Base):
    Mensagem: str
    IDExecucaoEmAndamento: int | None


class ExecucaoCriada(_Base):
    IDExecucao: int
    Origem: OrigemExecucao
    Status: StatusExecucao
    IniciadoEm: DataHoraUtc
    Mensagem: str = "Execução iniciada em background. Acompanhe em GET /execucoes/{IDExecucao}."


class ExecucaoItemSchema(_Base):
    IDExecucaoItem: int
    IDExecucao: int
    Ordem: int
    Paciente: str
    Status: StatusItem
    Tentativas: int
    MensagemErro: str | None
    EvidenciaCaminho: str | None
    ProcessadoEm: DataHoraUtc


class ExecucaoResumo(_Base):
    IDExecucao: int
    Origem: OrigemExecucao
    Status: StatusExecucao
    IniciadoEm: DataHoraUtc
    FinalizadoEm: DataHoraUtc | None
    DuracaoSegundos: float | None
    TotalItens: int
    TotalSucesso: int
    TotalFalha: int
    MensagemErro: str | None


class ExecucaoDetalhe(ExecucaoResumo):
    Itens: list[ExecucaoItemSchema]


class ListaExecucoes(_Base):
    Total: int
    Limite: int
    Deslocamento: int
    Execucoes: list[ExecucaoResumo]


class Metricas(_Base):
    TotalExecucoes: int
    ExecucoesPorStatus: dict[StatusExecucao, int]
    ExecucoesPorOrigem: dict[OrigemExecucao, int]
    TotalItensProcessados: int
    TotalItensSucesso: int
    TotalItensFalha: int
    TotalItensIgnorados: int
    TaxaSucessoPercentual: float | None = Field(
        description="Itens com SUCESSO / (SUCESSO + FALHA) × 100. Ignorados não entram (não foram tentados)."
    )
    DuracaoMediaSegundos: float | None = Field(description="Média das execuções finalizadas")
    UltimaExecucao: ExecucaoResumo | None
    ProximaExecucaoAgendada: DataHoraUtc | None
    IDExecucaoEmAndamento: int | None
    TotalExecucoesRecusadas: int = Field(description="Disparos recusados (409) ou ignorados pelo job")
