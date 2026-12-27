"""How OYB messages look on Discord, on a phone first and a PC second.

Every board and notice is a Components V2 card: one container with a colour
strip for the kind of message, a short heading, text lines and a footer in
small grey text. Tables are fixed-width code blocks narrow enough not to wrap
on a phone (Discord wraps a code block there at about 30 characters), so names
are cut short and the side goes last. Times are Discord timestamps, which every
reader sees in their own time zone and which count up on their own.
"""
from __future__ import annotations

import unicodedata
from datetime import datetime

import discord

# One colour per kind of message, so a glance says what it is.
COLOURS = {
    "live": 0x3BA55D,      # a match on air
    "house": 0xA9BC8C,     # boards and results
    "info": 0x5865F2,      # help, how-tos, links
    "good": 0x57F287,      # done, approved, welcome
    "warn": 0xFAA61A,      # needs a look
    "bad": 0xED4245,       # bans, errors, refused
    "staff": 0x9B59B6,     # staff-only notices
}
# Discord's cap on the text of all text displays in one message.
TEXT_LIMIT = 4000
NAME = 11
SIDES = {"US": "US", "USSR": "RU", "FIA": "FIA"}
HELI_NOTE = "heli kills are on the heli board"
OPPOSITE = {"US": "USSR", "USSR": "US"}


def colour(kind):
    """The colour for a kind of message; a number (an owner's own pick) is used as it is."""
    return kind if isinstance(kind, int) else COLOURS.get(kind, COLOURS["house"])


def clean_name(value, width=NAME):
    """Player text kept inside its table cell, Markdown and control characters included."""
    value = "".join(" " if ch.isspace() else ch for ch in str(value)
                    if not unicodedata.category(ch).startswith("C"))
    value = " ".join(value.replace("`", "'").split()) or "Unknown player"
    return value[:width - 1] + "…" if len(value) > width else value


def side_code(faction, switched=False):
    if not faction:
        return "-"
    return SIDES.get(faction, faction[:3]) + ("*" if switched else "")


def table(rows, offset=0):
    """The standings as a narrow code block. A row is (name, kills, deaths) and an optional side tag,
    which goes last so a long name can never push it off a phone screen."""
    if not rows:
        return ""
    # Fixed widths, so every page of a board lines up the same and none wraps on a phone.
    place = max(3, len(str(offset + len(rows))))
    kills = max(4, 1 + max(len(str(r[1])) for r in rows))
    deaths = max(4, 1 + max(len(str(r[2])) for r in rows))
    sided = any(len(r) > 3 and r[3] for r in rows)
    lines = [f"{'#':>{place}} {'Name':{NAME}}{'K':>{kills}}{'D':>{deaths}}"]
    for position, (name, k, d, *side) in enumerate(rows, offset + 1):
        line = f"{position:>{place}} {clean_name(name):{NAME}}{k:>{kills}}{d:>{deaths}}"
        if sided:
            line += f" {(side[0] if side else '') or '-'}"
        lines.append(line)
    return "```\n" + "\n".join(lines) + "\n```"


def tables(rows, budget):
    """The standings split into code blocks of at most `budget` characters each, in order."""
    return tables_from(rows, 0, budget)


def tables_from(rows, start, budget):
    """tables() for the rows from `start` on, numbered on from there."""
    blocks, at = [], start
    while at < len(rows):
        size = len(rows) - at
        while size > 1 and len(table(rows[at:at + size], at)) > budget:
            size -= 1
        blocks.append(table(rows[at:at + size], at))
        at += size
    return blocks


def stamp(when, style="t"):
    """A Discord timestamp: t = 14:05, R = 25 minutes ago, f = 8 December 2026 14:05."""
    if isinstance(when, datetime):
        when = when.timestamp()
    return f"<t:{int(when)}:{style}>"


