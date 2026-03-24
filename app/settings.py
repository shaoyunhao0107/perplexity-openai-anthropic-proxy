from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    host: str = "127.0.0.1"
    port: int = 8787
    api_keys: str = "sk-local-demo"
    default_model: str = "pplx-auto"
    app_name: str = "Perplexity OpenAI Proxy"
    log_level: str = "info"
    language: str = "en-US"
    enable_stream: bool = True
    perplexity_cookies: str = ""

    model_config = SettingsConfigDict(
        env_prefix="PROXY_",
        env_file=".env",
        extra="ignore",
    )


settings = Settings()
