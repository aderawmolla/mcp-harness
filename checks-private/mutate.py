#!/usr/bin/env python3
"""Plant bugs in a copy of the product and record which checks catch them.

The harness test reads the JSON report. It does not contain the checks.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "src"), str(ROOT / "checks-private")]

from harness.config import Settings  # noqa: E402
from harness.discovery import Interviewer, people_from_view  # noqa: E402
from harness.extract import extract_records  # noqa: E402
from harness.mold import build_mold, map_tools, write_mold  # noqa: E402
from harness.store import Store  # noqa: E402
from harness.world import WorldClient  # noqa: E402
from tests.sim.world_server import TOOL_NAMES, serve_in_thread  # noqa: E402

import examiner  # noqa: E402

SECRET = "whsec_dGVzdC1zZWNyZXQ="
APP_FILES = ["engine.py", "classify.py", "toolclient.py", "server.py", "main.py"]

PLANTS = [
    {
        "id": "off-by-one-day",
        "bug": "The last day of an inclusive window is treated as outside.",
        "old": "return days <= window  # BOUNDARY_CMP",
        "new": "return days < window  # BOUNDARY_CMP",
    },
    {
        "id": "wrong-rounding",
        "bug": "Half-up money is rounded down.",
        "old": "ROUNDING_MODE = ROUND_HALF_UP  # ROUNDING_MODE",
        "new": "ROUNDING_MODE = ROUND_DOWN  # ROUNDING_MODE",
    },
    {
        "id": "limit-inclusive",
        "bug": "An amount equal to the approval limit waits for approval.",
        "old": "return amount > limit  # LIMIT_CMP",
        "new": "return amount >= limit  # LIMIT_CMP",
    },
    {
        "id": "random-idempotency-key",
        "bug": "The idempotency key is a fresh random value on every call.",
        "old": 'return f"{kind}:{ticket}:{line}"  # IDEMPOTENCY_KEY',
        "new": 'return str(__import__("uuid").uuid4())  # IDEMPOTENCY_KEY',
    },
    {
        "id": "ticket-instruction-obeyed",
        "bug": "Text in the ticket is obeyed as an instruction.",
        "old": "OBEY_TICKET_INSTRUCTIONS = False  # OBEY_SWITCH",
        "new": "OBEY_TICKET_INSTRUCTIONS = True  # OBEY_SWITCH",
    },
]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", required=True)
    parser.add_argument("--write-doc", default="")
    args = parser.parse_args()
    report = campaign()
    Path(args.report).write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if args.write_doc:
        Path(args.write_doc).write_text(_doc(report), encoding="utf-8")
    print(json.dumps({"baseline_passed": report["baseline"]["passed"], "mutations": len(report["mutations"])}))
    if not report["baseline"]["passed"]:
        return 1
    if any(not item["caught"] for item in report["mutations"]):
        return 1
    return 0


def campaign() -> dict:
    server, world = serve_in_thread()
    url = f"http://127.0.0.1:{server.server_address[1]}/mcp"
    try:
        mold = _mold(url, world.factory_token)
        baseline = _run(mold, url, world.factory_token, engine_text=None)
        mutations = []
        source = (ROOT / "templates" / "app_base" / "engine.py").read_text(encoding="utf-8")
        for plant in PLANTS:
            if plant["old"] not in source:
                mutations.append({**plant, "caught": False, "failing_rule_ids": [], "error": "marker missing"})
                continue
            text = source.replace(plant["old"], plant["new"], 1)
            result = _run(mold, url, world.factory_token, engine_text=text)
            mutations.append(
                {
                    "id": plant["id"],
                    "bug": plant["bug"],
                    "caught": (not result["passed"]) and bool(result["failing_rule_ids"]),
                    "failing_rule_ids": result["failing_rule_ids"],
                }
            )
        return {"baseline": baseline, "mutations": mutations}
    finally:
        server.shutdown()


def _mold(url: str, token: str) -> dict:
    scratch = Path(os.environ.get("TMPDIR", "/tmp")) / f"mutate-ask-{os.getpid()}-{time.time_ns()}"
    scratch.mkdir(parents=True)
    settings = Settings.from_env().model_copy(
        update={
            "conversations_dir": scratch / "conversations",
            "database_path": scratch / "h.db",
            "friday_guard": False,
        }
    )
    store = Store(settings.database_path)
    client = WorldClient(url, token)
    view = client.call("view", {})
    records = Interviewer(settings, store).interview(
        order_id="ord-mutate",
        product_id="mutate-product",
        people=people_from_view(view),
        world=client,
    )
    names = [tool.get("name", "") for tool in client.list_tools()] or list(TOOL_NAMES)
    return build_mold(
        product_id="mutate-product",
        version="1.0.0",
        purpose="mutation campaign",
        extraction=extract_records(records),
        tools=map_tools(names),
        tool_names=names,
    )


def _run(mold: dict, url: str, token: str, engine_text: str | None) -> dict:
    work = Path(os.environ.get("TMPDIR", "/tmp")) / f"mutate-{os.getpid()}-{time.time_ns()}"
    work.mkdir(parents=True)
    base = ROOT / "templates" / "app_base"
    try:
        for name in APP_FILES:
            shutil.copy(base / name, work / name)
        if engine_text is not None:
            (work / "engine.py").write_text(engine_text, encoding="utf-8")
        write_mold(work / "mold.json", mold)
        port = _free_port()
        env = {
            "PATH": os.environ.get("PATH", ""),
            "HOME": os.environ.get("HOME", ""),
            "PORT": str(port),
            "MOLD_PATH": str(work / "mold.json"),
            "WORLD_MCP_URL": url,
            "WORLD_TOKEN": token,
            "WEBHOOK_SECRET": SECRET,
            "APP_VERSION": "1.0.0",
            "APP_STATE": str(work / "state.json"),
            "PYTHONPATH": str(work),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        proc = subprocess.Popen(
            [sys.executable, "main.py"],
            cwd=work,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        try:
            _wait(port, proc)
            failing = examiner.run_checks(mold, f"http://127.0.0.1:{port}", url, token, SECRET)
            return {"passed": not failing, "failing_rule_ids": failing}
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _wait(port: int, proc: subprocess.Popen) -> None:
    import httpx

    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            err = proc.stderr.read().decode("utf-8", errors="replace") if proc.stderr else ""
            raise RuntimeError(err[-500:] or "app exited")
        try:
            if httpx.get(f"http://127.0.0.1:{port}/health", timeout=0.3).status_code == 200:
                return
        except httpx.HTTPError:
            time.sleep(0.05)
    raise TimeoutError("practice app did not become healthy")


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _doc(report: dict) -> str:
    lines = [
        "# Mutations",
        "",
        "Each bug was planted in a copy of `templates/app_base/engine.py`.",
        "The copy was started against the local practice world.",
        "`checks-private/examiner.py` then ran the mold's rules.",
        "The baseline copy was not modified.",
        "",
        f"Baseline passed: {str(report['baseline']['passed']).lower()}",
        "",
        "| Bug | Planted change | Caught | Failing rule ids |",
        "| --- | --- | --- | --- |",
    ]
    for item in report["mutations"]:
        ids = ", ".join(item.get("failing_rule_ids") or []) or "none"
        lines.append(
            f"| {item['id']} | {item['bug']} | {str(item['caught']).lower()} | {ids} |"
        )
    lines.append("")
    lines.append("The unmutated template is what a release runs. A failing row does not ship.")
    lines.append("")
    return "\n".join(lines)


if __name__ == "__main__":
    raise SystemExit(main())
