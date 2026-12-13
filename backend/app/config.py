"""
Application configuration loaded from environment variables.
"""

from pathlib import Path
from urllib.parse import urlsplit

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings
from typing import List, Literal


class Settings(BaseSettings):
    # MongoDB
    MONGODB_URL: str = "mongodb://localhost:27017"
    DATABASE_NAME: str = "book_intelligence"

    # AI Keys
    GEMINI_API_KEY: str = ""
    GROQ_API_KEY: str = ""
    LLM_PROVIDER: str = "gemini"  # "gemini" or "groq"
    GROQ_MODEL: str = "openai/gpt-oss-20b"
    GEMINI_MODEL: str = "gemini-2.5-flash"
    FOLIO_LLM_STRICT_PROVIDER: bool = False
    FOLIO_QA_PROMPT_VARIANT: Literal["standard", "concise"] = "standard"

    # Folio enables only its explicit, metadata-only Q&A traces.
    FOLIO_LANGSMITH_TRACING: bool = False
    LANGSMITH_API_KEY: str = ""
    LANGSMITH_PROJECT: str = "folio-phase0"
    LANGSMITH_ENDPOINT: str = "https://api.smith.langchain.com"

    # Optional contact for Open Library's application User-Agent.
    OPEN_LIBRARY_CONTACT_EMAIL: str = ""
    GOOGLE_OIDC_CLIENT_ID: str = ""
    GOOGLE_OIDC_CLIENT_SECRET: SecretStr = SecretStr("")
    GOOGLE_OIDC_REDIRECT_URI: str = "http://127.0.0.1:8002/api/auth/google/callback"
    FOLIO_APP_URL: str = "http://127.0.0.1:5174"
    FOLIO_PRODUCTION: bool = False
    FOLIO_STATIC_DIR: str = ""
    RENDER_EXTERNAL_URL: str = ""
    RENDER_GIT_COMMIT: str = ""

    FOLIO_RETRIEVAL: Literal["chroma", "atlas"] = "chroma"
    FOLIO_EMBEDDING_DIR: Path = Path("/app/embedding")
    CHROMA_DB_PATH: str = "./chroma_db"

    # CORS
    ALLOWED_ORIGINS: str = (
        "http://localhost:3000,http://localhost:5173,http://127.0.0.1:5173," \
        "http://localhost:5174,http://127.0.0.1:5174"
    )

    @property
    def origins_list(self) -> List[str]:
        if self.FOLIO_PRODUCTION:
            return [self.FOLIO_APP_URL]
        origins = [origin.strip().rstrip("/") for origin in self.ALLOWED_ORIGINS.split(",")]
        return list(dict.fromkeys(
            origin for origin in [*origins, self.FOLIO_APP_URL.rstrip("/")]
            if origin.startswith(("http://", "https://"))
        ))

    @model_validator(mode="after")
    def configure_production(self):
        if not self.FOLIO_PRODUCTION:
            return self
        origin = self.FOLIO_APP_URL
        if origin == "http://127.0.0.1:5174":
            origin = self.RENDER_EXTERNAL_URL
        origin = origin.rstrip("/")
        url = urlsplit(origin)
        if url.scheme != "https" or not url.hostname or url.username or url.password or url.path or url.query or url.fragment:
            raise ValueError("Set FOLIO_APP_URL to the public HTTPS origin.")
        if not self.FOLIO_STATIC_DIR or not (Path(self.FOLIO_STATIC_DIR) / "index.html").is_file():
            raise ValueError("Production requires a built Folio frontend in FOLIO_STATIC_DIR.")
        self.FOLIO_APP_URL = origin
        self.GOOGLE_OIDC_REDIRECT_URI = origin + "/api/auth/google/callback"
        return self

    class Config:
        env_file = ".env"
        extra = "ignore"
        hide_input_in_errors = True


settings = Settings()
