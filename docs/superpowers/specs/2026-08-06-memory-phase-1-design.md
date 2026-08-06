# NPC Memory Phase 1 Design

## Goal

Add hard NPC knowledge boundaries and compact per-scene working memory without changing the existing `POST /chat` request or response contract.

## Scope

Phase 1 delivers four capabilities:

1. Every vectorized memory has explicit `world_id`, `npc_id`, `visibility_scope`, `epistemic_status`, `confidence`, and `lifecycle_status` metadata.
2. Vector retrieval constrains the Qdrant query with those fields before semantic search returns results.
3. Each NPC has one compact Scene Blackboard scoped to its world, holding the current dialogue topic, immediate goal, intention, emotions, recent actions, and unresolved questions.
4. Chat audit data reports the retrieved-memory IDs, the memory scopes used, Blackboard presence, and knowledge-boundary result.

## Compatibility

`world_id` defaults to the current `player_id`. This preserves the existing one-player-per-world behavior and gives later multiplayer work a stable extension point. Existing `EvidenceBundle` fields remain in place; the memory records within `long_memory` gain metadata fields only.

The existing `long_term_memories` SQLite table remains untouched in this phase. New turns continue to write the compatibility record, while their vector payloads receive the new metadata.

## Data Model

Add `scene_blackboards` to SQLite with `(world_id, npc_id)` as its primary key. The persisted state is JSON-safe and bounded:

- `current_topic`, `immediate_goal`, `current_intention`: nullable strings.
- `emotions`: object of emotion labels to values in `[0, 1]`.
- `recent_actions`: at most five strings.
- `unresolved_questions`: at most three strings.
- `updated_at`: UTC timestamp.

Add an internal `SceneBlackboard` Pydantic model and a `MemoryVisibility` model. Supported Phase 1 scopes are `private_memory` and `public_knowledge`; supported epistemic states are `observed`, `experienced`, `heard`, `inferred`, and `verified`.

## Read Path

1. The dialogue pipeline derives `world_id = player_id`.
2. It reads the current Blackboard before evidence retrieval.
3. The retriever calls vector search with `world_id`, `npc_id`, and allowed scopes (`private_memory`, `public_knowledge`).
4. Qdrant constructs a `must` filter for world, NPC, active lifecycle state, and the allowed scopes. It never fetches another NPC's private memory and filters it later in Python.
5. The pipeline passes the Blackboard to the LLM prompt alongside existing evidence.
6. The response audit records the hard-filter context and the retrieved IDs.

## Write Path

1. Existing dialogue events and compatibility long-memory records are stored unchanged.
2. The vector upsert uses `world_id=player_id`, `visibility_scope=private_memory`, `epistemic_status=experienced`, `confidence=0.6`, and `lifecycle_status=active`.
3. After the NPC reply, the Blackboard is updated deterministically: the user message becomes the topic, the NPC reply is appended to recent actions, and its emotion becomes the active emotion. This phase deliberately does not infer secrets or objectives with an LLM.

## Error Handling

If Blackboard storage fails, the chat response continues without a Blackboard and logs `scene_blackboard_error` in its audit. If vector retrieval fails, the existing retriever behavior remains: return no long memories and record the retrieval error. Neither failure may relax visibility filtering.

## Tests

- Qdrant filter includes `world_id`, `npc_id`, active lifecycle, and allowed scopes.
- A private memory for one NPC cannot be returned by another NPC's search.
- Upsert payload supplies Phase 1 metadata and defaults `world_id` to `player_id` through the pipeline.
- Blackboard round-trips through SQLite, enforces list bounds, and is scoped by world and NPC.
- Pipeline supplies Blackboard to the agent runtime and emits knowledge-boundary audit fields while preserving the existing `ChatResponse` fields.

## Out of Scope

- World event / observation / Atom tables.
- Automatic extraction, conflict merging, and memory summarization.
- NPC belief graph, disclosure policy, or relationship-vector migration.
- API endpoints for Blackboard inspection.
