# Claims

Each claim points at a file. Figures that were not computed from `ledger/`
or `deliveries/` are written as not measured. Sim Hours debrief scores are
not in those files and are not copied here.

## What this repo does

| Claim | File |
| --- | --- |
| The front door implements describe, submit_order, order_status, and deliver, and rejects a bad or stale signature. | `src/harness/front_door.py`, `src/harness/signatures.py`, `tests/test_m1_front_door.py` |
| A webhook id and a request id are acted on once. | `src/harness/store.py`, `tests/test_m1_front_door.py` |
| World calls retry only temporary errors, at most 4 times, inside a deadline. | `src/harness/world.py`, `tests/test_m2_world.py` |
| Discovery asks at most 50 questions first and saves each answer. | `src/harness/discovery.py`, `conversations/larkspur-order-1/`, `tests/test_m3_discovery.py` |
| A mold rule needs a conversation source or a DEFAULT reason. Sourced Larkspur rules cite `conversations/`. | `src/harness/mold.py`, `molds/larkspur-order-1.json`, `tests/test_m4_policy.py` |
| The harness creates a local product git repo and `issues/ISSUE-N.md`, and commits as `verified-delivery-harness`. | `src/harness/git_home.py`, `ledger/product-issues/`, `ledger/product-commits.jsonl`, `tests/test_m5_stages.py` |
| Five planted bugs are caught by the examiner. Money-moving checks are run twice when practice fixtures exist. | `checks-private/MUTATIONS.md`, `checks-private/examiner.py` |
| A routing flip waits only for the old version's in-flight work. New traffic uses the new version. | `src/harness/deploy.py`, `ledger/routing.jsonl`, `tests/test_m8_bluegreen.py` |
| Release records are generated from ledger files. Each RELEASES commit appears in `ledger/stages.jsonl`. | `scripts/generate_records.py`, `RESULTS.md`, `RELEASES.md` |
| Checks sit in `checks-private/` in this repository, not in a product repo. | `DESIGN.md`, `checks-private/PROOF.md` |

## Measured results

Source of figures: `python scripts/generate_records.py` reading `ledger/` and `deliveries/`.

Friday's Sim Hours product is Larkspur Pantry (`larkspur-order-1`).
Live run files: `deliveries/01a28f5e-03fc-7654-bcb3-96043761db97.jsonl` and
`deliveries/01a28fe4-31d1-7240-8fc6-13bd792d45d2.jsonl`.
`check-run_id.jsonl` is the Factory Contract check, not the live shift.

See `RESULTS.md` for stage seconds, cost (0; no model calls), routing reasons,
in-flight counts, and delivery counts by version. See `RELEASES.md` for
version, commit, time, and run.

New delivery rows include `ts`. Older rows have duration only; those wall-clock
times are not measured.

## Rehearsal

Halden Trail was exercised locally in `tests/test_m11_rehearsal.py` against
`tests/sim/world_server.py`. There is no Halden `conversations/` log in this
checkout. Friday's client is the product with conversations and a mold copy.

## Known gaps

- Older product commits in `ledger/product-commits.jsonl` still show the host
  git user. New commits from `git_home.py` use `verified-delivery-harness`.
  History was not rewritten.
- Live deliveries in the recorded Sim Hours runs are mostly `rejected`. The
  product often timed out calling world tools. Sim Hours scores are not copied
  here.
- When the world has no `practice_seed` / `practice_state`, money-moving
  examiner cases are not built. Those rules get a static mold check instead.
  Full money checks and the mutation campaign ran against the local simulator.
- Approval in the rebuilt Larkspur mold is €300 from Aoife's interview
  (`conversations/larkspur-order-1/013.json`). The change-order €20 rule is in
  the purpose text; if extract order prefers the later €300, the €20 limit may
  not be the current parameter.
- No Halden Trail mold or conversation log is in the harness repository.
- `claude` and `codex` are not installed. Implement copies `templates/app_base`.
- On the host, a developer can read `checks-private`. The image was not started
  here; see `BLOCKERS.md`.
- This environment has no public URL. Loopback webhook URLs are refused by
  Sim Hours.

## What a client would need to trust

Trust the gate, not the builder. Confirm product commits are authored by
`verified-delivery-harness`, that `RELEASES.md` commits exist in
`ledger/stages.jsonl`, that `RESULTS.md` was produced by
`scripts/generate_records.py`, and that each mold rule is sourced from
`conversations/` or marked DEFAULT. Read the known gaps before sending live
tickets: recorded live deliveries were mostly rejected, and Sim Hours money
fixtures were not available to the examiner. This build has not moved real
money.
