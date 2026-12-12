from rag.retrieve.hybrid import normalize, rrf, rrf_fuse
from rag.retrieve.types import Candidate


def cand(cid, retriever, rank):
    c = Candidate(cid, "d", "doc.pdf", 1, "text", "", 1, 1, "x")
    c.ranks[retriever] = rank
    c.scores[retriever] = 1.0 / rank
    return c


def test_rrf_matches_bootdev():
    assert rrf(None, 60) == 0
    assert rrf(1, 60) == 1 / 61


def test_rrf_fuse_rewards_agreement():
    kw = [cand("a", "keyword", 1), cand("b", "keyword", 2)]
    vec = [cand("b", "vector", 1), cand("c", "vector", 2)]
    fused = rrf_fuse(kw, vec, k=60, limit=10)
    assert fused[0].chunk_id == "b"  # found by both
    assert {c.chunk_id for c in fused} == {"a", "b", "c"}
    assert fused[0].ranks == {"keyword": 2, "vector": 1}


def test_normalize():
    assert normalize([]) == []
    assert normalize([2, 2]) == [1.0, 1.0]
    assert normalize([0, 5, 10]) == [0.0, 0.5, 1.0]
