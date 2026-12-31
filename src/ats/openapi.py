"""Print the API's OpenAPI document without starting a server.

    python -m ats.openapi > openapi.json

The React client's types are generated from this document. CI regenerates them
and fails when the committed file differs, so a backend change that alters the
contract cannot land without the matching frontend types.
"""

from __future__ import annotations

import json
import sys


def main() -> None:
    from ats.api.main import app

    json.dump(app.openapi(), sys.stdout, indent=2, sort_keys=False)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
