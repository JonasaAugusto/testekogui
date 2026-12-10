"""Aplicação FastAPI: composição das dependências e ciclo de vida (lifespan).

Inicialização (em ordem): logs → banco → recuperação de execuções órfãs → scheduler.
Encerramento: para o scheduler → sinaliza parada ao robô e espera a RUN atual → fecha o banco.

Suba com ``uvicorn app.main:create_app --factory`` — a fábrica valida o ``.env`` antes de qualquer
coisa (falha rápida se faltar protocolo/URL/banco).
"""

from __future__ import annotations

import logging
import threading
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.rotas import router
from app.core.config import Settings, get_settings
from app.core.logging import configurar_logging
from app.db.session import criar_engine, criar_fabrica_sessoes
from app.rpa.agendamento_bot import RoboAgendamento
from app.scheduler.agendador import criar_agendador, proxima_execucao
from app.services.gerenciador import GerenciadorExecucoes
from app.services.plataforma_client import PlataformaClient
from app.services.processamento import ClienteFila, ProcessadorExecucao, Robo

logger = logging.getLogger(__name__)

DESCRICAO = """
Orquestração do robô RPA de agendamentos da **Clínica Hexa Saúde**.

- `POST /execucoes` dispara o robô (Origem **MANUAL**) e retorna o `IDExecucao` imediatamente (202).
  Se já houver execução em andamento, responde **409**.
- Um job do APScheduler dispara o robô a cada 30 minutos (Origem **AGENDADA**).
- `GET /execucoes`, `GET /execucoes/{IDExecucao}` e `GET /metricas` expõem histórico e métricas.

Contratos em PascalCase; erros no formato `{"Mensagem": "..."}`.
"""


def create_app(
    settings: Settings | None = None,
    *,
    fabrica_robo: Callable[[], Robo] | None = None,
    fabrica_cliente: Callable[[threading.Event], ClienteFila] | None = None,
) -> FastAPI:
    """As fábricas opcionais existem para os testes injetarem robô/cliente falsos."""
    cfg = settings or get_settings()

    def _robo_padrao() -> Robo:
        return RoboAgendamento(cfg)

    def _cliente_padrao(parar: threading.Event) -> ClienteFila:
        return PlataformaClient(
            base_url=cfg.api_url,
            protocolo=cfg.protocolo,
            timeout_segundos=cfg.HEXA_API_TIMEOUT_SEGUNDOS,
            max_tentativas=cfg.HEXA_API_MAX_TENTATIVAS,
            backoff_segundos=cfg.HEXA_API_BACKOFF_SEGUNDOS,
            esperar=parar.wait,  # backoff interrompível no desligamento
        )

    criar_robo = fabrica_robo or _robo_padrao
    criar_cliente = fabrica_cliente or _cliente_padrao

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        configurar_logging(cfg.LOG_NIVEL, cfg.LOG_FORMATO, cfg.LOG_ARQUIVO)
        engine = criar_engine(cfg.DATABASE_URL)
        fabrica_sessoes = criar_fabrica_sessoes(engine)
        parar = threading.Event()
        processador = ProcessadorExecucao(
            fabrica_sessoes=fabrica_sessoes,
            fabrica_robo=criar_robo,
            fabrica_cliente=lambda: criar_cliente(parar),
            max_tentativas=cfg.RPA_MAX_TENTATIVAS,
            evidencias_dir=cfg.RPA_EVIDENCIAS_DIR,
            parar=parar,
        )
        gerenciador = GerenciadorExecucoes(fabrica_sessoes, processador, parar)
        gerenciador.recuperar_orfas()

        app.state.fabrica_sessoes = fabrica_sessoes
        app.state.gerenciador = gerenciador
        app.state.agendador = None
        if cfg.SCHEDULER_HABILITADO:
            agendador = criar_agendador(
                gerenciador, cfg.SCHEDULER_INTERVALO_MINUTOS, cfg.SCHEDULER_EXECUTAR_AO_INICIAR
            )
            agendador.start()
            app.state.agendador = agendador
            logger.info(
                "Scheduler iniciado",
                extra={
                    "IntervaloMinutos": cfg.SCHEDULER_INTERVALO_MINUTOS,
                    "ProximaExecucao": str(proxima_execucao(agendador)),
                },
            )
        logger.info("API pronta", extra={"SiteUrl": cfg.site_url, "Headless": cfg.RPA_HEADLESS})
        try:
            yield
        finally:
            if app.state.agendador is not None:
                app.state.agendador.shutdown(wait=False)
            gerenciador.encerrar()
            engine.dispose()
            logger.info("API encerrada")

    app = FastAPI(
        title="Hexa Saúde RPA — Orquestrador",
        version="1.0.0",
        description=DESCRICAO,
        lifespan=lifespan,
    )
    app.include_router(router)
    _registrar_tratadores_erro(app)
    return app


def _registrar_tratadores_erro(app: FastAPI) -> None:
    """Erros sempre no formato da plataforma: {"Mensagem": ...} (+ "Erros" no 422)."""

    @app.exception_handler(RequestValidationError)
    async def _validacao(_: Request, exc: RequestValidationError) -> JSONResponse:
        erros = [
            {
                "Campo": ".".join(str(p) for p in e.get("loc", ()) if p not in ("path", "query", "body")),
                "Mensagem": e.get("msg", ""),
            }
            for e in exc.errors()
        ]
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content={"Mensagem": "Parâmetro inválido", "Erros": erros},
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content={"Mensagem": str(exc.detail)})

    @app.exception_handler(Exception)
    async def _inesperado(_: Request, exc: Exception) -> JSONResponse:
        logger.exception("Erro não tratado na API")
        return JSONResponse(status_code=500, content={"Mensagem": "Erro interno do servidor"})
