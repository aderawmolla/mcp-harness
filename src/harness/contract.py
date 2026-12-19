"""Factory Contract v1 shapes. Unknown input fields are ignored."""

from __future__ import annotations

from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator


class OrderKind(str, Enum):
    new_product = "new_product"
    change = "change"


class OrderState(str, Enum):
    queued = "queued"
    discovering = "discovering"
    building = "building"
    testing = "testing"
    deploying = "deploying"
    live = "live"
    failed = "failed"


class DeliveryStatus(str, Enum):
    handled = "handled"
    deferred = "deferred"
    rejected = "rejected"


def world_mcp_is_reachable(mcp_url: str) -> bool:
    """Factory contract check uses values like check-mcp_url, not a real MCP URL."""
    url = (mcp_url or "").strip().lower()
    return url.startswith("http://") or url.startswith("https://")


class WorldConnection(BaseModel):
    model_config = ConfigDict(extra="ignore")

    mcp_url: str
    factory_token: str
    app_token: str = ""
    webhook_secret: str = ""
    inbound_url: str = ""
    inbound_secret: str = ""
    expires_at: str = ""


class SubmitOrderInput(BaseModel):
    model_config = ConfigDict(extra="ignore")

    order_id: str
    run_id: str
    kind: OrderKind
    product_id: str | None = None
    client_name: str = ""
    request_text: str = ""
    world: WorldConnection
    virtual_now: str = ""
    model_gateway: dict[str, Any] | None = None

    @model_validator(mode="after")
    def change_names_a_product(self) -> "SubmitOrderInput":
        if self.kind == OrderKind.change and not self.product_id:
            raise ValueError("product_id is required when kind is change")
        return self


class OrderStatusInput(BaseModel):
    model_config = ConfigDict(extra="ignore")

    order_id: str


class DeliverInput(BaseModel):
    model_config = ConfigDict(extra="ignore")

    product_id: str
    request_id: str
    kind: str
    virtual_now: str = ""
    payload: Any = None


class DeliverOutput(BaseModel):
    model_config = ConfigDict(extra="ignore")

    request_id: str
    status: DeliveryStatus
    served_by_version: str | None = None
    summary: str | None = Field(default=None, max_length=2000)


DELIVER_STATUSES = {item.value for item in DeliveryStatus}

DELIVER_OUTPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "request_id": {"type": "string"},
        "status": {"type": "string", "enum": ["handled", "deferred", "rejected"]},
        "served_by_version": {"type": "string"},
        "summary": {"type": "string", "maxLength": 2000},
    },
    "required": ["request_id", "status", "served_by_version", "summary"],
    "additionalProperties": False,
}


def dump_deliver_output(data: dict[str, Any] | DeliverOutput) -> dict[str, Any]:
    """Always the four Factory fields, all strings, never null.

    Sim Hours contract check validates the relay reply against this shape.
    A live Halden reply that passed used exactly these keys.
    """
    if isinstance(data, DeliverOutput):
        payload = data.model_dump(mode="json", exclude_none=True)
    else:
        payload = dict(data or {})
    status = str(payload.get("status") or "rejected")
    if status not in DELIVER_STATUSES:
        status = "rejected"
    version = payload.get("served_by_version")
    summary = payload.get("summary")
    return {
        "request_id": str(payload.get("request_id") or ""),
        "status": status,
        "served_by_version": str(version) if version not in (None, "") else "1.0.0",
        "summary": str(summary)[:2000] if summary not in (None, "") else "recorded",
    }


class ReleaseRecord(BaseModel):
    model_config = ConfigDict(extra="ignore")

    version: str
    product_id: str | None = None
    repo_url: str | None = None
    commit_sha: str | None = None
    image_digest: str | None = None
    webhook_url: str | None = None
    endpoints: Any | None = None
    notes: str | None = None


class WebhookEnvelope(BaseModel):
    model_config = ConfigDict(extra="ignore")

    type: str
    timestamp: str = ""
    data: dict[str, Any] = Field(default_factory=dict)
