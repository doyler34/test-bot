"""The bot's core: a commands.Bot that runs each feature as its own cog.

A feature is a background job, the Discord events it listens to and the slash
commands it owns. Its commands are on the bot's one command tree only while its
cog is loaded, the same as a cog's own app commands. Each one starts and stops on its own: a feature that crashes
is logged and started again a minute later while the rest carry on, and any
feature can be switched off with BOT_FEATURES_OFF (comma separated names).
"""
from __future__ import annotations

import asyncio
import logging
import os

import discord
from discord.ext import commands

LOG = logging.getLogger("reforger.core")
TRUTHY = ("1", "true", "yes", "on")
RESTART_AFTER = 60
SYNC_RETRIES = (0, 30, 120, 300)


def switched_off() -> set[str]:
    return {name.strip().lower() for name in os.getenv("BOT_FEATURES_OFF", "").split(",") if name.strip()}


def bot_intents() -> discord.Intents:
    intents = discord.Intents.default()
    intents.voice_states = True
    # Privileged intents only when they are also enabled in the Developer
    # Portal, so the bot never fails to log in by default.
    if os.getenv("ENABLE_MEMBERS_INTENT", "").strip().lower() in TRUTHY:
        intents.members = True
    if os.getenv("ENABLE_PRESENCE_INTENT", "").strip().lower() in TRUTHY:
        intents.presences = True
    return intents


class Feature(commands.Cog):
    """One feature as a cog. The job is looked up on its owner when it starts,
    so the owner can be swapped or patched after the bot is built."""

    def __init__(self, bot, name, owner=None, job=None, events=None, slash=(), close=None):
        self.__cog_name__ = name
        self.bot = bot
        self.name = name
        self.owner = owner
        self.job = job
        self.events = dict(events or {})
        self.slash = tuple(slash)
        self.closer = close
        self.task = None
        self.closed = False

    async def cog_load(self):
        for event, handler in self.events.items():
            self.bot.add_listener(handler, event)
        for command in self.slash:
            self.bot.tree.add_command(command, guild=self.bot.guild_object, override=True)

    async def cog_unload(self):
        for event, handler in self.events.items():
            self.bot.remove_listener(handler, event)
        for command in self.slash:
            self.bot.tree.remove_command(command.name, guild=self.bot.guild_object)
        await self.stop()

    def start(self):
        if self.job and (self.task is None or self.task.done()):
            self.closed = False
            self.task = asyncio.create_task(self.keep_running(), name=f"feature:{self.name}")
        return self.task

    async def keep_running(self):
        while True:
            try:
                await getattr(self.owner, self.job)()
                return
            except asyncio.CancelledError:
                raise
            except Exception:
                LOG.exception("%s stopped with an error; starting it again in %ss", self.name, RESTART_AFTER)
            await asyncio.sleep(RESTART_AFTER)

    async def stop(self):
        if self.closed:
            return
        self.closed = True
        if self.closer:
            try:
                await getattr(self.owner, self.closer)()
            except Exception:
                LOG.exception("%s did not close cleanly", self.name)
        if self.task and not self.task.done():
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)


class OybBot(commands.Bot):
    """commands.Bot with the feature list, one slash command tree and nothing
    else. Prefix commands are not used, so messages are never parsed for them."""

    def __init__(self, guild_id):
        super().__init__(command_prefix=commands.when_mentioned, help_command=None, intents=bot_intents())
        self.guild_object = discord.Object(id=guild_id)
        self.features: list[Feature] = []

    def feature(self, name, **parts):
        if name in switched_off():
            LOG.info("%s is switched off (BOT_FEATURES_OFF)", name)
            return None
        added = Feature(self, name, **parts)
        self.features.append(added)
        return added

    async def load_features(self):
        for feature in self.features:
            await self.add_cog(feature)

    def start_features(self):
        return [task for task in (feature.start() for feature in self.features) if task]

    async def stop_features(self):
        for feature in self.features:
            await feature.stop()

    async def on_message(self, message):
        pass

    async def sync_commands(self):
        # Retry failures without taking anything else offline.
        for delay in SYNC_RETRIES:
            if delay:
                await asyncio.sleep(delay)
            try:
                await self.tree.sync(guild=self.guild_object)
                for command in self.tree.get_commands(guild=self.guild_object):
                    LOG.info("OYB /%s command ready", command.name)
                return
            except discord.HTTPException:
                LOG.exception("Could not register the slash commands; check applications.commands authorization")
