"""DEV ONLY: in-process stand-in for Meko so the agent loop can be tested without network/quota.

Naive keyword-overlap retrieval. Not used for reported results.
"""
from __future__ import annotations

import re
import uuid
from collections import Counter

from .config import DATA


def _tok(s: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9_]+", s.lower()) if len(w) > 2}


class OfflineMeko:
    def __init__(self):
        self.calls: Counter[str] = Counter()
        self.memories: list[dict] = []
        self.kb: list[dict] = []
        for p in sorted((DATA / "kb").glob("*.md")):
            for sec in p.read_text(encoding="utf-8").split("\n## ")[1:]:
                self.kb.append({"id": f"{p.stem}#{len(self.kb)}", "text": "## " + sec, "source": "knowledge_base"})

    def _rank(self, items, query, limit):
        q = _tok(query)
        scored = sorted(((len(q & _tok(i["text"])) / (len(q) or 1), i) for i in items), key=lambda x: -x[0])
        return [dict(i, score=round(s, 3)) for s, i in scored[:limit] if s > 0.15]

    def context_search(self, query, limit=5, **_):
        self.calls["context_search"] += 1
        return {"results": self._rank(self.memories, query, 3) + self._rank(self.kb, query, 3)}

    def kb_search(self, query, limit=3, **_):
        self.calls["knowledgebase_search"] += 1
        # drop the steering prefixes the desk adds for Meko's hybrid search; they'd only dilute keyword overlap
        query = re.sub(r"^(Parcelly Runbook section:|RESOLVED SUPPORT ISSUE Run: \S+)\s*", "", query)
        return {"results": self._rank(self.kb, query, limit)}

    def memory_add(self, text, agent_id, metadata=None, **_):
        self.calls["memory_add"] += 1
        m = {"id": "mem_" + uuid.uuid4().hex[:8], "text": text, "source": "memory", "metadata": metadata or {}}
        self.memories.append(m)
        return {"results": [m]}

    def memory_promote(self, memory_ids, **_):
        self.calls["memory_promote"] += 1
        # like Meko: promoted memories move into the datapack's shared knowledge
        moved = [m for m in self.memories if m["id"] in memory_ids]
        self.kb.extend(dict(m, source="knowledge_base") for m in moved)
        self.memories = [m for m in self.memories if m["id"] not in memory_ids]
        return {"inserted_ids": memory_ids}

    def conversation_create(self, **_):
        return {"id": "conv_" + uuid.uuid4().hex[:8]}

    def conversation_add_message(self, **_):
        return {"id": "msg"}

    def conversation_update(self, **_):
        return {}

    def track_token_usage(self, **_):
        return {}

    def close(self):
        pass
