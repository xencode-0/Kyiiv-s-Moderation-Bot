"""Database schema. Add new migrations to the end of MIGRATIONS (never edit old ones)."""

MIGRATIONS = [
    (1, [
        """CREATE TABLE IF NOT EXISTS settings (
            guild_id INTEGER NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL,
            PRIMARY KEY (guild_id, key))""",
        """CREATE TABLE IF NOT EXISTS cases (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id INTEGER NOT NULL, case_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL DEFAULT 0, moderator_id INTEGER NOT NULL,
            action TEXT NOT NULL, reason TEXT, created_at REAL NOT NULL,
            expires_at REAL, active INTEGER NOT NULL DEFAULT 1, extra TEXT,
            UNIQUE (guild_id, case_id))""",
        "CREATE INDEX IF NOT EXISTS idx_cases_user ON cases (guild_id, user_id)",
        "CREATE INDEX IF NOT EXISTS idx_cases_expiry ON cases (active, expires_at)",
        """CREATE TABLE IF NOT EXISTS embed_templates (
            guild_id INTEGER NOT NULL, name TEXT NOT NULL, data TEXT NOT NULL, created_by INTEGER,
            PRIMARY KEY (guild_id, name))""",
        """CREATE TABLE IF NOT EXISTS rr_panels (
            id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER NOT NULL, name TEXT NOT NULL,
            type TEXT NOT NULL, title TEXT, description TEXT, max_roles INTEGER NOT NULL DEFAULT 0,
            channel_id INTEGER, message_id INTEGER, UNIQUE (guild_id, name))""",
        """CREATE TABLE IF NOT EXISTS rr_roles (
            panel_id INTEGER NOT NULL REFERENCES rr_panels(id) ON DELETE CASCADE,
            role_id INTEGER NOT NULL, emoji TEXT, label TEXT,
            PRIMARY KEY (panel_id, role_id))""",
        """CREATE TABLE IF NOT EXISTS giveaways (
            id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER NOT NULL, channel_id INTEGER NOT NULL,
            message_id INTEGER, prize TEXT NOT NULL, host_id INTEGER NOT NULL, winners INTEGER NOT NULL DEFAULT 1,
            ends_at REAL NOT NULL, ended INTEGER NOT NULL DEFAULT 0, cancelled INTEGER NOT NULL DEFAULT 0,
            min_account_days REAL NOT NULL DEFAULT 0, min_server_days REAL NOT NULL DEFAULT 0,
            required_roles TEXT NOT NULL DEFAULT '[]', excluded_roles TEXT NOT NULL DEFAULT '[]',
            winner_ids TEXT NOT NULL DEFAULT '[]')""",
        """CREATE TABLE IF NOT EXISTS giveaway_entries (
            giveaway_id INTEGER NOT NULL REFERENCES giveaways(id) ON DELETE CASCADE,
            user_id INTEGER NOT NULL, PRIMARY KEY (giveaway_id, user_id))""",
        """CREATE TABLE IF NOT EXISTS polls (
            id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER NOT NULL, channel_id INTEGER NOT NULL,
            message_id INTEGER, question TEXT NOT NULL, options TEXT NOT NULL, multi INTEGER NOT NULL DEFAULT 0,
            style TEXT NOT NULL DEFAULT 'buttons', ends_at REAL NOT NULL, ended INTEGER NOT NULL DEFAULT 0,
            creator_id INTEGER NOT NULL)""",
        """CREATE TABLE IF NOT EXISTS poll_votes (
            poll_id INTEGER NOT NULL REFERENCES polls(id) ON DELETE CASCADE,
            user_id INTEGER NOT NULL, option_index INTEGER NOT NULL,
            PRIMARY KEY (poll_id, user_id, option_index))""",
        """CREATE TABLE IF NOT EXISTS suggestions (
            id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER NOT NULL, number INTEGER NOT NULL,
            channel_id INTEGER, message_id INTEGER, user_id INTEGER NOT NULL, content TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending', staff_id INTEGER, staff_note TEXT, created_at REAL NOT NULL,
            UNIQUE (guild_id, number))""",
        """CREATE TABLE IF NOT EXISTS suggestion_votes (
            suggestion_id INTEGER NOT NULL REFERENCES suggestions(id) ON DELETE CASCADE,
            user_id INTEGER NOT NULL, vote INTEGER NOT NULL, PRIMARY KEY (suggestion_id, user_id))""",
        """CREATE TABLE IF NOT EXISTS reminders (
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, guild_id INTEGER,
            channel_id INTEGER NOT NULL, message TEXT NOT NULL, remind_at REAL NOT NULL, created_at REAL NOT NULL)""",
        "CREATE INDEX IF NOT EXISTS idx_reminders_due ON reminders (remind_at)",
        """CREATE TABLE IF NOT EXISTS afk (
            guild_id INTEGER NOT NULL, user_id INTEGER NOT NULL, reason TEXT, since REAL NOT NULL,
            PRIMARY KEY (guild_id, user_id))""",
        """CREATE TABLE IF NOT EXISTS levels (
            guild_id INTEGER NOT NULL, user_id INTEGER NOT NULL, xp INTEGER NOT NULL DEFAULT 0,
            level INTEGER NOT NULL DEFAULT 0, messages INTEGER NOT NULL DEFAULT 0, last_xp REAL NOT NULL DEFAULT 0,
            PRIMARY KEY (guild_id, user_id))""",
        "CREATE INDEX IF NOT EXISTS idx_levels_xp ON levels (guild_id, xp)",
        """CREATE TABLE IF NOT EXISTS level_rewards (
            guild_id INTEGER NOT NULL, level INTEGER NOT NULL, role_id INTEGER NOT NULL,
            PRIMARY KEY (guild_id, level))""",
        """CREATE TABLE IF NOT EXISTS autoroles (
            guild_id INTEGER NOT NULL, role_id INTEGER NOT NULL, PRIMARY KEY (guild_id, role_id))""",
        """CREATE TABLE IF NOT EXISTS blocked_words (
            guild_id INTEGER NOT NULL, word TEXT NOT NULL, PRIMARY KEY (guild_id, word))""",
    ]),
]
