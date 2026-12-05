"""Lumantir on Slack, in Socket Mode (no public URL): /world, /watch, /worry, /whatif, /briefing and alerts.

Needs SLACK_BOT_TOKEN (xoxb-...), SLACK_APP_TOKEN (xapp-..., scope connections:write) and LUMANTIR_API_KEY.
Alerts go to SLACK_ALERT_CHANNEL when it is set. Create the app from slack-manifest.yml.
All the logic lives in lumantir_bots.core; this file only wires it to slack_bolt.
"""
from __future__ import annotations

import logging
import os
import threading

from slack_bolt import App
from slack_bolt.adapter.socket_mode import SocketModeHandler

from lumantir_bots.client import MSG_NO_KEY
from lumantir_bots.core import (COMMANDS, AlertWatcher, Commands, Settings, card_from, error_text, requests_per_day,
                                slack_alert, slack_error, slack_message)

log = logging.getLogger("lumantir_bots.slack")


def main() -> None:
    s = Settings.from_env()
    bot_token = os.environ.get("SLACK_BOT_TOKEN", "").strip()
    app_token = os.environ.get("SLACK_APP_TOKEN", "").strip()
    if not s.api_key:
        raise SystemExit(MSG_NO_KEY)
    if not bot_token or not app_token:
        raise SystemExit("Set SLACK_BOT_TOKEN (xoxb-...) and SLACK_APP_TOKEN (xapp-...).")
    alert_channel = os.environ.get("SLACK_ALERT_CHANNEL", "").strip()

    lm = s.client()
    commands = Commands(lm, s.cache_seconds)
    app = App(token=bot_token)

    def handler_for(name: str):
        def handler(ack, command, respond):
            ack()
            try:
                msg = slack_message(card_from(commands.run(name, command.get("text") or "")))
            except Exception as e:  # every failure becomes a friendly message
                msg = slack_error(error_text(e))
            respond(response_type="in_channel", **msg)
        return handler

    for name in COMMANDS:
        app.command(f"/{name}")(handler_for(name))

    if alert_channel:
        watcher = AlertWatcher.from_settings(lm, s)
        stop = threading.Event()

        def alerts_loop():
            log.info("alerts every %s min (%s requests/day) to %s", watcher.every_minutes,
                     requests_per_day(watcher.every_minutes), alert_channel)
            while not stop.is_set():
                try:
                    for ev in watcher.poll():
                        app.client.chat_postMessage(channel=alert_channel, unfurl_links=False, **slack_alert(ev))
                except Exception:
                    log.exception("alerts: could not post")
                stop.wait(watcher.interval_seconds)

        threading.Thread(target=alerts_loop, name="lumantir-alerts", daemon=True).start()

    SocketModeHandler(app, app_token).start()


if __name__ == "__main__":
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"))
    main()
