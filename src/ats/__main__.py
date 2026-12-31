"""Entry point.

    python -m ats

This exists because of one Windows detail. asyncio defaults to the Proactor
event loop there and psycopg's async mode cannot run on it. Setting the policy
before calling `uvicorn.run` is not enough, because uvicorn sets its own policy
when it starts. So we build the loop ourselves and hand uvicorn a server to run
inside it, which is the only ordering that holds.

On Linux and macOS none of this applies and `uvicorn ats.api.main:app` works
directly.
"""

from __future__ import annotations

import asyncio
import sys


def main() -> None:
    import uvicorn

    from ats.config import settings

    cfg = settings()
    config = uvicorn.Config(
        "ats.api.main:app",
        host=cfg.host,
        port=cfg.port,
        log_level="debug" if cfg.debug else "info",
    )
    server = uvicorn.Server(config)

    if sys.platform == "win32":
        # Runner rather than asyncio.run: it takes a loop factory, so the loop
        # type is ours to decide rather than the policy's.
        with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
            runner.run(server.serve())
    else:
        asyncio.run(server.serve())


if __name__ == "__main__":
    main()
