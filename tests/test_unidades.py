"""Regras puras: consolidação de status, configuração, migration, logs e comparação com a tela."""

from __future__ import annotations

import json
import logging
from datetime import date

import pytest
from alembic import command
from alembic.config import Config
from pydantic import ValidationError
from sqlalchemy import create_engine, inspect

from app.core.config import Settings
from app.core.logging import FormatadorJson, configurar_logging, contexto_log
from app.models.execucao import StatusExecucao
from app.rpa.agendamento_bot import AgendamentoNaTela, corresponde, quando_esperado
from app.services.consolidacao import consolidar_status
from app.services.plataforma_client import ItemFila


@pytest.mark.parametrize(
    ("sucesso", "falha", "ignorado", "fatal", "esperado"),
    [
        (0, 0, 0, False, StatusExecucao.SUCESSO),  # fila vazia
        (3, 0, 0, False, StatusExecucao.SUCESSO),
        (2, 1, 0, False, StatusExecucao.SUCESSO_PARCIAL),
        (2, 0, 1, False, StatusExecucao.SUCESSO_PARCIAL),
        (0, 3, 0, False, StatusExecucao.FALHA),
        (0, 0, 2, False, StatusExecucao.FALHA),
        (0, 0, 0, True, StatusExecucao.FALHA),  # fila inacessível
    ],
)
def test_consolidar_status(sucesso, falha, ignorado, fatal, esperado):
    assert consolidar_status(sucesso, falha, ignorado, fatal) is esperado


def test_config_exige_protocolo_guid_valido():
    with pytest.raises(ValidationError, match="HEXA_PROTOCOLO"):
        Settings(
            _env_file=None,
            HEXA_PROTOCOLO="nao-e-guid",
            HEXA_SITE_URL="http://x",  # type: ignore[call-arg]
            HEXA_API_URL="http://x",
            DATABASE_URL="sqlite://",
        )


def test_config_falha_sem_variaveis_obrigatorias(monkeypatch):
    for var in ("HEXA_PROTOCOLO", "HEXA_SITE_URL", "HEXA_API_URL", "DATABASE_URL"):
        monkeypatch.delenv(var, raising=False)
    with pytest.raises(ValidationError) as info:
        Settings(_env_file=None)  # type: ignore[call-arg]
    faltando = {e["loc"][0] for e in info.value.errors()}
    assert {"HEXA_PROTOCOLO", "HEXA_SITE_URL", "HEXA_API_URL", "DATABASE_URL"} <= faltando


def test_migration_cria_tabelas_e_indice_de_lock(tmp_path, monkeypatch):
    url = f"sqlite:///{(tmp_path / 'mig.db').as_posix()}"
    monkeypatch.setenv("DATABASE_URL", url)
    cfg = Config("alembic.ini")
    command.upgrade(cfg, "head")

    inspetor = inspect(create_engine(url))
    assert {"Execucao", "ExecucaoItem", "ExecucaoRecusada"} <= set(inspetor.get_table_names())
    colunas = {c["name"] for c in inspetor.get_columns("ExecucaoItem")}
    assert colunas == {
        "IDExecucaoItem",
        "IDExecucao",
        "Ordem",
        "Paciente",
        "Status",
        "Tentativas",
        "MensagemErro",
        "EvidenciaCaminho",
        "ProcessadoEm",
    }
    indices = {i["name"]: i for i in inspetor.get_indexes("Execucao")}
    assert indices["UX_Execucao_EmAndamento"]["unique"]

    command.downgrade(cfg, "base")
    assert "Execucao" not in inspect(create_engine(url)).get_table_names()


def test_log_json_inclui_contexto_da_execucao_e_do_paciente(capsys):
    configurar_logging("INFO", "json", None)
    logger = logging.getLogger("teste")
    with contexto_log(IDExecucao=7, Origem="MANUAL"), contexto_log(Ordem=3, Paciente="Ana"):
        logger.info("Processando", extra={"Tentativa": 1})
    linha = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert linha["IDExecucao"] == 7 and linha["Ordem"] == 3 and linha["Paciente"] == "Ana"
    assert linha["Mensagem"] == "Processando" and linha["Tentativa"] == 1
    assert isinstance(FormatadorJson().format(logging.makeLogRecord({"msg": "x"})), str)


def _item() -> ItemFila:
    return ItemFila(
        Ordem=1,
        Paciente="Úrsula  Xavier Correia",
        Data=date(2027, 2, 22),
        Hora="09:30",
        CrmMedico="556677-RJ",
        Medico="Dr. Thiago Barreto",
        TipoConsulta="Revisão de Exames",
    )


def test_comparacao_com_lista_da_tela_exige_todos_os_campos():
    item = _item()
    na_tela = AgendamentoNaTela(
        "1", "Úrsula Xavier Correia", "Revisão de Exames", "22/02/2027 09:30", "Dr. Thiago Barreto"
    )
    assert quando_esperado(item) == "22/02/2027 09:30"
    assert corresponde(na_tela, item)
    assert not corresponde(AgendamentoNaTela(**{**na_tela.__dict__, "Quando": "22/02/2027 10:00"}), item)
    assert not corresponde(AgendamentoNaTela(**{**na_tela.__dict__, "TipoConsulta": "Retorno"}), item)
