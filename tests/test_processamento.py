"""Regras de negócio da RUN: remoção só após confirmação, isolamento de falhas, retentativa."""

from __future__ import annotations

import threading
from pathlib import Path

from selenium.common.exceptions import WebDriverException
from sqlalchemy.orm import Session, sessionmaker

from app.core.tempo import agora_utc
from app.db.session import sessao_transacional
from app.models.execucao import Execucao, OrigemExecucao, StatusExecucao, StatusItem
from app.repositories import execucao_repository as repo
from app.rpa.agendamento_bot import ResultadoAgendamento
from app.rpa.exceptions import ErroTelaTransitorio, ErroValidacaoTela
from app.services.plataforma_client import (
    ItemJaRemovido,
    PlataformaIndisponivel,
    RecursoNaoEncontrado,
)
from app.services.processamento import ProcessadorExecucao
from tests.conftest import ClienteFalso, RoboFalso, item


def _rodar(
    fabrica: sessionmaker[Session],
    robo: RoboFalso,
    cliente: ClienteFalso,
    tmp_path: Path,
    parar: threading.Event | None = None,
) -> Execucao:
    with sessao_transacional(fabrica) as s:
        id_execucao = repo.inserir_execucao_em_andamento(s, OrigemExecucao.MANUAL, agora_utc()).IDExecucao
    ProcessadorExecucao(
        fabrica_sessoes=fabrica,
        fabrica_robo=lambda: robo,
        fabrica_cliente=lambda: cliente,
        max_tentativas=3,
        evidencias_dir=tmp_path / "evidencias",
        parar=parar or threading.Event(),
    ).executar(id_execucao, OrigemExecucao.MANUAL)
    with sessao_transacional(fabrica) as s:
        execucao = repo.obter_execucao_com_itens(s, id_execucao)
        assert execucao is not None
        return execucao


def _itens_por_ordem(execucao: Execucao) -> dict[int, object]:
    return {i.Ordem: i for i in execucao.Itens}


def test_todos_com_sucesso_remove_cada_item_somente_apos_agendar(fabrica, eventos, tmp_path):
    robo = RoboFalso(eventos)
    cliente = ClienteFalso(eventos, [item(1), item(2), item(3)])

    execucao = _rodar(fabrica, robo, cliente, tmp_path)

    assert execucao.Status is StatusExecucao.SUCESSO
    assert (execucao.TotalItens, execucao.TotalSucesso, execucao.TotalFalha) == (3, 3, 0)
    assert execucao.FinalizadoEm is not None and execucao.DuracaoSegundos is not None
    assert eventos == ["agendado:1", "remover:1", "agendado:2", "remover:2", "agendado:3", "remover:3"]
    assert robo.fechado and cliente.fechado


def test_falha_de_negocio_nao_remove_nao_retenta_e_nao_interrompe_os_demais(fabrica, eventos, tmp_path):
    robo = RoboFalso(eventos, {2: [ErroValidacaoTela("Horário indisponível")]})
    cliente = ClienteFalso(eventos, [item(1), item(2), item(3)])

    execucao = _rodar(fabrica, robo, cliente, tmp_path)

    assert execucao.Status is StatusExecucao.SUCESSO_PARCIAL
    assert (execucao.TotalSucesso, execucao.TotalFalha) == (2, 1)
    assert "remover:2" not in eventos  # nunca remove sem confirmação
    assert eventos.index("agendado:3") > eventos.index("falha:2")  # seguiu para o próximo
    falho = _itens_por_ordem(execucao)[2]
    assert falho.Status is StatusItem.FALHA
    assert falho.Tentativas == 1  # erro não retentável
    assert "Horário indisponível" in falho.MensagemErro
    assert falho.EvidenciaCaminho and Path(falho.EvidenciaCaminho).exists()
    assert "execucao_" in falho.EvidenciaCaminho and "ordem_02_tentativa_1" in falho.EvidenciaCaminho


def test_erro_transitorio_retenta_e_conta_tentativas(fabrica, eventos, tmp_path):
    robo = RoboFalso(eventos, {1: [ErroTelaTransitorio("timeout"), ErroTelaTransitorio("timeout")]})
    cliente = ClienteFalso(eventos, [item(1)])

    execucao = _rodar(fabrica, robo, cliente, tmp_path)

    unico = execucao.Itens[0]
    assert unico.Status is StatusItem.SUCESSO and unico.Tentativas == 3
    assert eventos[-2:] == ["agendado:1", "remover:1"]


