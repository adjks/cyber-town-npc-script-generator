extends Node

signal chat_response_received(npc_id: String, payload: Dictionary)
signal chat_error(npc_id: String, error_message: String)
signal npc_status_received(statuses: Array)
signal npc_list_received(npcs: Array)
signal reaction_batch_started(batch: Dictionary)
signal reaction_ready(reaction: Dictionary)
signal reaction_fallback(reaction: Dictionary)
signal reaction_batch_completed(batch: Dictionary)
signal reaction_error(error_message: String)

var http_chat: HTTPRequest
var http_status: HTTPRequest
var http_npcs: HTTPRequest
var http_relationship: HTTPRequest
var http_health: HTTPRequest
var http_reaction_access: HTTPRequest
var http_reaction_batch: HTTPRequest
var pending_chat_npc_id: String = ""
var reaction_socket: WebSocketPeer
var reaction_world: String = ""
var reaction_token: String = ""
var token_expires_at: float = 0.0
var reconnect_delay: float = 1.0
var reconnect_at: float = 0.0
var active_batches: Dictionary = {}
var delivered_reaction_ids: Dictionary = {}
var reaction_connection_requested: bool = false
var reaction_socket_connected: bool = false
var _connection_task_running: bool = false
var connection_generation: int = 0
var request_generation: int = 0
var _recovery_task_running: bool = false
var pending_recovery: bool = false
var recovery_generation: int = 0
var _reaction_batch_request_running: bool = false
var _batch_request_owner: int = 0
var _batch_request_sequence: int = 0

const TOKEN_REFRESH_MARGIN_SECONDS: float = 10.0
const MAX_RECONNECT_DELAY_SECONDS: float = 16.0
const REACTION_DEDUPE_MAX_SIZE: int = 512


func _ready() -> void:
	http_chat = _new_request(_on_chat_request_completed)
	http_status = _new_request(_on_status_request_completed)
	http_npcs = _new_request(_on_npcs_request_completed)
	http_relationship = HTTPRequest.new()
	http_health = HTTPRequest.new()
	http_reaction_access = HTTPRequest.new()
	http_reaction_batch = HTTPRequest.new()
	http_reaction_access.timeout = 10.0
	http_reaction_batch.timeout = 10.0
	add_child(http_relationship)
	add_child(http_health)
	add_child(http_reaction_access)
	add_child(http_reaction_batch)
	Config.log_info("APIClient ready")


func _process(_delta: float) -> void:
	_purge_delivered_reaction_ids()
	if not reaction_connection_requested:
		return
	if _now_seconds() < reconnect_at:
		return
	if _reaction_token_needs_refresh():
		_begin_reaction_connection(true)
		return
	if reaction_socket == null:
		if _now_seconds() >= reconnect_at:
			_begin_reaction_connection(false)
		return
	reaction_socket.poll()
	var state := reaction_socket.get_ready_state()
	if state == WebSocketPeer.STATE_OPEN:
		if not reaction_socket_connected:
			reaction_socket_connected = true
			_on_reaction_socket_open()
		while reaction_socket.get_available_packet_count() > 0:
			_handle_reaction_packet(reaction_socket.get_packet())
	elif state == WebSocketPeer.STATE_CLOSED:
		_schedule_reconnect()


func health() -> Dictionary:
	return await _one_shot_request(http_health, Config.API_HEALTH)


func get_npcs() -> Dictionary:
	return await _one_shot_request(http_npcs, Config.API_NPCS)


func get_statuses() -> Dictionary:
	return await _one_shot_request(http_status, Config.API_NPC_STATUS)


func get_relationship(npc_id: String, player_id: String) -> Dictionary:
	return await _one_shot_request(http_relationship, Config.relationship_url(npc_id, player_id))


func chat(npc_id: String, player_id: String, message: String) -> Dictionary:
	var body: String = JSON.stringify({
		"npc_id": npc_id,
		"player_id": player_id,
		"message": message,
	})
	return await _fresh_request(
		Config.chat_url(),
		HTTPClient.METHOD_POST,
		body,
		PackedStringArray(["Content-Type: application/json"])
	)


