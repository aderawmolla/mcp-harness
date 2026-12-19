# Decisions

The builder had no one to ask. Each item is the choice and the reason.

## Missing docs/brief.md and docs/final.md

The workspace contained `prompt.txt` and `note.md` only. `prompt.txt` says
those two docs are the source of truth. They were reconstructed into
`docs/brief.md` and `docs/final.md` from `prompt.txt` and the Factory
Contract v1 recorded in the Week 2 assignment notes
(`week2/halden_trail/REQUIREMENTS.md`). The harness code follows those
files. Client returns rules from that assignment are not hard-coded; they
appear only as answers from the local simulator, which stands in for the
world.

## Accepted is a boolean

`submit_order` returns `"accepted": true`. The contract names `accepted`
as the output of accepting an order and does not publish a JSON type.

## describe harnesses and models are string lists

The contract leaves their JSON types open. `describe` returns arrays of
strings. Extra fields are ignored on input.

## SQLite, not Postgres

The milestone asks for a SQLite store. Unique constraints implement
idempotency. The database file is gitignored because it holds world tokens.

## Environment variables are not loaded from a file

`Settings.from_env` reads the process environment only. `.env.example`
documents the names. A filled `.env` is gitignored and is not read
automatically, so a stray file cannot change a test run.

## Signatures

Standard Webhooks: HMAC-SHA256 over `id.timestamp.raw_body`, key is the
base64 payload of the `whsec_` secret, header `v1,<base64>`. Comparison
uses `hmac.compare_digest`. Skew over 300 seconds is rejected. A missing
secret fails closed.

## Webhook-id replay stores the raw response

The first response bytes and status are stored. A repeat of that
`webhook-id` returns them and does not run the handler again. Order
idempotency is separate: a new `webhook-id` with a known `order_id`
returns the stored acceptance and does not start a second pipeline.

## No coding CLI

`claude` and `codex` were not on `PATH` when this repo was built. The
router selects the `template` harness and records that reason. The
template copies `templates/app_base` and writes the mold into the product
repo. It does not pretend a model wrote the code. If a CLI or
`SIMHOURS_MODEL_API_KEY` is present later, the router selects it and
records why.

## Interviewer without a model key

Discovery is model-driven when `SIMHOURS_MODEL_API_KEY` is set: the model
may only classify and extract into the mold schema, with the conversation
passed as data. Without a key, a deterministic interviewer asks the topic
list in the prompt and a pattern extractor fills the mold. Extractions
that do not match a pattern become open questions. Money rules with no
extracted parameter fail closed (no payment call).

## Friday product commits

The guard's earliest time is `2026-12-18T06:00:00+00:00`. The harness never
back-dates. When `HARNESS_FRIDAY_GUARD=1` and the product repo is under
`SIMHOURS_WORKDIR`, `git commit` waits until that instant. Tests and the
local rehearsal use temporary directories and turn the guard off so they
do not sleep. Those commits are not the Friday submission product.

## checks-private

Release checks and the examiner live only under `checks-private/`. The
harness launches that program as a subprocess and reads a single JSON
object: `passed` and `failing_rule_ids`. Builder scratch directories
receive the mold and `templates/app_base` only. See `checks-private/PROOF.md`.

## Policy kernel

`templates/app_base` executes a small set of generic operators (date
windows, fees, approval comparison, handoff, identity, gift method,
proration, rounding). Every threshold is mold data. A mold that does not
supply a threshold does not move money. This is not a Halden Trail module;
the local simulator is the only place that speaks that client's rules.

## Change selection

Tickets opened at or after the change order's `virtual_now` use the new
parameter set. Tickets opened earlier keep the previous set, when the mold
says so. Holiday delivery windows are a parameter range on the new set,
not a branch in the harness.

## Relay

The signed HTTP front door stays in place. When both relay variables are
set, a poller calls `endpoint_inbox_next`, stores the item, acknowledges
it, handles `call`, `health`, `probe`, and `webhook`, then replies.
Relay webhooks are unsigned. The harness signs them with the order's
`webhook_secret` before forwarding to the product. `mark_build_complete`
omits `webhook_url` while Relay is on.

## Cost figures

Token counts and costs are written only when a model call returns them.
Runs that do not call a model write tokens `0` and cost `0`, which the
results script sums from the ledger. Missing measurements stay
`not measured`.
