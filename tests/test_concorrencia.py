"""Lock de execução (banco), recusa 409/job ignorado e recuperação de execuções órfãs."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.core.tempo import agora_utc
from app.db.session import sessao_transacional
from app.models.execucao import Execucao, ExecucaoRecusada, OrigemExecucao, StatusExecucao
from app.repositories import execucao_repository as repo
from app.scheduler.agendador import JOB_ID, criar_agendador, executar_job_agendado, proxima_execucao
from app.services.gerenciador import ExecucaoEmAndamentoErro, GerenciadorExecucoes


class ProcessadorBloqueado:
    """Simula um robô em andamento até ``liberar`` ser sinalizado."""

    def __init__(self) -> None:
        self.liberar = threading.Event()
        self.iniciou = threading.Event()

    def executar(self, id_execucao: int, origem: OrigemExecucao) -> None:
        self.iniciou.set()
        self.liberar.wait(5)


def _gerenciador(fabrica, processador) -> GerenciadorExecucoes:
    return GerenciadorExecucoes(fabrica, processador, threading.Event())  # type: ignore[arg-type]


def test_banco_recusa_segunda_execucao_em_andamento(fabrica):
    with sessao_transacional(fabrica) as s:
        repo.inserir_execucao_em_andamento(s, OrigemExecucao.MANUAL, agora_utc())
    with pytest.raises(IntegrityError), sessao_transacional(fabrica) as s:
        repo.inserir_execucao_em_andamento(s, OrigemExecucao.AGENDADA, agora_utc())


def test_execucoes_finalizadas_nao_bloqueiam_novas(fabrica):
    for _ in range(3):
        with sessao_transacional(fabrica) as s:
            e = repo.inserir_execucao_em_andamento(s, OrigemExecucao.MANUAL, agora_utc())
            repo.finalizar_execucao(
                s,
                id_execucao=e.IDExecucao,
                status=StatusExecucao.SUCESSO,
                finalizado_em=agora_utc(),
                total_itens=0,
                total_sucesso=0,
                total_falha=0,
                mensagem_erro=None,
            )
    with sessao_transacional(fabrica) as s:
        assert s.scalar(select(func.count()).select_from(Execucao)) == 3


def test_disparo_manual_com_execucao_em_andamento_e_recusado_e_registrado(fabrica):
    processador = ProcessadorBloqueado()
    gerenciador = _gerenciador(fabrica, processador)
    try:
        primeira = gerenciador.disparar(OrigemExecucao.MANUAL)
        assert processador.iniciou.wait(2)
        with pytest.raises(ExecucaoEmAndamentoErro) as info:
            gerenciador.disparar(OrigemExecucao.MANUAL)
        assert info.value.id_em_andamento == primeira.IDExecucao
    finally:
        processador.liberar.set()
        gerenciador.encerrar()

    with sessao_transacional(fabrica) as s:
        recusa = s.scalar(select(ExecucaoRecusada))
        assert recusa.Origem is OrigemExecucao.MANUAL
        assert recusa.IDExecucaoEmAndamento == primeira.IDExecucao


def test_disparos_simultaneos_resultam_em_uma_unica_execucao(fabrica):
    processador = ProcessadorBloqueado()
    gerenciador = _gerenciador(fabrica, processador)
    barreira = threading.Barrier(8)

    def disparar(origem):
        barreira.wait()
        try:
            return gerenciador.disparar(origem).IDExecucao
        except ExecucaoEmAndamentoErro:
            return None

    try:
        with ThreadPoolExecutor(8) as pool:
            origens = [OrigemExecucao.MANUAL, OrigemExecucao.AGENDADA] * 4
            resultados = list(pool.map(disparar, origens))
    finally:
        processador.liberar.set()
        gerenciador.encerrar()

    assert len([r for r in resultados if r is not None]) == 1
    with sessao_transacional(fabrica) as s:
        assert s.scalar(select(func.count()).select_from(ExecucaoRecusada)) == 7


def test_job_agendado_ignora_e_registra_quando_ha_execucao_em_andamento(fabrica):
    processador = ProcessadorBloqueado()
    gerenciador = _gerenciador(fabrica, processador)
    try:
        gerenciador.disparar(OrigemExecucao.MANUAL)
        executar_job_agendado(gerenciador)  # não pode lançar
    finally:
        processador.liberar.set()
        gerenciador.encerrar()

    with sessao_transacional(fabrica) as s:
        recusa = s.scalar(select(ExecucaoRecusada))
        assert recusa.Origem is OrigemExecucao.AGENDADA
        assert "ignorado" in recusa.Motivo


def test_job_agendado_dispara_com_origem_agendada(fabrica):
    processador = ProcessadorBloqueado()
    processador.liberar.set()
    gerenciador = _gerenciador(fabrica, processador)
    executar_job_agendado(gerenciador)
    gerenciador.encerrar()
    with sessao_transacional(fabrica) as s:
        assert s.scalar(select(Execucao)).Origem is OrigemExecucao.AGENDADA


def test_scheduler_registra_job_de_30_minutos_e_expoe_proxima_execucao(fabrica):
    gerenciador = _gerenciador(fabrica, ProcessadorBloqueado())
    agendador = criar_agendador(gerenciador, intervalo_minutos=30, executar_ao_iniciar=False)
    agendador.start()
    try:
        job = agendador.get_job(JOB_ID)
        assert job.trigger.interval.total_seconds() == 30 * 60
        assert job.max_instances == 1 and job.coalesce is True
        proxima = proxima_execucao(agendador)
        assert proxima is not None and 29 * 60 < (proxima - agora_utc()).total_seconds() <= 30 * 60
    finally:
        agendador.shutdown(wait=False)
        gerenciador.encerrar()


def test_execucao_orfa_e_encerrada_no_startup_liberando_o_lock(fabrica):
    with sessao_transacional(fabrica) as s:
        orfa = repo.inserir_execucao_em_andamento(s, OrigemExecucao.AGENDADA, agora_utc())
    gerenciador = _gerenciador(fabrica, ProcessadorBloqueado())

    assert gerenciador.recuperar_orfas() == [orfa.IDExecucao]
    with sessao_transacional(fabrica) as s:
        execucao = s.get(Execucao, orfa.IDExecucao)
        assert execucao.Status is StatusExecucao.FALHA and "reiniciada" in execucao.MensagemErro
    assert gerenciador.em_andamento() is None
    gerenciador.encerrar()
