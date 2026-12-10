"""Ponto único de disparo de execuções (API manual e job agendado passam por aqui).

Controle de concorrência em duas camadas complementares:

1. **Lock no banco** — ``disparar`` insere a ``Execucao`` já como EM_ANDAMENTO; o índice único
   parcial ``UX_Execucao_EmAndamento`` faz o próprio PostgreSQL recusar uma segunda. É atômico
   (não existe janela entre "verificar" e "inserir") e vale mesmo com vários workers/processos.
2. **Uma thread de robô** — ``ThreadPoolExecutor(max_workers=1)``: o Selenium roda fora do event
   loop da API, e nunca há dois navegadores disputando a mesma fila.

Recusas (409 na API ou job agendado ignorado) são persistidas em ``ExecucaoRecusada``.
"""

from __future__ import annotations

import logging
import threading
from concurrent.futures import Future, ThreadPoolExecutor

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.tempo import agora_utc
from app.db.session import sessao_transacional
from app.models.execucao import Execucao, OrigemExecucao, StatusExecucao
from app.repositories import execucao_repository as repo
from app.services.processamento import ProcessadorExecucao

logger = logging.getLogger(__name__)

MOTIVO_ORFA = "Execução interrompida: a aplicação foi reiniciada enquanto a execução estava em andamento"


class ExecucaoEmAndamentoErro(Exception):
    def __init__(self, id_em_andamento: int | None) -> None:
        self.id_em_andamento = id_em_andamento
        super().__init__(
            f"Já existe uma execução em andamento (IDExecucao={id_em_andamento})"
            if id_em_andamento
            else "Já existe uma execução em andamento"
        )


class GerenciadorExecucoes:
    def __init__(
        self, fabrica_sessoes: sessionmaker[Session], processador: ProcessadorExecucao, parar: threading.Event
    ) -> None:
        self._sessoes = fabrica_sessoes
        self._processador = processador
        self._parar = parar
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="robo-rpa")

    def recuperar_orfas(self) -> list[int]:
        with sessao_transacional(self._sessoes) as sessao:
            ids = repo.encerrar_orfas(sessao, agora_utc(), MOTIVO_ORFA)
        if ids:
            logger.warning("Execuções órfãs encerradas como FALHA no startup", extra={"IDsExecucao": ids})
        return ids

    def em_andamento(self) -> int | None:
        with sessao_transacional(self._sessoes) as sessao:
            execucao = repo.obter_em_andamento(sessao)
            return execucao.IDExecucao if execucao else None

    def disparar(self, origem: OrigemExecucao) -> Execucao:
        """Cria a execução (adquire o lock) e agenda o robô em background. Retorna imediatamente.

        Lança ``ExecucaoEmAndamentoErro`` (→ 409 na API / ignorado no job) se já houver uma.
        """
        execucao = self._adquirir(origem)
        try:
            futuro = self._executor.submit(self._processador.executar, execucao.IDExecucao, origem)
        except RuntimeError:  # executor já desligado (API encerrando)
            self._liberar_sem_executar(execucao.IDExecucao, "API em desligamento; execução não iniciada")
            raise
        futuro.add_done_callback(_registrar_erro_inesperado)
        logger.info("Execução disparada", extra={"IDExecucao": execucao.IDExecucao, "Origem": origem.value})
        return execucao

    def encerrar(self) -> None:
        """Desligamento gracioso: sinaliza parada (itens restantes viram IGNORADO) e espera a RUN atual."""
        self._parar.set()
        self._executor.shutdown(wait=True, cancel_futures=True)

    # ------------------------------------------------------------------ internos
    def _adquirir(self, origem: OrigemExecucao) -> Execucao:
        # Caminho rápido: recusa sem tentar o INSERT (no PostgreSQL um INSERT que viola o índice
        # ainda consome um valor da sequence e deixaria lacunas no IDExecucao). NÃO é a garantia:
        # entre esta leitura e o INSERT outra execução pode começar — quem decide é o índice único.
        id_conflito = self.em_andamento()
        if id_conflito is not None:
            self._registrar_recusa(origem, id_conflito)
            raise ExecucaoEmAndamentoErro(id_conflito)

        # Duas tentativas: se o conflito era com uma execução que terminou nesse meio-tempo,
        # a segunda inserção passa; se continua em andamento, é recusa legítima.
        for _ in range(2):
            try:
                with sessao_transacional(self._sessoes) as sessao:
                    return repo.inserir_execucao_em_andamento(sessao, origem, agora_utc())
            except IntegrityError:
                id_conflito = self.em_andamento()
                if id_conflito is not None:
                    break
        self._registrar_recusa(origem, id_conflito)
        raise ExecucaoEmAndamentoErro(id_conflito)

    def _registrar_recusa(self, origem: OrigemExecucao, id_em_andamento: int | None) -> None:
        motivo = (
            "Disparo manual recusado (HTTP 409): já existe execução em andamento"
            if origem is OrigemExecucao.MANUAL
            else "Disparo agendado ignorado: já existe execução em andamento"
        )
        with sessao_transacional(self._sessoes) as sessao:
            repo.registrar_recusa(sessao, origem, agora_utc(), id_em_andamento, motivo)
        logger.warning(motivo, extra={"Origem": origem.value, "IDExecucaoEmAndamento": id_em_andamento})

    def _liberar_sem_executar(self, id_execucao: int, motivo: str) -> None:
        with sessao_transacional(self._sessoes) as sessao:
            repo.finalizar_execucao(
                sessao,
                id_execucao=id_execucao,
                status=StatusExecucao.FALHA,
                finalizado_em=agora_utc(),
                total_itens=0,
                total_sucesso=0,
                total_falha=0,
                mensagem_erro=motivo,
            )


def _registrar_erro_inesperado(futuro: Future[None]) -> None:
    if not futuro.cancelled() and (exc := futuro.exception()) is not None:
        logger.error("Thread do robô terminou com exceção não tratada", exc_info=exc)
