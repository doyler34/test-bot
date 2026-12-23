"""Persistent self-service notification roles; no gameplay permissions.

A match starting is worth a ping to the people who want one and nobody else.
Each server gets its own mentionable role with no permissions, members opt in
from a panel of buttons, and the match alert mentions that role rather than
everyone in the guild.
"""
import logging

import discord

LOG = logging.getLogger("reforger.notification_roles")

PANEL_MARKER = "OYB • Match notifications"

# What the roles were called before they followed the server names; used to find them again.
NAMES = {"server-1": "Server One", "server-2": "Server Two", "server-3": "Server Three"}


def safe_role(role, guild):
    return (role is not None and not role.is_default() and not role.managed
            and role.permissions.value == 0 and guild.me is not None
            and guild.me.top_role > role)


async def prepare_role(bot, guild, server):
    from bot.discord.server_stats import label_for
    bot.store.db.execute("CREATE TABLE IF NOT EXISTS notification_roles (server TEXT PRIMARY KEY, role INTEGER NOT NULL)")
    bot.store.db.commit()
    row = bot.store.db.execute("SELECT role FROM notification_roles WHERE server=?", (server.id,)).fetchone()
    role = guild.get_role(row[0]) if row else None
    if role is None:
        old = NAMES.get(server.id, server.name + " Notifications")
        matches = [r for r in guild.roles if r.name == old]
        if len(matches) > 1:
            raise RuntimeError(f"Multiple notification roles named {old}; resolve duplicates")
        role = matches[0] if matches else await guild.create_role(
            name=label_for(server)[:100], permissions=discord.Permissions.none(), mentionable=True,
            reason="OYB opt-in match notifications")
    if not safe_role(role, guild):
        raise RuntimeError("Notification role must have no permissions and be below the bot role")
    if not role.mentionable:
        role = await role.edit(mentionable=True, reason="Allow opt-in match role mentions")
    name = label_for(server)[:100]
    if role.name != name:
        try:
            role = await role.edit(name=name, reason="Server name changed in OYB Control") or role
        except discord.HTTPException:
            LOG.warning("Couldn't rename the %s notification role to %s", role.name, name)
    with bot.store.db:
        bot.store.db.execute("INSERT OR REPLACE INTO notification_roles VALUES (?,?)", (server.id, role.id))
    bot.roles_by_server[server.id] = role
    return role


async def toggle_notification(bot, interaction, server_id):
    if interaction.guild_id != bot.config.guild_id:
        await interaction.response.send_message("Use this button in the OYB server.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True, thinking=True)
    # Serialize clicks and read fresh member roles so repeated clicks toggle
    # predictably without needing the privileged members gateway intent.
    async with bot.notification_role_lock:
        guild = interaction.guild
        role = bot.roles_by_server.get(server_id)
        role = guild.get_role(role.id) if role is not None else None
        if not safe_role(role, guild):
            await interaction.followup.send("An admin needs to put the bot role above the notification role and check its permissions.", ephemeral=True)
            return
        try:
            member = await guild.fetch_member(interaction.user.id)
            subscribed = any(r.id == role.id for r in member.roles)
            if subscribed:
                await member.remove_roles(role, reason="Member opted out of match alerts")
            else:
                await member.add_roles(role, reason="Member opted in to match alerts")
            state = "off" if subscribed else "on"
            await interaction.followup.send(f"Match notifications for {role.name}: **{state}**.",
                                            ephemeral=True, allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            await interaction.followup.send("Could not update your notification role. Please try again; an admin may need to check Manage Roles and the bot's role position.", ephemeral=True)


class NotificationView(discord.ui.View):
    def __init__(self, bot, server_id):
        super().__init__(timeout=None)
        self.bot = bot
        self.server_id = server_id
        button = discord.ui.Button(label="Toggle match notifications", style=discord.ButtonStyle.primary,
                                   custom_id=f"oyb:match-notifications:{server_id}")
        button.callback = self.toggle
        self.add_item(button)

    async def toggle(self, interaction):
        await toggle_notification(self.bot, interaction, self.server_id)


class ServersNotificationView(discord.ui.View):
    """One combined card: a match-notification toggle button per enabled server."""
    def __init__(self, bot):
        super().__init__(timeout=None)
        self.bot = bot
        from bot.discord.server_stats import HIDDEN, label_for
        for server in bot.config.servers:
            if not server.enabled or server.id in HIDDEN:
                continue
            button = discord.ui.Button(
                label=f"🔔 {label_for(server)}"[:80], style=discord.ButtonStyle.primary,
                custom_id=f"oyb:match-notifications:{server.id}")
            button.callback = self._toggle(server.id)
            self.add_item(button)

    def _toggle(self, server_id):
        async def handler(interaction):
            await toggle_notification(self.bot, interaction, server_id)
        return handler


PANEL_MARK = 7111


async def prepare_notifications(bot, guild, channel):
    """Make sure the roles exist and the opt-in panel is in that channel.

    Posted once and edited afterwards, the way the faction picker is, so the
    panel stays a single message however many times the bot restarts.
    """
    from bot.discord.server_stats import HIDDEN, label_for
    bot.notification_channel = channel
    ready = []
    for server in bot.config.servers:
        if server.id in HIDDEN:
            # No button to turn it off any more, so its match posts stop pinging too.
            bot.roles_by_server.pop(server.id, None)
        elif server.enabled:
            await prepare_role(bot, guild, server)
            ready.append(label_for(server))
    if not ready:
        return
    from bot.discord import look
    card = look.Card(ServersNotificationView(bot), "## 🔔 Match notifications",
                     "Get a ping when a match starts on the servers you actually play.",
                     "Press a button to turn that server's alerts on, press it again to turn them off. "
                     "No ping unless you ask for one, and nobody is pinged who did not.",
                     "\n".join(f"🔔 **{name}**" for name in ready), kind="info", marker=PANEL_MARK)
    await look.keep(channel, bot.user.id, card, PANEL_MARK, look.footer_is(PANEL_MARKER))
