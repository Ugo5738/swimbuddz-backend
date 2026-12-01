"""Per-tenant Knowledge Base (Layer 1 — Hybrid Lexical + Semantic RAG).

Supports:
- Heading-aware Markdown chunking (`sa_knowledge_docs` -> `sa_knowledge_chunks`)
- Safe SSRF-checked website URL ingestion (HTML -> clean readable Markdown/text)
- Hybrid retrieval combining BM25-style lexical token + phrase scoring with
  optional dense embeddings (`embedding_json` computed via `runner.py`) so it
  works identically on Postgres and SQLite with zero external DB extensions.
"""

from __future__ import annotations

import ipaddress
import math
import re
import socket
import uuid
from html.parser import HTMLParser
from typing import Any, Optional
from urllib.parse import urlparse

import httpx
from libs.common.logging import get_logger
from services.sales_agent_service.models import KnowledgeChunk, KnowledgeDoc
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

logger = get_logger(__name__)

_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "can",
        "do",
        "for",
        "from",
        "get",
        "have",
        "how",
        "i",
        "in",
        "is",
        "it",
        "me",
        "my",
        "of",
        "on",
        "or",
        "our",
        "that",
        "the",
        "their",
        "there",
        "they",
        "this",
        "to",
        "us",
        "we",
        "what",
        "when",
        "where",
        "which",
        "who",
        "with",
        "you",
        "your",
    }
)


def _tokenize(text: str) -> list[str]:
    return [
        tok
        for tok in re.findall(r"[a-z0-9]+", (text or "").lower())
        if len(tok) > 1 and tok not in _STOPWORDS
    ]


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


def chunk_markdown(
    content_markdown: str, *, max_chars: int = 850, overlap_chars: int = 120
) -> list[dict[str, Any]]:
    """Split Markdown content into clean heading-aware chunks."""
    text = (content_markdown or "").strip()
    if not text:
        return []

    sections: list[tuple[Optional[str], list[str]]] = []
    current_heading: Optional[str] = None
    current_lines: list[str] = []

    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            if current_lines:
                sections.append((current_heading, current_lines))
                current_lines = []
            current_heading = stripped.lstrip("#").strip()[:240] or None
        else:
            current_lines.append(line)
    if current_lines or current_heading:
        sections.append((current_heading, current_lines))

    chunks: list[dict[str, Any]] = []
    for heading, lines in sections:
        body = "\n".join(lines).strip()
        if not body and heading:
            body = heading
        if not body:
            continue

        paragraphs = [p.strip() for p in re.split(r"\n\s*\n", body) if p.strip()]
        buf = ""
        for para in paragraphs:
            candidate = f"{buf}\n\n{para}".strip() if buf else para
            if len(candidate) <= max_chars:
                buf = candidate
                continue
            if buf:
                chunks.append(
                    {
                        "heading": heading,
                        "content_text": buf,
                        "token_count": max(1, len(buf.split())),
                    }
                )
            if len(para) <= max_chars:
                tail = buf[-overlap_chars:].strip() if buf and overlap_chars > 0 else ""
                buf = f"{tail}\n\n{para}".strip() if tail else para
            else:
                # Hard-slice very long paragraphs safely
                step = max(200, max_chars - overlap_chars)
                for start in range(0, len(para), step):
                    piece = para[start : start + max_chars].strip()
                    if piece:
                        chunks.append(
                            {
                                "heading": heading,
                                "content_text": piece,
                                "token_count": max(1, len(piece.split())),
                            }
                        )
                buf = ""
        if buf:
            chunks.append(
                {
                    "heading": heading,
                    "content_text": buf,
                    "token_count": max(1, len(buf.split())),
                }
            )
    return chunks


