"""Lightweight RAG helper for CampusAdminAgent.

- Loads a PDF (from env RAG_PDF_PATH or backend/faq.pdf if present)
- Splits into passages
- Builds a TF-IDF vector index in-memory
- Provides a simple similarity search

Dependencies: pypdf, scikit-learn
"""
from __future__ import annotations
import os
from pathlib import Path
from typing import List, Tuple

from pypdf import PdfReader
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity


class _RAGIndex:
    def __init__(self, texts: List[str]):
        self.texts = texts
        self.vectorizer = TfidfVectorizer(stop_words="english")
        self.matrix = self.vectorizer.fit_transform(texts)

    def search(self, query: str, k: int = 3) -> List[Tuple[str, float]]:
        if not query or not self.texts:
            return []
        qv = self.vectorizer.transform([query])
        sims = cosine_similarity(qv, self.matrix)[0]
        pairs = list(zip(self.texts, sims))
        pairs.sort(key=lambda x: x[1], reverse=True)
        return pairs[:k]


_index: _RAGIndex | None = None
_loaded_path: str | None = None


def _default_pdf_path() -> Path:
    # Prefer env var RAG_PDF_PATH; else use backend/faq.pdf if exists
    env = os.getenv("RAG_PDF_PATH")
    if env:
        return Path(env)
    local = Path(__file__).resolve().parent / "faq.pdf"
    return local


def _extract_pdf_texts(pdf_path: Path) -> List[str]:
    if not pdf_path.exists():
        return []
    reader = PdfReader(str(pdf_path))
    chunks: List[str] = []
    for page in reader.pages:
        txt = page.extract_text() or ""
        # Split page text into paragraphs for better granularity
        for para in txt.split("\n\n"):
            p = para.strip()
            if len(p) >= 50:
                chunks.append(p)
    return chunks


def ensure_index() -> Tuple[bool, str]:
    """Load or reuse the global index. Returns (ok, message)."""
    global _index, _loaded_path
    pdf_path = _default_pdf_path()
    try:
        if _index is None or _loaded_path != str(pdf_path):
            texts = _extract_pdf_texts(pdf_path)
            if not texts:
                _index = None
                _loaded_path = None
                return False, f"RAG PDF not found or empty at {pdf_path}"
            _index = _RAGIndex(texts)
            _loaded_path = str(pdf_path)
        return True, f"RAG index ready from {pdf_path}"
    except Exception as e:
        _index = None
        _loaded_path = None
        return False, f"Failed to build RAG index: {e}"


def rag_search(query: str, k: int = 3) -> List[Tuple[str, float]]:
    ok, _ = ensure_index()
    if not ok or _index is None:
        return []
    return _index.search(query, k=k)
