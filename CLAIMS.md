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
| A mold rule needs a conversation source or a DEFAULT reason. | `src/harness/mold.py`, `molds/larkspur-order-1.json`, `tests/test_m4_policy.py` |
| Product commits name the issue and the run. The builder directory has no checks. | `src/harness/git_home.py`, `src/harness/stages.py`, `tests/test_m5_stages.py` |
| Five planted bugs are caught by the examiner. The failing rule ids are the ones written by that run. | `checks-private/MUTATIONS.md`, `checks-private/mutate.py` |
| A routing flip waits for in-flight work. Each delivery is attributed to the version that accepted it. | `src/harness/deploy.py`, `ledger/routing.jsonl`, `tests/test_m8_bluegreen.py` |
| Release records are generated from ledger files. | `scripts/generate_records.py`, `RESULTS.md`, `RELEASES.md` |
| The harness creates a local product git repo and `issues/ISSUE-N.md` files. | `src/harness/git_home.py` |
| Checks sit in `checks-private/` in this repository, not in a product repo. | `DESIGN.md`, `checks-private/PROOF.md` |

## Measured results

Source of figures: `python scripts/generate_records.py` reading `ledger/` and `deliveries/`.

Friday's Sim Hours product in this checkout is Larkspur Pantry (`larkspur-order-1`).
The submitted live run id in `deliveries/` is `01a28f5e-03fc-7654-bcb3-96043761db97`.
`check-run_id.jsonl` is the Factory Contract check, not the live shift.

See `RESULTS.md` for stage seconds, cost (0; no model calls), routing reasons,
in-flight counts, and delivery counts by version. See `RELEASES.md` for
version, commit, time, and run. See `deliveries/01a28f5e-03fc-7654-bcb3-96043761db97.jsonl`
for each live `request_id`, `served_by_version`, `status`, and duration.

Wall-clock time per delivery is not in those files: not measured.

## Rehearsal

Halden Trail was exercised locally in `tests/test_m11_rehearsal.py` against
`tests/sim/world_server.py`. There is no Halden product repository, mold, or
`conversations/` log in this checkout. Friday's client is the only product
with conversations and a mold copy.

## Known gaps

Copied from `KNOWN_GAPS.md`, plus what this checkout actually shows.

- Product git commits use the host git identity (`git_home.py` does not set
  `GIT_AUTHOR_*`). They are not a dedicated harness identity.
- `conversations/larkspur-order-1/*.json` store Sim Hours envelopes as JSON
  strings (`{ok, data: {reply}}`). The mold copy is therefore mostly DEFAULT
  safety rules. `open_questions` still lists `full_refund_days`,
  `approval_limit`, and `label_fee`. Skip, packing cutoff, and euro refund
  rules the people stated are not parameters in `molds/larkspur-order-1.json`.
- The Larkspur examiner does not run money-moving fixtures when the world has
  no `practice_seed` / `practice_state`. The gate can pass without those checks.
  Money-moving mutations were run against the local simulator only
  (`checks-private/MUTATIONS.md`).
- Live deliveries for run `01a28f5e-03fc-7654-bcb3-96043761db97` are recorded
  as `rejected`. The product timed out calling Sim Hours tools. Safety and
  exactly-once scores in Sim Hours are not in `ledger/` and are not restated
  as figures here.
- Delivery logs have duration (`seconds`) and no event timestamp.
- Relay polling is implemented. The process must be started with the relay URL
  and key exported.
- The extractor is a pattern matcher. There is no model interviewer and no
  model classifier.
- This environment has no public URL. Loopback webhook URLs are refused by
  Sim Hours.
- `claude` and `codex` are not installed. Implement copies `templates/app_base`.
- The policy kernel only understands the operators it implements. Anything
  else is handed to a person.
- On the host, a developer can read `checks-private`. `Dockerfile` sets that
  directory to mode 700 for user `examiner`. The image was not started here;
  see `BLOCKERS.md`.
- No Halden Trail mold or conversation log is in the harness repository.

## What a client would need to trust

Trust the gate, not the builder. Confirm that `checks-private` is unreadable
by the builder user, that `RESULTS.md` and `RELEASES.md` were produced by
`scripts/generate_records.py` from this run's `ledger/` and `deliveries/`,
and that each mold rule is either sourced from `conversations/` or marked
DEFAULT. Read the known gaps before sending live tickets: this Larkspur mold
did not absorb most of the interview, live tickets in the recorded run were
`rejected`, and the examiner did not exercise Sim Hours money tools. This
build has not moved real money.
