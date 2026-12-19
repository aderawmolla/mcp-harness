# Verified delivery harness

Generic Factory Contract v1 harness. It accepts an order, interviews the
world, writes a mold, builds a product service in its own git repo, gates
the release on checks the builder cannot read, and serves `deliver` from
the live version.

Generated apps are small services. They are not websites. Client rules
live in the mold, not in `src/harness`.

## Start

```bash
python3.12 -m venv .venv
. .venv/bin/activate
pip install -e ".[dev]"
export HARNESS_SIGNING_SECRET='whsec_replace-me'
export PORT=8080
python -m harness
```

Config is environment variables only. Names are in `.env.example`. The
process does not read a `.env` file. Export the file with
`set -a; source .env; set +a` before `python -m harness`.
When `SIMHOURS_RELAY_URL` and `SIMHOURS_RELAY_KEY` are set, the process
also polls Sim Hours Relay. `HARNESS_FRIDAY_GUARD=1` makes
product commits under `SIMHOURS_WORKDIR` wait until
`HARNESS_PRODUCT_COMMIT_NOT_BEFORE` (default `2026-12-18T06:00:00+00:00`).
The harness does not back-date commits.

```bash
pytest
python scripts/secret_scan.py
python scripts/generate_records.py
python scripts/audit.py
```

`python scripts/generate_records.py` rewrites `RELEASES.md` and `RESULTS.md` from `ledger/` and `deliveries/` only. It does not invent scores.

The image serves the front door on `$PORT`:

```bash
docker build --platform linux/amd64 -t verified-delivery-harness .
docker run --rm -p 8080:8080 -e PORT=8080 -e HARNESS_SIGNING_SECRET='whsec_replace-me' verified-delivery-harness
```

`GET /health` is unsigned. `POST /mcp` and `POST /webhooks/<product>/<version>`
require a Standard Webhooks signature.

## Registered harnesses and models

| Name | When it is used |
| --- | --- |
| template | Analyse, plan, and implement. Copies `templates/app_base` and writes `mold.json`. |
| claude | Registered when the `claude` CLI is on `PATH`. Not invoked. |
| codex | Registered when the `codex` CLI is on `PATH`. Not invoked. |
| model-api | Registered as a name. Not called, even when `SIMHOURS_MODEL_API_KEY` is set. |
| examiner | The evaluate stage. The subprocess is `checks-private/examiner.py`. Its model slot is `SIMHOURS_EXAMINER_MODEL` (default `examiner`), which is not the builder slot. |

`describe` returns the names `router.registered_harnesses` and
`router.registered_models` see in the current process. This environment
has no `claude` or `codex` binary and no model key, so implement records
harness `template` and model `none`.

## Layout

- `src/harness` — front door, world client, discovery, mold, stages, gate, deploy
- `templates/app_base` — the product runtime the builder is allowed to see
- `checks-private` — examiner and mutation record. Not copied into a product repo
- `tests/sim/world_server.py` — local world used when Sim Hours is unreachable
- `ledger/` — every stage and routing flip (`stages.jsonl`, `routing.jsonl`, `deliveries.jsonl`)
- `conversations/` — `view`, `ask_person`, and policy reads that produced each mold
- `molds/` — a copy of each product's `mold.json` (read with `conversations/`)
- `deliveries/` — one jsonl file per Sim Hours `run_id` (`request_id`, version, status, duration)

## Credits

The Factory Contract v1 shapes and the Halden Trail scenario wording come
from the Week 2 assignment notes. They were reconstructed into `docs/brief.md`
and `docs/final.md` because those files were not in the workspace. See
`DECISIONS.md`.

Original in this repo: the harness package, the policy kernel in
`templates/app_base`, the examiner, the local simulator, and the record
scripts. No third-party application code is vendored. Runtime libraries
are FastAPI, Uvicorn, Pydantic, and HTTPX.
