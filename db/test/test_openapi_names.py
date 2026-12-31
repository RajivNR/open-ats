"""Every API shape keeps the plain name the web app refers to it by."""

from __future__ import annotations


def test_no_two_models_share_a_class_name():
    # Two Pydantic models with one class name, in two routers, make FastAPI
    # rename both by module path in the OpenAPI document, which silently breaks
    # every components["schemas"]["Name"] the web app already uses.
    from ats.api.main import app

    names = app.openapi()["components"]["schemas"]
    # Upload bodies are named from their path ("Body_upload_..._post"), which
    # is expected; a renamed model starts with its module path.
    renamed = sorted(name for name in names if name.startswith("ats__"))
    assert renamed == [], f"Rename one of each pair of models: {renamed}"
