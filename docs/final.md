# Final harness — acceptance

Source: `prompt.txt`. The contract shapes are in `docs/brief.md`.

The harness is generic. It must not hard-code a client's rules. Generated
apps are services. Builders never receive `checks-private/`.

## Milestones

M0. Config from the environment, SQLite, a JSONL ledger, pytest, a
Dockerfile stub, `.env.example`, `.gitignore`.

M1. Front door: `describe`, `submit_order`, `order_status`, `deliver`.
Signature checks (5 minute skew, constant-time compare, one action per
`webhook-id`). Order idempotency. `submit_order` returns in under 10
seconds and continues in the background. `request_id` cache.

M2. World client: 3 s timeout, 4 attempts, jittered backoff, temporary
errors only, deadline respected. Tests against a fake MCP server.

M3. Discovery. `view`, then a model-driven interviewer when a model key is
configured, otherwise a deterministic interviewer that covers the same
topics. At most about 50 of the 60 questions, leaving spares for the change
order. Save every Q&A under `conversations/<product>/NNN.json`.

M4. Mold: purpose, event kinds, tools, rules (each rule has a conversation
source or `DEFAULT` plus a reason), numeric parameters as data, decisions,
handoff conditions, reply style, success measures, open questions.

M5. A git repo and issues per product. Stages `analyse`, `plan`,
`implement`, `evaluate`. `router.py` records which coding harness and model
ran each stage and why. Builders see only the mold and `templates/app_base`.
One ledger row per stage run. Commits name the issue id and the run id and
are never back-dated. Product commits in the configured workdir wait until
Friday 06:00 UTC when the Friday guard is on.

M6. `checks-private/` examiner on a different model slot from the builders.
Checks are written from the mold, not from builder code. The harness sees
only pass/fail and failing rule ids. At least five planted bugs, with
`MUTATIONS.md` recording which check catches which. Release only on pass.
Proof of isolation in `checks-private/PROOF.md`.

M7. Each released version is a process on its own port. `deliver` routes to
the live version, caches `request_id`, and appends
`deliveries/<run_id>.jsonl` with `served_by_version`. Webhook proxy
`/webhooks/<product>/<version>` verifies and forwards. Then
`mark_build_complete`. `order_status` stays honest.

M8. Change orders: delta discovery, new mold version, build, gate, start
beside the old version, health check, atomic routing flip, in-flight
requests finish on the old version, `report_change_live`. A continuous
delivery test during the flip must show zero drops and the right version
on every response.

M9. Dockerfile for `linux/amd64`, front door on `$PORT`, using
`SIMHOURS_MODEL_OPENAI_BASE_URL`, `SIMHOURS_MODEL_ANTHROPIC_BASE_URL`,
`SIMHOURS_MODEL_API_KEY`, `SIMHOURS_BUDGET_USD`, `SIMHOURS_GIT_REMOTE`,
`SIMHOURS_WORKDIR`.

M10. `scripts/generate_records.py` writes `RELEASES.md` and `RESULTS.md`
only from `ledger/` and `deliveries/`. `README.md`, `DESIGN.md`,
`CLAIMS.md`. Audit: every number traces to a file, every release commit
exists, no secrets in history.

M11. If the world is reachable, run it. If it is not, run a local simulator
under `tests/` and say so in `CLAIMS.md`.

## Records and honesty

Do not fabricate a figure. Missing measurements are written `not measured`.
Weaknesses go into `KNOWN_GAPS.md` immediately. Secrets stay in the
environment. A secret scan runs before every commit. Per-run model budget
and `guiderails/KILL`.
