# Three server notification channels

This optional mode uses one Discord bot for three read-only text channels.
Each server gets a category such as `🟢 SERVER ONE · ~25 MIN`. Category IDs and
last rename attempts are saved in the notification database. Updates are at least
five minutes apart (checked every 30 seconds); Discord rate limits can delay them.
This applies to start/end transitions too, so headings can briefly show old state.
Inactive servers show COMING SOON; servers without a detected match show WAITING.
The bot moves each managed information channel below its category. It also moves
the existing VOICE_CHANNEL_ID beneath VOICE_TIMER_SERVER_ID (default server-1),
preserving voice permissions. It clears the old voice status and no longer runs
a timer there. Additional voice channels can be moved under the category manually.

The permanent information card shows the detected match's start time and a
Discord relative timestamp, including matches older than the announcement's
30-minute lifetime. Cards update on match start/end; relative timestamps do not
require periodic message edits. Only Toggle match notifications remains as a
button; Check match time has been removed.

- **server-1-vanilla:** enabled; watches the existing REFORGER_LOG_DIR.
  Includes the supplied OYB in-game rules, condensed without changing their meaning.
  Only vanilla/unmodded is confirmed; unspecified settings are labelled accordingly.
- **server-2** and **server-3:** coming-soon information channels. Disabled game
  monitors mean no fake match announcements.

Each channel has one permanent settings/rules message. A detected GAME transition
posts a new match announcement with a relative start timestamp. The announcement
is deleted 30 minutes after the match started, normally within the worker's five-second
check interval. Discord rate limits and downtime can delay deletion.

Members opt in or out with the **Toggle match notifications** button on each
information card. The bot creates Server One, Server Two and Server Three roles
with no permissions. Announcements mention only the matching role; no everyone,
here or user mentions are allowed. Confirmation is private to the clicking member.
Buttons are restored on startup. Delivery still depends on each member's Discord
and device settings, including suppression of role mentions.

The bot's highest role must be above the notification roles. The roles are
mentionable so the bot can ping them without broad Mention Everyone permission.
Other members may also mention those roles wherever they can send messages.

For an existing installation, run `.venv/bin/python -m deploy.update_server_rules`
after pulling this update and before restarting the bot. This backs up the local
JSON and changes only Server 1's rules to the shorter version.

## Enable on the existing VPS

Grant the bot **Manage Channels**, **Manage Roles** (channel permission overwrites),
**View Channel**, **Send Messages**, **Embed Links** and **Read Message History**.
Do not give Administrator just for this feature. Administrators and the server
owner can still write because Discord allows them to bypass channel overwrites.

Then run:

```bash
cd /root/test-bot && git pull --ff-only origin main && { test -f servers.local.json || cp servers.example.json servers.local.json; } && sed -i '/^[[:space:]]*SERVERS_CONFIG[[:space:]]*=/d' .env && printf '\nSERVERS_CONFIG=servers.local.json\n' >> .env && systemctl restart reforger-timer
```

The game server stays running. The three channels are created when the bot connects.
Existing unrelated channels are not repurposed, even if their names match.

## Add the future game servers

Edit servers.local.json. Set each future server's enabled value to true, add its
real readable log_dir, settings and rules, then restart reforger-timer. Each active
server needs its own log directory. Optional a2s_host and a2s_port must be supplied
together. Keep each id unchanged: it identifies the server's channel and announcements.

The JSON contains exactly three entries. Settings allow up to 1024 characters and
rules up to 4096. Keep local customisations in servers.local.json so updates do not
overwrite them.

## Restart behaviour

Category updates wait for the first monitor scan, so restarting the bot cannot
spend its rename budget displaying WAITING before recovering the current match.
The same log start record restores the same elapsed time and announcement key.
A new game-server log session, or POSTGAME followed by GAME, starts a new clock.
An empty/missing log clears detected match state until a new start is observed.
The category may retain its old heading until the five-minute rename cooldown
expires; the information card uses the new state as soon as detected.

The bot only reads the game logs. It never changes game saves or performs wipes.
If a game restart loads a saved campaign, the timer measures the new process's
GAME session; it does not claim to measure that campaign's lifetime across saves.

If PLAYTIME_ENABLED=true, each enabled server also runs the experimental
playtime tracker using its JSON server id. The existing server-1 totals carry
over when using the bundled configuration. Use the report command with
`--server server-2` or `--server server-3` for future servers. See PLAYTIME.md.

data/notifications.sqlite3 records channel IDs, information-message IDs, match
identities, announcement IDs and deletion deadlines. Keep this file when updating
or restarting; it is not committed to Git. Only run one instance against this
database and Discord setup.

An existing match less than 30 minutes old can be announced on first setup.
Already-recorded matches are not announced again after a bot restart, even if
their announcements have been deleted. Older recovered matches are not announced.
An unsent announcement for a match already 30 minutes old is discarded rather than sent late.
Previously posted alerts use this same match-start deadline after upgrading.

The bot also checks its own channel history after an interrupted send to recover
a message accepted before its ID could be saved. Pending deletions resume after a
restart, including announcements whose deadlines passed while the bot was offline.
It never purges the channel or schedules deletion of the information message.

## Settings

Everything the bot reads from .env goes through `bot/config.py`, and it is read
live, so a channel or role picked in OYB Control is used without a restart. At
start-up the bot checks .env and logs `Setting ignored: ...` for any value it
can't use (an ID with letters in it, a number like `80a`, a switch that isn't on
or off). It still starts, and that setting behaves as if it weren't set.

## Features

Each part of the bot runs as its own cog (`bot/core.py`). If one crashes, it is
logged as `<name> stopped with an error` and started again a minute later while
the rest keep going. Switch any of them off with a comma-separated list in .env,
for example `BOT_FEATURES_OFF=heli_board,mortar`, then restart the bot:

| Name | What it runs |
|---|---|
| match_alerts | match-started posts and the #servers card refresh |
| ranks | rank sync and roles, `/rank` |
| message_xp | XP for Discord posts |
| combat | kill feed ingest, `/stats`, `/lifetime` |
| leaderboard | the weekly leaderboard board |
| weekly_winners | the weekly winners post |
| live_board | the live match board |
| match_results | the end-of-match results post |
| heli_board | the heli pilots board |
| server_stats | the SERVER STATS channels |
| maintenance | database tidy-up |
| ban_roles | ban roles from the panel's bans |
| ban_tickets | spotting banned players opening tickets |
| welcome | the Start here message and arrivals |
| mortar | the mortar web page and `/mortar` |
| help | `/help`, listing whichever commands are on |

Switching a feature off stops its job, its Discord events and its slash command.
The server channels, linking panel and onboarding are always set up.

## Verification

```bash
journalctl -u reforger-timer -n 30 --no-pager
```

Look for “Ready: three read-only channels; 1 active game monitors”, followed by
“Discord accepted match announcement” on a new match and “Deleted expired
announcement” after the deadline.
