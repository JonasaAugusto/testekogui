"""Configuração da aplicação, 100% via variáveis de ambiente (ou arquivo .env).

Nada de protocolo, URL ou credencial no código: tudo é lido aqui e validado no startup.
Se algo obrigatório faltar ou estiver malformado, a aplicação não sobe (falha rápida com
mensagem clara), em vez de falhar no meio de uma execução do robô.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal
from uuid import UUID

from pydantic import AnyHttpUrl, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # --- Plataforma alvo -------------------------------------------------------------------
    HEXA_PROTOCOLO: UUID = Field(description="Protocolo (GUID) exclusivo do candidato")
    HEXA_SITE_URL: AnyHttpUrl = Field(description="URL da landing page (ex.: https://hexasaude.kogui.com.br)")
    HEXA_API_URL: AnyHttpUrl = Field(description="URL base da API da plataforma")
    HEXA_API_TIMEOUT_SEGUNDOS: float = Field(default=15.0, gt=0)
    HEXA_API_MAX_TENTATIVAS: int = Field(default=3, ge=1, le=10)
    HEXA_API_BACKOFF_SEGUNDOS: float = Field(default=1.0, ge=0)

    # --- Banco de dados --------------------------------------------------------------------
    DATABASE_URL: str = Field(description="URL SQLAlchemy, ex.: postgresql+psycopg://user:pass@host:5432/db")

    # --- Robô (Selenium) -------------------------------------------------------------------
    RPA_HEADLESS: bool = True
    RPA_TIMEOUT_SEGUNDOS: float = Field(default=15.0, gt=0, description="Timeout das esperas explícitas")
    RPA_TIMEOUT_CARREGAMENTO_SEGUNDOS: float = Field(default=30.0, gt=0, description="Page load timeout")
    RPA_MAX_TENTATIVAS: int = Field(default=3, ge=1, le=10, description="Tentativas por paciente")
    RPA_EVIDENCIAS_DIR: Path = Path("evidencias")
    RPA_CHROME_BINARY: str | None = Field(default=None, description="Caminho do Chrome/Chromium (container)")
    RPA_CHROMEDRIVER_PATH: str | None = Field(default=None, description="Caminho do chromedriver (container)")
    RPA_JANELA: str = Field(default="1366,900", pattern=r"^\d{3,4},\d{3,4}$")

    # --- Agendador -------------------------------------------------------------------------
    SCHEDULER_HABILITADO: bool = True
    SCHEDULER_INTERVALO_MINUTOS: int = Field(default=30, ge=1)
    SCHEDULER_EXECUTAR_AO_INICIAR: bool = False

    # --- Logs ------------------------------------------------------------------------------
    LOG_NIVEL: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    LOG_FORMATO: Literal["json", "texto"] = "json"
    LOG_ARQUIVO: Path | None = Path("logs/robo.log")

    @field_validator("HEXA_SITE_URL", "HEXA_API_URL", mode="after")
    @classmethod
    def _sem_barra_final(cls, v: AnyHttpUrl) -> AnyHttpUrl:
        return AnyHttpUrl(str(v).rstrip("/"))

    @property
    def protocolo(self) -> str:
        return str(self.HEXA_PROTOCOLO)

    @property
    def site_url(self) -> str:
        return str(self.HEXA_SITE_URL).rstrip("/")

    @property
    def api_url(self) -> str:
        return str(self.HEXA_API_URL).rstrip("/")


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # campos obrigatórios vêm do ambiente
