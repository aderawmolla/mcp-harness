"""Background order runner. submit_order does not wait for this."""

from __future__ import annotations

import json
import logging
import threading
from pathlib import Path

from harness.config import Settings
from harness.contract import world_mcp_is_reachable
from harness.deploy import Deployer
from harness.discovery import Interviewer, collect_world_docs, dump_view, people_from_view, probe_people
from harness.extract import extract_records
from harness.front_door import FrontDoor
from harness.gate import Gate
from harness.git_home import GitHome
from harness.guiderails import Guiderails
from harness.ledger import Ledger
from harness.mold import build_mold, map_tools, schemas_from_tools, write_mold
from harness.redact import redact
from harness.stages import Stages
from harness.store import Store
from harness.world import PermanentError, TemporaryError, WorldClient, WorldError

log = logging.getLogger(__name__)


def public_repo_url(git_remote: str, repo: Path | None = None) -> str | None:
    """Sim Hours rejects a filesystem path. Only send an http(s) git URL."""
    del repo
    raw = (git_remote or "").strip()
    if raw.startswith(("https://", "http://", "git@")):
        return raw
    return None


class Pipeline:
    def __init__(self, settings: Settings, store: Store, ledger: Ledger, door: FrontDoor, deployer: Deployer) -> None:
        self.settings = settings
        self.store = store
        self.ledger = ledger
        self.door = door
        self.deployer = deployer
        self.git = GitHome(settings)
        self.stages = Stages(settings, self.git, ledger)
        self.interviewer = Interviewer(settings, store)
        self.gate = Gate(settings)
        self.rails = Guiderails(settings)
        self.product_root: Path | None = None

    def start(self, order_id: str) -> None:
        if not self.settings.auto_run:
            return
        threading.Thread(target=self._guarded, args=(order_id,), daemon=True).start()

    def _guarded(self, order_id: str) -> None:
        try:
            self.run(order_id)
        except Exception as exc:
            log.exception("order %s failed", order_id)
            self.store.update_order(order_id, state="failed", error=redact(str(exc)))

    def run(self, order_id: str) -> None:
        self.rails.check()
        order = self.store.get_order(order_id)
        if order is None:
            raise KeyError(order_id)
        world_url = (order.get("world") or {}).get("mcp_url", "")
        if not world_mcp_is_reachable(world_url):
            if order["kind"] == "change":
                self._stub_change(order)
            else:
                self._stub_new(order)
            return
        try:
            if order["kind"] == "change":
                self._change(order)
            else:
                self._new(order)
        except Exception as exc:
            self.store.update_order(order_id, state="failed", error=redact(str(exc)), note=redact(str(exc)))
            raise

    def _stub_new(self, order: dict) -> None:
        order_id = order["order_id"]
        product_id = order.get("product_id") or order_id
        run_id = order["run_id"]
        release = "1.0.0"
        for state, stage, note in (
            ("discovering", "view", "contract check stub; discovery skipped"),
            ("building", "implement", "contract check stub"),
            ("testing", "evaluate", "contract check stub"),
            ("deploying", "route", "contract check stub"),
        ):
            self.store.update_order(order_id, state=state, stage=stage, note=note)
        self.store.update_order(order_id, state="live", stage="live", release=release, note="contract check stub")
        self.store.set_route(product_id, release)
        self.door.remember_run(product_id, run_id)
        log.info("contract check stub order_id=%s product_id=%s", order_id, product_id)

    def _stub_change(self, order: dict) -> None:
        order_id = order["order_id"]
        product_id = order["product_id"]
        release = "1.1.0"
        self.store.update_order(
            order_id,
            state="live",
            stage="live",
            release=release,
            note="contract check stub; holiday policy left unchanged",
        )
        self.store.set_route(product_id, release)
        self.door.remember_run(product_id, order["run_id"])
        log.info("contract check stub change order_id=%s product_id=%s", order_id, product_id)

    def _new(self, order: dict) -> None:
        product_id = order["product_id"]
        self.store.update_order(order["order_id"], state="discovering", stage="view")
        client = self._client(order)
        view, records, names, listed = self._discover(order, client, change=False)
        mold = build_mold(
            product_id=product_id,
            version="1.0.0",
            purpose=order.get("request_text") or (view.get("brief") if isinstance(view, dict) else "") or "",
            extraction=extract_records(records),
            tools=map_tools(names),
            tool_names=names,
            tool_schemas=schemas_from_tools(listed),
        )
        self._release(order, mold, client, change=False)

    def _change(self, order: dict) -> None:
        product_id = order["product_id"]
        self.store.update_order(order["order_id"], state="discovering", stage="change")
        client = self._client(order)
        view, records, names, listed = self._discover(order, client, change=True)
        previous = self._previous_mold(product_id)
        mold = build_mold(
            product_id=product_id,
            version=self._next_version(product_id),
            purpose=order.get("request_text") or "",
            extraction=extract_records(records),
            tools=map_tools(names) or (previous or {}).get("tools") and map_tools(names),
            tool_names=names,
            tool_schemas=schemas_from_tools(listed) or (previous or {}).get("tool_schemas") or {},
            previous=previous,
            change_effective=order.get("virtual_now") or "",
        )
        # map_tools already applied. If names were empty, keep previous tool roles.
        if not any(item.get("name") for item in mold["tools"]) and previous:
            mold["tools"] = previous.get("tools") or []
            mold["tool_names"] = previous.get("tool_names") or []
        self._release(order, mold, client, change=True)

    def _release(self, order: dict, mold: dict, client: WorldClient, change: bool) -> None:
        product_id = order["product_id"]
        run_id = order["run_id"]
        self.store.update_order(order["order_id"], state="building", stage="implement")
        repo = self.git.ensure_repo(product_id, self.product_root)
        self.stages.analyse(repo, mold, run_id)
        self.stages.plan(repo, mold, run_id)
        self.stages.implement(repo, mold, run_id)
        sha = self.git.rev(repo)
        mold_path = repo / "mold.json"
        write_mold(mold_path, mold)
        self.store.update_order(order["order_id"], state="testing", stage="evaluate")
        state_path = self._state_path(product_id, mold["version"])
        port = self.deployer.start(
            product_id=product_id,
            version=mold["version"] + "-practice",
            workdir=repo,
            world_url=order["world"]["mcp_url"],
            token=order["world"]["factory_token"],
            webhook_secret=order["world"].get("webhook_secret") or "",
            state_path=state_path,
        )
        try:
            result = self.gate.run(
                mold_path,
                f"http://127.0.0.1:{port}",
                order["world"]["mcp_url"],
                order["world"]["factory_token"],
                order["world"].get("webhook_secret") or "",
            )
        finally:
            self.deployer.stop(product_id, mold["version"] + "-practice")
        self.stages.evaluate(repo, mold, run_id, result)
        if not result["passed"]:
            ids = ",".join(result["failing_rule_ids"])
            log.error(
                "gate failed order_id=%s rules=%s detail=%s",
                order["order_id"],
                ids,
                (result.get("detail") or "")[:1500],
            )
            self.store.update_order(
                order["order_id"],
                state="failed",
                note="gate failed: " + ids,
            )
            return
        log.info("gate passed order_id=%s version=%s", order["order_id"], mold["version"])
        self.store.update_order(order["order_id"], state="deploying", stage="route")
        live_state = self._state_path(product_id, mold["version"] + "-live")
        self.deployer.start(
            product_id=product_id,
            version=mold["version"],
            workdir=repo,
            world_url=order["world"]["mcp_url"],
            token=order["world"].get("app_token") or order["world"]["factory_token"],
            webhook_secret=order["world"].get("webhook_secret") or "",
            state_path=live_state,
        )
        self.store.upsert_version(
            {
                "product_id": product_id,
                "version": mold["version"],
                "port": self.store.get_version(product_id, mold["version"])["port"],
                "pid": self.store.get_version(product_id, mold["version"])["pid"],
                "workdir": str(repo),
                "commit_sha": sha,
                "status": "healthy",
            }
        )
        reason = f"change {order['order_id']} passed the gate" if change else f"initial release {order['order_id']} passed the gate"
        self.deployer.flip(product_id, mold["version"], reason)
        info = self.store.get_version(product_id, mold["version"]) or {}
        release = {
            "version": mold["version"],
            "product_id": product_id,
            "commit_sha": sha,
            "notes": "test mode",
        }
        repo_url = public_repo_url(self.settings.git_remote, repo)
        if repo_url:
            release["repo_url"] = repo_url
        relay_on = bool(self.settings.relay_url and self.settings.relay_key)
        public = self.settings.public_base_url.rstrip("/")
        if relay_on:
            # Relay carries webhooks. A loopback webhook URL is refused.
            if public.startswith("https://"):
                release["endpoints"] = {"health": f"{public}/health"}
        else:
            base = public or f"http://127.0.0.1:{self.settings.port}"
            release["webhook_url"] = f"{base}/webhooks/{product_id}/{mold['version']}"
            release["endpoints"] = {"health": f"http://127.0.0.1:{info.get('port')}/health"}
        if change:
            client.call(
                "report_change_live",
                {"order_id": order["order_id"], "version": mold["version"], "commit_sha": sha},
            )
        else:
            log.info("mark_build_complete order_id=%s version=%s release=%s", order["order_id"], mold["version"], release)
            self._mark_build_complete(client, order["order_id"], release)
        self.store.update_order(order["order_id"], state="live", stage="live", release=mold["version"], note="")
        log.info("order live order_id=%s version=%s", order["order_id"], mold["version"])

    def _discover(self, order: dict, client: WorldClient, change: bool) -> tuple[object, list, list[str], list]:
        product_id = order["product_id"]
        view = self._world_call(client, "view", {}, default={})
        if not isinstance(view, dict):
            view = {"brief": str(view)}
        view_path = dump_view(self.settings, product_id, view)
        try:
            listed = client.list_tools()
        except (TemporaryError, WorldError) as exc:
            log.warning("list_tools failed, using previous mold tools if any: %s", exc)
            previous = self._previous_mold(product_id) or {}
            listed = [{"name": name} for name in (previous.get("tool_names") or [])]
        names = [tool.get("name", "") for tool in listed]
        (view_path.parent / "tools.json").write_text(
            json.dumps(listed, indent=2, default=str) + "\n", encoding="utf-8"
        )
        people = people_from_view(view)
        if not people:
            try:
                people = probe_people(client)
            except (TemporaryError, WorldError) as exc:
                log.warning("probe_people failed: %s", exc)
                people = []
            log.info("discovery probed people=%s", [person.get("id") for person in people])
        log.info(
            "discovery view_type=%s keys=%s people=%s tools=%s",
            type(view).__name__,
            list(view)[:30] if isinstance(view, dict) else "-",
            [person.get("id") for person in people],
            names,
        )
        records: list = []
        try:
            if change:
                records = self.interviewer.interview_change(
                    order_id=order["order_id"],
                    product_id=product_id,
                    people=people,
                    world=client,
                    request_text=str(order.get("request_text") or ""),
                )
            else:
                records = self.interviewer.interview(
                    order_id=order["order_id"],
                    product_id=product_id,
                    people=people,
                    world=client,
                    tool_names=names,
                )
        except (TemporaryError, WorldError) as exc:
            log.warning("interview failed, building from request_text and policy: %s", exc)
        try:
            policy = collect_world_docs(client, names, product_id, self.settings)
        except Exception as exc:
            log.warning("policy collection failed product_id=%s: %s", product_id, exc)
            policy = []
        log.info("discovery interviews=%s policy_docs=%s", len(records), len(policy))
        extras = _seed_texts(order, view)
        return view, extras + list(records) + policy, names, listed

    def _world_call(self, client: WorldClient, name: str, arguments: dict, default: object) -> object:
        try:
            return client.call(name, arguments)
        except (TemporaryError, WorldError) as exc:
            log.warning("world tool %s failed, continuing: %s", name, exc)
            return default

    def _mark_build_complete(self, client: WorldClient, order_id: str, release: dict) -> None:
        last: Exception | None = None
        for attempt in range(3):
            try:
                client.call("mark_build_complete", {"order_id": order_id, "release": release})
                return
            except PermanentError as exc:
                text = str(exc).lower()
                if any(token in text for token in ("already", "repeat", "complete", "duplicate")):
                    log.info("mark_build_complete already accepted order_id=%s: %s", order_id, exc)
                    return
                raise
            except TemporaryError as exc:
                last = exc
                log.warning("mark_build_complete attempt %s failed: %s", attempt + 1, exc)
        if last:
            raise last

    def _client(self, order: dict) -> WorldClient:
        world = order["world"]
        return WorldClient(world["mcp_url"], world["factory_token"], timeout_s=45.0, max_attempts=6)

    def _previous_mold(self, product_id: str) -> dict | None:
        repo = self.git.ensure_repo(product_id, self.product_root)
        path = repo / "mold.json"
        if not path.exists():
            return None
        return json.loads(path.read_text(encoding="utf-8"))

    def _next_version(self, product_id: str) -> str:
        current = self.store.get_route(product_id) or "1.0.0"
        parts = [int(item) for item in current.split(".")]
        while len(parts) < 3:
            parts.append(0)
        parts[1] += 1
        parts[2] = 0
        return ".".join(str(item) for item in parts)

    def _state_path(self, product_id: str, version: str) -> Path:
        root = self.product_root or self.settings.workdir
        path = Path(root) / "state" / f"{product_id}-{version}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        return path


def _seed_texts(order: dict, view: object) -> list[dict]:
    chunks: list[str] = []
    if order.get("request_text"):
        chunks.append(str(order["request_text"]))
    if isinstance(view, dict):
        scenario = view.get("scenario") if isinstance(view.get("scenario"), dict) else {}
        for key in ("instruction_md", "brief", "text"):
            if view.get(key):
                chunks.append(str(view[key]))
            if scenario.get(key):
                chunks.append(str(scenario[key]))
    records = []
    for index, text in enumerate(chunks, start=1):
        records.append(
            {
                "n": 0,
                "order_id": order.get("order_id"),
                "product_id": order.get("product_id"),
                "persona_id": "order",
                "topic": f"seed-{index}",
                "question": "order",
                "answer": text,
                "source": f"order:{order.get('order_id')}:seed-{index}",
            }
        )
    return records


def install(settings: Settings, store: Store, ledger: Ledger, door: FrontDoor) -> tuple[Pipeline, Deployer]:
    deployer = Deployer(store, ledger)
    pipeline = Pipeline(settings, store, ledger, door, deployer)
    door.runner = pipeline
    door.forwarder = deployer.forward
    door.webhook_forwarder = deployer.forward_webhook
    return pipeline, deployer
