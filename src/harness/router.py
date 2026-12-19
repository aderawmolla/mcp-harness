"""Map each stage to a coding harness and a model, and record why."""

from __future__ import annotations

import shutil
from typing import Any

from harness.config import Settings

_HARNESS_NAMES: list[str] | None = None


def registered_harnesses() -> list[str]:
    global _HARNESS_NAMES
    if _HARNESS_NAMES is None:
        names = ["template"]
        if shutil.which("claude"):
            names.append("claude")
        if shutil.which("codex"):
            names.append("codex")
        names.append("model-api")
        names.append("examiner")
        _HARNESS_NAMES = names
    return list(_HARNESS_NAMES)


def registered_models(settings: Settings) -> list[str]:
    return [settings.builder_model, settings.examiner_model]


def available() -> dict[str, str]:
    found = {
        "template": "Copy templates/app_base and the mold into the product repo.",
    }
    if shutil.which("claude"):
        found["claude"] = "Claude Code CLI is on PATH."
    if shutil.which("codex"):
        found["codex"] = "Codex CLI is on PATH."
    return found


def route_stage(stage: str, settings: Settings) -> dict[str, str]:
    """Return harness, model, and why. Evaluate never uses the builder model."""
    present = available()
    has_key = bool(settings.model_api_key)
    if stage == "evaluate":
        model = settings.examiner_model
        why = (
            "Release checks run in checks-private on the examiner model slot. "
            "The builder model is not used, and builder code is not an input."
        )
        if model == settings.builder_model:
            why += " The configured names match; the examiner still does not read builder code."
        return {"harness": "examiner", "model": model, "why": why}
    if stage == "implement":
        extra = ""
        if "claude" in present or "codex" in present or has_key:
            extra = " A CLI or a model key may be present. This build does not call either."
        return {
            "harness": "template",
            "model": "none",
            "why": (
                "The product is materialised from templates/app_base and the mold."
                + extra
            ),
        }
    if has_key:
        return {
            "harness": "template",
            "model": "none",
            "why": (
                f"{stage} is a deterministic summary of the mold. "
                "SIMHOURS_MODEL_API_KEY is set, and this build does not call it."
            ),
        }
    return {
        "harness": "template",
        "model": "none",
        "why": f"{stage} is a deterministic summary of the mold because no model key is set.",
    }


def routing_row(stage: str, settings: Settings) -> dict[str, Any]:
    decision = route_stage(stage, settings)
    decision["stage"] = stage
    return decision
