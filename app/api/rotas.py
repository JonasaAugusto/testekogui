"""Rotas da API de orquestração (RF02)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models.execucao import OrigemExecucao, StatusExecucao, StatusItem
from app.repositories import execucao_repository as repo
from app.scheduler.agendador import proxima_execucao
from app.schemas.execucao import (
    Erro,
    ErroConflito,
    ExecucaoCriada,
    ExecucaoDetalhe,
    ExecucaoResumo,
    ListaExecucoes,
    Metricas,
)
from app.services.gerenciador import ExecucaoEmAndamentoErro, GerenciadorExecucoes

router = APIRouter()


def obter_sessao(request: Request):  # type: ignore[no-untyped-def]
    sessao: Session = request.app.state.fabrica_sessoes()
    try:
        yield sessao
    finally:
        sessao.close()


def obter_gerenciador(request: Request) -> GerenciadorExecucoes:
    return request.app.state.gerenciador


SessaoDep = Annotated[Session, Depends(obter_sessao)]
GerenciadorDep = Annotated[GerenciadorExecucoes, Depends(obter_gerenciador)]


@router.post(
    "/execucoes",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=ExecucaoCriada,
    responses={409: {"model": ErroConflito, "description": "Já existe execução em andamento"}},
    summary="Dispara o robô (Origem MANUAL) de forma assíncrona",
    tags=["Execuções"],
)
def disparar_execucao(gerenciador: GerenciadorDep) -> ExecucaoCriada | JSONResponse:
    try:
        execucao = gerenciador.disparar(OrigemExecucao.MANUAL)
    except ExecucaoEmAndamentoErro as exc:
        corpo = ErroConflito(Mensagem=str(exc), IDExecucaoEmAndamento=exc.id_em_andamento)
        return JSONResponse(status_code=status.HTTP_409_CONFLICT, content=corpo.model_dump())
    return ExecucaoCriada.model_validate(execucao)


@router.get(
    "/execucoes",
    response_model=ListaExecucoes,
    summary="Histórico de execuções (mais recentes primeiro)",
    tags=["Execuções"],
)
def listar_execucoes(
    sessao: SessaoDep,
    Limite: Annotated[int, Query(ge=1, le=200)] = 50,
    Deslocamento: Annotated[int, Query(ge=0)] = 0,
) -> ListaExecucoes:
    execucoes, total = repo.listar_execucoes(sessao, Limite, Deslocamento)
    return ListaExecucoes(
        Total=total,
        Limite=Limite,
        Deslocamento=Deslocamento,
        Execucoes=[ExecucaoResumo.model_validate(e) for e in execucoes],
    )


@router.get(
    "/execucoes/{IDExecucao}",
    response_model=ExecucaoDetalhe,
    responses={404: {"model": Erro, "description": "Execução não encontrada"}},
    summary="Detalhe de uma execução com os itens (pacientes) processados",
    tags=["Execuções"],
)
def detalhar_execucao(IDExecucao: int, sessao: SessaoDep) -> ExecucaoDetalhe | JSONResponse:
    execucao = repo.obter_execucao_com_itens(sessao, IDExecucao)
    if execucao is None:
        return JSONResponse(
            status_code=status.HTTP_404_NOT_FOUND,
            content=Erro(Mensagem=f"Execução {IDExecucao} não encontrada").model_dump(),
        )
    return ExecucaoDetalhe.model_validate(execucao)


@router.get("/metricas", response_model=Metricas, summary="Métricas consolidadas", tags=["Métricas"])
def obter_metricas(request: Request, sessao: SessaoDep) -> Metricas:
    agregado = repo.agregar_metricas(sessao)
    sucesso = agregado.itens_por_status.get(StatusItem.SUCESSO, 0)
    falha = agregado.itens_por_status.get(StatusItem.FALHA, 0)
    ignorado = agregado.itens_por_status.get(StatusItem.IGNORADO, 0)
    tentados = sucesso + falha
    em_andamento = repo.obter_em_andamento(sessao)
    return Metricas(
        TotalExecucoes=agregado.total_execucoes,
        ExecucoesPorStatus={s: agregado.execucoes_por_status.get(s, 0) for s in StatusExecucao},
        ExecucoesPorOrigem={o: agregado.execucoes_por_origem.get(o, 0) for o in OrigemExecucao},
        TotalItensProcessados=sucesso + falha + ignorado,
        TotalItensSucesso=sucesso,
        TotalItensFalha=falha,
        TotalItensIgnorados=ignorado,
        TaxaSucessoPercentual=round(sucesso / tentados * 100, 2) if tentados else None,
        DuracaoMediaSegundos=(
            round(agregado.duracao_media_segundos, 3) if agregado.duracao_media_segundos is not None else None
        ),
        UltimaExecucao=ExecucaoResumo.model_validate(agregado.ultima_execucao)
        if agregado.ultima_execucao
        else None,
        ProximaExecucaoAgendada=proxima_execucao(getattr(request.app.state, "agendador", None)),
        IDExecucaoEmAndamento=em_andamento.IDExecucao if em_andamento else None,
        TotalExecucoesRecusadas=agregado.total_recusadas,
    )


@router.get("/saude", summary="Healthcheck (API + banco)", tags=["Operação"])
def saude(sessao: SessaoDep) -> dict[str, str]:
    sessao.execute(text("SELECT 1"))
    return {"Status": "OK"}