func send_chat(npc_id: String, player_id: String, message: String) -> void:
	pending_chat_npc_id = npc_id
	var body: String = JSON.stringify({
		"npc_id": npc_id,
		"player_id": player_id,
		"message": message,
	})
	var error: int = http_chat.request(
		Config.chat_url(),
		PackedStringArray(["Content-Type: application/json"]),
		HTTPClient.METHOD_POST,
		body
	)
	if error != OK:
		chat_error.emit(npc_id, "Backend unavailable")


func start_reaction_stream(world_id: String = "") -> void:
	var next_world := world_id if not world_id.is_empty() else Config.reaction_world_id()
	_switch_reaction_world(next_world)
	connection_generation += 1
	request_generation += 1
	reaction_world = next_world
	reaction_connection_requested = true
	reconnect_at = _now_seconds()
	_begin_reaction_connection(true)


func _switch_reaction_world(next_world: String) -> void:
	if not reaction_world.is_empty() and reaction_world != next_world:
		_cancel_reaction_requests()
		if reaction_socket != null:
			reaction_socket.close()
		reaction_socket = null
		active_batches.clear()
		delivered_reaction_ids.clear()
		recovery_generation += 1
		_recovery_task_running = false
		pending_recovery = false


func stop_reaction_stream() -> void:
	connection_generation += 1
	request_generation += 1
	reaction_connection_requested = false
	active_batches.clear()
	delivered_reaction_ids.clear()
	reaction_token = ""
	token_expires_at = 0.0
	recovery_generation += 1
	pending_recovery = false
	_recovery_task_running = false
	_cancel_reaction_requests()
	if reaction_socket != null:
		reaction_socket.close()
	reaction_socket = null


func get_reaction_batch(batch_id: String) -> Dictionary:
	if reaction_token.is_empty() or reaction_world.is_empty():
		return {"ok": false, "error": "Reaction stream is not authenticated"}
	var expected_connection := connection_generation
	var expected_request := request_generation
	var expected_world := reaction_world
	var expected_token := reaction_token
	while _reaction_batch_request_running:
		await get_tree().process_frame
		if not _batch_request_context_is_current(expected_connection, expected_request, expected_world, expected_token):
			return {"ok": false, "error": "Reaction batch request invalidated"}
	_batch_request_sequence += 1
	var owner := _batch_request_sequence
	_batch_request_owner = owner
	_reaction_batch_request_running = true
	var response := await _one_shot_request(
		http_reaction_batch,
		Config.reaction_batch_url(batch_id, expected_world, expected_token)
	)
	if _batch_request_owner == owner:
		_reaction_batch_request_running = false
		_batch_request_owner = 0
	if not _batch_request_context_is_current(expected_connection, expected_request, expected_world, expected_token):
		return {"ok": false, "error": "Reaction batch request invalidated"}
	return response


func _batch_request_context_is_current(expected_connection: int, expected_request: int, expected_world: String, expected_token: String) -> bool:
	return connection_generation == expected_connection and request_generation == expected_request \
		and reaction_world == expected_world and reaction_token == expected_token and reaction_connection_requested


func _cancel_reaction_requests() -> void:
	if http_reaction_access != null:
		http_reaction_access.cancel_request()
	if http_reaction_batch != null:
		http_reaction_batch.cancel_request()


func _begin_reaction_connection(refresh_token: bool) -> void:
	if _connection_task_running or not reaction_connection_requested:
		return
	_connection_task_running = true
	request_generation += 1
	var current_request := request_generation
	var current_connection := connection_generation
	var current_world := reaction_world
	if refresh_token or _reaction_token_needs_refresh():
		var token_ok := await _request_reaction_access()
		if not _connection_request_is_current(current_request, current_connection, current_world):
			reaction_token = ""
			token_expires_at = 0.0
			_connection_task_running = false
			return
		if not token_ok:
			_connection_task_running = false
			_schedule_reconnect()
			return
	_open_reaction_socket()
	_connection_task_running = false


func _connection_request_is_current(current_request: int, current_connection: int, current_world: String) -> bool:
	return reaction_connection_requested and request_generation == current_request \
		and connection_generation == current_connection and reaction_world == current_world