class _HtmlToTextParser(HTMLParser):
    """Dependency-free HTML -> clean readable text extractor for URL KB imports."""

    _SKIP_TAGS = frozenset({"script", "style", "noscript", "svg", "nav", "footer"})
    _BLOCK_TAGS = frozenset(
        {"p", "div", "section", "article", "li", "h1", "h2", "h3", "h4", "br", "tr"}
    )

    def __init__(self) -> None:
        super().__init__()
        self._skip_depth = 0
        self._in_title = False
        self.title_parts: list[str] = []
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        low = tag.lower()
        if low in self._SKIP_TAGS:
            self._skip_depth += 1
        elif low == "title":
            self._in_title = True
        elif low in {"h1", "h2", "h3"} and self._skip_depth == 0:
            self.parts.append("\n\n## ")
        elif low == "li" and self._skip_depth == 0:
            self.parts.append("\n- ")
        elif low in self._BLOCK_TAGS and self._skip_depth == 0:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        low = tag.lower()
        if low in self._SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
        elif low == "title":
            self._in_title = False
        elif low in self._BLOCK_TAGS and self._skip_depth == 0:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0:
            return
        cleaned = " ".join(data.split())
        if not cleaned:
            return
        if self._in_title:
            self.title_parts.append(cleaned)
        else:
            self.parts.append(cleaned + " ")


def _validate_public_http_url(url: str) -> str:
    """Reject non-http(s), localhost, and private/internal IPs to prevent SSRF."""
    cleaned = (url or "").strip()
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("URL must be a valid public http:// or https:// address.")
    host = parsed.hostname.lower()
    if host in {"localhost", "127.0.0.1", "0.0.0.0", "::1"} or host.endswith(".local"):
        raise ValueError("Private or localhost URLs are not permitted for KB import.")
    try:
        infos = socket.getaddrinfo(
            host, parsed.port or (443 if parsed.scheme == "https" else 80)
        )
    except socket.gaierror as exc:
        raise ValueError(f"Could not resolve hostname '{host}'.") from exc
    for info in infos:
        ip_str = info[4][0]
        ip_obj = ipaddress.ip_address(ip_str)
        if (
            ip_obj.is_private
            or ip_obj.is_loopback
            or ip_obj.is_link_local
            or ip_obj.is_multicast
            or ip_obj.is_reserved
        ):
            raise ValueError(
                "URL resolves to a private/internal network address and cannot be imported."
            )
    return cleaned


async def _optional_embeddings(texts: list[str]) -> list[Optional[list[float]]]:
    """Compute optional dense embeddings via the allowlisted `runner` adapter."""
    if not texts:
        return []
    try:
        from services.sales_agent_service.services.runner import compute_text_embeddings

        return await compute_text_embeddings(texts)
    except Exception as exc:
        logger.debug("Optional KB embeddings skipped: %s", exc)
        return [None for _ in texts]


async def _rebuild_doc_chunks(
    db: AsyncSession, doc: KnowledgeDoc, *, compute_embeddings: bool = True
) -> int:
    await db.execute(delete(KnowledgeChunk).where(KnowledgeChunk.doc_id == doc.id))
    pieces = chunk_markdown(doc.content_markdown)
    embeddings = (
        await _optional_embeddings(
            [
                f"{doc.title}\n{p['heading'] or ''}\n{p['content_text']}".strip()
                for p in pieces
            ]
        )
        if compute_embeddings and pieces
        else [None for _ in pieces]
    )
    for idx, piece in enumerate(pieces):
        db.add(
            KnowledgeChunk(
                tenant_id=doc.tenant_id,
                doc_id=doc.id,
                chunk_index=idx,
                heading=piece["heading"],
                content_text=piece["content_text"],
                token_count=piece["token_count"],
                embedding_json=embeddings[idx] if idx < len(embeddings) else None,
            )
        )
    doc.chunk_count = len(pieces)
    await db.flush()
    return len(pieces)


