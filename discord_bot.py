"""Lumantir on Discord: /world, /watch, /worry, /whatif, /briefing and alerts in one channel.

Needs DISCORD_TOKEN and LUMANTIR_API_KEY. Alerts go to DISCORD_ALERT_CHANNEL_ID when it is set.
All the logic lives in lumantir_bots.core; this file only wires it to discord.py.
"""
from __future__ import annotations

import asyncio
import logging
import os

import discord
from discord import app_commands

from lumantir_bots.client import MSG_NO_KEY
from lumantir_bots.core import (COMMANDS, AlertWatcher, Commands, Settings, card_from, discord_alert, discord_embed,
                                discord_error, error_text, requests_per_day)

log = logging.getLogger("lumantir_bots.discord")


def main() -> None:
    s = Settings.from_env()
    token = os.environ.get("DISCORD_TOKEN", "").strip()
    if not s.api_key:
        raise SystemExit(MSG_NO_KEY)
    if not token:
        raise SystemExit("Set DISCORD_TOKEN (Discord Developer Portal → your app → Bot → Token).")
    alert_channel = int(os.environ.get("DISCORD_ALERT_CHANNEL_ID") or 0)

    lm = s.client()
    commands = Commands(lm, s.cache_seconds)
    bot = discord.Client(intents=discord.Intents.default(), allowed_mentions=discord.AllowedMentions.none())
    tree = app_commands.CommandTree(bot)
    tasks: set[asyncio.Task] = set()

    async def answer(interaction: discord.Interaction, name: str, arg: str = "") -> None:
        await interaction.response.defer(thinking=True)
        try:
            result = await asyncio.to_thread(commands.run, name, arg)
            embed = discord_embed(card_from(result))
        except Exception as e:  # every failure becomes a friendly message
            embed = discord_error(error_text(e))
        await interaction.followup.send(embed=discord.Embed.from_dict(embed))

    @tree.command(name="world", description=COMMANDS["world"][1][:100])
    async def world(interaction: discord.Interaction):
        await answer(interaction, "world")

    @tree.command(name="watch", description=COMMANDS["watch"][1][:100])
    @app_commands.describe(region="A strait, a sea, a country or a world region, for example hormuz")
    async def watch(interaction: discord.Interaction, region: str):
        await answer(interaction, "watch", region)

    @tree.command(name="worry", description=COMMANDS["worry"][1][:100])
    @app_commands.describe(topic="A country, a market or a word, for example oil")
    async def worry(interaction: discord.Interaction, topic: str):
        await answer(interaction, "worry", topic)

    @tree.command(name="whatif", description=COMMANDS["whatif"][1][:100])
    @app_commands.describe(shock="For example: Hormuz closes for 14 days")
    async def whatif(interaction: discord.Interaction, shock: str):
        await answer(interaction, "whatif", shock)

    @tree.command(name="briefing", description=COMMANDS["briefing"][1][:100])
    async def briefing(interaction: discord.Interaction):
        await answer(interaction, "briefing")

    async def alerts_loop() -> None:
        await bot.wait_until_ready()
        watcher = AlertWatcher.from_settings(lm, s)
        log.info("alerts every %s min (%s requests/day) to channel %s", watcher.every_minutes,
                 requests_per_day(watcher.every_minutes), alert_channel)
        channel = bot.get_channel(alert_channel) or await bot.fetch_channel(alert_channel)
        while not bot.is_closed():
            try:
                for ev in await asyncio.to_thread(watcher.poll):
                    await channel.send(embed=discord.Embed.from_dict(discord_alert(ev)))
            except Exception:
                log.exception("alerts: could not post")
            await asyncio.sleep(watcher.interval_seconds)

    async def setup_hook() -> None:
        await tree.sync()
        if alert_channel:
            t = asyncio.create_task(alerts_loop())
            tasks.add(t)
            t.add_done_callback(tasks.discard)

    bot.setup_hook = setup_hook
    bot.run(token, log_handler=None)


if __name__ == "__main__":
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"))
    main()
