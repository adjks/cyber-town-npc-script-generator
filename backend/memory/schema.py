SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS dialogue_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    player_id TEXT NOT NULL,
    npc_id TEXT NOT NULL,
    speaker TEXT NOT NULL,
    text TEXT NOT NULL,
    emotion TEXT NOT NULL,
    slot TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_dialogue_events_scope
ON dialogue_events (player_id, npc_id, event_id);

CREATE TABLE IF NOT EXISTS long_term_memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    memory_id TEXT UNIQUE NOT NULL,
    player_id TEXT NOT NULL,
    npc_id TEXT NOT NULL,
    text TEXT NOT NULL,
    emotion TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_long_term_memories_scope
ON long_term_memories (player_id, npc_id, id);

CREATE TABLE IF NOT EXISTS relationships (
    player_id TEXT NOT NULL,
    npc_id TEXT NOT NULL,
    score INTEGER NOT NULL DEFAULT 0,
    level TEXT NOT NULL DEFAULT 'stranger',
    last_delta INTEGER NOT NULL DEFAULT 0,
    reason TEXT NOT NULL DEFAULT 'initial state',
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (player_id, npc_id)
);

CREATE TABLE IF NOT EXISTS scene_blackboards (
    world_id TEXT NOT NULL,
    npc_id TEXT NOT NULL,
    state_json TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (world_id, npc_id)
);
"""
