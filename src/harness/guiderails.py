"""Test-mode budget and kill switch. No real money moves here."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from harness.config import Settings


class KillSwitch(RuntimeError):
    pass


class BudgetExceeded(RuntimeError):
    pass


class Guiderails:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.root = settings.repo_root / "guiderails"
        self.root.mkdir(parents=True, exist_ok=True)
        self.kill_file = self.root / "KILL"
        self.spend_file = self.root / "spend.json"

    def check(self) -> None:
        if self.kill_file.exists():
            raise KillSwitch("guiderails/KILL is present")
        spent = self.spent()
        if spent >= self.settings.budget_usd:
            raise BudgetExceeded(f"spent {spent} of budget {self.settings.budget_usd}")

    def spent(self) -> Decimal:
        if not self.spend_file.exists():
            return Decimal("0")
        raw = self.spend_file.read_text(encoding="utf-8").strip() or "0"
        return Decimal(raw)

    def add_spend(self, amount: Decimal) -> Decimal:
        total = self.spent() + amount
        self.spend_file.write_text(str(total), encoding="utf-8")
        return total