def score(found, cap=None, ended=False):
    """(headline, detail) for the control points: "US 5 – 2 RU", then who is winning.
    Only control points count, and a side needs `cap` of them (the server's m_iControlPointsCap)
    before its countdown starts. ("", "") when the autosaves can't say."""
    if not found or not found.get("total"):
        return "", ""
    points = found.get("points") or {}
    us, ru = points.get("US", 0), points.get("USSR", 0)
    headline = f"US {us} – {ru} RU"
    others = {s: n for s, n in points.items() if s not in ("US", "USSR") and n}
    if others:
        headline += " · " + " · ".join(f"{side_code(s)} {n}" for s, n in sorted(others.items()))
    to_win = f"{cap} to win" if cap else f"{found['total']} on the map"
    if ended:
        if found.get("winner"):
            return headline, f"🏆 **{side_code(found['winner'])} won** · held the control points until the countdown ran out"
        return headline, f"Control points · {to_win} · no winner, the match ended before a countdown ran out"
    side, left = found.get("side"), found.get("left")
    if side:
        other = side_code(OPPOSITE.get(side, "")) if side in OPPOSITE else "the others"
        if left is not None and left > 0:
            minutes = max(1, round(left / 60))
            return headline, f"**{side_code(side)} is winning** · wins in about {minutes} min unless {other} takes one back"
        return headline, f"**{side_code(side)} is winning** · the countdown is about to run out"
    if not cap:
        return headline, f"Control points · {to_win} · no one is winning yet"
    held = {s: n for s, n in points.items() if n}
    top = max(held.values(), default=0)
    if top >= cap:
        leader = max(held, key=held.get)
        return headline, f"**{side_code(leader)} is winning** · holds {top} of {cap}, countdown starting"
    if not top:
        return headline, f"Control points · {to_win} · no one holds any yet"
    order = {"US": 0, "USSR": 1}
    leaders = [side_code(s) for s in sorted(held, key=lambda s: (order.get(s, 2), s)) if held[s] == top]
    who = f"{leaders[0]} needs" if len(leaders) == 1 else " and ".join(leaders) + " each need"
    return headline, f"Control points · {to_win} · no one is winning yet · {who} {cap - top} more"


def bases_line(bases):
    """'Bases at the end · US 24 · RU 16', most first; blank without a save."""
    if not bases:
        return ""
    held = " · ".join(f"{side_code(s)} {n}" for s, n in sorted(bases.items(), key=lambda kv: -kv[1]))
    return f"Bases at the end · {held}"


def small(*parts):
    """A footer line in Discord's small grey text."""
    text = " · ".join(str(p) for p in parts if p)
    return "\n".join(f"-# {line}" for line in text.splitlines() if line.strip())


def card(*blocks, kind="house", marker=None, buttons=(), ping=None):
    """One Components V2 message: a coloured container holding the text blocks in order.
    A block is text, None (skipped), "---" for a divider, or a ready-made item such as a picture. `marker` is a number kept on the
    container so the bot can find its own message again after a restart. Buttons go in a row
    under the text, inside the card. `ping` (a role or member mention) goes on its own line above
    the card, where Discord notifies it like a normal message would."""
    view = discord.ui.LayoutView(timeout=None)
    if ping:
        view.add_item(discord.ui.TextDisplay(ping))
    container = discord.ui.Container(accent_colour=colour(kind), id=marker)
    for block in blocks:
        if not block:
            continue
        if block == "---":
            container.add_item(discord.ui.Separator())
        elif isinstance(block, discord.ui.Item):
            container.add_item(block)
        else:
            container.add_item(discord.ui.TextDisplay(block))
    if buttons:
        row = discord.ui.ActionRow()
        for button in buttons:
            row.add_item(button)
        container.add_item(row)
    view.add_item(container)
    return view


class Card(discord.ui.LayoutView):
    """card() for a message whose buttons and menus come from a classic View.
    The View's own items go in rows under the text, so their callbacks and the
    View's checks run as before; the View is kept as `inner`."""

    def __init__(self, view, *blocks, kind="house", marker=None, ping=None):
        super().__init__(timeout=view.timeout)
        self.inner = view
        if ping:
            self.add_item(discord.ui.TextDisplay(ping))
        self.container = discord.ui.Container(accent_colour=colour(kind), id=marker)
        for block in blocks:
            if not block:
                continue
            if isinstance(block, discord.ui.Item):
                self.container.add_item(block)      # a picture, say
            else:
                self.container.add_item(discord.ui.Separator() if block == "---" else discord.ui.TextDisplay(block))
        for row in item_rows(view.children):
            self.container.add_item(row)
        self.add_item(self.container)

    async def interaction_check(self, interaction):
        return await self.inner.interaction_check(interaction)

    async def on_timeout(self):
        await self.inner.on_timeout()

    async def on_error(self, interaction, error, item):
        await self.inner.on_error(interaction, error, item)


