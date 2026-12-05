"""`python -m lumantir_bots` starts the bot named in the BOT environment variable (discord, slack or telegram)."""
from __future__ import annotations

import importlib
import logging
import os
import sys

ENTRYPOINTS = {"discord": "discord_bot", "slack": "slack_bot", "telegram": "telegram_bot"}


def entrypoint(bot: str | None) -> str:
    name = str(bot or "").strip().lower()
    if name not in ENTRYPOINTS:
        raise SystemExit(f"Set BOT to one of: {', '.join(ENTRYPOINTS)} (got {bot!r}).")
    return ENTRYPOINTS[name]


def main(argv: list[str] | None = None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    module = importlib.import_module(entrypoint(argv[0] if argv else os.environ.get("BOT")))
    module.main()


if __name__ == "__main__":
    main()
