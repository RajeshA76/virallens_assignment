"""Answer generation through LiteLLM: one call, any provider, chosen by LLM_MODEL.

    LLM_MODEL=ollama_chat/qwen3:4b-instruct-2507-q4_K_M  LLM_API_BASE=http://localhost:11434   <- local (default setup)
    LLM_MODEL=hosted_vllm/<model>   LLM_API_BASE=http://vllm:8000/v1      <- local
    LLM_MODEL=openrouter/anthropic/claude-sonnet-5.5   (+ OPENROUTER_API_KEY) <- hosted

Only this step can leave the machine, and only when a hosted model is configured: parsing, OCR,
embeddings and reranking always run locally.
"""

from __future__ import annotations

import os

# Must be set before importing litellm: otherwise it downloads its model price map from GitHub on
# import, which breaks (or leaks a request) on an offline/internal deployment.
os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")

import litellm  # noqa: E402
from openai import APIError as ProviderError  # base class of every litellm provider error  # noqa: E402

import logging  # noqa: E402

from rag.config import get_settings  # noqa: E402

log = logging.getLogger(__name__)

litellm.telemetry = False
litellm.drop_params = True  # ignore params a provider doesn't support (e.g. temperature)


class LLMNotConfigured(RuntimeError):
    pass


class LLMUnavailable(RuntimeError):
    pass


def _provider_options() -> dict:
    s = get_settings()
    opts: dict = {}
    if s.llm_json_mode:
        # JSON mode (Ollama `format: json`, OpenAI json_object): small local models otherwise
        # tend to wrap the object in prose. Dropped for providers that don't support it.
        opts["response_format"] = {"type": "json_object"}
    if s.llm_model.startswith(("ollama/", "ollama_chat/")):
        opts["num_ctx"] = s.llm_num_ctx
        opts["think"] = s.llm_think
    return opts


def complete(system: str, user: str) -> str:
    s = get_settings()
    if not s.llm_model:
        raise LLMNotConfigured("LLM_MODEL is not set")
    try:
        response = litellm.completion(
            model=s.llm_model,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            temperature=0,
            seed=0,
            api_base=s.llm_api_base or None,
            api_key=s.llm_api_key or None,
            timeout=s.llm_timeout_s,
            num_retries=1,
            **_provider_options(),
        )
    except litellm.exceptions.AuthenticationError as exc:
        raise LLMNotConfigured("LLM credentials were rejected") from exc
    except ProviderError as exc:
        # Log the error type only: provider messages can echo the prompt (document text).
        log.warning("LLM call failed: %s", type(exc).__name__)
        raise LLMUnavailable(type(exc).__name__) from exc
    return response.choices[0].message.content or ""
