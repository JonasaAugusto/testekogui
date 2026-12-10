"""Robô Selenium que agenda UM paciente da fila na plataforma Hexa Saúde.

Fluxo de ``RoboAgendamento.agendar`` (uma tentativa):

1. ``_acessar_agendamento``: landing → "Agendar Consulta" → Protocolo → ``/agendamento``.
2. ``_buscar_agendamento_existente``: se a lista "Consultas agendadas" já tem este paciente com
   os mesmos dados, NÃO agenda de novo (idempotência: cobre o caso de uma RUN anterior ter
   agendado mas não ter conseguido remover o item da fila).
3. ``_preencher_formulario``: Paciente, Data, Hora, Médico (filtro por CRM), Tipo (filtro por
   descrição) — cada campo é relido da tela depois de preenchido.
4. ``_abrir_popup_e_conferir_resumo``: "Agendar" → popup; o resumo do popup tem de bater com a fila.
5. ``_confirmar``: "Confirmar" → aguarda a página recarregar (POST do formulário).
6. ``_validar_sucesso``: toast "✓" E a linha correspondente na lista de consultas agendadas.

O robô NÃO fala com a API da fila: remover o item é responsabilidade do serviço, que só o faz
depois que ``agendar`` retorna (ou seja, depois da confirmação na tela).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from selenium.common.exceptions import WebDriverException
from selenium.webdriver.common.by import By
from selenium.webdriver.remote.webdriver import WebDriver
from selenium.webdriver.remote.webelement import WebElement
from selenium.webdriver.support import expected_conditions as EC

from app.core.config import Settings
from app.rpa import seletores as S
from app.rpa.driver import criar_driver
from app.rpa.exceptions import (
    ErroDadoInexistente,
    ErroDivergenciaTela,
    ErroProtocoloInvalido,
    ErroTelaTransitorio,
    ErroValidacaoTela,
)
from app.rpa.navegador import Condicao, Navegador, texto_de
from app.services.plataforma_client import ItemFila

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AgendamentoNaTela:
    Id: str
    Paciente: str
    TipoConsulta: str
    Quando: str
    Medico: str


@dataclass(frozen=True)
class ResultadoAgendamento:
    ja_existia: bool
    id_agendamento: str
    mensagem_tela: str


def quando_esperado(item: ItemFila) -> str:
    """Formato exibido na lista da tela: dd/mm/aaaa HH:MM."""
    return f"{item.Data:%d/%m/%Y} {item.Hora}"


def corresponde(agendamento: AgendamentoNaTela, item: ItemFila) -> bool:
    return (
        agendamento.Paciente == " ".join(item.Paciente.split())
        and agendamento.Quando == quando_esperado(item)
        and agendamento.Medico == item.Medico
        and agendamento.TipoConsulta == item.TipoConsulta
    )


class RoboAgendamento:
    def __init__(
        self, settings: Settings, fabrica_driver: Callable[[Settings], WebDriver] = criar_driver
    ) -> None:
        self._settings = settings
        self._fabrica_driver = fabrica_driver
        self._driver: WebDriver | None = None
        self._nav: Navegador | None = None

    # ---------------------------------------------------------------- ciclo de vida
    def _navegador(self) -> Navegador:
        if self._nav is None:
            logger.info("Iniciando navegador", extra={"Headless": self._settings.RPA_HEADLESS})
            self._driver = self._fabrica_driver(self._settings)
            self._nav = Navegador(self._driver, self._settings.RPA_TIMEOUT_SEGUNDOS)
        return self._nav

    def reiniciar(self) -> None:
        """Descarta o navegador (ex.: travou/caiu); o próximo ``agendar`` abre um novo."""
        self.fechar()

    def fechar(self) -> None:
        if self._driver is not None:
            try:
                self._driver.quit()
            except WebDriverException:
                logger.warning("Falha ao encerrar o navegador (já estava fechado?)", exc_info=True)
        self._driver = None
        self._nav = None

    def capturar_evidencia(self, caminho_png: Path) -> str | None:
        """Screenshot + HTML do momento da falha. Nunca lança: evidência é best-effort."""
        if self._nav is None:
            return None
        try:
            return str(self._nav.salvar_evidencia(caminho_png))
        except Exception:  # noqa: BLE001 — falhar ao tirar print não pode mascarar o erro original
            logger.warning(
                "Não foi possível salvar a evidência", extra={"Caminho": str(caminho_png)}, exc_info=True
            )
            return None

    # ---------------------------------------------------------------- fluxo principal
    def agendar(self, item: ItemFila) -> ResultadoAgendamento:
        nav = self._navegador()
        self._acessar_agendamento(nav)

        existente = self._buscar_agendamento_existente(nav, item)
        if existente is not None:
            logger.warning(
                "Agendamento já consta na lista da tela; não será duplicado",
                extra={"IDAgendamento": existente.Id},
            )
            return ResultadoAgendamento(True, existente.Id, "Agendamento já existente na lista da plataforma")

        self._preencher_formulario(nav, item)
        self._abrir_popup_e_conferir_resumo(nav, item)
        self._confirmar(nav)
        return self._validar_sucesso(nav, item)

    # ---------------------------------------------------------------- passo 1
    def _acessar_agendamento(self, nav: Navegador) -> None:
        nav.abrir(self._settings.site_url)
        nav.clicar(S.BOTAO_AGENDAR_CONSULTA)
        nav.digitar(S.INPUT_PROTOCOLO, self._settings.protocolo)
        nav.clicar(S.BOTAO_ACESSAR_AGENDAMENTO)

        def _resultado(driver: WebDriver) -> tuple[str, str] | bool:
            if urlparse(driver.current_url).path.rstrip("/").endswith("/agendamento") and nav.existe_visivel(
                S.FORMULARIO_AGENDAMENTO
            ):
                return ("ok", "")
            erro = nav.existe_visivel(S.ERRO_PROTOCOLO)
            if erro is not None and texto_de(erro):
                return ("erro", texto_de(erro))
            return False

        status, mensagem = nav.aguardar(_resultado, "tela de agendamento após informar o protocolo")  # type: ignore[misc]
        if status == "erro":
            raise ErroProtocoloInvalido(f"Plataforma recusou o protocolo: {mensagem}")
        logger.info("Tela de agendamento aberta")

    # ---------------------------------------------------------------- passo 2
    def _ler_agendamentos(self, nav: Navegador) -> list[AgendamentoNaTela]:
        agendamentos: list[AgendamentoNaTela] = []
        for linha in nav.driver.find_elements(By.CSS_SELECTOR, S.LINHAS_AGENDAMENTOS_CSS):
            celulas = linha.find_elements(By.TAG_NAME, "td")
            if len(celulas) < 3:
                continue
            paciente, tipo = _texto_e_detalhe(celulas[1])
            quando, medico = _texto_e_detalhe(celulas[2])
            agendamentos.append(
                AgendamentoNaTela(
                    Id=linha.get_attribute("data-id") or texto_de(celulas[0]),
                    Paciente=paciente,
                    TipoConsulta=tipo,
                    Quando=quando,
                    Medico=medico,
                )
            )
        return agendamentos

    def _buscar_agendamento_existente(self, nav: Navegador, item: ItemFila) -> AgendamentoNaTela | None:
        return next((a for a in self._ler_agendamentos(nav) if corresponde(a, item)), None)

    # ---------------------------------------------------------------- passo 3
    def _preencher_formulario(self, nav: Navegador, item: ItemFila) -> None:
        paciente = " ".join(item.Paciente.split())
        nav.digitar(S.INPUT_PACIENTE, paciente)
        _conferir("Paciente", nav.valor(S.INPUT_PACIENTE), paciente)

        nav.definir_valor_nativo(S.INPUT_DATA, item.Data.isoformat())
        _conferir("Data", nav.valor(S.INPUT_DATA), item.Data.isoformat())

        nav.definir_valor_nativo(S.INPUT_HORA, item.Hora)
        _conferir("Hora", nav.valor(S.INPUT_HORA), item.Hora)

        def _medico(opcoes: list[WebElement]) -> WebElement | None:
            return next((o for o in opcoes if o.get_attribute("data-valor") == item.CrmMedico), None)

        opcao_medico = self._selecionar_no_combo(
            nav,
            S.INPUT_MEDICO,
            S.LISTA_MEDICO_ID,
            S.HIDDEN_MEDICO_CRM,
            item.CrmMedico,
            _medico,
            f"médico CRM {item.CrmMedico}",
        )
        nome_na_tela = _titulo_opcao(opcao_medico)
        if nome_na_tela != item.Medico:
            raise ErroDadoInexistente(
                f"CRM {item.CrmMedico} na tela pertence a '{nome_na_tela}', mas a fila indica '{item.Medico}'"
            )

        def _tipo(opcoes: list[WebElement]) -> WebElement | None:
            return next((o for o in opcoes if _titulo_opcao(o) == item.TipoConsulta), None)

        self._selecionar_no_combo(
            nav,
            S.INPUT_TIPO_CONSULTA,
            S.LISTA_TIPO_CONSULTA_ID,
            S.HIDDEN_TIPO_CONSULTA_ID,
            item.TipoConsulta,
            _tipo,
            f"tipo de consulta '{item.TipoConsulta}'",
        )
        logger.info("Formulário preenchido")

    def _selecionar_no_combo(
        self,
        nav: Navegador,
        alvo_input: S.Alvo,
        id_lista: str,
        alvo_hidden: S.Alvo,
        termo: str,
        escolher: Callable[[list[WebElement]], WebElement | None],
        descricao: str,
    ) -> WebElement:
        """Digita o filtro, espera a lista filtrada e clica na opção exata.

        Valida pelo campo oculto que a página preenche ao selecionar — é ele que vai no POST.
        """
        nav.digitar(alvo_input, termo)

        def _opcoes(driver: WebDriver) -> tuple[str, list[WebElement]] | bool:
            lista = f"#{id_lista}"
            visiveis = [
                o
                for o in driver.find_elements(By.CSS_SELECTOR, f"{lista} li[data-valor]")
                if o.is_displayed()
            ]
            if visiveis:
                return ("opcoes", visiveis)
            if any(v.is_displayed() for v in driver.find_elements(By.CSS_SELECTOR, f"{lista} li.vazio")):
                return ("vazio", [])
            return False

        situacao, opcoes = nav.aguardar(_opcoes, f"lista filtrada para {descricao}")  # type: ignore[misc]
        escolhida = escolher(opcoes) if situacao == "opcoes" else None
        if escolhida is None:
            encontrados = [_titulo_opcao(o) for o in opcoes]
            raise ErroDadoInexistente(
                f"{descricao} não encontrado na lista da tela (opções: {encontrados or 'nenhuma'})"
            )

        valor_esperado = escolhida.get_attribute("data-valor") or ""
        nav.clicar_elemento(escolhida, descricao)
        nav.aguardar(
            lambda _d: nav.valor(alvo_hidden) == valor_esperado, f"seleção de {descricao} registrada"
        )
        return escolhida

    # ---------------------------------------------------------------- passo 4
    def _abrir_popup_e_conferir_resumo(self, nav: Navegador, item: ItemFila) -> None:
        nav.clicar(S.BOTAO_AGENDAR)

        def _popup_ou_validacao(driver: WebDriver) -> tuple[str, str] | bool:
            if nav.existe_visivel(S.BOTAO_CONFIRMAR):
                return ("popup", "")
            mensagens = [
                texto_de(m)
                for m in driver.find_elements(By.CSS_SELECTOR, S.MENSAGENS_ERRO_CAMPO_CSS)
                if texto_de(m)
            ]
            return ("validacao", "; ".join(mensagens)) if mensagens else False

        situacao, mensagem = nav.aguardar(_popup_ou_validacao, "popup de confirmação")  # type: ignore[misc]
        if situacao == "validacao":
            raise ErroValidacaoTela(f"Validação do formulário: {mensagem}")

        esperado = {
            "Paciente": (nav.texto(S.RESUMO_PACIENTE), " ".join(item.Paciente.split())),
            "Data": (nav.texto(S.RESUMO_DATA), f"{item.Data:%d/%m/%Y}"),
            "Hora": (nav.texto(S.RESUMO_HORA), item.Hora),
            "Tipo de consulta": (nav.texto(S.RESUMO_TIPO), item.TipoConsulta),
        }
        divergencias = [
            f"{campo}: tela='{tela}' fila='{fila}'"
            for campo, (tela, fila) in esperado.items()
            if tela != fila
        ]
        medico = nav.texto(S.RESUMO_MEDICO)
        if item.Medico not in medico or item.CrmMedico not in medico:
            divergencias.append(f"Médico: tela='{medico}' fila='{item.Medico} CRM {item.CrmMedico}'")
        if divergencias:
            nav.clicar(S.BOTAO_CANCELAR_POPUP)
            raise ErroDivergenciaTela("Resumo do popup diverge da fila — " + " | ".join(divergencias))
        logger.info("Resumo do popup conferido com a fila")

    # ---------------------------------------------------------------- passo 5
    def _confirmar(self, nav: Navegador) -> None:
        formulario = nav.localizar(S.FORMULARIO_AGENDAMENTO, Condicao.PRESENTE)
        nav.clicar(S.BOTAO_CONFIRMAR)
        # A confirmação faz POST do formulário e a página é recarregada: o form antigo fica "stale".
        nav.aguardar(
            EC.staleness_of(formulario),
            "recarregamento da página após confirmar",
            timeout=self._settings.RPA_TIMEOUT_CARREGAMENTO_SEGUNDOS,
        )

    # ---------------------------------------------------------------- passo 6
    def _validar_sucesso(self, nav: Navegador, item: ItemFila) -> ResultadoAgendamento:
        def _resultado(_driver: WebDriver) -> tuple[str, str] | bool:
            erro = nav.existe_visivel(S.ERRO_FORMULARIO)
            if erro is not None and texto_de(erro):
                return ("erro", texto_de(erro))
            toast = nav.primeiro_presente(S.TOAST)
            if toast is None:
                return False
            classes = (toast.get_attribute("class") or "").split()
            texto = texto_de(toast)
            if "mostrar" in classes and texto:
                return ("erro" if "erro" in classes else "ok", texto)
            return False

        situacao, mensagem = nav.aguardar(_resultado, "mensagem de resultado do agendamento")  # type: ignore[misc]
        if situacao == "erro":
            raise ErroValidacaoTela(f"Plataforma recusou o agendamento: {mensagem}")

        confirmado = self._buscar_agendamento_existente(nav, item)
        if confirmado is None:
            raise ErroTelaTransitorio(
                f"Mensagem de sucesso exibida ('{mensagem}'), mas o agendamento não aparece na lista da tela"
            )
        logger.info(
            "Agendamento confirmado na tela", extra={"IDAgendamento": confirmado.Id, "MensagemTela": mensagem}
        )
        return ResultadoAgendamento(False, confirmado.Id, mensagem)


def _conferir(campo: str, na_tela: str, esperado: str) -> None:
    if na_tela != esperado:
        raise ErroDivergenciaTela(f"Campo {campo} ficou '{na_tela}' após preencher; esperado '{esperado}'")


def _titulo_opcao(opcao: WebElement) -> str:
    """Opções do combo: <li><b>Título</b><small>detalhe</small></li>."""
    titulos = opcao.find_elements(By.TAG_NAME, "b")
    return texto_de(titulos[0]) if titulos else texto_de(opcao)


def _texto_e_detalhe(celula: WebElement) -> tuple[str, str]:
    """Células da lista: 'Texto principal<small>detalhe</small>'."""
    completo = celula.get_attribute("textContent") or ""
    smalls = celula.find_elements(By.TAG_NAME, "small")
    detalhe = (smalls[0].get_attribute("textContent") or "") if smalls else ""
    principal = (
        completo[: len(completo) - len(detalhe)] if detalhe and completo.endswith(detalhe) else completo
    )
    return " ".join(principal.split()), " ".join(detalhe.split())
