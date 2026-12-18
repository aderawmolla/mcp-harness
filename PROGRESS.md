# Progress

## M0 — skeleton

- Status: done
- Commit: b62c8968eadd78d86ce6c3b688882f398af27385
- Tests: `pytest tests/test_m0_foundation.py` — 6 passed. `python scripts/secret_scan.py` — ok
- Next: front door

## M1 — front door

- Status: done
- Commit: 6f34cc68c1a76ab2c545a5dfba89dd7aa1f08c52
- Tests: `pytest tests/test_m1_front_door.py` — 6 passed
- Next: world client

## M2 — world client

- Status: done
- Commit: 5ff4a7c546dd8e98f171dbb12fce7b4344f0ac99
- Tests: `pytest tests/test_m2_world.py` — 5 passed
- Next: discovery

## M3 — discovery

- Status: done
- Commit: 3fcd155478327325b84de1f163f5a68df02702b3
- Tests: `pytest tests/test_m3_discovery.py` — 1 passed. Full suite before the M3–M11 commits: 30 passed
- Next: mold

## M4 — mold

- Status: done
- Commit: 0a199fd174cb5d5321e02b2717aa517a18d71b71
- Tests: `pytest tests/test_m4_policy.py` — 6 passed
- Next: git and stages

## M5 — git and stages

- Status: done
- Commit: 6c1b9f81442bba68ae77a3504e7a8fe0e77e1208
- Tests: `pytest tests/test_m5_stages.py` — 1 passed
- Next: checks-private

## M6 — checks-private

- Status: done
- Commit: c33f0def48dcd1066fff55874072cbd3b152c55e
- Tests: `pytest tests/test_m6_mutations.py` — 1 passed. Five planted bugs caught; rule ids are in `checks-private/MUTATIONS.md`
- Next: deploy and traffic

## M7 — deploy and traffic

- Status: done
- Commit: 755d7802042154bcee79f49c4768472c61c1d5c6
- Tests: full suite 30 passed, including practice delivery through the live version in `tests/test_m11_rehearsal.py`
- Next: blue-green

## M8 — blue-green

- Status: done
- Commit: 8cf555bfde7d9046a73fb787bde8435f49c57e4a
- Tests: `pytest tests/test_m8_bluegreen.py` — 1 passed. Six in-flight deliveries finished on 1.0.0; three later deliveries were served by 1.1.0
- Next: packaging

## M9 — packaging

- Status: done
- Commit: 219b6b57fff0c99843d051683210199d0e2e5c71
- Tests: image not started. `docker build` failed because the daemon socket is missing. See `BLOCKERS.md`
- Next: records

## M10 — records

- Status: done
- Commit: e7d7bde36f6cd43dcd85ab7c22c406f9e3453647
- Tests: `pytest tests/test_m10_records.py` — 2 passed. `python scripts/audit.py` — audit ok. `RESULTS.md` and `RELEASES.md` say not measured because `ledger/` and `deliveries/` have no rows
- Next: rehearsal

## M11 — rehearsal

- Status: done
- Commit: 759f98a599a79919c0d7c244f7996b59e34d90dc
- Tests: `pytest tests/test_m11_rehearsal.py` — 1 passed against `tests/sim/world_server.py`. Sim Hours was not reachable. Full suite: 30 passed
- Next: human steps in `BLOCKERS.md`
