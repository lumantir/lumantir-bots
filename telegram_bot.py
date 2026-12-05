"""Lumantir on Telegram (long polling): /world, /watch, /worry, /whatif, /briefing and alerts in one chat.

Needs TELEGRAM_TOKEN (from @BotFather) and LUMANTIR_API_KEY. Alerts go to TELEGRAM_ALERT_CHAT_ID when it is set.
All the logic lives in lumantir_bots.core; this file only wires it to python-telegram-bot.
"""
from __future__ import annotations

import asyncio
import logging
import os

from telegram import BotCommand, LinkPreviewOptions, Update
from telegram.constants import ParseMode
from telegram.ext import Application, CommandHandler, ContextTypes

from lumantir_bots.client import MSG_NO_KEY
from lumantir_bots.core import (BRAND, COMMANDS, AlertWatcher, Commands, Settings, card_from, error_text, help_text,
                                requests_per_day, telegram_alert, telegram_error, telegram_html, tg)

log = logging.getLogger("lumantir_bots.telegram")
NO_PREVIEW = LinkPreviewOptions(is_disabled=True)


def main() -> None:
    s = Settings.from_env()
    token = os.environ.get("TELEGRAM_TOKEN", "").strip()
    if not s.api_key:
        raise SystemExit(MSG_NO_KEY)
    if not token:
        raise SystemExit("Set TELEGRAM_TOKEN (talk to @BotFather to create a bot).")
    alert_chat = os.environ.get("TELEGRAM_ALERT_CHAT_ID", "").strip()

    lm = s.client()
    commands = Commands(lm, s.cache_seconds)

    def handler_for(name: str):
        async def handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
            try:
                result = await asyncio.to_thread(commands.run, name, " ".join(context.args or []))
                text = telegram_html(card_from(result))
            except Exception as e:  # every failure becomes a friendly message
                text = telegram_error(error_text(e))
            await update.effective_message.reply_text(text, parse_mode=ParseMode.HTML, link_preview_options=NO_PREVIEW)
        return handler

    async def on_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        await update.effective_message.reply_text(f"<b>{BRAND}</b>\n{tg(help_text(), 3000)}", parse_mode=ParseMode.HTML,
                                                  link_preview_options=NO_PREVIEW)

    async def post_init(app: Application) -> None:
        await app.bot.set_my_commands([BotCommand(name, desc[:256]) for name, (_, desc) in COMMANDS.items()])

    app = Application.builder().token(token).post_init(post_init).build()
    for name in COMMANDS:
        app.add_handler(CommandHandler(name, handler_for(name)))
    app.add_handler(CommandHandler(["start", "help"], on_help))

    if alert_chat:
        watcher = AlertWatcher.from_settings(lm, s)

        async def alerts(context: ContextTypes.DEFAULT_TYPE) -> None:
            for ev in await asyncio.to_thread(watcher.poll):
                try:
                    await context.bot.send_message(alert_chat, telegram_alert(ev), parse_mode=ParseMode.HTML,
                                                   link_preview_options=NO_PREVIEW)
                except Exception:
                    log.exception("alerts: could not post")

        log.info("alerts every %s min (%s requests/day) to %s", watcher.every_minutes,
                 requests_per_day(watcher.every_minutes), alert_chat)
        app.job_queue.run_repeating(alerts, interval=watcher.interval_seconds, first=10)

    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"))
    main()
