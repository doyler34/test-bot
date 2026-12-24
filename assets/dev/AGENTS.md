# OYB website: rules for AI assistants

Read this whole file before you change anything. It applies to Claude, ChatGPT,
Codex, Copilot, Cursor and any other assistant.

The person you are helping is probably new to this. Use short, simple answers and
everyday words, do one thing at a time, and never present a guess as a fact. If something
isn't covered here or in the repo, say you don't know and ask.

## What this repo is

- A copy of the public OYB Gaming website, for the dev team to work on.
- **Nothing here goes live by itself.** The live site, oybgaming.com, runs from
  separate code. A main dev moves approved work over by hand.
- Plain HTML, CSS and JavaScript in `site/`. No framework, no build step, no
  packages to install. Keep it that way.
- `README.md` says which file is which page. `API.md` describes the data. If
  this file and `API.md` disagree about the data, check the live API and say so.

## Before you write code

1. Read `README.md` and the files for the page you're changing.
2. Look for something that already does the job, and reuse it.
3. Say in two or three lines what you'll change and in which files.

## Rules

**Always**
- Put every value from the API through `esc()` before it goes into HTML. Players
  choose their own names, so a name can contain code.
- Handle loading, empty and failed data. Servers are often offline and many
  fields can be empty or `null`.
- Make it work on a phone first, then on a desktop.
- Match the colours, fonts, spacing and class names already on the site.
- Change only what was asked for. Mention anything else you notice; don't fix it.

**Never**
- Load scripts, styles or fonts from another website.
- Add a framework, a package, a build step or a backend.
- Add forms, logins, cookies, tracking or analytics.
- Put a key, token, password, IP list or private player data in the repo.
- Invent an API address or a field. If the data isn't listed below, it doesn't
  exist yet: tell the person to ask for it in the Discord dev channel.
- Use made-up numbers, players or servers as if they were real.
- Touch, link to or guess at the staff panel, the bot or the game servers.
- Delete or weaken `tools/check.py` to get a change through.

## Teach as you go

The people here are learning the website, so help them learn it.

- Before a change, say which file you'll touch and why, in plain words.
- After it, finish with three short lines: **what changed**, **the word for it**
  (for example "that space is called padding"), and **how to check it**.
- Explain a new term the first time you use it, in one sentence.
- If a request is vague, ask one question instead of guessing.
- Keep it short. Show the lines that changed, not the whole file.

## The data

Base address: `https://oybgaming.com/api/v1`

It is public and read-only (GET only, no key) and answers in JSON. Answers may
be cached for 10 seconds, so don't ask more often than that. Errors look like
`{"error": "..."}` with status 400, 404 or 405. Fields called `at`, `started`
and `ended` are times in seconds: use `new Date(value * 1000)`.

| Address | What comes back |
|---|---|
| `/site` | `name`, `tagline`, `about`, `discord` |
| `/servers` | `online`, `playing`, `slots`, `health`, `servers[]` |
| `/servers/{id}/history?hours=24` | `server`, `hours`, `samples[]` of `at`, `players`. Up to 168 hours |
| `/leaderboard?board=weekly` | `board`, `since`, `players`, `rows[]` of `place`, `name`, `kills`, `deaths`, `kd`. Use `board=lifetime` for all time, `limit` up to 500 |
| `/players?q=name` | `players[]` of `identity`, `name`. At least 2 letters, `limit` up to 50 |
| `/players/{id}` | One player: `id`, `name`, `playtime` (seconds), `kills`, `deaths`, `teamkills`, `kd`, `servers[]`, `sides[]`, `matches[]`, `names[]` |
| `/matches?server=&limit=20` | `matches[]` of `server`, `started`, `ended`, `name`, `number`. `limit` up to 100 |
| `/kills?server=&limit=50` | `kills[]` of `server`, `at`, `killer`, `killer_name`, `victim`, `victim_name`, `kind`, `distance`, `damage`. `limit` up to 200 |
| `/ranks` | `ranks[]` of `name`, `slug`, `threshold`, `hours`, and `xp` |
| `/rules` | `rules[]`, one line of text each |

Easy to get wrong:
- Each entry in `/servers` has `id`, `name`, `slug`, `online` (true or false),
  `players` (a number), `slots` (can be `null`), `game`, `map`, `mode`, `setup`,
  `version`, `join`, `address`. The text ones can be empty.
- At the top of `/servers`, `online` is how many servers are up, not true or false.
- `health` is `healthy`, `partial`, `down` or `unknown`.
- Search results call a player's ID `identity`. The player's own page calls it `id`.
- `players` in `/leaderboard` is a count. In `/players` it is a list.
- `killer` is `null` when the AI or the world did it. `kind` is `kill`,
  `teamkill` or `suicide`.

## Checking your work

1. Run the site: `python3 -m http.server -d site 8000`, then open
   `http://localhost:8000`.
2. Look at the changed page at phone width and at desktop width.
3. Run `python3 tools/check.py`. It has to pass.
4. Say what you tested and what you didn't. "Should work" is not tested.

## Sending it in

Devs can't push to this repo, so don't try to.

1. Fork the repo and make the change on a new branch in the fork.
2. Open a pull request to `main` here. Keep it to one change.
3. Say what changed, why, and how it was tested. Add a screenshot if it changes
   how something looks.
4. Gazlagom, burd or dk approves and merges it. An AI assistant never merges.
