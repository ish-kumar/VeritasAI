"""
Configuration management.

Design principle: Explicit configuration.
- No magic environment detection
- Fail fast if config is missing
- Easy to override for testing

Why Pydantic for config:
- Type validation
- Auto-documentation
- IDE autocomplete
- Easy to extend
"""

from pathlib import Path
from typing import Literal, Optional

from pydantic import Field
from pydantic_settings import BaseSettings

DEFAULT_EMBEDDING_MODELS = {"fastembed": "BAAI/bge-small-en-v1.5", "openai": "text-embedding-3-small"}


class Settings(BaseSettings):
    """
    Application settings.
    
    Design decisions:
    1. Use env vars for secrets (never commit API keys)
    2. Use defaults for non-sensitive config
    3. Validate at startup (fail fast)
    
    Why different LLM providers:
    - OpenAI: Industry standard, good reasoning
    - Anthropic: Best for complex legal analysis
    - Groq: FASTEST inference, open-source models (Llama, Mixtral)
    - Can A/B test or use different providers per agent
    """
    
    # API Keys (from environment) - at least one required
    openai_api_key: Optional[str] = Field(default=None, description="OpenAI API key (optional)")
    anthropic_api_key: Optional[str] = Field(default=None, description="Anthropic API key (optional)")
    groq_api_key: Optional[str] = Field(default=None, description="Groq API key (optional)")
    supabase_url: Optional[str] = Field(default=None, description="Supabase project URL")
    supabase_service_role_key: Optional[str] = Field(default=None, description="Supabase service role key")
    supabase_bucket: str = Field(default="legal-documents", description="Supabase bucket")
    database_url: Optional[str] = Field(
        default=None,
        description="Postgres connection string for pgvector mode (preferred over SUPABASE_DB_URL)"
    )
    storage_backend: Optional[Literal["local", "supabase"]] = Field(
        default=None,
        description="Where uploaded originals are stored. Unset: supabase if its credentials exist, else local"
    )
    local_storage_dir: str = Field(default="./data/uploads", description="Directory for STORAGE_BACKEND=local")
    supabase_db_url: Optional[str] = Field(
        default=None,
        description="Deprecated alias for DATABASE_URL (kept for existing deployments)"
    )
    
    # LLM Configuration
    llm_provider: Literal["openai", "anthropic", "groq"] = Field(
        default="groq",
        description="Which LLM provider to use"
    )
    llm_model: str = Field(
        default="openai/gpt-oss-20b",
        description="""Model name examples:
        - Groq: openai/gpt-oss-20b, openai/gpt-oss-120b (see console.groq.com/docs/models)
        - OpenAI: gpt-4-turbo-preview, gpt-4, gpt-3.5-turbo
        - Anthropic: claude-3-opus-20240229, claude-3-sonnet-20240229
        """
    )
    llm_reasoning_effort: Optional[Literal["low", "medium", "high"]] = Field(
        default=None,
        description="Groq reasoning models only. Unset = 'low' for openai/gpt-oss-*, otherwise not sent"
    )
    llm_temperature: float = Field(
        default=0.0,
        ge=0.0,
        le=2.0,
        description="Temperature for LLM (0=deterministic, higher=creative)"
    )
    
    # Retrieval Configuration
    vector_store_type: Literal["faiss", "pgvector"] = Field(
        default="faiss",
        description="Vector store backend"
    )
    embedding_provider: Literal["fastembed", "openai"] = Field(
        default="fastembed",
        description="fastembed = local CPU model (no key); openai = Embeddings API"
    )
    embedding_model: Optional[str] = Field(
        default=None,
        description="Unset = provider default (BAAI/bge-small-en-v1.5 or text-embedding-3-small)"
    )
    embedding_dim: int = Field(
        default=384,
        ge=1,
        description="Vector size; must match the database column and stored index"
    )
    embedding_batch_size: int = Field(default=8, ge=1, le=512, description="Passages per inference batch")
    embedding_cache_dir: str = Field(
        default="~/.cache/veritasai/fastembed",
        description="Persistent directory for downloaded model files"
    )
    retrieval_top_k: int = Field(
        default=8,
        ge=1,
        le=20,
        description="Number of clauses to retrieve"
    )
    retrieval_min_similarity: float = Field(
        default=0.25,
        ge=0.0,
        le=1.0,
        description="Minimum similarity threshold for accepting retrieved clauses"
    )
    allow_stub_fallback: bool = Field(
        default=False,
        description="Allow retriever to fall back to stub clauses when backend retrieval fails"
    )
    
    # Confidence & Risk Thresholds
    high_confidence_threshold: float = Field(
        default=85.0,
        ge=0.0,
        le=100.0,
        description="Threshold for answering without warnings"
    )
    low_confidence_threshold: float = Field(
        default=60.0,
        ge=0.0,
        le=100.0,
        description="Below this, refuse to answer"
    )
    
    # API Configuration
    api_host: str = Field(default="0.0.0.0", description="API host")
    api_port: int = Field(default=8000, ge=1, le=65535, description="API port")
    api_reload: bool = Field(default=True, description="Auto-reload on code changes (dev only)")
    
    # Paths
    data_dir: str = Field(default="./data", description="Data directory")
    vector_store_path: str = Field(default="./data/vector_store", description="Vector store path")
    
    # Logging
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = Field(
        default="INFO",
        description="Logging level"
    )
    
    def resolved_embedding_model(self, provider: Optional[str] = None) -> str:
        provider = provider or self.embedding_provider
        if self.embedding_model and provider == self.embedding_provider:
            return self.embedding_model
        return DEFAULT_EMBEDDING_MODELS[provider]

    def resolved_embedding_cache_dir(self) -> str:
        return str(Path(self.embedding_cache_dir).expanduser())

    @property
    def embedding_identity(self) -> str:
        return f"{self.embedding_provider}:{self.resolved_embedding_model()}"

    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"
        case_sensitive = False
        extra = "ignore"  # tolerate platform vars (e.g. PYTHON_VERSION) in .env


# Singleton instance
_settings: Optional[Settings] = None


def get_settings() -> Settings:
    """
    Get settings singleton.
    
    Why singleton:
    - Load config once at startup
    - Share across entire app
    - Easy to override for testing
    """
    global _settings
    if _settings is None:
        _settings = Settings()
    return _settings


def validate_runtime_env(settings: Settings) -> None:
    """Fail at startup, with every missing variable listed, instead of on the first request."""
    model = settings.resolved_embedding_model()
    if settings.embedding_provider == "fastembed" and model.startswith("text-embedding"):
        raise ValueError(
            f"EMBEDDING_MODEL={model} is an OpenAI model but EMBEDDING_PROVIDER=fastembed. "
            "Remove EMBEDDING_MODEL or set EMBEDDING_PROVIDER=openai."
        )
    missing = []
    llm_key = f"{settings.llm_provider}_api_key"
    if not getattr(settings, llm_key):
        missing.append(llm_key.upper())
    if settings.embedding_provider == "openai" and not settings.openai_api_key and "OPENAI_API_KEY" not in missing:
        missing.append("OPENAI_API_KEY (embeddings)")
    if settings.vector_store_type == "pgvector" and not (settings.database_url or settings.supabase_db_url):
        missing.append("DATABASE_URL")
    if settings.storage_backend == "supabase" and not (settings.supabase_url and settings.supabase_service_role_key):
        missing.append("SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY")
    if missing:
        raise ValueError("Missing required configuration: " + ", ".join(missing) + ". See backend/.env.example.")
