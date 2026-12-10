"""Logs estruturados com contexto de execução.

O contexto (IDExecucao, Origem, Ordem, Paciente) fica em ``contextvars`` e é injetado
automaticamente em todo registro de log emitido dentro de ``contexto_log(...)``. Assim cada
linha de log do robô é rastreável até a execução e o paciente, sem precisar repassar esses
campos manualmente para cada chamada de ``logger.info``.
"""

from __future__ import annotations

import json
import logging
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

CAMPOS_CONTEXTO = ("IDExecucao", "Origem", "Ordem", "Paciente")

_contexto: ContextVar[dict[str, Any]] = ContextVar("contexto_log", default={})  # noqa: B039

# Atributos padrão de LogRecord: tudo que não estiver aqui e vier em ``extra=`` vira campo do log.
_ATRIBUTOS_PADRAO = set(logging.LogRecord("", 0, "", 0, "", None, None).__dict__) | {"message", "asctime"}


@contextmanager
def contexto_log(**campos: Any) -> Iterator[None]:
    """Adiciona campos ao contexto de log enquanto o bloco estiver ativo (aninhável)."""
    token = _contexto.set({**_contexto.get(), **{k: v for k, v in campos.items() if v is not None}})
    try:
        yield
    finally:
        _contexto.reset(token)


class _FiltroContexto(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        for chave, valor in _contexto.get().items():
            if not hasattr(record, chave):
                setattr(record, chave, valor)
        return True


def _extras(record: logging.LogRecord) -> dict[str, Any]:
    return {k: v for k, v in record.__dict__.items() if k not in _ATRIBUTOS_PADRAO and not k.startswith("_")}


class FormatadorJson(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        dados: dict[str, Any] = {
            "Momento": datetime.fromtimestamp(record.created, tz=UTC).isoformat(timespec="milliseconds"),
            "Nivel": record.levelname,
            "Logger": record.name,
            "Mensagem": record.getMessage(),
        }
        dados.update(_extras(record))
        if record.exc_info:
            dados["Excecao"] = self.formatException(record.exc_info)
        return json.dumps(dados, ensure_ascii=False, default=str)


class FormatadorTexto(logging.Formatter):
    """Formato chave=valor, legível no terminal."""

    def format(self, record: logging.LogRecord) -> str:
        momento = datetime.fromtimestamp(record.created).strftime("%Y-%m-%d %H:%M:%S")
        extras = _extras(record)
        contexto = " ".join(f"{k}={extras.pop(k)}" for k in CAMPOS_CONTEXTO if k in extras)
        resto = " ".join(f"{k}={v!r}" for k, v in extras.items())
        linha = f"{momento} {record.levelname:<7} [{record.name}] {contexto} | {record.getMessage()}"
        if resto:
            linha += f" | {resto}"
        if record.exc_info:
            linha += "\n" + self.formatException(record.exc_info)
        return linha


def configurar_logging(nivel: str = "INFO", formato: str = "json", arquivo: Path | None = None) -> None:
    formatador: logging.Formatter = FormatadorJson() if formato == "json" else FormatadorTexto()
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stdout)]
    if arquivo is not None:
        arquivo.parent.mkdir(parents=True, exist_ok=True)
        # Arquivo sempre em JSON (uma linha por evento): fácil de filtrar por IDExecucao com jq/grep.
        handler_arquivo = RotatingFileHandler(arquivo, maxBytes=5_000_000, backupCount=5, encoding="utf-8")
        handler_arquivo.setFormatter(FormatadorJson())
        handlers.append(handler_arquivo)
    handlers[0].setFormatter(formatador)

    raiz = logging.getLogger()
    for h in list(raiz.handlers):
        raiz.removeHandler(h)
    filtro = _FiltroContexto()
    for h in handlers:
        h.addFilter(filtro)
        raiz.addHandler(h)
    raiz.setLevel(nivel)
    # Bibliotecas muito verbosas em DEBUG/INFO.
    for ruidoso in ("selenium", "urllib3", "httpx", "httpcore", "apscheduler.executors"):
        logging.getLogger(ruidoso).setLevel(logging.WARNING)
