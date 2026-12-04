"""Runtime configuration loaded from environment / .env."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
RESULTS = ROOT / "results"
load_dotenv(ROOT / ".env")

USER_AGENT = "never-solve-it-twice/0.1 (contextcon-track02)"


@dataclass(frozen=True)
class Settings:
    ollama_host: str = field(default_factory=lambda: os.getenv("OLLAMA_HOST", "http://localhost:11434"))
    ollama_model: str = field(default_factory=lambda: os.getenv("OLLAMA_MODEL", "qwen2.5:7b"))
    meko_api_key: str = field(default_factory=lambda: os.getenv("MEKO_API_KEY", ""))
    meko_mcp_url: str = field(default_factory=lambda: os.getenv("MEKO_MCP_URL", "https://mcp.mekodata.ai/mcp"))
    meko_api_url: str = field(default_factory=lambda: os.getenv("MEKO_API_URL", "https://api.mekodata.ai/api/v1"))
    meko_datapack: str = field(default_factory=lambda: os.getenv("MEKO_DATAPACK", "never-solve-it-twice"))
    meko_call_budget: int = field(default_factory=lambda: int(os.getenv("MEKO_CALL_BUDGET", "400")))

    def require_meko(self) -> None:
        if not self.meko_api_key.startswith("mko_"):
            raise SystemExit("MEKO_API_KEY missing or malformed — copy .env.example to .env and set it.")


settings = Settings()
