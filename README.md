# Community Bot

A modular, production-style Discord community management bot written in Python (discord.py 2.x).
Moderation, logging, embed builder, role panels, giveaways, polls, suggestions, auto moderation,
welcome/autoroles, leveling and per-server configuration, all using the `!` prefix.

* Persistent SQLite storage (giveaways, polls, panels, suggestions, reminders, cases, XP and settings survive restarts)
* Buttons, select menus, modals and native timeouts (persistent views via `DynamicItem`)
* Every server has independent configuration; nothing is hardcoded
* Hierarchy checks, confirmation prompts, input validation and a global error handler

## 1. Requirements
Python **3.10+** (3.12 recommended).

## 2. Create the Discord application
1. Open <https://discord.com/developers/applications> → **New Application**.
2. **Bot** tab → **Reset Token** → copy it (shown once).
3. Same tab, **Privileged Gateway Intents**: enable **Server Members Intent** and **Message Content Intent**. The bot will not start without them.
4. Invite the bot: **OAuth2 → URL Generator**, scopes `bot` + `applications.commands`, then give it these permissions (or simply Administrator):
   Kick Members, Ban Members, Manage Roles, Manage Channels, Manage Nicknames, Moderate Members, Manage Messages, View Audit Log, Read Message History, Send Messages, Embed Links, Add Reactions, Attach Files, Use External Emojis.
   After it is running, `!invite` also generates a ready-made link.
5. **Important:** in *Server Settings → Roles* drag the bot's role **above** any role it must manage (muted, reaction, auto and level roles) and above members it should moderate.

## 3. Install and run
```bash
cp .env.example .env        # then edit .env and set DISCORD_TOKEN
./run.sh                    # Linux/macOS: creates .venv, installs deps, starts the bot
run.bat                     # Windows
```
Manual alternative:
```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python bot.py
```
Only `.env` needs editing. The token is read from the environment and is never logged or stored in the database.
Logs go to the console and `logs/bot.log` (rotating). The database lives in `data/bot.db`.

## 4. First steps in your server
Run `!setup` (needs *Manage Server*): pick the log channel, welcome channel, suggestion channel and moderator roles from native pickers.
Then `!help` to browse everything, or `!moderation`, `!logging`, `!giveaways`... for one category.

## 5. Features and commands
(Arguments: `<required>` `[optional]`. `!help <command>` shows usage and examples for any command.)

| Area | Commands |
|---|---|
| Moderation | `kick ban unban softban mute unmute warn warnings clearwarns purge slowmode lock unlock nickname timeout untimeout modlogs case` |
| Logging | `logs`, `logs set/setall/enable/disable/ignore` — categories: messages, members, moderation, roles, channels, server |
| Auto moderation | `automod` (on/off/toggle/action/set/words/exempt/whitelist): spam, flood, duplicates, mentions, blocked words, links, invites |
| Embeds | `embed create/edit/send`, `embed template list/show/use/delete` (interactive designer, no JSON) |
| Reaction roles | `reactionrole create/add/remove/send/edit/delete/list` — button, select-menu and emoji panels |
| Giveaways | `giveaway start/end/reroll/cancel/list` with account/server age, required and excluded roles |
| Polls | `poll`, `poll create`, `poll end` — single/multiple choice, buttons or reactions |
| Suggestions | `suggest suggestions approve deny consider suggestionstatus suggestionpanel` |
| Announcements | `announce say dm` |
| Info | `serverinfo userinfo avatar roleinfo channelinfo membercount botinfo` |
| Utility | `ping uptime invite remind afk translate` |
| Welcome | `welcome setup/test/message/title/color/embed/toggle`, `welcome goodbye ...`, `autorole add/remove/list` |
| Leveling | `rank leaderboard levels levelconfig` (rates, cooldown, ignored channels/roles, rewards, announcements) |
| Configuration | `setup`, `config` (prefix, staff roles, durations, warning actions, confirmations, reset) |

Highlights:
* **Cases**: every action (including purge, lock, slowmode, nickname) gets a per-server case number with moderator, target, reason, time. Review with `!modlogs @user` or `!case 12`.
* **Safety**: moderators cannot act on members with an equal/higher role; the bot refuses targets above its own role; `ban`, `kick`, `softban`, `clearwarns`, large `purge` and deletions ask for confirmation (toggle with `!config confirm off`).
* **Warning escalation**: `!config warnaction 3 timeout 1h`, `!config warnaction 5 kick`.
* **Staff access**: a command works if the user has the relevant Discord permission **or** holds a role set with `!config modroles add @Role` (similarly `embedroles`, `giveawayroles`).
* **Templates** in welcome/goodbye/level messages: `{user} {username} {displayname} {userid} {server} {membercount}` (`{level}` for level-ups).
* **Mentions** inside `!say`/`!announce` are only parsed if the author has *Mention Everyone*.

## 6. Project layout
```
bot.py               entry point, global checks, logging setup
core/                database, schema, settings cache, moderation logic, UI helpers, utils
cogs/                one module per system (moderation, logs, automod, embeds, reactionroles,
                     giveaways, polls, suggestions, announce, info, utility, welcome,
                     leveling, config, help, errors)
data/                SQLite database (created at runtime)
```
Adding a feature = a new file in `cogs/` plus its name in `COGS` in `bot.py`.

## 7. How persistence works
* Settings, cases, giveaways, polls, panels, suggestions, reminders, AFK and XP are rows in SQLite.
* Buttons/selects use stable `custom_id`s registered at startup, so old messages keep working after restarts.
* Timed work (mute expiry, giveaway/poll endings, reminders) is driven by database timestamps polled by background loops, so anything that expired while the bot was offline is handled on startup.
* Schema changes go in `core/schema.py` as a new numbered migration; applied automatically.

## 8. Switching to PostgreSQL later
All code talks to the small `Database` interface in `core/database.py` (`execute`, `fetchone`, `fetchall`, `transaction`) using portable SQL (`?` placeholders, `ON CONFLICT`). To add PostgreSQL: implement a `PostgresDatabase(Database)` (e.g. with `asyncpg`, converting `?` → `$n` and returning the new id via `RETURNING id`), apply `core/schema.py` with `AUTOINCREMENT` → `SERIAL`, and map `postgresql://` URLs to it in `create_database`. Until then a non-SQLite `DATABASE_URL` stops the bot with a clear message.

## 9. Troubleshooting
| Problem | Fix |
|---|---|
| "Enable Server Members Intent..." on start | Turn on both privileged intents (step 2.3) |
| Login failed | Token in `.env` is wrong; reset it in the Developer Portal |
| Commands do nothing | Message Content Intent off, or the bot can't see/send in that channel |
| "I can't moderate / assign that role" | Move the bot's role higher in Server Settings → Roles |
| No logs appearing | Run `!logs`; set channels with `!logs setall #channel`; bot needs Send Messages + Embed Links there |
| Kick/ban events not attributed | Grant **View Audit Log** |
| `!translate` fails | Uses a free web service via `deep-translator`; retry later |

Hosting: any always-on machine works (VPS, Raspberry Pi, a container). Run `python bot.py` under `systemd`, `pm2` or Docker and keep `data/` on persistent storage.
