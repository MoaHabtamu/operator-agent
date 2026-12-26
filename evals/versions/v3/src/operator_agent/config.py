"""Settings, read from the environment. Secrets are named by file, so they never appear in a command line."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _secret(name: str) -> str:
    path = os.getenv(f"{name}_FILE", "").strip()
    if path:
        text = Path(path).expanduser().read_text(encoding="utf-8").strip()
        return text.split("=", 1)[1].strip() if text.startswith(("OPERATOR_", "SIMHOURS_")) and "=" in text else text
    return os.getenv(name, "").strip()


@dataclass
class Config:
    state_dir: Path = field(default_factory=lambda: ROOT / "state")
    registry_dir: Path = field(default_factory=lambda: ROOT / "registry")
    model_base_url: str = "https://openrouter.ai/api/v1"
    model_key: str = field(default="", repr=False)
    budget_usd: float = 150.0  # list price; my four-week run of 36 people came to 85
    relay_url: str = "https://simhours.10academy.org/api/mcp/relay"
    relay_key: str = field(default="", repr=False)
    signing_secret: str = field(default="", repr=False)
    allow_unsigned: bool = False
    repo_url: str = ""
    deliver_budget_s: float = 50.0  # the contract's default deadline is 60 s
    stop_wait_s: float = 8.0  # `stop` has to answer within 15 s
    parallel_tasks: int = 4
    wait_for_limit_s: float = 21600.0  # how long to wait when the Claude subscription's limit is reached; 0 fails at once

    @classmethod
    def from_env(cls) -> "Config":
        return cls(
            state_dir=Path(os.getenv("OPERATOR_STATE_DIR", str(ROOT / "state"))).expanduser().resolve(),
            registry_dir=Path(os.getenv("OPERATOR_REGISTRY_DIR", str(ROOT / "registry"))).expanduser().resolve(),
            model_base_url=os.getenv("OPERATOR_MODEL_BASE_URL", cls.model_base_url).rstrip("/"),
            model_key=_secret("OPERATOR_MODEL_KEY"),
            budget_usd=float(os.getenv("OPERATOR_BUDGET_USD", "150")),
            relay_url=os.getenv("OPERATOR_RELAY_URL", cls.relay_url).rstrip("/"),
            relay_key=_secret("OPERATOR_RELAY_KEY"),
            signing_secret=_secret("OPERATOR_SIGNING_SECRET"),
            allow_unsigned=os.getenv("OPERATOR_ALLOW_UNSIGNED", "") == "1",
            wait_for_limit_s=float(os.getenv("OPERATOR_WAIT_FOR_LIMIT_S", "21600")),
            repo_url=os.getenv("OPERATOR_REPO_URL", ""),
        )
