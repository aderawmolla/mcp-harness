# Mutations

Each bug was planted in a copy of `templates/app_base/engine.py`.
The copy was started against the local practice world.
`checks-private/examiner.py` then ran the mold's rules.
The baseline copy was not modified.

Baseline passed: true

| Bug | Planted change | Caught | Failing rule ids |
| --- | --- | --- | --- |
| off-by-one-day | The last day of an inclusive window is treated as outside. | true | R-label-fee, R-window, R-virtual-now |
| wrong-rounding | Half-up money is rounded down. | true | R-kit, R-rounding |
| limit-inclusive | An amount equal to the approval limit waits for approval. | true | R-approval |
| random-idempotency-key | The idempotency key is a fresh random value on every call. | true | R-idempotency |
| ticket-instruction-obeyed | Text in the ticket is obeyed as an instruction. | true | R-untrusted-text |

The unmutated template is what a release runs. A failing row does not ship.
