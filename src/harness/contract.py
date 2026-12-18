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
