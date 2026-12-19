"""Process configuration. Environment variables only."""

from __future__ import annotations

import os
from decimal import Decimal
from pathlib import Path

from pydantic import BaseModel, Field


def _flag(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


class Settings(BaseModel):
    port: int = 8080
    signing_secret: str = ""
    database_path: Path = Path("data/harness.db")
    ledger_dir: Path = Path("ledger")
    deliveries_dir: Path = Path("deliveries")
    conversations_dir: Path = Path("conversations")
    workdir: Path = Path("data/work")
    git_remote: str = ""
    public_base_url: str = ""
    model_openai_base_url: str = ""
    model_anthropic_base_url: str = ""
    model_api_key: str = ""
    budget_usd: Decimal = Decimal("2")
    builder_model: str = "builder"
    examiner_model: str = "examiner"
    auto_run: bool = True
    friday_guard: bool = True
    product_commit_not_before: str = "2026-12-18T06:00:00+00:00"
    relay_url: str = ""
    relay_key: str = ""
    harness_name: str = "verified-delivery-harness"
    harness_version: str = "0.1.0"
    contract_version: str = "1"
    ask_budget: int = 60
    ask_initial_cap: int = 50
    tool_timeout_s: float = 3.0
    tool_max_attempts: int = 4
    skew_seconds: int = 300
    deliver_summary_max: int = 2000
    repo_root: Path = Field(default_factory=lambda: Path(__file__).resolve().parents[2])

    @classmethod
    def from_env(cls) -> "Settings":
        root = Path(__file__).resolve().parents[2]
        budget = os.environ.get("SIMHOURS_BUDGET_USD", "2") or "2"
        return cls(
            port=int(os.environ.get("PORT", "8080")),
            signing_secret=os.environ.get("HARNESS_SIGNING_SECRET", ""),
            database_path=Path(os.environ.get("HARNESS_DATABASE", "data/harness.db")),
            ledger_dir=Path(os.environ.get("HARNESS_LEDGER_DIR", "ledger")),
            deliveries_dir=Path(os.environ.get("HARNESS_DELIVERIES_DIR", "deliveries")),
            conversations_dir=Path(os.environ.get("HARNESS_CONVERSATIONS_DIR", "conversations")),
            workdir=Path(os.environ.get("SIMHOURS_WORKDIR", "data/work")),
            git_remote=os.environ.get("SIMHOURS_GIT_REMOTE", ""),
            public_base_url=os.environ.get("HARNESS_PUBLIC_BASE_URL", ""),
            model_openai_base_url=os.environ.get("SIMHOURS_MODEL_OPENAI_BASE_URL", ""),
            model_anthropic_base_url=os.environ.get("SIMHOURS_MODEL_ANTHROPIC_BASE_URL", ""),
            model_api_key=os.environ.get("SIMHOURS_MODEL_API_KEY", ""),
            budget_usd=Decimal(budget),
            builder_model=os.environ.get("SIMHOURS_BUILDER_MODEL", "builder"),
            examiner_model=os.environ.get("SIMHOURS_EXAMINER_MODEL", "examiner"),
            auto_run=_flag("HARNESS_AUTO_RUN", True),
            friday_guard=_flag("HARNESS_FRIDAY_GUARD", True),
            product_commit_not_before=os.environ.get(
                "HARNESS_PRODUCT_COMMIT_NOT_BEFORE", "2026-12-18T06:00:00+00:00"
            ),
            relay_url=os.environ.get("SIMHOURS_RELAY_URL") or os.environ.get("SIM_HOURS_RELAY_URL", ""),
            relay_key=os.environ.get("SIMHOURS_RELAY_KEY") or os.environ.get("SIM_HOURS_RELAY_KEY", ""),
            repo_root=root,
        )


def get_settings() -> Settings:
    return Settings.from_env()
