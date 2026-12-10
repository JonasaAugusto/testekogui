"""Processamento de UMA execução (RUN): lê a fila, agenda cada paciente e consolida o resultado.

Regras de negócio garantidas aqui:
- **Remoção só após confirmação na tela**: ``cliente.remover`` só é chamado depois que
  ``robo.agendar`` retornou com sucesso — e ``agendar`` só retorna depois de ver o agendamento
  na lista da tela. Qualquer exceção antes disso pula a remoção.
- **Falha isolada por paciente**: cada item tem seu próprio ``try``; o erro vira um
  ``ExecucaoItem`` com Status FALHA e o laço segue para o próximo paciente.
- **A fila é a fonte da verdade**: cada RUN relê ``GET .../{protocolo}`` e processa só os itens
  pendentes; itens removidos em RUNs anteriores nem aparecem.
- **Execução sempre finalizada**: o ``finally`` grava FinalizadoEm/Status mesmo em erro
  inesperado, liberando o lock (índice único de EM_ANDAMENTO).
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from selenium.common.exceptions import WebDriverException
from sqlalchemy.orm import Session, sessionmaker

from app.core.logging import contexto_log
from app.core.tempo import agora_utc
from app.db.session import sessao_transacional
from app.models.execucao import OrigemExecucao, StatusItem
from app.repositories import execucao_repository as repo
from app.rpa.agendamento_bot import ResultadoAgendamento
from app.rpa.exceptions import ErroRobo
from app.services.consolidacao import consolidar_status
from app.services.plataforma_client import ErroPlataforma, ItemFila, ItemJaRemovido, ListagemPacientes

logger = logging.getLogger(__name__)


class Robo(Protocol):
    def agendar(self, item: ItemFila) -> ResultadoAgendamento: ...
    def capturar_evidencia(self, caminho_png: Path) -> str | None: ...
    def reiniciar(self) -> None: ...
    def fechar(self) -> None: ...


class ClienteFila(Protocol):
    def listar_pendentes(self) -> ListagemPacientes: ...
    def remover(self, ordem: int) -> ItemFila: ...
    def fechar(self) -> None: ...


@dataclass(frozen=True)
class ResultadoItem:
    status: StatusItem
    tentativas: int
    mensagem_erro: str | None = None
    evidencia_caminho: str | None = None


MSG_INTERROMPIDA = "Execução interrompida (desligamento da API) antes de processar este paciente"


class ProcessadorExecucao:
    def __init__(
        self,
        fabrica_sessoes: sessionmaker[Session],
        fabrica_robo: Callable[[], Robo],
        fabrica_cliente: Callable[[], ClienteFila],
        max_tentativas: int,
        evidencias_dir: Path,
        parar: threading.Event,
    ) -> None:
        self._sessoes = fabrica_sessoes
        self._fabrica_robo = fabrica_robo
        self._fabrica_cliente = fabrica_cliente
        self._max_tentativas = max_tentativas
        self._evidencias_dir = evidencias_dir
        self._parar = parar

    # ------------------------------------------------------------------ RUN
    def executar(self, id_execucao: int, origem: OrigemExecucao) -> None:
        with contexto_log(IDExecucao=id_execucao, Origem=origem.value):
            logger.info("Execução iniciada")
            erro_fatal: str | None = None
            robo: Robo | None = None
            cliente: ClienteFila | None = None
            try:
                cliente = self._fabrica_cliente()
                pendentes = self._ler_fila(cliente)
                with sessao_transacional(self._sessoes) as sessao:
                    repo.definir_total_itens(sessao, id_execucao, len(pendentes))
                logger.info("Fila lida", extra={"Pendentes": len(pendentes)})

                if pendentes:
                    robo = self._fabrica_robo()
                for item in pendentes:
                    assert robo is not None
                    with contexto_log(Ordem=item.Ordem, Paciente=item.Paciente):
                        resultado = self._processar_item(id_execucao, item, robo, cliente)
                        self._registrar(id_execucao, item, resultado)
            except ErroPlataforma as exc:
                erro_fatal = f"Falha ao consultar a fila na API da plataforma: {exc.mensagem}"
                logger.error("Execução abortada: fila indisponível", extra={"Erro": exc.mensagem})
            except Exception as exc:  # noqa: BLE001 — qualquer erro não previsto ainda precisa finalizar a RUN
                erro_fatal = f"Erro inesperado na execução: {type(exc).__name__}: {exc}"
                logger.exception("Execução abortada por erro inesperado")
            finally:
                if robo is not None:
                    robo.fechar()
                if cliente is not None:
                    cliente.fechar()
                self._finalizar(id_execucao, erro_fatal)

    def _ler_fila(self, cliente: ClienteFila) -> list[ItemFila]:
        listagem = cliente.listar_pendentes()
        return sorted((i for i in listagem.Itens if not i.Removido), key=lambda i: i.Ordem)

    # ------------------------------------------------------------------ item
    def _processar_item(
        self, id_execucao: int, item: ItemFila, robo: Robo, cliente: ClienteFila
    ) -> ResultadoItem:
        if self._parar.is_set():
            logger.warning("Paciente ignorado: execução interrompida")
            return ResultadoItem(StatusItem.IGNORADO, 0, MSG_INTERROMPIDA)

        logger.info(
            "Processando paciente",
            extra={
                "Data": item.Data.isoformat(),
                "Hora": item.Hora,
                "CrmMedico": item.CrmMedico,
                "TipoConsulta": item.TipoConsulta,
            },
        )
        tentativas = 0
        erro: str | None = None
        evidencia: str | None = None
        confirmado: ResultadoAgendamento | None = None

        try:
            for tentativa in range(1, self._max_tentativas + 1):
                if self._parar.is_set():
                    break
                tentativas = tentativa
                try:
                    confirmado = robo.agendar(item)
                    break
                except ErroRobo as exc:
                    erro = exc.mensagem
                    evidencia = self._evidencia(robo, id_execucao, item, tentativa) or evidencia
                    logger.warning(
                        "Tentativa falhou",
                        extra={
                            "Tentativa": tentativa,
                            "Retentavel": exc.retentavel,
                            "Erro": exc.mensagem,
                            "EvidenciaCaminho": evidencia,
                        },
                    )
                    if not exc.retentavel:
                        break
                except WebDriverException as exc:
                    # Navegador travou/caiu/perdeu sessão: evidência (se possível) e navegador novo.
                    erro = f"Erro do navegador: {(exc.msg or type(exc).__name__).splitlines()[0]}"
                    evidencia = self._evidencia(robo, id_execucao, item, tentativa) or evidencia
                    logger.warning(
                        "Tentativa falhou (navegador)", extra={"Tentativa": tentativa, "Erro": erro}
                    )
                    robo.reiniciar()
        except Exception as exc:  # noqa: BLE001 — bug inesperado num item não pode derrubar os demais
            logger.exception("Erro inesperado no paciente")
            evidencia = self._evidencia(robo, id_execucao, item, max(tentativas, 1)) or evidencia
            return ResultadoItem(
                StatusItem.FALHA, tentativas, f"Erro inesperado: {type(exc).__name__}: {exc}", evidencia
            )

        if confirmado is None:
            mensagem = erro or MSG_INTERROMPIDA
            status = StatusItem.FALHA if erro else StatusItem.IGNORADO
            logger.error("Paciente NÃO agendado; item mantido na fila", extra={"Erro": mensagem})
            return ResultadoItem(status, tentativas, mensagem, evidencia)

        # Só chega aqui com o agendamento confirmado na tela.
        return self._remover_da_fila(item, cliente, tentativas, confirmado)

    def _remover_da_fila(
        self, item: ItemFila, cliente: ClienteFila, tentativas: int, confirmado: ResultadoAgendamento
    ) -> ResultadoItem:
        try:
            cliente.remover(item.Ordem)
        except ItemJaRemovido as exc:
            # Estado final desejado (agendado + fora da fila) já está atingido.
            logger.warning("Item já estava removido da fila (409)", extra={"Mensagem": exc.mensagem})
        except ErroPlataforma as exc:
            mensagem = (
                f"Agendamento confirmado na tela (ID {confirmado.id_agendamento}), mas a remoção "
                f"da fila falhou: {exc.mensagem}. O item continua pendente; a próxima execução o "
                "reconhece na lista da tela e apenas o remove, sem duplicar."
            )
            logger.error(
                "Falha ao remover item da fila", extra={"StatusHttp": exc.status_http, "Erro": exc.mensagem}
            )
            return ResultadoItem(StatusItem.FALHA, tentativas, mensagem)

        logger.info(
            "Paciente agendado e removido da fila",
            extra={
                "IDAgendamento": confirmado.id_agendamento,
                "JaExistia": confirmado.ja_existia,
                "Tentativas": tentativas,
            },
        )
        return ResultadoItem(StatusItem.SUCESSO, tentativas)

    def _evidencia(self, robo: Robo, id_execucao: int, item: ItemFila, tentativa: int) -> str | None:
        momento = agora_utc().strftime("%Y%m%dT%H%M%S")
        caminho = (
            self._evidencias_dir
            / f"execucao_{id_execucao}"
            / f"ordem_{item.Ordem:02d}_tentativa_{tentativa}_{momento}.png"
        )
        return robo.capturar_evidencia(caminho)

    # ------------------------------------------------------------------ persistência
    def _registrar(self, id_execucao: int, item: ItemFila, resultado: ResultadoItem) -> None:
        with sessao_transacional(self._sessoes) as sessao:
            repo.registrar_item(
                sessao,
                id_execucao=id_execucao,
                ordem=item.Ordem,
                paciente=item.Paciente,
                status=resultado.status,
                tentativas=resultado.tentativas,
                mensagem_erro=resultado.mensagem_erro,
                evidencia_caminho=resultado.evidencia_caminho,
                processado_em=agora_utc(),
            )

    def _finalizar(self, id_execucao: int, erro_fatal: str | None) -> None:
        try:
            with sessao_transacional(self._sessoes) as sessao:
                contagem = repo.contar_itens(sessao, id_execucao)
                status = consolidar_status(
                    contagem.sucesso, contagem.falha, contagem.ignorado, erro_fatal is not None
                )
                mensagens = [m for m in (erro_fatal, _resumo_falhas(contagem.falha, contagem.ignorado)) if m]
                execucao = repo.finalizar_execucao(
                    sessao,
                    id_execucao=id_execucao,
                    status=status,
                    finalizado_em=agora_utc(),
                    total_itens=contagem.total,
                    total_sucesso=contagem.sucesso,
                    total_falha=contagem.falha,
                    mensagem_erro=" | ".join(mensagens) or None,
                )
            logger.info(
                "Execução finalizada",
                extra={
                    "Status": status.value,
                    "TotalItens": contagem.total,
                    "TotalSucesso": contagem.sucesso,
                    "TotalFalha": contagem.falha,
                    "TotalIgnorado": contagem.ignorado,
                    "DuracaoSegundos": execucao.DuracaoSegundos,
                },
            )
        except Exception:
            # Sem banco não há como gravar; a execução fica EM_ANDAMENTO e é encerrada como
            # órfã no próximo startup (repo.encerrar_orfas).
            logger.exception("Não foi possível finalizar a execução no banco")


def _resumo_falhas(falhas: int, ignorados: int) -> str | None:
    partes = []
    if falhas:
        partes.append(f"{falhas} paciente(s) com falha (ver itens)")
    if ignorados:
        partes.append(f"{ignorados} paciente(s) ignorado(s) por interrupção")
    return "; ".join(partes) or None
