from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables / .env file."""

    groq_api_key: str = ""
    google_api_key: str = ""
    nvidia_api_key: str = ""
    hf_api_token: str = ""

    # Supabase Auth (JWT verification)
    supabase_jwt_secret: str = ""
    # Project URL, e.g. https://<ref>.supabase.co. Lets the API verify tokens
    # signed with the project's public keys (ES256/RS256).
    supabase_url: str = ""

    # LLM provider selection: "google" (Gemini) or "nvidia" (OpenAI-compatible endpoint).
    llm_provider: str = "google"

    # Default to a Gemini model when using GOOGLE_API_KEY.
    llm_model: str = "gemini-3.1-flash-lite"

    # NVIDIA hosted endpoint base URL (OpenAI-compatible).
    nvidia_base_url: str = "https://integrate.api.nvidia.com"
    embedding_model: str = "all-MiniLM-L6-v2"

    chroma_persist_dir: str = "./chroma_data"
    # Support multiple env var names for free-tier deployments.
    redis_url: str = Field(
        default="redis://redis:6379/1",
        validation_alias="UPSTASH_REDIS_URL",
    )
    database_url: str = "sqlite+aiosqlite:///./sift.db"

    max_sources_per_query: int = 5
    chunk_size: int = 512
    chunk_overlap: int = 64

    # User-Agent for public source APIs. Wikimedia rejects generic or
    # placeholder agents; operators should add contact details, e.g.
    # "SiftResearch/0.2 (https://example.org; ops@example.org)".
    source_user_agent: str = "SiftResearch/0.2 (self-hosted research assistant)"
    # Reddit only serves its API to OAuth apps; without these the Reddit
    # source is listed as unavailable. Create a "script" app at
    # https://www.reddit.com/prefs/apps.
    reddit_client_id: str = ""
    reddit_client_secret: str = ""

    # Base URL of the web app; share links point here.
    frontend_url: str = "http://localhost:3000"
    # Other addresses whose pages may call this API from a browser (CORS), comma
    # separated, e.g. "https://sift.vercel.app". FRONTEND_URL is always allowed.
    allowed_origins: str = "http://localhost:3000"
    # Directory scanned for custom source plugins at startup; relative paths
    # are resolved from the backend folder.
    plugins_dir: str = "plugins"
    # Extract entities/relationships into the knowledge graph after each
    # signed-in research turn.
    knowledge_extraction_enabled: bool = True

    # Time limits for the language model (seconds). A slower model that needs
    # longer can raise these; the research stream errors instead of hanging.
    llm_decompose_timeout_s: float = 30.0
    llm_first_token_timeout_s: float = 60.0
    llm_stream_idle_timeout_s: float = 30.0
    llm_request_timeout_s: float = 90.0
    # Fallback model, used when a call to the main model fails: quota or rate
    # limit, server or network error, or no answer in time. Only "nvidia" is
    # supported, and it needs NVIDIA_API_KEY; an empty provider turns it off.
    llm_fallback_provider: str = "nvidia"
    llm_fallback_model: str = "nvidia/nemotron-3.5-lightning-30b-a3b"
    # With a fallback available, how long the main model gets before Sift
    # switches: to start the answer, or to finish any other call. Healthy
    # calls take about 1.4 s (95% are under 8 s). Keep it well under the
    # agents' 20 s limit per call, or the fallback gets no turn there.
    llm_fallback_after_s: float = 8.0
    # NVIDIA-hosted reasoning models think before answering by default, which
    # can use up the whole reply budget; ask them to answer directly.
    nvidia_disable_thinking: bool = True
    # Deep-mode agents: "deep" research runs the ReAct agent (off: the fixed
    # pipeline, like the other depths). The iteration budget, the time after
    # which the agent stops researching and answers, and how long the
    # coordinator waits for each specialist agent.
    agent_mode_enabled: bool = True
    agent_max_iterations: int = 8
    agent_time_budget_s: float = 150.0
    # Multi-agent research (Sprint 12): comparison, theory and implementation
    # questions go to specialist agents; off = the coordinator alone.
    agent_multi_enabled: bool = True
    # How long one specialist (or the fact-check) may take before it is left out.
    agent_specialist_timeout_s: float = 75.0
    # Extra agent tools, as comma-separated "package.module:ClassName" entries
    # (docs/adding-agent-tools.md). Empty: the built-in tools only.
    agent_extra_tools: str = ""
    # Proactive suggestions (Sprint 13): look for the user's topics on the
    # Hacker News front page (and r/programming when Reddit keys are set).
    proactive_trending_enabled: bool = True

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        # .env also holds settings read elsewhere (APP_ENV and the TRACE_*
        # keys read by app.observability.trace_config), so unknown keys are
        # ignored instead of failing startup.
        extra="ignore",
    )

    @property
    def cors_origins(self) -> list[str]:
        """Every address allowed to call the API from a browser, without duplicates."""
        urls = [self.frontend_url, *self.allowed_origins.split(",")]
        return list(dict.fromkeys(u.strip().rstrip("/") for u in urls if u.strip()))


@lru_cache
def get_settings() -> Settings:
    return Settings()