func _request_reaction_access() -> bool:
	if reaction_world.is_empty():
		reaction_error.emit("Reaction world is not configured")
		return false
	var key := Config.reaction_client_api_key()
	if key.is_empty():
		reaction_error.emit("Reaction client key is not configured")
		return false
	var response := await _one_shot_request(
		http_reaction_access,
		Config.reaction_access_url(reaction_world),
		HTTPClient.METHOD_POST,
		"",
		PackedStringArray(["X-Reaction-Client-Key: " + key])
	)
	if not response.get("ok", false) or not response.get("data", {}) is Dictionary:
		reaction_error.emit(str(response.get("error", "Reaction access failed")))
		return false
	var data: Dictionary = response["data"]
	reaction_token = str(data.get("world_token", ""))
	if reaction_token.is_empty():
		reaction_error.emit("Reaction access returned no token")
		return false
	token_expires_at = _token_expiry(reaction_token, str(data.get("expires_at", "")))
	return token_expires_at > _now_seconds()


func _open_reaction_socket() -> void:
	if reaction_socket != null:
		reaction_socket.close()
	reaction_socket_connected = false
	reaction_socket = WebSocketPeer.new()
	var error := reaction_socket.connect_to_url(Config.reaction_ws_url(reaction_world, reaction_token))
	if error != OK:
		reaction_socket = null
		reaction_error.emit("Reaction WebSocket connection failed: %s" % error)
		_schedule_reconnect()
		return
	reconnect_at = 0.0


func _on_reaction_socket_open() -> void:
	# A successful connect_to_url only starts the handshake. Reset backoff once
	# polling observes STATE_OPEN, and only on that transition.
	reconnect_delay = 1.0
	reconnect_at = 0.0
	_start_recovery()


func _handle_reaction_packet(packet: PackedByteArray) -> void:
	var event = JSON.parse_string(packet.get_string_from_utf8())
	if not event is Dictionary:
		reaction_error.emit("Malformed reaction event")
		return
	if not event.has("world_id") or str(event.get("world_id", "")) != reaction_world:
		reaction_error.emit("Reaction event world mismatch")
		return
	var event_type := str(event.get("type", ""))
	var batch_id := str(event.get("reaction_batch_id", ""))
	if batch_id.is_empty():
		reaction_error.emit("Reaction event batch is missing")
		return
	if event_type == "reaction.batch.started":
		var batch_variant = event.get("batch", null)
		if not batch_variant is Dictionary:
			reaction_error.emit("Malformed reaction batch")
			return
		var batch: Dictionary = batch_variant
		if not _batch_identity_is_valid(batch, batch_id):
			return
		if not batch.is_empty():
			active_batches[batch_id] = true
			reaction_batch_started.emit(batch)
	elif event_type == "reaction.batch.completed":
		var completed_variant = event.get("batch", null)
		if not completed_variant is Dictionary or not _batch_identity_is_valid(completed_variant, batch_id):
			reaction_error.emit("Malformed reaction completion")
			return
		active_batches.erase(batch_id)
		reaction_batch_completed.emit(completed_variant)
	elif event_type == "reaction.ready" or event_type == "reaction.fallback":
		var reaction_variant = event.get("reaction", null)
		if not reaction_variant is Dictionary:
			reaction_error.emit("Malformed reaction payload")
			return
		var reaction: Dictionary = reaction_variant
		if str(reaction.get("reaction_batch_id", "")) != batch_id:
			reaction_error.emit("Reaction batch mismatch")
			return
		_emit_reaction_once(reaction, event_type == "reaction.fallback")
	else:
		reaction_error.emit("Unknown reaction event")


func _batch_identity_is_valid(batch: Dictionary, batch_id: String) -> bool:
	if str(batch.get("world_id", "")) != reaction_world or str(batch.get("reaction_batch_id", "")) != batch_id:
		reaction_error.emit("Reaction batch identity mismatch")
		return false
	return true


func _schedule_reconnect() -> void:
	if not reaction_connection_requested:
		return
	reaction_socket = null
	reaction_socket_connected = false
	reconnect_at = _now_seconds() + reconnect_delay
	reconnect_delay = min(reconnect_delay * 2.0, MAX_RECONNECT_DELAY_SECONDS)


func _reaction_token_needs_refresh() -> bool:
	return reaction_token.is_empty() or token_expires_at <= _now_seconds() + TOKEN_REFRESH_MARGIN_SECONDS


func _start_recovery() -> void:
	if _recovery_task_running:
		pending_recovery = true
		return
	_recovery_task_running = true
	pending_recovery = false
	var task_connection_generation := connection_generation
	recovery_generation += 1
	var task_recovery_generation := recovery_generation
	_recover_active_batches(task_connection_generation, task_recovery_generation, reaction_world)


