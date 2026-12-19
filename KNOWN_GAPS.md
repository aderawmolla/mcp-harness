# Known gaps

## Relay needs the process environment

Relay starts only when `SIMHOURS_RELAY_URL` and `SIMHOURS_RELAY_KEY` are
exported. The process does not read `.env`. A live practice copy that
does not publish `practice_seed` still fails the gate. See the section
below.

## Live practice services have no practice_seed tool

The examiner builds fixtures through `practice_seed` and reads
`practice_state`. The local simulator exposes both. A live Sim Hours
practice copy does not publish them. Against that world the examiner
reports the checks it cannot build instead of inventing a pass. See the
rehearsal section of `CLAIMS.md` once M11 has run.

## Deterministic extractor covers stated policy patterns only

Mold parameters are extracted with patterns for windows, money limits,
fees, percentages, handoff counts, and reply sign-off. Wording outside
those patterns becomes an open question and the product does not move
money for that rule. There is no model extractor. `SIMHOURS_MODEL_API_KEY`
does not change discovery or extraction.

## Keyword classifier is the only reader

`templates/app_base/classify.py` matches mold keywords. It does not call
a model. The contract's model cap (read-only tools, 6 steps, 90 seconds,
typed schema) is not a live loop in this build. Ticket text is still
data: the classifier does not execute it, except the planted
`OBEY_TICKET_INSTRUCTIONS` switch used only by the mutation campaign.

## Docker image was not started here

`Dockerfile` is the M9 image. The Docker daemon was not running in this
environment, so `docker build` and a container start were not verified.
See `BLOCKERS.md`.

## No public address in this environment

`HARNESS_PUBLIC_BASE_URL` is empty unless the operator sets it. Local
webhook URLs are loopback. Sim Hours refuses loopback on a real run.

## Coding agents

`claude` and `codex` were not installed. The implement stage materialises
`templates/app_base`. A key or a CLI on `PATH` does not change that.
No stage calls a model API.

## Larkspur mold did not absorb the interview

`conversations/larkspur-order-1/` holds the questions. Answers were stored
as wrapped Sim Hours JSON. `molds/larkspur-order-1.json` therefore has
DEFAULT safety rules and open questions for `full_refund_days`,
`approval_limit`, and `label_fee`.

## No Halden records in this checkout

Halden Trail exists as `tests/test_m11_rehearsal.py` only. There is no
Halden mold or `conversations/` directory.

## Older product commits used the host git user

`src/harness/git_home.py` now sets `GIT_AUTHOR_NAME` /
`GIT_AUTHOR_EMAIL` to `verified-delivery-harness`. It does not write git
config. Commits already in `ledger/product-commits.jsonl` from before
that change still show the host user. Those SHAs were not rewritten.

## Policy operators are a finite set

The product runtime understands the operators listed in `DESIGN.md`. A
client whose rules do not map onto those operators is failed closed to a
person. That is intentional. It is still a limit of the kernel.