def item_rows(items):
    """Classic View items as action rows: by their `row` when set, otherwise in order,
    five buttons or one menu to a row."""
    fixed, loose = {}, []
    for item in items:
        if item.row is not None:
            fixed.setdefault(item.row, []).append(item)
            continue
        menu = isinstance(item, discord.ui.Select)
        if not loose or menu or len(loose[-1]) >= 5 or isinstance(loose[-1][0], discord.ui.Select):
            loose.append([])
        loose[-1].append(item)
    built = []
    for group in loose + [fixed[n] for n in sorted(fixed)]:
        row = discord.ui.ActionRow()
        for item in group:
            item.row = None
            row.add_item(item)
        built.append(row)
    return built


def footer_is(*texts):
    """Recognises a message of ours in the old embed look by its footer text."""
    return lambda message: any(e.footer and e.footer.text in texts for e in getattr(message, "embeds", None) or ())


async def keep(channel, bot_id, view, marker, legacy=None, known=None, limit=50):
    """Post a card once and edit it from then on, so a panel stays one message however often
    the bot restarts. `known` is a message already found (from a saved id) to try first.
    `legacy(message)` spots the same panel in the old embed look: that can't be turned into a
    card, so it is deleted and the card posted in its place. Returns the card's message."""
    none = discord.AllowedMentions.none()

    def ours(message):
        return message is not None and getattr(message.author, "id", None) == bot_id
    found = known if ours(known) and (marked(known, marker) or (legacy and legacy(known))) else None
    if found is None:
        async for message in channel.history(limit=limit):
            if ours(message) and (marked(message, marker) or (legacy and legacy(message))):
                found = message
                if marked(message, marker):
                    break
    if found is not None and not marked(found, marker):
        try:
            await found.delete()
        except discord.HTTPException:
            pass
        found = None
    if found is None:
        return await channel.send(view=view, silent=True, allowed_mentions=none)
    if not unchanged(found, view):
        await found.edit(view=view, allowed_mentions=none)
    return found


def text_of(blocks):
    return sum(len(b) for b in blocks if b and b != "---")


def message_text(message):
    """Every text display in a Components V2 message, joined, for recognising it later."""
    found = []

    def walk(components):
        for component in components or ():
            if isinstance(component, discord.components.TextDisplay):
                found.append(component.content)
            walk(getattr(component, "children", None))
    walk(getattr(message, "components", None))
    return "\n".join(found)


def blocks_of(message):
    """The text blocks and dividers of a card we sent, in order, to build its next version from."""
    found = []

    def walk(components):
        for component in components or ():
            if isinstance(component, discord.components.TextDisplay):
                found.append(component.content)
            elif isinstance(component, discord.components.SeparatorComponent):
                found.append("---")
            elif not isinstance(component, discord.components.ActionRow):
                walk(getattr(component, "children", None))
    walk(getattr(message, "components", None))
    return found


def parsed(view):
    """A view as Discord hands it back on a message: component objects, not ui items."""
    return [discord.components._component_factory(c, None) for c in view.to_components()]


def marked(message, marker):
    """True for a Components V2 message whose container carries `marker`."""
    return any(isinstance(c, discord.components.Container) and c.id == marker
               for c in getattr(message, "components", None) or ())


def view_text(view):
    """Every text display in a view we built, joined; what the message will read."""
    found = []

    def walk(items):
        for item in items:
            if isinstance(item, discord.ui.TextDisplay):
                found.append(item.content)
            walk(getattr(item, "children", ()))
    walk(view.children)
    return "\n".join(found)


def first_line(view):
    """The first text the view shows, such as the ping above a card."""
    text = view_text(view)
    return text.split("\n", 1)[0] if text else ""


def view_colour(view):
    container = next((i for i in view.children if isinstance(i, discord.ui.Container)), None)
    accent = getattr(container, "accent_colour", None)
    return getattr(accent, "value", accent)


def fingerprint(components):
    """What a message shows (colour, text, dividers, buttons), ignoring the ids Discord adds."""
    found = []

    def walk(items):
        for item in items or ():
            if isinstance(item, discord.components.TextDisplay):
                found.append(("text", item.content))
            elif isinstance(item, discord.components.Button):
                found.append(("button", item.custom_id, item.url, item.label, item.disabled, int(item.style.value)))
            elif isinstance(item, discord.components.SeparatorComponent):
                found.append(("divider",))
            elif isinstance(item, discord.components.Container):
                found.append(("card", getattr(item.accent_colour, "value", None)))
            walk(getattr(item, "children", None))
    walk(components)
    return found


def view_fingerprint(view):
    return fingerprint(parsed(view))


def unchanged(message, view):
    """True when the message already shows exactly what the view would."""
    return not message.embeds and not message.content and \
        fingerprint(getattr(message, "components", None)) == view_fingerprint(view)
