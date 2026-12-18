# Proof that builders cannot read the checks

The release checks and this examiner live only in `checks-private/`.

What the builder receives: a scratch directory that contains `templates/app_base`
and `mold.json`. The implement stage refuses to continue if that directory
contains `checks-private` or `examiner.py`. The product repo is copied from
that scratch directory. `evaluation.json` in the product repo contains only
`passed` and `failing_rule_ids`.

What the harness receives: the examiner is a subprocess. Its stdout contract
is one JSON object, `passed` and `failing_rule_ids`. The subprocess environment
does not include `SIMHOURS_MODEL_API_KEY`. The examiner model name is
`EXAMINER_MODEL`, which is not the builder model slot.

The checks are written from the mold's parameters. They do not import the
product's `engine.py`.

OS isolation: the image in `Dockerfile` runs the front door as user `harness`
and keeps this directory owned by user `examiner` with mode `700`. The gate
starts the examiner with `sudo -u examiner` when `HARNESS_EXAMINER_USER` is
set. That image was not started here because the Docker daemon was not
running. A local developer account can still read this directory.