func _recover_active_batches(task_connection_generation: int, task_recovery_generation: int, task_world: String) -> void:
	var recovery_world := task_world
	for batch_id in active_batches.keys():
		var response: Dictionary = await get_reaction_batch(str(batch_id))
		if not _reaction_stream_is_current(task_connection_generation, task_recovery_generation, recovery_world):
			_finish_recovery(task_connection_generation, task_recovery_generation)
			return
		if not response.get("ok", false):
			var response_status := int(response.get("status_code", 0))
			if response_status == 404 or response_status == 410:
				active_batches.erase(batch_id)
			continue
		var data_variant = response.get("data", null)
		if not data_variant is Dictionary:
			reaction_error.emit("Malformed reaction recovery response")
			continue
		var data: Dictionary = data_variant
		var batch_variant = data.get("batch", null)
		var reactions_variant = data.get("reactions", null)
		if not batch_variant is Dictionary or not reactions_variant is Array:
			reaction_error.emit("Malformed reaction recovery batch")
			continue
		var batch: Dictionary = batch_variant
		if not _batch_identity_is_valid(batch, str(batch_id)):
			continue
		for reaction_variant in reactions_variant:
			if not reaction_variant is Dictionary:
				reaction_error.emit("Malformed recovered reaction")
				continue
			var recovered: Dictionary = reaction_variant
			if str(recovered.get("reaction_batch_id", "")) != str(batch_id):
				reaction_error.emit("Recovered reaction batch mismatch")
				continue
			if _reaction_is_expired(recovered):
				continue
			if not _reaction_stream_is_current(task_connection_generation, task_recovery_generation, recovery_world):
				_finish_recovery(task_connection_generation, task_recovery_generation)
				return
			_emit_reaction_once(recovered, str(recovered.get("origin", "pi")) == "fallback")
		var batch_status := str(batch.get("status", ""))
		if batch_status == "completed" or batch_status == "failed" or _batch_is_expired(batch):
			active_batches.erase(batch_id)
	_finish_recovery(task_connection_generation, task_recovery_generation)


func _finish_recovery(task_connection_generation: int, task_recovery_generation: int) -> void:
	if connection_generation == task_connection_generation and recovery_generation == task_recovery_generation:
		_recovery_task_running = false
		if pending_recovery and _reaction_stream_is_current(task_connection_generation, task_recovery_generation, reaction_world):
			pending_recovery = false
			_start_recovery()


func _reaction_stream_is_current(task_connection_generation: int, task_recovery_generation: int, recovery_world: String) -> bool:
	return reaction_connection_requested and connection_generation == task_connection_generation \
		and recovery_generation == task_recovery_generation and reaction_world == recovery_world


func _emit_reaction_once(reaction: Dictionary, fallback: bool) -> void:
	_purge_delivered_reaction_ids()
	var reaction_id := str(reaction.get("reaction_id", ""))
	if reaction_id.is_empty():
		return
	if delivered_reaction_ids.has(reaction_id):
		return
	var expiry := Time.get_unix_time_from_datetime_string(str(reaction.get("expires_at", "")))
	if expiry <= 0:
		expiry = _now_seconds() + 60.0
	delivered_reaction_ids[reaction_id] = expiry
	_purge_delivered_reaction_ids()
	if fallback:
		reaction_fallback.emit(reaction)
	else:
		reaction_ready.emit(reaction)


func _purge_delivered_reaction_ids() -> void:
	var now := _now_seconds()
	for reaction_id in delivered_reaction_ids.keys():
		if float(delivered_reaction_ids[reaction_id]) <= now:
			delivered_reaction_ids.erase(reaction_id)
	while delivered_reaction_ids.size() > REACTION_DEDUPE_MAX_SIZE:
		var oldest_id = null
		var oldest_expiry := INF
		for reaction_id in delivered_reaction_ids.keys():
			var expiry := float(delivered_reaction_ids[reaction_id])
			if expiry < oldest_expiry:
				oldest_expiry = expiry
				oldest_id = reaction_id
		if oldest_id == null:
			break
		delivered_reaction_ids.erase(oldest_id)


func _reaction_is_expired(reaction: Dictionary) -> bool:
	return _expiry_is_past(str(reaction.get("expires_at", "")))


