extends Node

var _ready_count: int = 0


func _ready() -> void:
	var client = load("res://scripts/api/api_client.gd").new()
	client.reaction_world = "world-a"
	client.reaction_connection_requested = true
	client.reaction_ready.connect(func(_reaction: Dictionary) -> void: _ready_count += 1)
	client._handle_reaction_packet(JSON.stringify({"type": "reaction.ready"}).to_utf8_buffer())
	if _ready_count != 0:
		get_tree().quit(1)
		return
	client.active_batches["rb-1"] = true
	client.delivered_reaction_ids["rx-1"] = client._now_seconds() + 60.0
	client._switch_reaction_world("world-b")
	if not client.active_batches.is_empty() or not client.delivered_reaction_ids.is_empty():
		get_tree().quit(1)
		return
	print("REACTION_HARNESS_OK")
	get_tree().quit(0)
