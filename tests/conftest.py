"""Hermetic tests. The Friday commit guard is off so tests do not sleep."""

from __future__ import annotations

import os

os.environ["HARNESS_FRIDAY_GUARD"] = "0"
os.environ["HARNESS_AUTO_RUN"] = "0"
os.environ.setdefault("HARNESS_SIGNING_SECRET", "whsec_dGVzdC1zZWNyZXQ=")
os.environ.pop("SIMHOURS_MODEL_API_KEY", None)
