"""Acesso a dados de Execucao / ExecucaoItem / ExecucaoRecusada.

O repositório só conhece SQLAlchemy e o modelo; regras de negócio (como consolidar o status
de uma execução) ficam em ``app.services``. As funções recebem a ``Session`` de quem chama,
que controla a transação (unidade de trabalho).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, selectinload

from app.core.tempo import garantir_utc
from app.models.execucao import (
    Execucao,
    ExecucaoItem,
    ExecucaoRecusada,
    OrigemExecucao,
    StatusExecucao,
    StatusItem,
)


def inserir_execucao_em_andamento(sessao: Session, origem: OrigemExecucao, agora: datetime) -> Execucao:
    """Insere a execução como EM_ANDAMENTO e faz flush.

    Se já existir outra EM_ANDAMENTO, o índice único parcial ``UX_Execucao_EmAndamento`` faz o
    banco lançar ``IntegrityError`` — é isso que torna a checagem atômica (sem janela de corrida
    entre "verificar" e "inserir").
    """
    execucao = Execucao(
        Origem=origem,
        Status=StatusExecucao.EM_ANDAMENTO,
        IniciadoEm=agora,
        TotalItens=0,
        TotalSucesso=0,
        TotalFalha=0,
    )
    sessao.add(execucao)
    sessao.flush()
    return execucao


def obter_em_andamento(sessao: Session) -> Execucao | None:
    return sessao.scalar(select(Execucao).where(Execucao.Status == StatusExecucao.EM_ANDAMENTO))


def registrar_recusa(
    sessao: Session,
    origem: OrigemExecucao,
    agora: datetime,
    id_em_andamento: int | None,
    motivo: str,
) -> ExecucaoRecusada:
    recusa = ExecucaoRecusada(
        Origem=origem, RecusadoEm=agora, IDExecucaoEmAndamento=id_em_andamento, Motivo=motivo
    )
    sessao.add(recusa)
    sessao.flush()
    return recusa


def definir_total_itens(sessao: Session, id_execucao: int, total: int) -> None:
    sessao.execute(update(Execucao).where(Execucao.IDExecucao == id_execucao).values(TotalItens=total))


def registrar_item(
    sessao: Session,
    *,
    id_execucao: int,
    ordem: int,
    paciente: str,
    status: StatusItem,
    tentativas: int,
    mensagem_erro: str | None,
    evidencia_caminho: str | None,
    processado_em: datetime,
) -> ExecucaoItem:
    item = ExecucaoItem(
        IDExecucao=id_execucao,
        Ordem=ordem,
        Paciente=paciente,
        Status=status,
        Tentativas=tentativas,
        MensagemErro=mensagem_erro,
        EvidenciaCaminho=evidencia_caminho,
        ProcessadoEm=processado_em,
    )
    sessao.add(item)
    sessao.flush()
    return item


@dataclass(frozen=True)
class ContagemItens:
    sucesso: int
    falha: int
    ignorado: int

    @property
    def total(self) -> int:
        return self.sucesso + self.falha + self.ignorado


def contar_itens(sessao: Session, id_execucao: int) -> ContagemItens:
    linhas = sessao.execute(
        select(ExecucaoItem.Status, func.count())
        .where(ExecucaoItem.IDExecucao == id_execucao)
        .group_by(ExecucaoItem.Status)
    ).all()
    por_status = {status: qtd for status, qtd in linhas}
    return ContagemItens(
        sucesso=por_status.get(StatusItem.SUCESSO, 0),
        falha=por_status.get(StatusItem.FALHA, 0),
        ignorado=por_status.get(StatusItem.IGNORADO, 0),
    )


def finalizar_execucao(
    sessao: Session,
    *,
    id_execucao: int,
    status: StatusExecucao,
    finalizado_em: datetime,
    total_itens: int,
    total_sucesso: int,
    total_falha: int,
    mensagem_erro: str | None,
) -> Execucao:
    execucao = sessao.get_one(Execucao, id_execucao)
    execucao.Status = status
    execucao.FinalizadoEm = finalizado_em
    duracao = garantir_utc(finalizado_em) - garantir_utc(execucao.IniciadoEm)
    execucao.DuracaoSegundos = round(duracao.total_seconds(), 3)
    execucao.TotalItens = total_itens
    execucao.TotalSucesso = total_sucesso
    execucao.TotalFalha = total_falha
    execucao.MensagemErro = mensagem_erro
    sessao.flush()
    return execucao


def encerrar_orfas(sessao: Session, agora: datetime, motivo: str) -> list[int]:
    """Marca como FALHA execuções que ficaram EM_ANDAMENTO (processo morto no meio da RUN).

    Sem isso, um crash deixaria o lock preso para sempre e toda nova execução receberia 409.
    """
    orfas = list(sessao.scalars(select(Execucao).where(Execucao.Status == StatusExecucao.EM_ANDAMENTO)))
    for execucao in orfas:
        contagem = contar_itens(sessao, execucao.IDExecucao)
        finalizar_execucao(
            sessao,
            id_execucao=execucao.IDExecucao,
            status=StatusExecucao.FALHA,
            finalizado_em=agora,
            total_itens=max(execucao.TotalItens, contagem.total),
            total_sucesso=contagem.sucesso,
            total_falha=contagem.falha,
            mensagem_erro=motivo,
        )
    return [e.IDExecucao for e in orfas]


def listar_execucoes(sessao: Session, limite: int, deslocamento: int) -> tuple[list[Execucao], int]:
    total = sessao.scalar(select(func.count()).select_from(Execucao)) or 0
    execucoes = list(
        sessao.scalars(
            select(Execucao)
            .order_by(Execucao.IniciadoEm.desc(), Execucao.IDExecucao.desc())
            .limit(limite)
            .offset(deslocamento)
        )
    )
    return execucoes, total


def obter_execucao_com_itens(sessao: Session, id_execucao: int) -> Execucao | None:
    return sessao.scalar(
        select(Execucao).options(selectinload(Execucao.Itens)).where(Execucao.IDExecucao == id_execucao)
    )


@dataclass(frozen=True)
class AgregadoMetricas:
    total_execucoes: int
    execucoes_por_status: dict[StatusExecucao, int]
    execucoes_por_origem: dict[OrigemExecucao, int]
    itens_por_status: dict[StatusItem, int]
    duracao_media_segundos: float | None
    ultima_execucao: Execucao | None
    total_recusadas: int


def agregar_metricas(sessao: Session) -> AgregadoMetricas:
    por_status = dict(sessao.execute(select(Execucao.Status, func.count()).group_by(Execucao.Status)).all())
    por_origem = dict(sessao.execute(select(Execucao.Origem, func.count()).group_by(Execucao.Origem)).all())
    itens = dict(
        sessao.execute(select(ExecucaoItem.Status, func.count()).group_by(ExecucaoItem.Status)).all()
    )
    duracao_media = sessao.scalar(
        select(func.avg(Execucao.DuracaoSegundos)).where(Execucao.FinalizadoEm.is_not(None))
    )
    ultima = sessao.scalar(
        select(Execucao).order_by(Execucao.IniciadoEm.desc(), Execucao.IDExecucao.desc()).limit(1)
    )
    recusadas = sessao.scalar(select(func.count()).select_from(ExecucaoRecusada)) or 0
    return AgregadoMetricas(
        total_execucoes=sum(por_status.values()),
        execucoes_por_status=por_status,
        execucoes_por_origem=por_origem,
        itens_por_status=itens,
        duracao_media_segundos=float(duracao_media) if duracao_media is not None else None,
        ultima_execucao=ultima,
        total_recusadas=recusadas,
    )
