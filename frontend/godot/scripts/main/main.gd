extends Node

@onready var game_state: Node = $GameState
@onready var api_client: Node = get_node("/root/APIClient")
@onready var cyber_town: Node = $CyberTown
@onready var dialogue_panel: Node = $UI/DialoguePanel
@onready var interaction_hint: Node = $UI/InteractionHint


func _ready() -> void:
	dialogue_panel.setup(game_state, api_client)
	cyber_town.npc_interaction_requested.connect(dialogue_panel.open_for_npc)
	cyber_town.interactable_changed.connect(interaction_hint.show_for_npc)
	cyber_town.interactable_cleared.connect(interaction_hint.hide_hint)
	cyber_town.backend_error.connect(_on_backend_error)
	cyber_town.setup(game_state, api_client)
	api_client.reaction_ready.connect(_on_reaction_ready)
	api_client.reaction_fallback.connect(_on_reaction_fallback)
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