def test_retentativas_esgotadas_falha_com_evidencia_e_mantem_na_fila(fabrica, eventos, tmp_path):
    robo = RoboFalso(eventos, {1: [ErroTelaTransitorio("timeout")] * 3})
    cliente = ClienteFalso(eventos, [item(1)])

    execucao = _rodar(fabrica, robo, cliente, tmp_path)

    assert execucao.Status is StatusExecucao.FALHA
    unico = execucao.Itens[0]
    assert unico.Status is StatusItem.FALHA and unico.Tentativas == 3
    assert unico.EvidenciaCaminho.endswith(".png") and "tentativa_3" in unico.EvidenciaCaminho
    assert not any(e.startswith("remover") for e in eventos)
    assert cliente.itens[0].Removido is False


def test_navegador_travado_reinicia_driver_e_retenta(fabrica, eventos, tmp_path):
    robo = RoboFalso(eventos, {1: [WebDriverException("chrome not reachable")]})
    cliente = ClienteFalso(eventos, [item(1)])

    execucao = _rodar(fabrica, robo, cliente, tmp_path)

    assert robo.reinicios == 1
    assert execucao.Itens[0].Status is StatusItem.SUCESSO and execucao.Itens[0].Tentativas == 2


def test_erro_inesperado_num_item_nao_derruba_a_execucao(fabrica, eventos, tmp_path):
    robo = RoboFalso(eventos, {1: [ZeroDivisionError("bug")]})
    cliente = ClienteFalso(eventos, [item(1), item(2)])

    execucao = _rodar(fabrica, robo, cliente, tmp_path)

    itens = _itens_por_ordem(execucao)
    assert itens[1].Status is StatusItem.FALHA and "ZeroDivisionError" in itens[1].MensagemErro
    assert itens[2].Status is StatusItem.SUCESSO
    assert execucao.Status is StatusExecucao.SUCESSO_PARCIAL


def test_remocao_409_e_tratada_como_estado_final_atingido(fabrica, eventos, tmp_path):
    cliente = ClienteFalso(eventos, [item(1)], erros_remover={1: ItemJaRemovido("Item já removido", 409)})

    execucao = _rodar(fabrica, RoboFalso(eventos), cliente, tmp_path)

    assert execucao.Itens[0].Status is StatusItem.SUCESSO


def test_falha_ao_remover_vira_falha_explicando_que_o_agendamento_existe(fabrica, eventos, tmp_path):
    erro = PlataformaIndisponivel("API da plataforma indisponível após 3 tentativa(s)", 503)
    cliente = ClienteFalso(eventos, [item(1)], erros_remover={1: erro})

    execucao = _rodar(fabrica, RoboFalso(eventos), cliente, tmp_path)

    unico = execucao.Itens[0]
    assert unico.Status is StatusItem.FALHA
    assert "Agendamento confirmado na tela" in unico.MensagemErro
    assert "não duplicar" in unico.MensagemErro or "sem duplicar" in unico.MensagemErro


def test_agendamento_ja_existente_na_tela_so_remove_da_fila(fabrica, eventos, tmp_path):
    ja_existia = ResultadoAgendamento(True, "7", "Agendamento já existente na lista da plataforma")
    robo = RoboFalso(eventos, {1: [ja_existia]})
    cliente = ClienteFalso(eventos, [item(1)])

    execucao = _rodar(fabrica, robo, cliente, tmp_path)

    assert execucao.Itens[0].Status is StatusItem.SUCESSO
    assert eventos == ["agendado:1", "remover:1"]


def test_fila_vazia_finaliza_com_sucesso_sem_abrir_navegador(fabrica, eventos, tmp_path):
    robo = RoboFalso(eventos)
    cliente = ClienteFalso(eventos, [])

    execucao = _rodar(fabrica, robo, cliente, tmp_path)

    assert execucao.Status is StatusExecucao.SUCESSO and execucao.TotalItens == 0
    assert eventos == []


def test_fila_inacessivel_404_finaliza_execucao_como_falha(fabrica, eventos, tmp_path):
    cliente = ClienteFalso(eventos, [], erro_listar=RecursoNaoEncontrado("Protocolo não encontrado", 404))

    execucao = _rodar(fabrica, RoboFalso(eventos), cliente, tmp_path)

    assert execucao.Status is StatusExecucao.FALHA
    assert "Protocolo não encontrado" in execucao.MensagemErro
    assert execucao.FinalizadoEm is not None  # lock liberado


def test_interrupcao_marca_itens_restantes_como_ignorados(fabrica, eventos, tmp_path):
    parar = threading.Event()
    parar.set()
    cliente = ClienteFalso(eventos, [item(1), item(2)])

    execucao = _rodar(fabrica, RoboFalso(eventos), cliente, tmp_path, parar)

    assert {i.Status for i in execucao.Itens} == {StatusItem.IGNORADO}
    assert execucao.Status is StatusExecucao.FALHA
    assert not any(e.startswith("remover") for e in eventos)
