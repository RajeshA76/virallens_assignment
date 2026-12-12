"""Download every model the pipeline needs into MODELS_DIR (default apps/rag/models), once.

    uv run python scripts/download_models.py

Afterwards set OFFLINE=true: parsing (Docling layout + TableFormer), OCR (RapidOCR), embeddings
and reranking then run with no internet access. Copy the models/ folder to an air-gapped host as is.
"""

from huggingface_hub import snapshot_download

from rag.config import docling_artifacts_dir, get_settings, hf_cache_dir


def main() -> None:
    s = get_settings()
    if s.offline:
        raise SystemExit("Unset OFFLINE to download models.")

    from docling.utils.model_downloader import download_models

    out = docling_artifacts_dir()
    print(f"Docling models -> {out}")
    download_models(
        output_dir=out,
        progress=True,
        with_layout=True,
        with_tableformer=True,
        with_rapidocr=True,
        # enrichment models we don't enable in the pipeline
        with_code_formula=False,
        with_picture_classifier=False,
    )

    for repo in (s.embed_model, s.rerank_model):
        print(f"{repo} -> {hf_cache_dir()}")
        # Only what sentence-transformers loads: config, tokenizer, safetensors weights.
        snapshot_download(
            repo,
            cache_dir=hf_cache_dir(),
            allow_patterns=["*.json", "*.txt", "*.model", "*.safetensors", "1_Pooling/*"],
        )
    print("Done. You can now set OFFLINE=true.")


if __name__ == "__main__":
    main()
