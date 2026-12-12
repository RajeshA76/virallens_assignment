"""Document RAG service.

Environment bootstrap runs here, before any submodule imports huggingface_hub, transformers or
litellm, because those libraries read their offline switches at import time.
"""

import os
from pathlib import Path

from dotenv import load_dotenv

_RAG_ROOT = Path(__file__).resolve().parents[2]  # apps/rag

# Export .env to os.environ (LiteLLM reads provider keys from there). Real env vars win.
load_dotenv(_RAG_ROOT / ".env", override=False)

if os.environ.get("OFFLINE", "").lower() in {"1", "true", "yes"}:
    # Never touch the internet: every model must already be in MODELS_DIR.
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")
