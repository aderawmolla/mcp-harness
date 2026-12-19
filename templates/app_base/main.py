"""Run one product version. Configuration is the process environment."""

from __future__ import annotations

import os

import uvicorn

from server import create_server


def main() -> None:
    from pathlib import Path

    port = int(os.environ["PORT"])
    mold_path = Path(os.environ.get("MOLD_PATH", "mold.json"))
    if not mold_path.is_absolute():
        mold_path = Path.cwd() / mold_path
    uvicorn.run(create_server(str(mold_path)), host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    main()
