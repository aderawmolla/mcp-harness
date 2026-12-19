# Claims

Each claim points at a file. Figures that were not computed from `ledger/`
or `deliveries/` are written as not measured.

## What this repo does

| Claim | File |
| --- | --- |
| The front door implements describe, submit_order, order_status, and deliver, and rejects a bad or stale signature. | `src/harness/front_door.py`, `src/harness/signatures.py`, `tests/test_m1_front_door.py` |
| A webhook id and a request id are acted on once. | `src/harness/store.py`, `tests/test_m1_front_door.py` |
| World calls retry only temporary errors, at most 4 times, inside a deadline. | `src/harness/world.py`, `tests/test_m2_world.py` |
| Discovery asks at most 50 questions first and saves each answer. | `src/harness/discovery.py`, `tests/test_m3_discovery.py` |
| A mold rule needs a conversation source or a DEFAULT reason. | `src/harness/mold.py`, `tests/test_m4_policy.py` |
| Product commits name the issue and the run. The builder directory has no checks. | `src/harness/git_home.py`, `src/harness/stages.py`, `tests/test_m5_stages.py` |
| Five planted bugs are caught by the examiner. The failing rule ids are the ones written by that run. | `checks-private/MUTATIONS.md`, `checks-private/mutate.py` |
| A routing flip waits for in-flight work. Each delivery is attributed to the version that accepted it. | `src/harness/deploy.py`, `tests/test_m8_bluegreen.py` |
| Release records are generated from ledger files. | `scripts/generate_records.py`, `RESULTS.md`, `RELEASES.md` |

## Measured results

Cost, tokens, stage seconds, delivery counts, and routing effects for a
Sim Hours run: not measured. `ledger/` and `deliveries/` are empty in this
checkout because those directories are gitignored runtime output.
`scripts/generate_records.py` wrote `RESULTS.md` and `RELEASES.md` from
that empty input.

The local rehearsal's pass or fail is the pytest result recorded in
`PROGRESS.md` for M11. That count is a test result, not a ledger figure,
so it is not copied here as a delivery or cost number.

## Rehearsal

Sim Hours was not reachable. `SIMHOURS_MODEL_API_KEY`,
`SIMHOURS_GIT_REMOTE`, and `HARNESS_PUBLIC_BASE_URL` were unset, and no
world URL was configured. The factory-contract sequence and the Halden
Trail scenario ran against `tests/sim/world_server.py`. Persona answers in
that file are the only place the Halden rules exist. The harness does not
special-case that client.

## Known gaps

Copied from `KNOWN_GAPS.md`.

- Relay polling is implemented. The process must be started with the relay URL and key exported. A live practice copy without `practice_seed` still fails the gate.
- A live practice copy that has no `practice_seed` or `practice_state` cannot be examined. The examiner fails those checks instead of passing them.
- The extractor is a pattern matcher. There is no model interviewer and no model classifier.
- This environment has no public URL. Loopback webhook URLs are refused by Sim Hours.
- `claude` and `codex` are not installed. Implement copies `templates/app_base`.
- The policy kernel only understands the operators it implements. Anything else is handed to a person.
- On the host, a developer can read `checks-private`. `Dockerfile` sets that directory to mode 700 for user `examiner`. The image was not started here; see `BLOCKERS.md`.

## What a client would need to trust

Trust the gate, not the builder. The client should confirm that
`checks-private` is unreadable by the builder user, that `RESULTS.md` was
produced by `scripts/generate_records.py` from the run's ledger, and that
the webhook URL in the release is the public front door they registered.
They should also read `KNOWN_GAPS.md` before sending live tickets. This
build has not moved real money and has not talked to a live world.
