# Verified delivery harness

Generic Factory Contract v1 harness. It accepts an order, interviews the
world, writes a mold, builds a product service in its own git repo, gates
the release on checks the builder cannot read, and serves `deliver`
from the live version.

The full operating notes are completed in M10. Until then:

```bash
python3.12 -m venv .venv
. .venv/bin/activate
pip install -e ".[dev]"
export HARNESS_SIGNING_SECRET='whsec_dGVzdC1zZWNyZXQ='
export HARNESS_FRIDAY_GUARD=0
pytest
python -m harness
```

Config is environment variables. Names are in `.env.example`.
