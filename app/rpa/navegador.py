"""Camada fina sobre o WebDriver: esperas explícitas, fallback de seletores e ações seguras.

Toda sincronização com a página passa por ``WebDriverWait`` com uma condição concreta
(elemento visível/clicável, URL, texto, staleness). Não há ``time.sleep``: a espera termina
assim que a condição é satisfeita, ou estoura ``RPA_TIMEOUT_SEGUNDOS`` com uma mensagem que
diz exatamente o que não apareceu.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from enum import Enum
from pathlib import Path
from typing import TypeVar

from selenium.common.exceptions import (
    ElementClickInterceptedException,
    ElementNotInteractableException,
    StaleElementReferenceException,
    TimeoutException,
)
from selenium.webdriver.remote.webdriver import WebDriver
from selenium.webdriver.remote.webelement import WebElement
from selenium.webdriver.support.ui import WebDriverWait

from app.rpa.exceptions import ErroTelaTransitorio
from app.rpa.seletores import Alvo

logger = logging.getLogger(__name__)

T = TypeVar("T")

_EXCECOES_IGNORADAS = (StaleElementReferenceException,)

# Setter nativo de "value" + eventos input/change: é como o navegador registra digitação.
# Usado em <input type=date|time>, cujo send_keys depende do locale/SO do Chrome
# (dd/mm/aaaa vs mm/dd/aaaa) — causa raiz de erros intermitentes em datas.
_JS_DEFINIR_VALOR = """
const [el, valor] = arguments;
const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
setter.call(el, valor);
el.dispatchEvent(new Event('input', { bubbles: true }));
el.dispatchEvent(new Event('change', { bubbles: true }));
"""


class Condicao(Enum):
    PRESENTE = "presente"
    VISIVEL = "visível"
    CLICAVEL = "clicável"


def _satisfaz(elemento: WebElement, condicao: Condicao) -> bool:
    if condicao is Condicao.PRESENTE:
        return True
    if condicao is Condicao.VISIVEL:
        return elemento.is_displayed()
    return elemento.is_displayed() and elemento.is_enabled()


class Navegador:
    def __init__(self, driver: WebDriver, timeout_segundos: float) -> None:
        self.driver = driver
        self.timeout = timeout_segundos

    # ---------------------------------------------------------------- esperas
    def aguardar(self, condicao: Callable[[WebDriver], T], descricao: str, timeout: float | None = None) -> T:
        """Espera explícita genérica; ``condicao`` retorna valor truthy quando satisfeita."""
        try:
            return WebDriverWait(
                self.driver, timeout or self.timeout, ignored_exceptions=_EXCECOES_IGNORADAS
            ).until(condicao)
        except TimeoutException as exc:
            raise ErroTelaTransitorio(
                f"Timeout de {timeout or self.timeout:.0f}s aguardando: {descricao}"
            ) from exc

    def localizar(
        self, alvo: Alvo, condicao: Condicao = Condicao.VISIVEL, timeout: float | None = None
    ) -> WebElement:
        """Testa os localizadores do alvo em ordem a cada polling; registra quando usa fallback."""
        usado: dict[str, int] = {}

        def _encontrar(driver: WebDriver) -> WebElement | bool:
            for indice, (por, valor) in enumerate(alvo.localizadores):
                for elemento in driver.find_elements(por, valor):
                    if _satisfaz(elemento, condicao):
                        usado["indice"] = indice
                        return elemento
            return False

        elemento = self.aguardar(_encontrar, f"{alvo.nome} ({condicao.value})", timeout)
        assert isinstance(elemento, WebElement)
        if usado.get("indice", 0) > 0:
            por, valor = alvo.localizadores[usado["indice"]]
            logger.warning(
                "Seletor principal não encontrou o alvo; usado fallback",
                extra={"Alvo": alvo.nome, "Fallback": f"{por}={valor}", "Camada": usado["indice"] + 1},
            )
        return elemento

    def primeiro_presente(self, alvo: Alvo) -> WebElement | None:
        """Checagem instantânea de presença no DOM (sem espera)."""
        for por, valor in alvo.localizadores:
            elementos = self.driver.find_elements(por, valor)
            if elementos:
                return elementos[0]
        return None

    def existe_visivel(self, alvo: Alvo) -> WebElement | None:
        """Checagem instantânea (sem espera) — usada dentro de condições compostas."""
        for por, valor in alvo.localizadores:
            for elemento in self.driver.find_elements(por, valor):
                try:
                    if elemento.is_displayed():
                        return elemento
                except StaleElementReferenceException:
                    continue
        return None

    # ---------------------------------------------------------------- ações
    def abrir(self, url: str) -> None:
        self.driver.get(url)
        self.aguardar(
            lambda d: d.execute_script("return document.readyState") == "complete",
            f"carregamento de {url}",
        )

    def clicar(self, alvo: Alvo) -> WebElement:
        """Clica quando o alvo estiver clicável; se algo o cobrir (animação, overlay), espera sair."""
        elemento = self.localizar(alvo, Condicao.CLICAVEL)
        self.clicar_elemento(elemento, alvo.nome)
        return elemento

    def clicar_elemento(self, elemento: WebElement, descricao: str) -> None:
        def _tentar_clique(_: WebDriver) -> bool:
            try:
                elemento.click()
                return True
            except (ElementClickInterceptedException, ElementNotInteractableException):
                return False

        self.aguardar(_tentar_clique, f"clique livre em {descricao}")

    def digitar(self, alvo: Alvo, texto: str) -> WebElement:
        elemento = self.localizar(alvo, Condicao.CLICAVEL)
        elemento.clear()
        elemento.send_keys(texto)
        return elemento

    def definir_valor_nativo(self, alvo: Alvo, valor: str) -> WebElement:
        elemento = self.localizar(alvo, Condicao.CLICAVEL)
        self.driver.execute_script(_JS_DEFINIR_VALOR, elemento, valor)
        return elemento

    def valor(self, alvo: Alvo) -> str:
        return self.localizar(alvo, Condicao.PRESENTE).get_attribute("value") or ""

    def texto(self, alvo: Alvo) -> str:
        return _texto_normalizado(self.localizar(alvo, Condicao.VISIVEL))

    def salvar_evidencia(self, caminho_png: Path) -> Path:
        caminho_png.parent.mkdir(parents=True, exist_ok=True)
        self.driver.save_screenshot(str(caminho_png))
        # HTML junto do print: mostra o estado do DOM (mensagens, valores) no momento da falha.
        caminho_png.with_suffix(".html").write_text(self.driver.page_source, encoding="utf-8")
        return caminho_png


def _texto_normalizado(elemento: WebElement) -> str:
    return " ".join((elemento.get_attribute("textContent") or "").split())


def texto_de(elemento: WebElement) -> str:
    return _texto_normalizado(elemento)
