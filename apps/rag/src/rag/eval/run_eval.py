"""Evaluation, ported from bootdev's evaluation_cli.py. A dev script that drives the running
services over HTTP, exactly like the app does:

    uv run python -m rag.eval.run_eval [--answers] [--limit 5] [--golden path]

Needs the Express API (EXPRESS_URL, default http://localhost:4000) and this RAG API running.
Documents are uploaded through Express (POST /api/documents) as user `eval-user`, retrieval is
measured with RAG /search, and answers (--answers) with Express /api/ask.

Retrieval: precision@k / recall@k / F1 per query, where "relevant" is a (document, page) pair
instead of bootdev's movie title. Answers: an answerable question must be answered and contain the
expected strings; an unanswerable one must be refused. A confident wrong answer is the worst
outcome and is counted separately.

Golden file (paths relative to it):
{
  "user": "eval-user",
  "documents": ["contract.pdf", ...],
  "test_cases": [
    {"query": "...", "relevant": [{"document": "contract.pdf", "page": 2}],
     "answerable": true, "expected": ["5%"]},
    {"query": "...", "relevant": [], "answerable": false}
  ]
}
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import httpx

from rag.config import RAG_ROOT, get_settings

DEFAULT_GOLDEN = RAG_ROOT / "samples" / "golden.json"


def _retrieval_scores(retrieved: list[tuple[str, int | None]], relevant: set[tuple[str, int]]):
    hits = [r for r in retrieved if r in relevant]
    precision = len(hits) / len(retrieved) if retrieved else 0.0
    recall = len(set(hits)) / len(relevant) if relevant else 0.0
    denom = precision + recall
    f1 = 2 * precision * recall / denom if denom else 0.0
    return precision, recall, f1


def _ensure_documents(api: httpx.Client, golden_dir: Path, names: list[str]) -> list[dict]:
    existing = {d["name"]: d for d in api.get("/api/documents").raise_for_status().json()["documents"]}
    for name in names:
        if name not in existing:
            with (golden_dir / name).open("rb") as f:
                r = api.post("/api/documents", files={"file": (name, f)})
            r.raise_for_status()
    deadline = time.monotonic() + 900
    while True:
        docs = [d for d in api.get("/api/documents").json()["documents"] if d["name"] in names]
        if all(d["status"] != "processing" for d in docs) and len(docs) == len(names):
            break
        if time.monotonic() > deadline:
            raise SystemExit("timed out waiting for documents to be indexed")
        time.sleep(2)
    for d in docs:
        if d["status"] != "ready":
            raise SystemExit(f"{d['name']} failed to index: {d['error']}")
    return docs


def main(golden_path: Path | None = None, limit: int = 5, answers: bool = False) -> None:
    s = get_settings()
    golden_path = golden_path or DEFAULT_GOLDEN
    golden = json.loads(golden_path.read_text())
    user = golden.get("user", "eval-user")

    api = httpx.Client(base_url=os.environ.get("EXPRESS_URL", "http://localhost:4000"),
                       headers={"X-User-Id": user}, timeout=120)
    rag = httpx.Client(base_url=f"http://{s.host}:{s.port}",
                       headers={"X-User-Id": user, "X-Service-Token": s.service_token}, timeout=120)

    docs = _ensure_documents(api, golden_path.parent, golden["documents"])
    refs = [{"id": d["id"], "version": d["version"], "name": d["name"]} for d in docs]

    totals = {"p": 0.0, "r": 0.0, "f1": 0.0, "n": 0}
    answer_stats = {"correct": 0, "refused_answerable": 0, "wrong": 0, "total": 0}

    for case in golden["test_cases"]:
        query = case["query"]
        relevant = {(r["document"], r["page"]) for r in case.get("relevant", [])}
        results = rag.post("/search", json={"query": query, "documents": refs, "limit": limit})
        results = results.raise_for_status().json()["results"]
        retrieved = [(r["document_name"], r["page_start"]) for r in results]

        print(f"Query: {query}")
        if relevant:
            p, r, f1 = _retrieval_scores(retrieved, relevant)
            totals["p"] += p
            totals["r"] += r
            totals["f1"] += f1
            totals["n"] += 1
            print(f"  - Precision@{limit}: {p:.4f}")
            print(f"  - Recall@{limit}: {r:.4f}")
            print(f"  - F1 Score: {f1:.4f}")
        top = results[0]["scores"].get("rerank", 0.0) if results else 0.0
        print(f"  - Top rerank score: {top:.3f}")
        print(f"  - Retrieved: {', '.join(f'{d} p.{pg}' for d, pg in retrieved)}")
        print(f"  - Relevant: {', '.join(f'{d} p.{pg}' for d, pg in sorted(relevant)) or '(none)'}")

        if answers:
            res = api.post("/api/ask", json={"question": query})
            if res.status_code != 200:
                print(f"  - Answer: error {res.status_code} {res.json()['error']['message']}")
            else:
                res = res.json()
                answer_stats["total"] += 1
                answerable = case.get("answerable", True)
                expected = [e.lower() for e in case.get("expected", [])]
                if not answerable:
                    outcome = "correct" if res["status"] == "not_found" else "wrong"
                elif res["status"] == "not_found":
                    outcome = "refused_answerable"
                else:
                    outcome = "correct" if all(e in res["answer"].lower() for e in expected) else "wrong"
                answer_stats[outcome] += 1
                print(f"  - Answer [{outcome}]: {res['answer']}")
                for c in res["citations"]:
                    print(f"      [{c['marker']}] {c['documentName']} p.{c['pageStart']}: \"{c['quote'][:80]}\"")
        print()

    if totals["n"]:
        n = totals["n"]
        print(f"Mean Precision@{limit}: {totals['p'] / n:.4f}  "
              f"Recall@{limit}: {totals['r'] / n:.4f}  F1: {totals['f1'] / n:.4f}")
    if answers and answer_stats["total"]:
        t = answer_stats["total"]
        print(f"Answers: {answer_stats['correct']}/{t} correct, "
              f"{answer_stats['refused_answerable']} refused but answerable, "
              f"{answer_stats['wrong']} WRONG")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="RAG evaluation")
    parser.add_argument("--golden", type=Path, default=None)
    parser.add_argument("--limit", type=int, default=5, help="k for precision@k / recall@k")
    parser.add_argument("--answers", action="store_true", help="Also evaluate answers (calls the LLM)")
    a = parser.parse_args()
    main(a.golden, a.limit, a.answers)
