extends SceneTree

var _ready_count: int = 0
var _error_count: int = 0
var _client: Node


func _init() -> void:
	print("REACTION_HARNESS_START")
	call_deferred("_run")


func _run() -> void:
	_client = load("res://scripts/api/api_client.gd").new()
	var client = _client
	client.reaction_world = "world-a"
	client.reaction_connection_requested = true
	client.reaction_ready.connect(func(_reaction: Dictionary) -> void: _ready_count += 1)
	client.reaction_error.connect(func(_error: String) -> void: _error_count += 1)
	client._handle_reaction_packet(JSON.stringify({
		"type": "reaction.ready",
		"world_id": "world-a",
		"reaction_batch_id": "rb-1",
		"reaction": [],
	}).to_utf8_buffer())
	if _ready_count != 0 or _error_count != 1:
		_finish(1, "malformed payload assertion failed: ready=%s errors=%s" % [_ready_count, _error_count])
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
		_finish(1, "dedupe assertion failed: ready=%s" % _ready_count)
		return
	client.active_batches["rb-1"] = true
	client._switch_reaction_world("world-b")
	if not client.active_batches.is_empty() or not client.delivered_reaction_ids.is_empty():
		_finish(1, "world switch did not clear reaction state")
		return
	print("REACTION_HARNESS_OK")
	_finish(0, "")


func _finish(code: int, message: String) -> void:
	if not message.is_empty():
		push_error(message)
	if is_instance_valid(_client):
		_client.free()
	_client = null
	call_deferred("quit", code)
