"""Write the OpenAPI document for the docs site's API reference.

    python scripts/docs_openapi.py

Only what an API key may call goes in, decided by the same rule the server
applies (ats.core.auth.api_key_may), so routes the web app uses internally
are not documented as an API. The result is committed at
docs-site/src/openapi.json; run this again after changing those routes.
"""

from __future__ import annotations

import json
from pathlib import Path

from ats.api.main import app
from ats.core.auth import api_key_may

OUT = Path(__file__).resolve().parents[1] / "docs-site" / "src" / "openapi.json"
METHODS = ("get", "post", "put", "patch", "delete")


def main() -> None:
    spec = app.openapi()
    paths = {
        path: item
        for path, item in spec["paths"].items()
        if api_key_may(path, "GET", read_only=False) is None
    }
    # Keep only the schemas those routes still reach.
    used: set[str] = set()
    pending = [json.dumps(paths)]
    schemas = spec.get("components", {}).get("schemas", {})
    while pending:
        for name in _refs(pending.pop()):
            if name not in used and name in schemas:
                used.add(name)
                pending.append(json.dumps(schemas[name]))
    spec["paths"] = paths
    spec["components"]["schemas"] = {k: v for k, v in schemas.items() if k in used}
    spec["info"]["title"] = "openATS API"
    spec["info"]["description"] = (
        "Every request carries an API key as a bearer token: "
        "`Authorization: Bearer <key>`. Owners and administrators make keys on the "
        "Integrations page. A key reaches permitted hiring-data routes across its "
        "organization and may be read-only; administration routes are excluded. "
        "Its changes are recorded under its own name."
    )
    spec["components"]["securitySchemes"] = {
        "apiKey": {"type": "http", "scheme": "bearer", "description": "An openATS API key."}
    }
    spec["security"] = [{"apiKey": []}]
    # Each installation has its own address; the examples use a stand-in.
    spec["servers"] = [{"url": "https://ats.example.com", "description": "Your installation"}]
    OUT.write_text(json.dumps(spec, indent=2) + "\n", encoding="utf-8")
    count = sum(1 for item in paths.values() for method in item if method in METHODS)
    print(f"Wrote {OUT.name}: {count} operations on {len(paths)} paths.")


def _refs(text: str) -> list[str]:
    marker = '"#/components/schemas/'
    found = []
    start = text.find(marker)
    while start != -1:
        end = text.find('"', start + len(marker))
        found.append(text[start + len(marker) : end])
        start = text.find(marker, end)
    return found


if __name__ == "__main__":
    main()
