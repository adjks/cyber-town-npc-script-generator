extends Node

const BASE_URL: String = "http://127.0.0.1:8000"
const API_HEALTH: String = BASE_URL + "/health"
const API_NPCS: String = BASE_URL + "/npcs"
const API_NPC_STATUS: String = BASE_URL + "/npcs/status"
const PLAYER_ID: String = "player_001"
const REACTION_CLIENT_API_KEY: String = ""
const REACTION_WORLD_ID: String = "world-1"
const NPC_STATUS_UPDATE_INTERVAL: float = 30.0
const DEBUG_MODE: bool = true


func chat_url() -> String:
	return BASE_URL + "/chat"


func reaction_access_url(world_id: String) -> String:
	return BASE_URL + "/reaction-access/%s" % world_id.uri_encode()


func reaction_batch_url(batch_id: String, world_id: String, token: String) -> String:
	return BASE_URL + "/reaction-batches/%s?world_id=%s&token=%s" % [
		batch_id.uri_encode(), world_id.uri_encode(), token.uri_encode(),
	]


func reaction_ws_url(world_id: String, token: String) -> String:
	var ws_base := BASE_URL.replace("http://", "ws://").replace("https://", "wss://")
	return ws_base + "/ws/reactions/%s?token=%s" % [world_id.uri_encode(), token.uri_encode()]


func reaction_client_api_key() -> String:
	var environment_key := OS.get_environment("REACTION_CLIENT_API_KEY")
	if not environment_key.is_empty():
		return environment_key
	return str(ProjectSettings.get_setting("application/reaction_client_api_key", REACTION_CLIENT_API_KEY))


func reaction_world_id() -> String:
	var environment_world := OS.get_environment("REACTION_WORLD_ID")
	if not environment_world.is_empty():
		return environment_world
	return str(ProjectSettings.get_setting("application/reaction_world_id", REACTION_WORLD_ID))


func relationship_url(npc_id: String, player_id: String) -> String:
	return BASE_URL + "/npcs/%s/relationship?player_id=%s" % [
		npc_id.uri_encode(),
		player_id.uri_encode(),
	]


func log_info(message: String) -> void:
	if DEBUG_MODE:
		print("[INFO] ", message)


func log_error(message: String) -> void:
	print("[ERROR] ", message)
