# Design

## Front door

The harness is an MCP server on `POST /mcp`. Every call except `GET /health`
carries a Standard Webhooks signature: HMAC-SHA256 of
`webhook-id.webhook-timestamp.<raw body>`, key material the base64 payload
of the `whsec_` secret, header `v1,<base64>`. Comparison is
`hmac.compare_digest`. A timestamp more than 300 seconds off is rejected.
The first response for a `webhook-id` is stored. A second call returns that
response and does not run the tool again. A forward that is not ready
raises `NotReady` and does not consume the id.

`describe` returns the contract version, harness version, and the harness
and model names this process can use. `submit_order` inserts the order once
and returns before the build. A repeated `order_id` does not start a second
pipeline. `order_status` reads the store. `deliver` routes to the live
version, returns the first result for a `request_id`, and appends a row to
`ledger/deliveries.jsonl` and `deliveries/<run_id>.jsonl` with
`served_by_version`.

## Discovery and the mold

`view` lists people. The interviewer asks each person about the topics that
match their role: success, handoff, money, fees, windows, systems, retries,
reply style, and what changes often. An answer that contains a number, a
fee, a limit, or an exception gets one follow-up. The first order uses at
most 50 of the 60 questions. The rest stay on the product's budget for a
change order. Change questions go to one operations, finance, or support
owner so an old limit does not overwrite the change. Each answer is
`conversations/<product>/NNN.json`.

The extractor turns those answers into parameters. `build_mold` refuses a
rule that has neither a conversation source nor `default: true` with a
reason. Amounts, windows, and approval limits are data. The harness has no
client name and no refund rule of its own.

## Stages and routing

Each product is a git repo under the work directory. Stages are analyse,
plan, implement, and evaluate. `router.py` records the harness, the model,
and why. Implement runs in a scratch directory that receives
`templates/app_base` and `mold.json` only. It refuses to continue if that
directory contains `checks-private` or `examiner.py`. Commits include
`issue: ISSUE-N` and `run: <run_id>`. Commits use the harness identity
`verified-delivery-harness <harness@verified-delivery.local>` via
`GIT_AUTHOR_*` environment variables. The process does not write git
config. Author dates are the machine clock.
A product under `SIMHOURS_WORKDIR` waits until the Friday instant instead
of back-dating.

The ledger row for a stage is product, stage, harness, model, tokens,
cost, seconds, outcome, and commit. Token and cost are 0 when no model
call was made. They are not estimated.

## Where the checks live

The checks live in this harness repository, directory `checks-private/`.
They are not a separate repository.

`checks-private/examiner.py` builds cases from the mold's parameters and
runs them against the practice copy of the world. It does not import the
product's `engine.py`. The harness subprocess reads one JSON line:
`passed` and `failing_rule_ids`. The builder's `evaluation.json` has the
same two fields. In the image, `checks-private` is mode 700 and owned by
user `examiner`. The front door runs as user `harness` and starts the
examiner with `sudo -u examiner`. A developer on the host can still read
the directory. That limit is in `KNOWN_GAPS.md`. Release flips the route
only when `passed` is true.

## Deployment and traffic

Each version is a subprocess on its own port. The harness polls `/health`
before the version can take traffic. The practice process uses the factory
token. The live process uses the app token. `deliver` looks up the routing
row, increments an in-flight counter, and calls that process.
`/webhooks/<product>/<version>` checks the signature and forwards the
original headers. `mark_build_complete` is called with version, commit,
webhook URL, and the health endpoint.

## Change-over

A change order spends the spare questions, writes the next mold version,
and starts it beside the old process. After the gate passes, one
`INSERT ... ON CONFLICT` flips the routing row. The flip waits until the
old version's in-flight counter is zero, then calls `report_change_live`.
Requests that had already entered the old version finish there and are
attributed to it. Requests that start after the flip use the new version.
The routing ledger records the reason and the in-flight count that finished.
It does not record a drop count that was not measured.
