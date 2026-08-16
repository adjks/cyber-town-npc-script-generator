extends SceneTree

var _ready_count: int = 0


func _initialize() -> void:
	var client = load("res://scripts/api/api_client.gd").new()
	client.reaction_world = "world-a"
	client.reaction_connection_requested = true
	var error_count := 0
	client.reaction_ready.connect(func(_reaction: Dictionary) -> void: _ready_count += 1)
	client.reaction_error.connect(func(_error: String) -> void: error_count += 1)
	client._handle_reaction_packet(JSON.stringify({
		"type": "reaction.ready",
		"world_id": "world-a",
		"reaction_batch_id": "rb-1",
		"reaction": [],
	}).to_utf8_buffer())
	if _ready_count != 0 or error_count != 1:
		quit(1)
		return
	var valid_reaction := {
		"reaction_id": "rx-1",
		"reaction_batch_id": "rb-1",
		"npc_id": "SV001",
		"action": "idle",
		"expression": "neutral",
		"bubble": "ok",
		"duration_ms": 500,
		"expires_at": "2099-01-01T00:00:00+00:00",
	}
	client._emit_reaction_once(valid_reaction, false)
	client._emit_reaction_once(valid_reaction, false)
	if _ready_count != 1:
		quit(1)
		return
	client.active_batches["rb-1"] = true
	client._switch_reaction_world("world-b")
	if not client.active_batches.is_empty() or not client.delivered_reaction_ids.is_empty():
		quit(1)
		return
	print("REACTION_HARNESS_OK")
	quit(0)