func _batch_is_expired(batch: Dictionary) -> bool:
	return _expiry_is_past(str(batch.get("expires_at", "")))


func _expiry_is_past(value: String) -> bool:
	if value.is_empty():
		return false
	var expiry := Time.get_unix_time_from_datetime_string(value)
	return expiry > 0 and expiry <= _now_seconds()


func _token_expiry(token: String, expires_at_text: String) -> float:
	var token_parts := token.split(".")
	if not token_parts.is_empty() and token_parts[0].is_valid_int():
		return float(token_parts[0])
	var parsed := Time.get_datetime_dict_from_datetime_string(expires_at_text, true)
	if parsed.is_empty():
		return 0.0
	return float(Time.get_unix_time_from_datetime_dict(parsed))


func _now_seconds() -> float:
	return Time.get_unix_time_from_system()


func request_npcs() -> void:
	var error: int = http_npcs.request(Config.API_NPCS)
	if error != OK:
		Config.log_error("Failed to request NPC list")


func request_statuses() -> void:
	var error: int = http_status.request(Config.API_NPC_STATUS)
	if error != OK:
		Config.log_error("Failed to request NPC statuses")


func _new_request(callback: Callable) -> HTTPRequest:
	var request: HTTPRequest = HTTPRequest.new()
	add_child(request)
	request.request_completed.connect(callback)
	return request


func _fresh_request(
	url: String,
	method: int = HTTPClient.METHOD_GET,
	body: String = "",
	headers: PackedStringArray = PackedStringArray()
) -> Dictionary:
	var request: HTTPRequest = HTTPRequest.new()
	add_child(request)
	var result: Dictionary = await _one_shot_request(request, url, method, body, headers)
	request.queue_free()
	return result


func _one_shot_request(
	request: HTTPRequest,
	url: String,
	method: int = HTTPClient.METHOD_GET,
	body: String = "",
	headers: PackedStringArray = PackedStringArray()
) -> Dictionary:
	var error: int = request.request(url, headers, method, body)
	if error != OK:
		return {"ok": false, "error": "Backend request failed before sending: %s" % error}

	var response = await request.request_completed
	var result_code: int = response[0]
	var http_status: int = response[1]
	var response_body: PackedByteArray = response[3]
	return _parse_response(result_code, http_status, response_body)


func _on_chat_request_completed(result: int, response_code: int, _headers: PackedStringArray, body: PackedByteArray) -> void:
	var parsed: Dictionary = _parse_response(result, response_code, body)
	if parsed.get("ok", false):
		chat_response_received.emit(pending_chat_npc_id, parsed["data"])
	else:
		chat_error.emit(pending_chat_npc_id, str(parsed.get("error", "Chat failed")))


func _on_status_request_completed(result: int, response_code: int, _headers: PackedStringArray, body: PackedByteArray) -> void:
	var parsed: Dictionary = _parse_response(result, response_code, body)
	if parsed.get("ok", false) and parsed["data"] is Array:
		npc_status_received.emit(parsed["data"])


func _on_npcs_request_completed(result: int, response_code: int, _headers: PackedStringArray, body: PackedByteArray) -> void:
	var parsed: Dictionary = _parse_response(result, response_code, body)
	if parsed.get("ok", false) and parsed["data"] is Array:
		npc_list_received.emit(parsed["data"])


func _parse_response(result_code: int, http_status: int, response_body: PackedByteArray) -> Dictionary:
	if result_code != HTTPRequest.RESULT_SUCCESS:
		return {
			"ok": false,
			"status_code": http_status,
			"error": "Backend unavailable (Godot HTTP result %s, status %s)" % [
				result_code,
				http_status,
			],
		}

	var text: String = response_body.get_string_from_utf8()
	var parsed = JSON.parse_string(text)
	if parsed == null:
		return {"ok": false, "error": "Invalid backend response"}

	if http_status < 200 or http_status >= 300:
		return {"ok": false, "status_code": http_status, "error": _extract_error(parsed)}

	return {"ok": true, "status_code": http_status, "data": parsed}


func _extract_error(payload: Variant) -> String:
	if payload is Dictionary:
		var detail = payload.get("detail", payload.get("error", "Chat failed"))
		if detail is Dictionary:
			return str(detail.get("message", detail.get("error", "Chat failed")))
		return str(detail)
	return "Chat failed"
