"""
Configuration management for UI Toolkit
"""
from pydantic_settings import BaseSettings
from typing import Optional


class ToolkitSettings(BaseSettings):
    """
    UI Toolkit settings loaded from environment variables
    """
    # Required
    encryption_key: str

    # Deployment settings
    deployment_type: str = "local"  # "local" or "production"
    domain: Optional[str] = None
    auth_username: str = "admin"
    auth_password_hash: Optional[str] = None

    # Database
    database_url: str = "sqlite+aiosqlite:///./data/unifi_toolkit.db"

    # Logging
    log_level: str = "INFO"

    # UniFi Controller (optional - can be configured via UI)
    unifi_controller_url: Optional[str] = None
    unifi_username: Optional[str] = None
    unifi_password: Optional[str] = None
    unifi_api_key: Optional[str] = None
    unifi_site_id: str = "default"
    unifi_verify_ssl: bool = False

    # Tool-specific settings
    stalker_refresh_interval: int = 60

    # Syslog settings (Network Advisor Diagnostics)
    syslog_enabled: bool = True
    syslog_port: int = 5514
    syslog_retention_days: int = 7

    # LLM settings (Ollama via OpenAI-compatible API)
    llm_base_url: str = "http://host.docker.internal:11434/v1"
    llm_model: str = "deepseek-r1:8b"

    # Server settings
    app_port: int = 8000

    class Config:
        env_file = ".env"
        extra = "ignore"


_settings: Optional[ToolkitSettings] = None


def get_settings() -> ToolkitSettings:
    """
    Get the global settings instance (singleton pattern)
    """
    global _settings
    if _settings is None:
        _settings = ToolkitSettings()
    return _settings
