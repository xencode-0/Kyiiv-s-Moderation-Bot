"""Per-server settings stored as JSON values, cached in memory."""
import copy
import json
import logging
from typing import Any, Dict

log = logging.getLogger(__name__)

DEFAULTS: Dict[str, Any] = {
    "prefix": "!",
    "mod_roles": [], "embed_roles": [], "giveaway_roles": [],
    "confirm_actions": True, "dm_on_action": True, "muted_role": None,
    "default_mute_duration": "1h", "default_timeout_duration": "10m",
    "warn_thresholds": {},
    "log_channels": {}, "log_disabled": [], "log_ignored_channels": [],
    "suggestion_channel": None,
    "welcome_enabled": False, "welcome_channel": None,
    "welcome_message": "Welcome to **{server}**, {user}! You are member #{membercount}.",
    "welcome_title": "Welcome!", "welcome_color": 0x57F287, "welcome_embed": True,
    "goodbye_enabled": False, "goodbye_channel": None,
    "goodbye_message": "**{username}** has left **{server}**. We're now {membercount} members.",
    "automod_enabled": False, "automod_exempt_roles": [], "automod_exempt_channels": [],
    "automod_rules": {},
    "xp_enabled": False, "xp_min": 15, "xp_max": 25, "xp_cooldown": 60, "xp_multiplier": 1.0,
    "xp_ignored_channels": [], "xp_ignored_roles": [],
    "level_announce": True, "level_channel": None,
    "level_message": "🎉 {user} reached **level {level}**!", "reward_stack": True,
}

# Automod rule defaults. Stored overrides are merged on top of these.
RULE_DEFAULTS: Dict[str, Dict[str, Any]] = {
    "spam": {"enabled": True, "action": "timeout", "duration": "5m", "count": 6, "seconds": 5},
    "flood": {"enabled": True, "action": "delete", "duration": "5m", "caps_percent": 70, "min_length": 12, "max_repeat": 12, "max_lines": 12},
    "duplicate": {"enabled": True, "action": "warn", "duration": "5m", "count": 3, "seconds": 30},
    "mentions": {"enabled": True, "action": "timeout", "duration": "10m", "max": 5},
    "words": {"enabled": True, "action": "warn", "duration": "10m"},
    "links": {"enabled": False, "action": "delete", "duration": "10m", "whitelist": []},
    "invites": {"enabled": True, "action": "warn", "duration": "10m"},
}


class Settings:
    def __init__(self, db):
        self.db = db
        self._cache: Dict[int, Dict[str, Any]] = {}

    async def load(self) -> None:
        self._cache.clear()
        for row in await self.db.fetchall("SELECT guild_id, key, value FROM settings"):
            try:
                self._cache.setdefault(row["guild_id"], {})[row["key"]] = json.loads(row["value"])
            except ValueError:
                log.warning("Skipping corrupt setting %s for guild %s", row["key"], row["guild_id"])

    def get(self, guild_id: int, key: str) -> Any:
        stored = self._cache.get(guild_id, {})
        if key in stored:
            return copy.deepcopy(stored[key])
        return copy.deepcopy(DEFAULTS[key])

    async def set(self, guild_id: int, key: str, value: Any) -> None:
        if key not in DEFAULTS:
            raise KeyError(key)
        await self.db.execute(
            "INSERT INTO settings (guild_id, key, value) VALUES (?, ?, ?) "
            "ON CONFLICT (guild_id, key) DO UPDATE SET value = excluded.value",
            (guild_id, key, json.dumps(value)),
        )
        self._cache.setdefault(guild_id, {})[key] = value

    async def reset(self, guild_id: int, key: str) -> None:
        await self.db.execute("DELETE FROM settings WHERE guild_id = ? AND key = ?", (guild_id, key))
        self._cache.get(guild_id, {}).pop(key, None)

    async def reset_guild(self, guild_id: int) -> None:
        await self.db.execute("DELETE FROM settings WHERE guild_id = ?", (guild_id,))
        self._cache.pop(guild_id, None)

    async def toggle_in_list(self, guild_id: int, key: str, value: Any) -> bool:
        """Add value to a list setting (or remove it). Returns True if it was added."""
        items = self.get(guild_id, key)
        if value in items:
            items.remove(value)
            added = False
        else:
            items.append(value)
            added = True
        await self.set(guild_id, key, items)
        return added

    def rule(self, guild_id: int, name: str) -> Dict[str, Any]:
        merged = copy.deepcopy(RULE_DEFAULTS[name])
        merged.update(self.get(guild_id, "automod_rules").get(name, {}))
        return merged

    async def set_rule(self, guild_id: int, name: str, **values: Any) -> None:
        overrides = self.get(guild_id, "automod_rules")
        overrides.setdefault(name, {}).update(values)
        await self.set(guild_id, "automod_rules", overrides)
