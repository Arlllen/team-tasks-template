"""`python -m app [--host H] [--port P]` - run the server with uvicorn.

The port defaults to `PORT` from the environment (Railway injects it), else
8101. The host defaults to 127.0.0.1 for local dev; a container passes
`--host 0.0.0.0`.
"""

from __future__ import annotations

import argparse
import dataclasses
import logging

import uvicorn

from app.config import load_settings
from app.main import create_app


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m app", description="Team Tasks server")
    parser.add_argument("--host", default="127.0.0.1", help="bind address (default 127.0.0.1)")
    parser.add_argument("--port", type=int, default=None, help="port (default: PORT or 8101)")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    settings = load_settings()
    if args.port is not None:
        # The startup log line reports settings.port; keep it the port actually bound.
        settings = dataclasses.replace(settings, port=args.port)
    uvicorn.run(create_app(settings), host=args.host, port=settings.port, log_level="info")


if __name__ == "__main__":
    main()
