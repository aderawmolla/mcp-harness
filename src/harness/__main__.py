"""Serve the front door. The build continues in a background thread."""

from __future__ import annotations

import logging

import uvicorn

from harness.config import get_settings
from harness.front_door import FrontDoor, create_app
from harness.ledger import Ledger
from harness.pipeline import install
from harness.relay import RelayWorker
from harness.store import Store


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    # Relay polls every few seconds. httpx INFO turns that into a wall of 200 OK.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    settings = get_settings()
    store = Store(settings.database_path)
    ledger = Ledger(settings.ledger_dir)
    door = FrontDoor(settings, store, ledger)
    _pipeline, deployer = install(settings, store, ledger, door)
    if settings.relay_url and settings.relay_key:
        RelayWorker(settings, store, door, deployer).start()
        logging.getLogger(__name__).info("relay poller started")
    uvicorn.run(create_app(door), host="0.0.0.0", port=settings.port, log_level="info")


if __name__ == "__main__":
    main()
