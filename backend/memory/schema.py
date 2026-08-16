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

CREATE TABLE IF NOT EXISTS world_events (
    event_id TEXT PRIMARY KEY,
    world_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    content_json TEXT NOT NULL DEFAULT '{}',
    occurred_at TEXT NOT NULL,
    location_id TEXT,
    participants_json TEXT NOT NULL DEFAULT '[]',
    observers_json TEXT NOT NULL DEFAULT '[]',
    truth_status TEXT NOT NULL DEFAULT 'unverified'
        CHECK (truth_status IN ('unverified', 'verified', 'disproven', 'retconned')),
    source_turn_id TEXT,
    raw_message_ids_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS npc_observations (
    observation_id TEXT PRIMARY KEY,
    event_id TEXT NOT NULL,
    world_id TEXT NOT NULL,
    observer_npc_id TEXT NOT NULL,
    acquisition_mode TEXT NOT NULL
        CHECK (acquisition_mode IN ('observed', 'experienced', 'heard', 'inferred', 'system_given')),
    source_actor_id TEXT,
    perceived_content TEXT NOT NULL,
    confidence REAL NOT NULL DEFAULT 1.0 CHECK (confidence >= 0.0 AND confidence <= 1.0),
    emotion_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (event_id) REFERENCES world_events(event_id)
);

CREATE TABLE IF NOT EXISTS memory_processing_jobs (
    job_id TEXT PRIMARY KEY,
    world_id TEXT NOT NULL,
    observation_id TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'processing', 'completed', 'retryable', 'failed')),
    attempt_count INTEGER NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
    available_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    claimed_at TEXT,
    last_error TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (observation_id) REFERENCES npc_observations(observation_id)
);

CREATE INDEX IF NOT EXISTS idx_phase2_jobs_available
ON memory_processing_jobs (status, available_at, created_at);

CREATE TABLE IF NOT EXISTS memory_atoms (
    memory_id TEXT PRIMARY KEY,
    world_id TEXT NOT NULL,
    npc_id TEXT NOT NULL,
    memory_type TEXT NOT NULL
        CHECK (memory_type IN ('episodic', 'belief', 'affective', 'relationship', 'promise', 'secret', 'lore_reference')),
    content TEXT NOT NULL,
    subject_id TEXT,
    predicate TEXT,
    object_id TEXT,
    epistemic_status TEXT NOT NULL
        CHECK (epistemic_status IN ('observed', 'experienced', 'heard', 'inferred', 'verified', 'fabricated')),
    source_event_id TEXT,
    source_observation_id TEXT,
    source_actor_id TEXT,
    confidence REAL NOT NULL CHECK (confidence >= 0.0 AND confidence <= 1.0),
    importance REAL NOT NULL CHECK (importance >= 0.0 AND importance <= 1.0),
    emotional_valence REAL NOT NULL CHECK (emotional_valence >= -1.0 AND emotional_valence <= 1.0),
    emotion_json TEXT NOT NULL DEFAULT '{}',
    visibility_scope TEXT NOT NULL DEFAULT 'private_memory'
        CHECK (visibility_scope IN ('private_memory', 'public_knowledge')),
    lifecycle_status TEXT NOT NULL DEFAULT 'active'
        CHECK (lifecycle_status IN ('active', 'superseded', 'retracted', 'expired')),
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    dedupe_key TEXT,
    valid_from TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    valid_to TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (source_event_id) REFERENCES world_events(event_id),
    FOREIGN KEY (source_observation_id) REFERENCES npc_observations(observation_id)
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_active_atom_dedupe
ON memory_atoms (world_id, npc_id, dedupe_key)
WHERE lifecycle_status = 'active';

CREATE TABLE IF NOT EXISTS perspective_scenes (
    scene_id TEXT PRIMARY KEY,
    world_id TEXT NOT NULL,
    npc_id TEXT NOT NULL,
    location_id TEXT,
    started_at TEXT NOT NULL,
    ended_at TEXT,
    summary TEXT NOT NULL,
    unresolved_threads_json TEXT NOT NULL DEFAULT '[]',
    evidence_memory_ids_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'closed')),
    vector_indexed_at TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""
