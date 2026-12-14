"""Policy retrieval (RAG).

mock: heading-based chunking + BM25 keyword scoring, in pure Python.
live: Qdrant hybrid search (dense + sparse BM25, fused with RRF).
"""
import math
import re
from collections import Counter
from functools import lru_cache

from . import config

TOKEN = re.compile(r"[a-z0-9$]+")
STOP = set("a an the and or of to for is are be if in on with by at it as not do no any our we us".split())


def tokenize(text):
    return [t for t in TOKEN.findall(text.lower()) if t not in STOP]


@lru_cache(maxsize=1)
def load_chunks():
    """Chunking strategy: one chunk per markdown heading (document-structure chunking)."""
    chunks = []
    for path in sorted(config.KNOWLEDGE_DIR.glob("*.md")):
        title, buf = None, []
        for line in path.read_text().splitlines():
            if line.startswith("# "):
                if title:
                    chunks.append({"title": title, "text": " ".join(buf).strip(), "source": path.name})
                title, buf = line[2:].strip(), []
            elif line.strip():
                buf.append(line.strip())
        if title:
            chunks.append({"title": title, "text": " ".join(buf).strip(), "source": path.name})
    return chunks


class BM25:
    def __init__(self, docs, k1=1.5, b=0.75):
        self.docs = [tokenize(d) for d in docs]
        self.k1, self.b = k1, b
        self.avg = sum(map(len, self.docs)) / max(len(self.docs), 1)
        df = Counter(t for d in self.docs for t in set(d))
        n = len(self.docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def score(self, query):
        qt = tokenize(query)
        out = []
        for d in self.docs:
            tf = Counter(d)
            s = 0.0
            for t in qt:
                if t in tf:
                    s += self.idf[t] * tf[t] * (self.k1 + 1) / (tf[t] + self.k1 * (1 - self.b + self.b * len(d) / self.avg))
            out.append(s)
        return out


def _mock_search(query, k):
    chunks = load_chunks()
    bm = BM25([c["title"] + " " + c["text"] for c in chunks])
    scores = bm.score(query)
    ranked = sorted(zip(scores, chunks), key=lambda x: -x[0])
    return [dict(c, score=round(s, 2)) for s, c in ranked[:k] if s > 0]


def _live_search(query, k):  # pragma: no cover - needs Qdrant
    from qdrant_client import QdrantClient, models

    client = QdrantClient(url=config.QDRANT_URL or ":memory:", api_key=config.QDRANT_API_KEY or None)
    client.set_model("sentence-transformers/all-MiniLM-L6-v2")
    client.set_sparse_model("Qdrant/bm25")
    if not client.collection_exists(config.QDRANT_COLLECTION):
        chunks = load_chunks()
        client.add(config.QDRANT_COLLECTION,
                   documents=[c["title"] + ": " + c["text"] for c in chunks],
                   metadata=chunks)
    hits = client.query(config.QDRANT_COLLECTION, query_text=query, limit=k)  # hybrid + RRF fusion
    return [dict(h.metadata, score=round(h.score, 3)) for h in hits]


def search_policy(query, k=3):
    if config.is_live() and config.QDRANT_URL:
        try:
            return _live_search(query, k)
        except Exception:
            pass
    return _mock_search(query, k)
