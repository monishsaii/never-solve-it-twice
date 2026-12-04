"""Thin synchronous client for Meko (MCP for context/memory/conversations, REST for datapacks/KB).

Meko has no Python SDK, so we speak MCP over streamable HTTP with the official `mcp` client.
A private asyncio loop runs in a daemon thread so agents can call Meko synchronously.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import threading
import time
from collections import Counter
from concurrent.futures import Future
from pathlib import Path
from typing import Any

import anyio
import httpx
from mcp import ClientSession
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

from .config import USER_AGENT, settings

# Tools that count against Meko free-tier meters.
METERED = {
    "context_search", "memory_search", "knowledgebase_search", "memory_add",
    "conversation_add_message",
}


# Tools that do NOT need a conversation_id.
NO_CONV = {"conversation_create", "conversation_list", "datapack_list", "datapack_search", "datapack_create"}


class MekoBudgetExceeded(RuntimeError):
    pass


# Transport failures after which a fresh MCP session is worth one retry (long runs: the server closes idle
# streamable-HTTP sessions). Tool-level errors are not retried.
_TRANSPORT_ERRORS = (anyio.ClosedResourceError, anyio.BrokenResourceError, anyio.EndOfStream,
                     httpx.TransportError, ConnectionError)


def _is_transport_error(e: BaseException) -> bool:
    if isinstance(e, _TRANSPORT_ERRORS):
        return True
    msg = str(e).lower()  # the mcp client sometimes wraps these in a generic error
    return "session terminated" in msg or "connection closed" in msg or "closed resource" in msg


class MekoClient:
    def __init__(self, datapack_id: str | None = None, budget: int | None = None):
        settings.require_meko()
        self.headers = {"Authorization": f"Bearer {settings.meko_api_key}", "User-Agent": USER_AGENT}
        self.datapack_id = datapack_id
        self.budget = budget if budget is not None else settings.meko_call_budget
        self.calls: Counter[str] = Counter()
        self.latency_ms: Counter[str] = Counter()
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, daemon=True)
        self._thread.start()
        self._session: ClientSession | None = None
        self._stack = None
        self._run(self._connect())

    # ------------------------------------------------------------------ plumbing
    def _run(self, coro) -> Any:
        fut: Future = asyncio.run_coroutine_threadsafe(coro, self._loop)
        return fut.result(timeout=120)

    async def _connect(self) -> None:
        from contextlib import AsyncExitStack

        self._stack = AsyncExitStack()
        http = create_mcp_http_client(headers=self.headers)
        await self._stack.enter_async_context(http)
        read, write, *_ = await self._stack.enter_async_context(
            streamable_http_client(settings.meko_mcp_url, http_client=http)
        )
        self._session = await self._stack.enter_async_context(ClientSession(read, write))
        await self._session.initialize()

    def _reconnect(self) -> None:
        old = self._stack
        self._stack = self._session = None
        if old is not None:
            try:
                self._run(old.aclose())
            except Exception:
                pass
        self._run(self._connect())
        self.reconnects = getattr(self, "reconnects", 0) + 1

    def close(self) -> None:
        if self._stack is not None:
            try:
                self._run(self._stack.aclose())
            except Exception:
                pass
        self._loop.call_soon_threadsafe(self._loop.stop)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def admin_conversation(self) -> str:
        """Housekeeping calls (setup, reset, listing) need a conversation for trace nesting."""
        if not getattr(self, "_admin_conv", None):
            res = self.call("conversation_create", agent_id="desk-admin", title="desk administration")
            self._admin_conv = (res.get("id") or res.get("conversation_id")) if isinstance(res, dict) else str(res)
        return self._admin_conv

    def list_tools(self) -> list[dict]:
        res = self._run(self._session.list_tools())
        return [{"name": t.name, "description": t.description, "schema": getattr(t, "input_schema", None) or getattr(t, "inputSchema", {})} for t in res.tools]

    def call(self, tool: str, **args: Any) -> Any:
        """Call a Meko MCP tool. Drops None args, injects datapack_id, parses JSON text results."""
        if tool in METERED and sum(self.calls[t] for t in METERED) >= self.budget:
            raise MekoBudgetExceeded(f"Meko call budget {self.budget} reached (free-tier guard)")
        if tool not in NO_CONV and not args.get("conversation_id"):
            args["conversation_id"] = self.admin_conversation()
        if self.datapack_id and "datapack_id" not in args:
            args["datapack_id"] = self.datapack_id
        args = {k: v for k, v in args.items() if v is not None}
        for k in ("metadata", "messages"):  # Meko expects JSON strings here
            if k in args and not isinstance(args[k], str):
                args[k] = json.dumps(args[k], default=str)
        t0 = time.perf_counter()
        try:
            res = self._run(self._session.call_tool(tool, args))
        except Exception as e:
            if not _is_transport_error(e):
                raise
            self._reconnect()
            res = self._run(self._session.call_tool(tool, args))
        self.calls[tool] += 1
        self.latency_ms[tool] += int((time.perf_counter() - t0) * 1000)
        if (getattr(res, "is_error", False) or getattr(res, "isError", False)):
            raise RuntimeError(f"Meko {tool} failed: {_text(res)[:500]}")
        structured = getattr(res, "structured_content", None) or getattr(res, "structuredContent", None)
        if structured:
            # Meko wraps JSON text as {"result": "<json>"}
            if isinstance(structured, dict) and set(structured) == {"result"} and isinstance(structured["result"], str):
                try:
                    return json.loads(structured["result"])
                except json.JSONDecodeError:
                    return structured["result"]
            return structured
        text = _text(res)
        try:
            return json.loads(text)
        except (json.JSONDecodeError, TypeError):
            return text

    # ------------------------------------------------------------------ MCP wrappers
    def context_search(self, query: str, agent_id: str | None = None, limit: int = 5,
                       force_source: str | None = None, conversation_id: str | None = None):
        return self.call("context_search", query=query, agent_id=agent_id, limit=limit,
                         force_source=force_source, conversation_id=conversation_id)

    def memory_search(self, query: str, agent_id: str | None = None, limit: int = 5,
                      conversation_id: str | None = None):
        return self.call("memory_search", query=query, agent_id=agent_id, limit=limit,
                         conversation_id=conversation_id)

    def memory_add(self, text: str, agent_id: str, metadata: dict | None = None,
                   conversation_id: str | None = None, run_id: str | None = None):
        return self.call("memory_add", text=text, agent_id=agent_id, metadata=metadata,
                         conversation_id=conversation_id, run_id=run_id)

    def memory_get_all(self, page_size: int = 100, promoted: bool | None = None, page: int | None = None):
        return self.call("memory_get_all", page_size=page_size, promoted=promoted, page=page)

    def memory_delete_all(self, agent_id: str | None = None):
        return self.call("memory_delete_all", agent_id=agent_id)

    def memory_promote(self, memory_ids: list[str], conversation_id: str | None = None):
        return self.call("memory_promote", memory_ids=memory_ids, conversation_id=conversation_id)

    def kb_search(self, query: str, limit: int = 3, agent_id: str | None = None,
                  conversation_id: str | None = None):
        return self.call("knowledgebase_search", query=query, limit=limit, agent_id=agent_id,
                         conversation_id=conversation_id)

    def conversation_create(self, agent_id: str, title: str, session_id: str | None = None,
                            run_id: str | None = None, metadata: dict | None = None):
        return self.call("conversation_create", agent_id=agent_id, title=title, session_id=session_id,
                         run_id=run_id, metadata=metadata)

    def conversation_add_message(self, conversation_id: str, agent_id: str, input: str, output: str,
                                 reasoning: str | None = None, plan: str | None = None,
                                 metadata: dict | None = None):
        return self.call("conversation_add_message", conversation_id=conversation_id, agent_id=agent_id,
                         input=input, output=output, reasoning=reasoning, plan=plan, metadata=metadata)

    def conversation_update(self, conversation_id: str, agent_id: str | None = None, title: str | None = None,
                            metadata: dict | None = None):
        return self.call("conversation_update", conversation_id=conversation_id, agent_id=agent_id,
                         title=title, metadata=metadata)

    def track_token_usage(self, conversation_id: str, name: str, input_tokens: int, output_tokens: int,
                          model: str, message_id: str | None = None):
        return self.call("track_token_usage", conversation_id=conversation_id, name=name,
                         input_tokens=input_tokens, output_tokens=output_tokens,
                         total_tokens=input_tokens + output_tokens, model=model, message_id=message_id)

    def selflearning_status(self):
        return self.call("selflearning_status")

    # ------------------------------------------------------------------ REST
    def _rest(self) -> httpx.Client:
        return httpx.Client(base_url=settings.meko_api_url, headers=self.headers, timeout=60)

    def ensure_datapack(self, name: str) -> str:
        self._admin_conv = None  # conversations live inside a datapack
        with self._rest() as c:
            r = c.get("/datapacks", params={"limit": 1000})
            r.raise_for_status()
            for dp in _items(r.json()):
                if (dp.get("datapack_name") or dp.get("name")) == name:
                    self.datapack_id = dp.get("id") or dp.get("datapack_id")
                    return self.datapack_id
            r = c.post("/datapacks", json={
                "name": name,
                "description": "Never Solve It Twice — shared support-agent memory (ContextCon Track 02)",
            })
            r.raise_for_status()
            body = r.json()
            body = body.get("data", body)
            self.datapack_id = body.get("id") or body.get("datapack_id")
            return self.datapack_id

    def kb_documents(self) -> list[dict]:
        with self._rest() as c:
            r = c.get(f"/datapacks/{self.datapack_id}/knowledge-bases/documents")
            r.raise_for_status()
            return _items(r.json())

    def kb_upload(self, path: Path) -> dict:
        data = path.read_bytes()
        meta = {
            "filename": path.name,
            "size": len(data),
            "content_hash": hashlib.sha256(data).hexdigest(),
        }
        with self._rest() as c:
            r = c.post(f"/datapacks/{self.datapack_id}/knowledge-bases/upload-url", json=meta)
            r.raise_for_status()
            info = r.json()
            info = info.get("data", info)
            if info.get("already_uploaded"):
                return info
            upload_url = info.get("upload_url") or info.get("url")
            fields = info.get("fields") or {}
            ctype = "text/markdown" if path.suffix == ".md" else "text/plain"
            if fields:  # S3-style presigned POST
                up = httpx.post(upload_url, data=fields, files={"file": (path.name, data, ctype)}, timeout=120)
            else:
                method = (info.get("method") or "PUT").upper()
                up = httpx.request(method, upload_url, content=data, headers={"Content-Type": ctype}, timeout=120)
            up.raise_for_status()
            return info

    def kb_status(self, status_url: str) -> dict:
        with self._rest() as c:
            r = c.get(status_url)
            r.raise_for_status()
            body = r.json()
            return body.get("data", body)

    def promote_rest(self, memory_ids: list[str]) -> dict:
        with self._rest() as c:
            r = c.post("/promote-memories", json={"datapack_id": self.datapack_id, "memory_ids": memory_ids})
            r.raise_for_status()
            return r.json()


def _text(res) -> str:
    parts = []
    for c in getattr(res, "content", []) or []:
        t = getattr(c, "text", None)
        if t:
            parts.append(t)
    return "\n".join(parts)


def _items(body: Any) -> list[dict]:
    """Normalize list responses: {data:[...]}, {data:{items:[...]}}, [...]"""
    if isinstance(body, list):
        return body
    if isinstance(body, dict):
        for key in ("data", "items", "datapacks", "documents", "results", "memories"):
            if key in body:
                return _items(body[key])
    return []
