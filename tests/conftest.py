"""Fixtures e dublês compartilhados.

``RoboFalso`` e ``ClienteFalso`` gravam numa mesma linha do tempo (``eventos``) o que aconteceu,
para os testes afirmarem ORDEM — ex.: ``remover:3`` só aparece depois de ``agendado:3``.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.db.session import Base, criar_engine, criar_fabrica_sessoes
from app.rpa.agendamento_bot import ResultadoAgendamento
from app.services.plataforma_client import Candidato, ItemFila, ListagemPacientes

PROTOCOLO_TESTE = "11111111-2222-3333-4444-555555555555"


def item(ordem: int, paciente: str | None = None) -> ItemFila:
    return ItemFila(
        Ordem=ordem,
        Paciente=paciente or f"Paciente {ordem}",
        Data=date(2027, 3, ordem),
        Hora="10:00",
        CrmMedico="123456-SP",
        Medico="Dra. Helena Martins",
        TipoConsulta="Retorno",
    )


class RoboFalso:
    """``roteiro[ordem]`` = lista de resultados por tentativa (exceção é lançada, resto é retorno)."""

    def __init__(self, eventos: list[str], roteiro: dict[int, list[object]] | None = None) -> None:
        self.eventos = eventos
        self.roteiro = roteiro or {}
        self.tentativas: dict[int, int] = {}
        self.reinicios = 0
        self.fechado = False

    def agendar(self, item: ItemFila) -> ResultadoAgendamento:
        n = self.tentativas.get(item.Ordem, 0)
        self.tentativas[item.Ordem] = n + 1
        passos = self.roteiro.get(item.Ordem, [])
        passo = passos[n] if n < len(passos) else None
        if isinstance(passo, BaseException):
            self.eventos.append(f"falha:{item.Ordem}")
            raise passo
        self.eventos.append(f"agendado:{item.Ordem}")
        return (
            passo
            if isinstance(passo, ResultadoAgendamento)
            else ResultadoAgendamento(False, str(100 + item.Ordem), "✓ ok")
        )

    def capturar_evidencia(self, caminho_png: Path) -> str | None:
        caminho_png.parent.mkdir(parents=True, exist_ok=True)
        caminho_png.write_bytes(b"png")
        self.eventos.append(f"evidencia:{caminho_png.name}")
        return str(caminho_png)

    def reiniciar(self) -> None:
        self.reinicios += 1

    def fechar(self) -> None:
        self.fechado = True


class ClienteFalso:
    def __init__(
        self,
        eventos: list[str],
        itens: list[ItemFila],
        erro_listar: Exception | None = None,
        erros_remover: dict[int, Exception] | None = None,
    ) -> None:
        self.eventos = eventos
        self.itens = itens
        self.erro_listar = erro_listar
        self.erros_remover = erros_remover or {}
        self.fechado = False

    def listar_pendentes(self) -> ListagemPacientes:
        if self.erro_listar:
            raise self.erro_listar
        pendentes = [i for i in self.itens if not i.Removido]
        return ListagemPacientes(
            Candidato=Candidato(Protocolo=PROTOCOLO_TESTE, Nome="Teste"),
            Total=len(self.itens),
            Pendentes=len(pendentes),
            Removidos=len(self.itens) - len(pendentes),
            Itens=pendentes,
        )

    def remover(self, ordem: int) -> ItemFila:
        self.eventos.append(f"remover:{ordem}")
        if ordem in self.erros_remover:
            raise self.erros_remover[ordem]
        alvo = next(i for i in self.itens if i.Ordem == ordem)
        alvo.Removido = True
        return alvo

    def fechar(self) -> None:
        self.fechado = True


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        HEXA_PROTOCOLO=PROTOCOLO_TESTE,
        HEXA_SITE_URL="http://site.teste",
        HEXA_API_URL="http://api.teste",
        DATABASE_URL=f"sqlite:///{(tmp_path / 'teste.db').as_posix()}",
        RPA_EVIDENCIAS_DIR=tmp_path / "evidencias",
        RPA_MAX_TENTATIVAS=3,
        SCHEDULER_HABILITADO=False,
        LOG_ARQUIVO=None,
        LOG_FORMATO="texto",
    )


@pytest.fixture
def engine(settings: Settings) -> Iterator[Engine]:
    eng = criar_engine(settings.DATABASE_URL)
    Base.metadata.create_all(eng)
    yield eng
    eng.dispose()


@pytest.fixture
def fabrica(engine: Engine) -> sessionmaker[Session]:
    return criar_fabrica_sessoes(engine)


@pytest.fixture
def eventos() -> list[str]:
    return []


@pytest.fixture
def parar() -> threading.Event:
    return threading.Event()
