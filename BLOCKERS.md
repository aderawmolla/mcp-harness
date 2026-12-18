# Blockers

Nothing here stops the local build. Each item needs a human before a live
Sim Hours run.

## Model API key

`SIMHOURS_MODEL_API_KEY` is not set. The harness builds with the template
implementer and the deterministic interviewer. A live unknown client with
wording the extractor does not recognise needs this key (and a base URL).

## Git remote

`SIMHOURS_GIT_REMOTE` is empty. Product repos are created locally. Pushing
them needs a remote and credentials.

## Public address

`HARNESS_PUBLIC_BASE_URL` is empty. Sim Hours refuses loopback. The human
must put the front door on public HTTPS port 443 or 8443 and set this
variable before `mark_build_complete` advertises a webhook URL.

## Docker

Checked during M9. If the build or the container start fails, the exact
error is appended here.

## Friday window

Product commits under `SIMHOURS_WORKDIR` wait until
`2026-12-18T06:00:00+00:00` when `HARNESS_FRIDAY_GUARD=1`. Do not turn the
guard off for the submission product. The harness will not back-date.
