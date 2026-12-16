"""Update keys in the local .env in place, without printing any value.

Values are read from environment variables named CGSET_<KEY> so they never appear on a
command line. Keys missing from .env are appended. Usage (from bootstrap_daily.sh):

    CGSET_AOAI_API_KEY=... CGSET_AOAI_ENDPOINT=... python infra/set_env.py
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

ENV = Path(__file__).resolve().parent.parent / ".env"
PREFIX = "CGSET_"


def main() -> int:
    updates = {k[len(PREFIX) :]: v for k, v in os.environ.items() if k.startswith(PREFIX) and v}
    if not updates:
        print("set_env: nothing to update")
        return 0
    lines = ENV.read_text(encoding="utf-8").splitlines() if ENV.exists() else []
    seen: set[str] = set()
    for i, line in enumerate(lines):
        m = re.match(r"^([A-Z0-9_]+)=", line)
        if m and m.group(1) in updates:
            lines[i] = f"{m.group(1)}={updates[m.group(1)]}"
            seen.add(m.group(1))
    lines += [f"{k}={v}" for k, v in updates.items() if k not in seen]
    ENV.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"set_env: updated {', '.join(sorted(updates))}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
