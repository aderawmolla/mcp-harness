"""Map each stage to a coding harness and a model, and record why."""

from __future__ import annotations

import shutil
from typing import Any

from harness.config import Settings


def registered_harnesses() -> list[str]:
    names = ["template"]
    if shutil.which("claude"):
        names.append("claude")
    if shutil.which("codex"):
        names.append("codex")
    names.append("model-api")
    names.append("examiner")
    return names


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
        if "claude" in present:
            return {
                "harness": "claude",
                "model": settings.builder_model,
                "why": "claude is on PATH, so implement is offered to that CLI first.",
            }
        if "codex" in present:
            return {
                "harness": "codex",
                "model": settings.builder_model,
                "why": "codex is on PATH and claude is not.",
            }
        if has_key:
            return {
                "harness": "template",
                "model": settings.builder_model,
                "why": (
                    "A model key is set, but money and status stay in the template. "
                    "The model may only extract the mold. It does not write the payment code."
                ),
            }
        return {
            "harness": "template",
            "model": "none",
            "why": (
                "claude and codex are not on PATH and SIMHOURS_MODEL_API_KEY is empty. "
                "The product is materialised from templates/app_base and the mold."
            ),
        }
    if has_key:
        return {
            "harness": "model-api",
            "model": settings.builder_model,
            "why": f"{stage} can call the model API because SIMHOURS_MODEL_API_KEY is set.",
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
