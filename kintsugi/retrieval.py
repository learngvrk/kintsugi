"""Policy retrieval (RAG).

mock (launched with mock only): heading-based chunking + BM25 keyword scoring, in pure Python.
live: Qdrant hybrid search (dense + sparse BM25, fused with RRF). Qdrant Cloud when QDRANT_URL is set,
otherwise an in-memory Qdrant indexed at first use. Errors are raised, never swapped for the mock.
"""
import math
import re
from collections import Counter
from functools import lru_cache

from .policy import POLICY
from .settings import SETTINGS
from .tracing import traceable

TOKEN = re.compile(r"[a-z0-9$]+")
STOP = set("a an the and or of to for is are be if in on with by at it as not do no any our we us".split())


def tokenize(text):
    return [t for t in TOKEN.findall(text.lower()) if t not in STOP]


@lru_cache(maxsize=1)
def load_chunks():
    """Chunking strategy: one chunk per markdown heading (document-structure chunking). The policy text names its
    numbers ({goodwill.Gold}); they are filled in here from rules/, so the LLM reads what the code enforces."""
    chunks = []
    for path in sorted(SETTINGS.knowledge_dir.glob("*.md")):
        title, buf = None, []
        for line in POLICY.render(path.read_text()).splitlines():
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


DENSE_MODEL = "sentence-transformers/all-MiniLM-L6-v2"  # 384-dim, runs locally via fastembed
SPARSE_MODEL = "Qdrant/bm25"
LAST_SOURCE = {"source": "none", "error": None}  # shown in the UI so a silent fallback is visible


@lru_cache(maxsize=1)
def _qdrant():  # pragma: no cover - needs Qdrant
    from qdrant_client import QdrantClient
    if not SETTINGS.qdrant_url:
        return QdrantClient(location=":memory:")
    return QdrantClient(url=SETTINGS.qdrant_url, api_key=SETTINGS.qdrant_api_key or None, timeout=30)


def index_policies(recreate=False):  # pragma: no cover - needs Qdrant
    """Chunk knowledge/*.md and upsert into Qdrant with a dense and a sparse (BM25) vector per chunk."""
    from qdrant_client import models

    client, name = _qdrant(), SETTINGS.qdrant_collection
    if recreate and client.collection_exists(name):
        client.delete_collection(name)
    if not client.collection_exists(name):
        client.create_collection(
            name,
            vectors_config={"dense": models.VectorParams(size=384, distance=models.Distance.COSINE)},
            sparse_vectors_config={"bm25": models.SparseVectorParams(modifier=models.Modifier.IDF)},
        )
    chunks = load_chunks()
    points = []
    for i, c in enumerate(chunks):
        text = c["title"] + ": " + c["text"]
        points.append(models.PointStruct(
            id=i,
            vector={"dense": models.Document(text=text, model=DENSE_MODEL),
                    "bm25": models.Document(text=text, model=SPARSE_MODEL)},
            payload=c,
        ))
    client.upsert(name, points=points)
    return len(points)


@lru_cache(maxsize=1)
def _ensure_index():  # pragma: no cover - needs Qdrant
    """Re-index once per app start, so an edit to knowledge/*.md is never served from an old collection."""
    return index_policies(recreate=True)


def _live_search(query, k):  # pragma: no cover - needs Qdrant
    from qdrant_client import models

    client, name = _qdrant(), SETTINGS.qdrant_collection
    _ensure_index()
    res = client.query_points(
        name,
        prefetch=[
            models.Prefetch(query=models.Document(text=query, model=DENSE_MODEL), using="dense", limit=10),
            models.Prefetch(query=models.Document(text=query, model=SPARSE_MODEL), using="bm25", limit=10),
        ],
        query=models.FusionQuery(fusion=models.Fusion.RRF),  # hybrid: dense + BM25 fused with RRF
        limit=k,
        with_payload=True,
    )
    return [dict(p.payload, score=round(p.score, 3)) for p in res.points]


@traceable(name="search_policy", run_type="retriever")
def search_policy(query, k=3):
    if SETTINGS.live:
        hits = _live_search(query, k)
        LAST_SOURCE.update(source="qdrant-cloud" if SETTINGS.qdrant_url else "qdrant-in-memory", error=None)
        return hits
    LAST_SOURCE.update(source="bm25-mock", error=None)
    return _mock_search(query, k)
