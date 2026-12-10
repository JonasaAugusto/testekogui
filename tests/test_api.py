"""API FastAPI ponta a ponta (com robô/cliente falsos e SQLite)."""

from __future__ import annotations

import threading
import time

import pytest
from fastapi.testclient import TestClient

from app.core.tempo import agora_utc
from app.db.session import Base, criar_engine, criar_fabrica_sessoes, sessao_transacional
from app.main import create_app
from app.models.execucao import OrigemExecucao
from app.repositories import execucao_repository as repo
from app.rpa.exceptions import ErroValidacaoTela
from tests.conftest import ClienteFalso, RoboFalso, item


@pytest.fixture
def cenario(settings):
    Base.metadata.create_all(criar_engine(settings.DATABASE_URL))
    eventos: list[str] = []
    cliente = ClienteFalso(eventos, [item(1), item(2), item(3)])
    robo = RoboFalso(eventos, {2: [ErroValidacaoTela("Horário indisponível")]})
    app = create_app(settings, fabrica_robo=lambda: robo, fabrica_cliente=lambda _parar: cliente)
    with TestClient(app) as http:
        yield http, eventos, settings


def _aguardar_fim(http: TestClient, id_execucao: int, limite: float = 10) -> dict:
    fim = time.monotonic() + limite
    while time.monotonic() < fim:
        corpo = http.get(f"/execucoes/{id_execucao}").json()
        if corpo["Status"] != "EM_ANDAMENTO":
            return corpo
        time.sleep(0.05)  # polling do teste, não sincronização do robô
    raise AssertionError("execução não terminou")


def test_post_execucoes_dispara_em_background_e_retorna_202(cenario):
    http, eventos, _ = cenario
    resposta = http.post("/execucoes")

    assert resposta.status_code == 202
    corpo = resposta.json()
    assert set(corpo) >= {"IDExecucao", "Origem", "Status", "IniciadoEm"}
    assert corpo["Origem"] == "MANUAL" and corpo["Status"] == "EM_ANDAMENTO"

    detalhe = _aguardar_fim(http, corpo["IDExecucao"])
    assert detalhe["Status"] == "SUCESSO_PARCIAL"
    assert (detalhe["TotalItens"], detalhe["TotalSucesso"], detalhe["TotalFalha"]) == (3, 2, 1)
    falho = next(i for i in detalhe["Itens"] if i["Ordem"] == 2)
    assert falho["Status"] == "FALHA" and "Horário indisponível" in falho["MensagemErro"]
    assert falho["EvidenciaCaminho"]
    assert "remover:2" not in eventos


def test_post_execucoes_retorna_409_se_ja_houver_execucao_em_andamento(cenario):
    http, _, settings = cenario
    fabrica = criar_fabrica_sessoes(criar_engine(settings.DATABASE_URL))
    with sessao_transacional(fabrica) as s:
        em_andamento = repo.inserir_execucao_em_andamento(s, OrigemExecucao.AGENDADA, agora_utc())

    resposta = http.post("/execucoes")

    assert resposta.status_code == 409
    assert resposta.json() == {
        "Mensagem": f"Já existe uma execução em andamento (IDExecucao={em_andamento.IDExecucao})",
        "IDExecucaoEmAndamento": em_andamento.IDExecucao,
    }
    assert http.get("/metricas").json()["TotalExecucoesRecusadas"] == 1


def test_listagem_e_detalhe(cenario):
    http, _, _ = cenario
    id1 = http.post("/execucoes").json()["IDExecucao"]
    _aguardar_fim(http, id1)
    id2 = http.post("/execucoes").json()["IDExecucao"]
    _aguardar_fim(http, id2)

    lista = http.get("/execucoes", params={"Limite": 1}).json()
    assert lista["Total"] == 2 and lista["Limite"] == 1
    assert [e["IDExecucao"] for e in lista["Execucoes"]] == [id2]  # mais recente primeiro
    assert "Itens" not in lista["Execucoes"][0]

    detalhe = http.get(f"/execucoes/{id1}").json()
    assert [i["Ordem"] for i in detalhe["Itens"]] == [1, 2, 3]


def test_detalhe_inexistente_retorna_404_no_formato_mensagem(cenario):
    http, _, _ = cenario
    resposta = http.get("/execucoes/999")
    assert resposta.status_code == 404
    assert resposta.json() == {"Mensagem": "Execução 999 não encontrada"}


def test_parametro_invalido_retorna_422_em_pascalcase(cenario):
    http, _, _ = cenario
    resposta = http.get("/execucoes", params={"Limite": 0})
    assert resposta.status_code == 422
    corpo = resposta.json()
    assert corpo["Mensagem"] == "Parâmetro inválido" and corpo["Erros"][0]["Campo"] == "Limite"


def test_metricas_consolidam_execucoes_e_itens(cenario):
    http, _, _ = cenario
    _aguardar_fim(http, http.post("/execucoes").json()["IDExecucao"])

    m = http.get("/metricas").json()
    assert m["TotalExecucoes"] == 1
    assert m["ExecucoesPorStatus"]["SUCESSO_PARCIAL"] == 1
    assert m["ExecucoesPorOrigem"] == {"MANUAL": 1, "AGENDADA": 0}
    assert (m["TotalItensSucesso"], m["TotalItensFalha"]) == (2, 1)
    assert m["TaxaSucessoPercentual"] == pytest.approx(66.67)
    assert m["DuracaoMediaSegundos"] is not None
    assert m["UltimaExecucao"]["Status"] == "SUCESSO_PARCIAL"
    assert m["ProximaExecucaoAgendada"] is None  # scheduler desabilitado nesta fixture
    assert m["IDExecucaoEmAndamento"] is None


def test_metricas_expoem_proxima_execucao_quando_scheduler_ativo(settings):
    cfg = settings.model_copy(update={"SCHEDULER_HABILITADO": True})
    Base.metadata.create_all(criar_engine(cfg.DATABASE_URL))
    eventos: list[str] = []
    app = create_app(
        cfg, fabrica_robo=lambda: RoboFalso(eventos), fabrica_cliente=lambda _p: ClienteFalso(eventos, [])
    )
    with TestClient(app) as http:
        assert http.get("/metricas").json()["ProximaExecucaoAgendada"] is not None


def test_swagger_exposto(cenario):
    http, _, _ = cenario
    assert http.get("/docs").status_code == 200
    rotas = http.get("/openapi.json").json()["paths"]
    assert {"/execucoes", "/execucoes/{IDExecucao}", "/metricas"} <= set(rotas)


def test_desligamento_da_api_e_gracioso(settings):
    Base.metadata.create_all(criar_engine(settings.DATABASE_URL))
    eventos: list[str] = []
    liberar = threading.Event()

    class RoboLento(RoboFalso):
        def agendar(self, i):
            liberar.wait(5)
            return super().agendar(i)

    app = create_app(
        settings,
        fabrica_robo=lambda: RoboLento(eventos),
        fabrica_cliente=lambda _p: ClienteFalso(eventos, [item(1), item(2)]),
    )
    with TestClient(app) as http:
        id_exec = http.post("/execucoes").json()["IDExecucao"]
        liberar.set()
    # saiu do "with": lifespan encerrou e esperou a thread do robô terminar a RUN
    fabrica = criar_fabrica_sessoes(criar_engine(settings.DATABASE_URL))
    with sessao_transacional(fabrica) as s:
        execucao = repo.obter_execucao_com_itens(s, id_exec)
        assert execucao.FinalizadoEm is not None
