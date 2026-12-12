"""Settings, read from env / apps/rag/.env (bootdev used load_dotenv + os.environ)."""

from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

RAG_ROOT = Path(__file__).resolve().parents[2]  # apps/rag


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=RAG_ROOT / ".env", extra="ignore")

    database_url: str = "postgresql://app:app@localhost:5433/app"

    # Answer generation via LiteLLM (see generate/llm.py). Provider keys such as
    # OPENROUTER_API_KEY are read by LiteLLM from the environment; LLM_API_KEY overrides.
    llm_model: str = ""
    llm_api_base: str = ""
    llm_api_key: str = ""
    llm_timeout_s: float = 180.0  # local models on a small GPU are slow
    llm_json_mode: bool = True
    # Ollama only. Its default context (4096 tokens) is too small for the instructions plus six
    # passages, and it silently drops the start of the prompt when it overflows.
    llm_num_ctx: int = 8192
    # Ollama only. Reasoning models (Qwen3) think for hundreds of tokens before answering: ~10x
    # slower here. Answers are verified server-side anyway, so it's off by default.
    llm_think: bool = False

    # Local models: document text never leaves the machine for parsing, OCR, embedding or
    # reranking. All weights live in models_dir; with offline=true nothing is downloaded.
    models_dir: Path = RAG_ROOT / "models"
    offline: bool = False
    embed_model: str = "BAAI/bge-small-en-v1.5"
    embed_dim: int = 384
    rerank_model: str = "BAAI/bge-reranker-base"

    # Chunking
    chunk_max_words: int = 220
    chunk_overlap_sentences: int = 1

    # Retrieval
    candidate_k: int = 40  # per retriever (keyword + vector)
    rerank_k: int = 30  # fused candidates sent to the cross-encoder
    context_k: int = 6  # chunks given to the LLM
    rrf_k: int = 60
    # Below this reranker probability (0..1) we refuse without calling the LLM. Only the first
    # guard: the LLM must also refuse, and every answer needs server-verified quotes. Tuned on
    # samples/golden.json: answerable questions scored >= 0.064, unanswerable <= 0.011.
    # Re-tune with the eval script when the reranker or documents change.
    min_rerank_score: float = Field(default=0.03, ge=0, le=1)
    # Passages below this are not sent to the LLM (noise that distracts small models). Lower
    # than the gate above: a cover page ("Effective date: ...") naturally scores low.
    min_source_score: float = Field(default=0.01, ge=0, le=1)
    # Overview questions ("summarize this") get the opening passages of each document.
    overview_k: int = 8
    # Documents this short (all selected ones together) are read in full when no single passage
    # matches the question. Keeps the prompt well inside LLM_NUM_CTX.
    whole_doc_max_words: int = 2500
    # Second attempts when an answer fails verification (invented value, misquote). 0 disables.
    answer_retries: int = Field(default=1, ge=0, le=3)

    # API
    env: str = "development"  # development | production
    host: str = "127.0.0.1"  # internal service: not exposed publicly
    port: int = 8001
    service_token: str = ""  # shared secret with the Express API; required in production

    @field_validator("models_dir")
    @classmethod
    def _resolve_models_dir(cls, v: Path) -> Path:
        return v if v.is_absolute() else (RAG_ROOT / v).resolve()


@lru_cache
def get_settings() -> Settings:
    return Settings()


def hf_cache_dir() -> str:
    return str(get_settings().models_dir / "hf")


def docling_artifacts_dir() -> Path:
    return get_settings().models_dir / "docling"
