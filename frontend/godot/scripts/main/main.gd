extends Node

@onready var game_state: Node = $GameState
@onready var api_client: Node = get_node("/root/APIClient")
@onready var cyber_town: Node = $CyberTown
@onready var dialogue_panel: Node = $UI/DialoguePanel
@onready var interaction_hint: Node = $UI/InteractionHint
const PENDING_REACTION_MAX_SIZE: int = 64
var pending_reactions: Dictionary = {}


func _ready() -> void:
	dialogue_panel.setup(game_state, api_client)
	cyber_town.npc_interaction_requested.connect(dialogue_panel.open_for_npc)
	cyber_town.interactable_changed.connect(interaction_hint.show_for_npc)
	cyber_town.interactable_cleared.connect(interaction_hint.hide_hint)
	cyber_town.backend_error.connect(_on_backend_error)
	api_client.reaction_ready.connect(_on_reaction_ready)
	api_client.reaction_fallback.connect(_on_reaction_fallback)
	await cyber_town.setup(game_state, api_client)
	_flush_pending_reactions()
	api_client.start_reaction_stream()


func _unhandled_input(event: InputEvent) -> void:
	if event.is_action_pressed("ui_cancel") and dialogue_panel.visible:
		dialogue_panel.close()


func _on_backend_error(message: String) -> void:
	print("Cyber Town backend warning: %s" % message)


func _on_reaction_ready(reaction: Dictionary) -> void:
	_dispatch_reaction(reaction)


func _on_reaction_fallback(reaction: Dictionary) -> void:
	_dispatch_reaction(reaction)


func _dispatch_reaction(reaction: Dictionary) -> void:
	_purge_pending_reactions()
	var target_npc_id := str(reaction.get("npc_id", ""))
	if target_npc_id.is_empty():
		return
	for npc in get_tree().get_nodes_in_group("npc"):
		if npc is NPCController and npc.npc_id == target_npc_id:
			npc.apply_reaction(
				str(reaction.get("action", "idle")),
				str(reaction.get("expression", "neutral")),
				str(reaction.get("bubble", "")),
				int(reaction.get("duration_ms", 250)),
			)
			return
	var reaction_id := str(reaction.get("reaction_id", ""))
	if not reaction_id.is_empty() and not _reaction_expired(reaction):
		pending_reactions[reaction_id] = reaction
		while pending_reactions.size() > PENDING_REACTION_MAX_SIZE:
			pending_reactions.erase(pending_reactions.keys()[0])


func _flush_pending_reactions() -> void:
	_purge_pending_reactions()
	for reaction in pending_reactions.values():
		_dispatch_reaction(reaction)
	pending_reactions.clear()


func _purge_pending_reactions() -> void:
	for reaction_id in pending_reactions.keys():
		if _reaction_expired(pending_reactions[reaction_id]):
			pending_reactions.erase(reaction_id)


func _reaction_expired(reaction: Dictionary) -> bool:
	var expires_at := str(reaction.get("expires_at", ""))
	if expires_at.is_empty():
		return false
	var expiry := Time.get_unix_time_from_datetime_string(expires_at)
	return expiry > 0 and expiry <= Time.get_unix_time_from_system()
