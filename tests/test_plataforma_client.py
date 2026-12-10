"""Cliente da API da plataforma: contratos PascalCase e tratamento explícito de 404/409/422/5xx."""

from __future__ import annotations

import httpx
import pytest

from app.services.plataforma_client import (
    ItemJaRemovido,
    ParametroInvalido,
    PlataformaClient,
    PlataformaIndisponivel,
    RecursoNaoEncontrado,
    RespostaInesperada,
)

PROTOCOLO = "11111111-2222-3333-4444-555555555555"
ITEM = {
    "Ordem": 1,
    "Paciente": "Ana",
    "Data": "2027-03-17",
    "Hora": "17:00",
    "CrmMedico": "445566-RJ",
    "Medico": "Dra. Vanessa Rocha",
    "TipoConsulta": "Retorno",
    "Removido": False,
    "RemovidoEm": None,
}


def _cliente(handler, esperas: list[float] | None = None) -> PlataformaClient:
    return PlataformaClient(
        "http://api.teste",
        PROTOCOLO,
        5,
        max_tentativas=3,
        backoff_segundos=0.5,
        esperar=(esperas.append if esperas is not None else (lambda _s: None)),
        transport=httpx.MockTransport(handler),
    )


def test_listar_pendentes_le_contrato_pascalcase():
    def handler(req: httpx.Request) -> httpx.Response:
        assert req.url.path == f"/api/listagem-paciente-candidato/{PROTOCOLO}"
        return httpx.Response(
            200,
            json={
                "Candidato": {"Protocolo": PROTOCOLO, "Nome": "X"},
                "Total": 1,
                "Pendentes": 1,
                "Removidos": 0,
                "Itens": [ITEM],
            },
        )

    listagem = _cliente(handler).listar_pendentes()
    assert listagem.Itens[0].CrmMedico == "445566-RJ" and str(listagem.Itens[0].Data) == "2027-03-17"


@pytest.mark.parametrize(
    ("status", "corpo", "excecao"),
    [
        (404, {"Mensagem": "Protocolo não encontrado"}, RecursoNaoEncontrado),
        (409, {"Mensagem": "Item já removido"}, ItemJaRemovido),
        (
            422,
            {"Mensagem": "Parâmetro inválido", "Erros": [{"Campo": "ordem", "Mensagem": "≥ 1"}]},
            ParametroInvalido,
        ),
        (418, {"Mensagem": "?"}, RespostaInesperada),
    ],
)
def test_remover_mapeia_codigos_de_erro_para_excecoes_explicitas(status, corpo, excecao):
    cliente = _cliente(lambda _r: httpx.Response(status, json=corpo))
    with pytest.raises(excecao) as info:
        cliente.remover(1)
    assert info.value.mensagem == corpo["Mensagem"] or status == 418
    if status == 422:
        assert info.value.erros == corpo["Erros"]


def test_erros_4xx_nao_sao_retentados():
    chamadas = []

    def handler(req):
        chamadas.append(req)
        return httpx.Response(409, json={"Mensagem": "Item já removido"})

    with pytest.raises(ItemJaRemovido):
        _cliente(handler).remover(1)
    assert len(chamadas) == 1


def test_5xx_e_rede_sao_retentados_com_backoff_exponencial():
    respostas = iter([httpx.ConnectError("caiu"), httpx.Response(503), httpx.Response(200, json=ITEM)])
    esperas: list[float] = []

    def handler(_req):
        r = next(respostas)
        if isinstance(r, Exception):
            raise r
        return r

    removido = _cliente(handler, esperas).remover(1)
    assert removido.Ordem == 1
    assert esperas == [0.5, 1.0]


def test_falha_persistente_vira_plataforma_indisponivel():
    def handler(_req):
        raise httpx.ReadTimeout("lento")

    with pytest.raises(PlataformaIndisponivel, match="3 tentativa"):
        _cliente(handler).listar_pendentes()


def test_corpo_fora_do_contrato_e_detectado():
    cliente = _cliente(lambda _r: httpx.Response(200, json={"Itens": "x"}))
    with pytest.raises(RespostaInesperada):
        cliente.listar_pendentes()


def test_resetar_envia_flag_manter_agendamentos():
    def handler(req: httpx.Request):
        assert req.method == "PUT" and req.url.path.endswith("/resetar")
        assert req.url.params["manter_agendamentos"] == "false"
        return httpx.Response(200, json={"Total": 10, "Pendentes": 10})

    assert _cliente(handler).resetar()["Pendentes"] == 10
