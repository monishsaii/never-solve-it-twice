"""Shared helpers for agents: normalizing Meko search hits, formatting context."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class Hit:
    id: str
    text: str
    source: str  # "memory" | "knowledge_base" | "conversation" | ...
    score: float = 0.0
    metadata: dict = field(default_factory=dict)


def normalize_hits(res: Any, default_source: str = "unknown") -> list[Hit]:
    """Meko returns slightly different shapes per tool; flatten into a list of Hit."""
    if res is None:
        return []
    if isinstance(res, str):
        return [Hit(id="", text=res, source=default_source)] if res.strip() else []
    if isinstance(res, dict):
        for key in ("results", "data", "items", "memories", "hits", "chunks", "documents"):
            if key in res and isinstance(res[key], (list, dict)):
                return normalize_hits(res[key], res.get("source", default_source))
        # dict of source -> list
        lists = {k: v for k, v in res.items() if isinstance(v, list)}
        if lists:
            out: list[Hit] = []
            for k, v in lists.items():
                out.extend(normalize_hits(v, k))
            return out
        return [_hit(res, default_source)]
    if isinstance(res, list):
        return [_hit(r, default_source) for r in res if r]
    return []


def _hit(r: Any, default_source: str) -> Hit:
    if isinstance(r, str):
        return Hit(id="", text=r, source=default_source)
    text = (r.get("memory") or r.get("text") or r.get("chunk_text") or r.get("content") or r.get("chunk")
            or r.get("snippet")
            or r.get("output") or "")
    src = str(r.get("source") or r.get("type") or r.get("kind") or default_source).lower()
    if "memor" in src or "learning" in src:
        src = "memory"
    elif "knowledge" in src or "document" in src or src == "kb":
        src = "knowledge_base"
    # knowledgebase_search puts provenance in metadata_filters (source=memory for promoted memories)
    meta = r.get("metadata") or r.get("metadata_filters") or {}
    if isinstance(meta, str):
        meta = {"raw": meta}
    return Hit(
        id=str(r.get("id") or r.get("memory_id") or r.get("document_id") or ""),
        text=str(text),
        source=src,
        score=float(r.get("score") or r.get("rerank_score") or r.get("relevance") or r.get("similarity") or 0.0),
        metadata=meta,
    )


def fmt_hits(hits: list[Hit], limit_chars: int = 700) -> str:
    if not hits:
        return "(none)"
    lines = []
    for h in hits:
        t = h.text.strip().replace("\n", " ")
        lines.append(f"[{h.id or '-'}] ({h.source}) {t[:limit_chars]}")
    return "\n".join(lines)


def ticket_text(t: dict) -> str:
    return (f"Ticket {t['ticket_id']} via {t['channel']} from {t['company']} (account {t['account_id']}):\n"
            f"{t['body']}")


def unit_interval(v):
    """Small models sometimes answer 95 instead of 0.95 — normalize percentages to [0,1]."""
    try:
        v = float(v)
    except (TypeError, ValueError):
        return 0.0
    if v > 1:
        v = v / 100 if v <= 100 else 1.0
    return max(0.0, v)
