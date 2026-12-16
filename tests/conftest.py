"""Test-wide settings. The A2A SDK reads this at import time (same setting as docker-compose.yml)."""

import os

os.environ.setdefault("OTEL_INSTRUMENTATION_A2A_SDK_ENABLED", "false")