async def create_knowledge_doc(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    title: str,
    content_markdown: str,
    category: str = "general",
    source_type: str = "markdown",
    source_url: Optional[str] = None,
    created_by: Optional[str] = None,
    compute_embeddings: bool = True,
) -> KnowledgeDoc:
    doc = KnowledgeDoc(
        tenant_id=tenant_id,
        title=title.strip()[:200],
        category=(category or "general").strip().lower()[:64],
        source_type=(source_type or "markdown").strip().lower()[:32],
        source_url=source_url.strip()[:1000] if source_url else None,
        content_markdown=content_markdown.strip(),
        is_active=True,
        created_by=created_by,
    )
    db.add(doc)
    await db.flush()
    await _rebuild_doc_chunks(db, doc, compute_embeddings=compute_embeddings)
    return doc


async def update_knowledge_doc(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    doc_id: uuid.UUID,
    title: Optional[str] = None,
    category: Optional[str] = None,
    content_markdown: Optional[str] = None,
    is_active: Optional[bool] = None,
    compute_embeddings: bool = True,
) -> KnowledgeDoc:
    doc = await db.scalar(
        select(KnowledgeDoc).where(
            KnowledgeDoc.id == doc_id, KnowledgeDoc.tenant_id == tenant_id
        )
    )
    if doc is None:
        raise ValueError("Knowledge document not found")
    if title is not None:
        doc.title = title.strip()[:200]
    if category is not None:
        doc.category = category.strip().lower()[:64]
    if is_active is not None:
        doc.is_active = is_active
    if content_markdown is not None:
        doc.content_markdown = content_markdown.strip()
        await _rebuild_doc_chunks(db, doc, compute_embeddings=compute_embeddings)
    await db.flush()
    return doc


async def delete_knowledge_doc(
    db: AsyncSession, *, tenant_id: uuid.UUID, doc_id: uuid.UUID
) -> bool:
    doc = await db.scalar(
        select(KnowledgeDoc).where(
            KnowledgeDoc.id == doc_id, KnowledgeDoc.tenant_id == tenant_id
        )
    )
    if doc is None:
        return False
    await db.execute(delete(KnowledgeChunk).where(KnowledgeChunk.doc_id == doc.id))
    await db.execute(delete(KnowledgeDoc).where(KnowledgeDoc.id == doc.id))
    await db.flush()
    return True


async def ingest_url_into_kb(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    url: str,
    title: Optional[str] = None,
    category: str = "website",
    created_by: Optional[str] = None,
    compute_embeddings: bool = True,
) -> KnowledgeDoc:
    """Fetch a public webpage safely, extract clean text, and index it into the KB."""
    safe_url = _validate_public_http_url(url)
    async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
        resp = await client.get(
            safe_url,
            headers={
                "User-Agent": "SwimBuddzSalesAgentKB/2.0 (+https://swimbuddz.com)"
            },
        )
        if resp.status_code >= 400:
            raise ValueError(f"Failed to fetch URL (HTTP {resp.status_code}).")
        raw_text = resp.text[:250_000]

    ctype = (resp.headers.get("content-type") or "").lower()
    extracted_title = title
    if "html" in ctype or "<html" in raw_text[:500].lower():
        parser = _HtmlToTextParser()
        parser.feed(raw_text)
        if not extracted_title and parser.title_parts:
            extracted_title = " ".join(parser.title_parts).strip()
        cleaned = re.sub(r"\n{3,}", "\n\n", "".join(parser.parts)).strip()
    else:
        cleaned = raw_text.strip()

    if len(cleaned) < 20:
        raise ValueError("Fetched page contained too little readable text to index.")

    final_title = (extracted_title or urlparse(safe_url).netloc)[:200]
    return await create_knowledge_doc(
        db,
        tenant_id=tenant_id,
        title=final_title,
        content_markdown=cleaned[:60_000],
        category=category or "website",
        source_type="url",
        source_url=safe_url,
        created_by=created_by,
        compute_embeddings=compute_embeddings,
    )


