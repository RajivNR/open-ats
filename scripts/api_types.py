"""Regenerate web/src/api/schema.d.ts from the backend, without a running server.

    python scripts/api_types.py

The file is generated, so it is never merged by hand. When two branches both
changed the API, take either side of a conflict in it, run this, and commit
the result. CI fails when the committed file differs from what this produces.

Run it with the project's virtualenv Python, which has the backend installed.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"


def main() -> int:
    npx = shutil.which("npx")
    if npx is None:
        print("npx was not found. Install Node 22 (see .nvmrc).", file=sys.stderr)
        return 1
    with tempfile.TemporaryDirectory() as scratch:
        spec = Path(scratch) / "openapi.json"
        with spec.open("wb") as out:
            subprocess.run([sys.executable, "-m", "ats.openapi"], cwd=ROOT, stdout=out, check=True)
        subprocess.run(
            [npx, "openapi-typescript", str(spec), "-o", "src/api/schema.d.ts"],
            cwd=WEB,
            check=True,
        )
    print("Regenerated web/src/api/schema.d.ts.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
