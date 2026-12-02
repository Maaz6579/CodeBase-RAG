from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    data_dir: Path = Path("./data")
    max_file_bytes: int = 500_000
    max_repository_bytes: int = 50_000_000
    github_timeout_seconds: float = 20.0
    llm_provider: str = "none"
    llm_api_key: str | None = None
    llm_base_url: str | None = None
    llm_model: str | None = None
    embedding_provider: str = "hash"
    embedding_model: str = "hash-v1"
    embedding_base_url: str | None = None
    model_config = SettingsConfigDict(env_prefix="CODEBASEGPT_", env_file=".env", extra="ignore")

    @property
    def database_path(self) -> Path:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        return self.data_dir / "codebasegpt.sqlite3"


@lru_cache
def get_settings() -> Settings:
    return Settings()
