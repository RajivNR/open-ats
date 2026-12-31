"""Domain services and background jobs must not depend on HTTP transport code."""

from __future__ import annotations

import ast
from pathlib import Path


def test_core_and_worker_do_not_import_http_layer():
    source = Path(__file__).resolve().parents[2] / "src" / "ats"
    paths = [*source.joinpath("core").rglob("*.py"), source / "worker.py"]
    violations = []
    for path in paths:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            imports = []
            if isinstance(node, ast.ImportFrom):
                imports = [node.module or ""]
                if node.module == "ats":
                    imports += [f"ats.{alias.name}" for alias in node.names]
            elif isinstance(node, ast.Import):
                imports = [alias.name for alias in node.names]
            if any(
                name == "ats.api" or name.startswith(("ats.api.", "fastapi", "starlette"))
                for name in imports
            ):
                violations.append(f"{path.relative_to(source)}:{node.lineno}")
    assert violations == [], "Move shared behaviour into core services: " + ", ".join(violations)
