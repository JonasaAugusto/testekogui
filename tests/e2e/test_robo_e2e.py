"""Robô Selenium com Chrome headless REAL contra a réplica local (tests/e2e/site_fake.py).

A réplica atrasa de propósito a abertura do modal, do popup e o envio do formulário: os testes
provam que as esperas explícitas sincronizam sem nenhum sleep no robô.
"""

from __future__ import annotations

import threading
from datetime import date
from pathlib import Path

import pytest

from app.core.config import Settings
from app.models.execucao import OrigemExecucao, StatusExecucao, StatusItem
from app.rpa.agendamento_bot import RoboAgendamento
from app.rpa.driver import criar_driver
from app.rpa.exceptions import ErroDadoInexistente, ErroProtocoloInvalido, ErroValidacaoTela
from app.services.plataforma_client import ItemFila
from tests.conftest import ClienteFalso
from tests.e2e.site_fake import PROTOCOLO_VALIDO, SiteFake

pytestmark = pytest.mark.e2e


def _item(
    ordem: int = 1,
    paciente: str = "Úrsula Xavier Correia",
    crm: str = "123456-SP",
    medico: str = "Dra. Helena Martins",
    tipo: str = "Retorno",
) -> ItemFila:
    return ItemFila(
        Ordem=ordem,
        Paciente=paciente,
        Data=date(2027, 2, 22),
        Hora="09:30",
        CrmMedico=crm,
        Medico=medico,
        TipoConsulta=tipo,
    )


@pytest.fixture(scope="module")
def chrome_disponivel() -> None:
    try:
        criar_driver(
            Settings(
                _env_file=None,
                HEXA_PROTOCOLO=PROTOCOLO_VALIDO,  # type: ignore[call-arg]
                HEXA_SITE_URL="http://x",
                HEXA_API_URL="http://x",
                DATABASE_URL="sqlite://",
            )
        ).quit()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Chrome/driver indisponível: {exc}")


@pytest.fixture
def site(chrome_disponivel):
    with SiteFake() as s:
        yield s


@pytest.fixture
def cfg_site(settings: Settings, site: SiteFake) -> Settings:
    return settings.model_copy(
        update={"HEXA_SITE_URL": site.url, "HEXA_PROTOCOLO": PROTOCOLO_VALIDO, "RPA_TIMEOUT_SEGUNDOS": 8.0}
    )


@pytest.fixture
def robo(cfg_site: Settings):
    r = RoboAgendamento(cfg_site)
    yield r
    r.fechar()


def test_agenda_confere_na_tela_e_nao_duplica_na_segunda_vez(robo, site):
    primeiro = robo.agendar(_item())
    assert primeiro.ja_existia is False and primeiro.mensagem_tela.startswith("✓")
    assert site.agendamentos == [
        {
            "Id": "1",
            "Paciente": "Úrsula Xavier Correia",
            "TipoConsulta": "Retorno",
            "Quando": "22/02/2027 09:30",
            "Medico": "Dra. Helena Martins",
        }
    ]

    segundo = robo.agendar(_item())
    assert segundo.ja_existia is True and segundo.id_agendamento == "1"
    assert site.posts_agendamento == 1  # não reenviou o formulário


def test_tipo_com_filtro_ambiguo_escolhe_a_descricao_exata(robo, site):
    # "Consulta" casa com "Primeira Consulta" e "Consulta de Urgência": precisa escolher a exata.
    robo.agendar(_item(tipo="Consulta de Urgência"))
    assert site.agendamentos[0]["TipoConsulta"] == "Consulta de Urgência"


def test_recusa_do_servidor_vira_erro_de_validacao_nao_retentavel(robo, site):
    with pytest.raises(ErroValidacaoTela, match="Horário indisponível") as info:
        robo.agendar(_item(paciente="Paciente RECUSAR"))
    assert info.value.retentavel is False
    assert site.agendamentos == []


def test_crm_inexistente_na_tela_falha_sem_enviar(robo, site):
    with pytest.raises(ErroDadoInexistente, match="999999-SP"):
        robo.agendar(_item(crm="999999-SP"))
    assert site.posts_agendamento == 0


def test_nome_do_medico_divergente_do_crm_falha_sem_enviar(robo, site):
    with pytest.raises(ErroDadoInexistente, match="pertence a"):
        robo.agendar(_item(crm="445566-RJ", medico="Dra. Helena Martins"))
    assert site.posts_agendamento == 0


def test_protocolo_recusado_pela_plataforma(cfg_site, site):
    robo = RoboAgendamento(
        cfg_site.model_copy(update={"HEXA_PROTOCOLO": "99999999-9999-9999-9999-999999999999"})
    )
    try:
        with pytest.raises(ErroProtocoloInvalido, match="Protocolo não encontrado"):
            robo.agendar(_item())
    finally:
        robo.fechar()


def test_execucao_completa_com_robo_real_falha_isolada_e_evidencia(cfg_site, site, fabrica, tmp_path):
    from app.core.tempo import agora_utc
    from app.db.session import sessao_transacional
    from app.repositories import execucao_repository as repo
    from app.services.processamento import ProcessadorExecucao

    eventos: list[str] = []
    cliente = ClienteFalso(eventos, [_item(1, "Ana Lima"), _item(2, "Bruno RECUSAR"), _item(3, "Carla Dias")])
    with sessao_transacional(fabrica) as s:
        id_exec = repo.inserir_execucao_em_andamento(s, OrigemExecucao.MANUAL, agora_utc()).IDExecucao

    ProcessadorExecucao(
        fabrica,
        lambda: RoboAgendamento(cfg_site),
        lambda: cliente,
        2,
        tmp_path / "evidencias",
        threading.Event(),
    ).executar(id_exec, OrigemExecucao.MANUAL)

    with sessao_transacional(fabrica) as s:
        execucao = repo.obter_execucao_com_itens(s, id_exec)
        itens = {i.Ordem: i for i in execucao.Itens}
    assert execucao.Status is StatusExecucao.SUCESSO_PARCIAL
    assert itens[1].Status is StatusItem.SUCESSO and itens[3].Status is StatusItem.SUCESSO
    assert itens[2].Status is StatusItem.FALHA and itens[2].Tentativas == 1
    assert Path(itens[2].EvidenciaCaminho).stat().st_size > 0
    assert Path(itens[2].EvidenciaCaminho).with_suffix(".html").exists()
    assert eventos == ["remover:1", "remover:3"]
    assert [a["Paciente"] for a in site.agendamentos] == ["Ana Lima", "Carla Dias"]