async def search_knowledge_base(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    query: str,
    category: Optional[str] = None,
    limit: int = 5,
    use_embeddings: bool = True,
) -> list[dict[str, Any]]:
    """Hybrid lexical + optional semantic search over a tenant's active Knowledge Base."""
    q = (query or "").strip()
    if not q:
        return []

    doc_stmt = select(KnowledgeDoc).where(
        KnowledgeDoc.tenant_id == tenant_id,
        KnowledgeDoc.is_active.is_(True),
    )
    if category and category.strip():
        doc_stmt = doc_stmt.where(KnowledgeDoc.category == category.strip().lower())
    docs = {d.id: d for d in (await db.scalars(doc_stmt)).all()}
    if not docs:
        return []

    chunks = list(
        (
            await db.scalars(
                select(KnowledgeChunk).where(
                    KnowledgeChunk.tenant_id == tenant_id,
                    KnowledgeChunk.doc_id.in_(list(docs.keys())),
                )
            )
        ).all()
    )
    if not chunks:
        return []

    q_tokens = _tokenize(q)
    q_token_set = set(q_tokens)
    q_low = q.lower()

    # Optional query embedding only if at least one chunk actually has an embedding
    q_emb: Optional[list[float]] = None
    if use_embeddings and any(c.embedding_json for c in chunks):
        embs = await _optional_embeddings([q])
        q_emb = embs[0] if embs else None

    # Compute document frequency for lightweight IDF weighting
    doc_freq: dict[str, int] = {}
    chunk_tokens_map: dict[uuid.UUID, list[str]] = {}
    for ch in chunks:
        doc = docs[ch.doc_id]
        combined = f"{doc.title} {ch.heading or ''} {ch.content_text}"
        toks = _tokenize(combined)
        chunk_tokens_map[ch.id] = toks
        for tok in set(toks):
            doc_freq[tok] = doc_freq.get(tok, 0) + 1

    total_chunks = max(1, len(chunks))
    scored: list[tuple[float, KnowledgeChunk, KnowledgeDoc]] = []

    for ch in chunks:
        doc = docs[ch.doc_id]
        toks = chunk_tokens_map[ch.id]
        tok_counts: dict[str, int] = {}
        for t in toks:
            tok_counts[t] = tok_counts.get(t, 0) + 1

        lexical = 0.0
        matched_terms = 0
        for qt in q_token_set:
            tf = tok_counts.get(qt, 0)
            if tf > 0:
                matched_terms += 1
                idf = math.log(1.0 + (total_chunks / (1.0 + doc_freq.get(qt, 1))))
                lexical += (1.0 + math.log(tf)) * idf

        # Normalize lexical score to ~0..1 range and reward exact phrase / heading hits
        coverage = matched_terms / max(1, len(q_token_set)) if q_token_set else 0.0
        phrase_bonus = (
            0.25
            if (len(q_low) >= 4 and q_low in ch.content_text.lower())
            else (
                0.15
                if (ch.heading and any(qt in ch.heading.lower() for qt in q_token_set))
                else 0.0
            )
        )
        lex_norm = (
            min(1.0, (lexical / max(1.0, len(q_token_set) * 1.4))) * 0.65
            + (coverage * 0.35)
            + phrase_bonus
        )

        sem_score = 0.0
        if q_emb and ch.embedding_json:
            sem_score = max(0.0, _cosine_similarity(q_emb, ch.embedding_json))

        final_score = (0.55 * sem_score + 0.45 * lex_norm) if q_emb else lex_norm
        if final_score > 0.05:
            scored.append((final_score, ch, doc))

    scored.sort(key=lambda item: item[0], reverse=True)
    results: list[dict[str, Any]] = []
    for score, ch, doc in scored[: max(1, min(limit, 10))]:
        results.append(
            {
                "doc_id": str(doc.id),
                "title": doc.title,
                "category": doc.category,
                "heading": ch.heading,
                "source_url": doc.source_url,
                "excerpt": ch.content_text[:900],
                "score": round(float(score), 3),
            }
        )
    return results
