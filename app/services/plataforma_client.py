"""Cliente HTTP da API da plataforma Hexa Saúde (fila de pacientes do candidato).

Cada código de erro documentado vira uma exceção explícita, para que quem chama trate o caso
de negócio (ex.: 409 "já removido") em vez de inspecionar status HTTP:

- 404 → ``RecursoNaoEncontrado`` (protocolo ou item inexistente)
- 409 → ``ItemJaRemovido``
- 422 → ``ParametroInvalido`` (com a lista ``Erros`` devolvida pela API)
- falha de rede / 5xx → retentado com backoff exponencial; esgotado → ``PlataformaIndisponivel``
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from datetime import date
from typing import Any

import httpx
from pydantic import BaseModel, Field, ValidationError

logger = logging.getLogger(__name__)


class ItemFila(BaseModel):
    Ordem: int = Field(ge=1)
    Paciente: str = Field(min_length=1)
    Data: date
    Hora: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    CrmMedico: str = Field(min_length=1)
    Medico: str = Field(min_length=1)
    TipoConsulta: str = Field(min_length=1)
    Removido: bool = False
    RemovidoEm: str | None = None


class Candidato(BaseModel):
    Protocolo: str
    Nome: str


class ListagemPacientes(BaseModel):
    Candidato: Candidato
    Total: int
    Pendentes: int
    Removidos: int
    Itens: list[ItemFila]


class ErroPlataforma(Exception):
    def __init__(self, mensagem: str, status_http: int | None = None) -> None:
        super().__init__(mensagem)
        self.mensagem = mensagem
        self.status_http = status_http


class RecursoNaoEncontrado(ErroPlataforma):
    """404: protocolo ou item não encontrado."""


class ItemJaRemovido(ErroPlataforma):
    """409: o item já tinha sido removido da fila."""


class ParametroInvalido(ErroPlataforma):
    """422: parâmetro inválido."""

    def __init__(self, mensagem: str, erros: list[dict[str, Any]] | None = None) -> None:
        super().__init__(mensagem, 422)
        self.erros = erros or []


class PlataformaIndisponivel(ErroPlataforma):
    """Rede/timeout/5xx persistentes após as retentativas."""


class RespostaInesperada(ErroPlataforma):
    """Status não previsto ou corpo fora do contrato."""


class PlataformaClient:
    def __init__(
        self,
        base_url: str,
        protocolo: str,
        timeout_segundos: float,
        max_tentativas: int = 3,
        backoff_segundos: float = 1.0,
        esperar: Callable[[float], object] = time.sleep,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        """``esperar`` é o backoff entre retentativas HTTP (não é sincronização de UI). O serviço
        injeta ``threading.Event.wait`` para que o desligamento da API interrompa o backoff."""
        self._protocolo = protocolo
        self._max_tentativas = max_tentativas
        self._backoff = backoff_segundos
        self._esperar = esperar
        self._http = httpx.Client(
            base_url=base_url,
            timeout=timeout_segundos,
            headers={"Accept": "application/json", "User-Agent": "hexa-saude-rpa/1.0"},
            transport=transport,
        )

    def __enter__(self) -> PlataformaClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.fechar()

    def fechar(self) -> None:
        self._http.close()

    # ---------------------------------------------------------------- operações de negócio
    def listar_pendentes(self) -> ListagemPacientes:
        resposta = self._requisitar("GET", f"/api/listagem-paciente-candidato/{self._protocolo}")
        try:
            return ListagemPacientes.model_validate(resposta.json())
        except (ValidationError, ValueError) as exc:
            raise RespostaInesperada(
                f"Resposta da fila fora do contrato: {exc}", resposta.status_code
            ) from exc

    def remover(self, ordem: int) -> ItemFila:
        resposta = self._requisitar(
            "PUT", f"/api/listagem-paciente-candidato/{self._protocolo}/remover/{ordem}"
        )
        try:
            return ItemFila.model_validate(resposta.json())
        except (ValidationError, ValueError) as exc:
            raise RespostaInesperada(
                f"Resposta de remoção fora do contrato: {exc}", resposta.status_code
            ) from exc

    def resetar(self, manter_agendamentos: bool = False) -> dict[str, Any]:
        resposta = self._requisitar(
            "PUT",
            f"/api/listagem-paciente-candidato/{self._protocolo}/resetar",
            params={"manter_agendamentos": str(manter_agendamentos).lower()},
        )
        return resposta.json() if resposta.content else {}

    # ---------------------------------------------------------------- infraestrutura HTTP
    def _requisitar(self, metodo: str, caminho: str, **kwargs: Any) -> httpx.Response:
        ultimo_erro = ""
        for tentativa in range(1, self._max_tentativas + 1):
            try:
                resposta = self._http.request(metodo, caminho, **kwargs)
            except httpx.TransportError as exc:  # rede, DNS, timeout de conexão/leitura
                ultimo_erro = f"{type(exc).__name__}: {exc}"
            else:
                if resposta.status_code < 500:
                    return self._validar_status(resposta)
                ultimo_erro = f"HTTP {resposta.status_code}: {_mensagem(resposta)}"

            logger.warning(
                "Falha transitória na API da plataforma",
                extra={"Metodo": metodo, "Rota": caminho, "Tentativa": tentativa, "Erro": ultimo_erro},
            )
            if tentativa < self._max_tentativas:
                self._esperar(self._backoff * 2 ** (tentativa - 1))
        raise PlataformaIndisponivel(
            f"API da plataforma indisponível após {self._max_tentativas} tentativa(s): {ultimo_erro}"
        )

    @staticmethod
    def _validar_status(resposta: httpx.Response) -> httpx.Response:
        status = resposta.status_code
        if 200 <= status < 300:
            return resposta
        mensagem = _mensagem(resposta)
        if status == 404:
            raise RecursoNaoEncontrado(mensagem, 404)
        if status == 409:
            raise ItemJaRemovido(mensagem, 409)
        if status == 422:
            erros = _json_ou_vazio(resposta).get("Erros")
            raise ParametroInvalido(mensagem, erros if isinstance(erros, list) else None)
        raise RespostaInesperada(f"HTTP {status} inesperado: {mensagem}", status)


def _json_ou_vazio(resposta: httpx.Response) -> dict[str, Any]:
    try:
        corpo = resposta.json()
    except ValueError:
        return {}
    return corpo if isinstance(corpo, dict) else {}


def _mensagem(resposta: httpx.Response) -> str:
    mensagem = _json_ou_vazio(resposta).get("Mensagem")
    return str(mensagem) if mensagem else (resposta.text[:300] or f"HTTP {resposta.status_code}")
