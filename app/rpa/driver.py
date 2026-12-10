"""Criação do Chrome/Chromium controlado pelo Selenium.

Local: o Selenium Manager resolve o chromedriver compatível com o Chrome instalado.
Container: ``RPA_CHROME_BINARY``/``RPA_CHROMEDRIVER_PATH`` apontam para o Chromium do sistema.
"""

from __future__ import annotations

from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service

from app.core.config import Settings


def criar_driver(settings: Settings) -> webdriver.Chrome:
    opcoes = Options()
    if settings.RPA_HEADLESS:
        opcoes.add_argument("--headless=new")
    opcoes.add_argument(f"--window-size={settings.RPA_JANELA}")
    opcoes.add_argument("--lang=pt-BR")
    opcoes.add_argument("--no-sandbox")  # necessário como root em container
    opcoes.add_argument("--disable-dev-shm-usage")  # /dev/shm pequeno em Docker
    opcoes.add_argument("--disable-gpu")
    opcoes.add_argument("--disable-extensions")
    opcoes.add_experimental_option(
        "prefs", {"credentials_enable_service": False, "profile.password_manager_enabled": False}
    )
    if settings.RPA_CHROME_BINARY:
        opcoes.binary_location = settings.RPA_CHROME_BINARY

    servico = (
        Service(executable_path=settings.RPA_CHROMEDRIVER_PATH)
        if settings.RPA_CHROMEDRIVER_PATH
        else Service()
    )
    driver = webdriver.Chrome(options=opcoes, service=servico)
    driver.implicitly_wait(0)  # nunca misturar espera implícita com explícita
    driver.set_page_load_timeout(settings.RPA_TIMEOUT_CARREGAMENTO_SEGUNDOS)
    return driver
