"""Job recorrente (APScheduler) que dispara o robô com Origem AGENDADA.

``BackgroundScheduler`` porque o job é síncrono e curto: ele só chama
``GerenciadorExecucoes.disparar`` (inserir a execução + submeter à thread do robô) e retorna.
O robô em si roda na thread dedicada do gerenciador, nunca na thread do scheduler.

- ``max_instances=1`` + ``coalesce=True``: disparos atrasados não se acumulam.
- Se já houver execução em andamento, o gerenciador recusa, persiste a recusa em
  ``ExecucaoRecusada`` e aqui só registramos em log — o job nunca derruba o scheduler.
"""

from __future__ import annotations

import logging
from datetime import datetime

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.interval import IntervalTrigger

from app.core.tempo import agora_utc
from app.models.execucao import OrigemExecucao
from app.services.gerenciador import ExecucaoEmAndamentoErro, GerenciadorExecucoes

logger = logging.getLogger(__name__)

JOB_ID = "execucao-agendada-robo"


def executar_job_agendado(gerenciador: GerenciadorExecucoes) -> None:
    try:
        gerenciador.disparar(OrigemExecucao.AGENDADA)
    except ExecucaoEmAndamentoErro as exc:
        logger.info(
            "Job agendado ignorado: execução em andamento",
            extra={"IDExecucaoEmAndamento": exc.id_em_andamento},
        )
    except Exception:  # noqa: BLE001 — falha pontual não pode matar o job recorrente
        logger.exception("Falha ao disparar execução agendada")


def criar_agendador(
    gerenciador: GerenciadorExecucoes, intervalo_minutos: int, executar_ao_iniciar: bool
) -> BackgroundScheduler:
    agendador = BackgroundScheduler(
        timezone="UTC",
        job_defaults={"coalesce": True, "max_instances": 1, "misfire_grace_time": 300},
    )
    opcoes = {"next_run_time": agora_utc()} if executar_ao_iniciar else {}
    agendador.add_job(
        executar_job_agendado,
        trigger=IntervalTrigger(minutes=intervalo_minutos, timezone="UTC"),
        args=[gerenciador],
        id=JOB_ID,
        name=f"Robô de agendamentos (a cada {intervalo_minutos} min)",
        replace_existing=True,
        **opcoes,
    )
    return agendador


def proxima_execucao(agendador: BackgroundScheduler | None) -> datetime | None:
    if agendador is None or not agendador.running:
        return None
    job = agendador.get_job(JOB_ID)
    return job.next_run_time if job else None
