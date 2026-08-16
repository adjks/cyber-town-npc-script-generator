extends Area2D
class_name NPCController

@export var npc_id: String = ""
@export var npc_name: String = "NPC"
@export var status: String = ""
@export var emotion: String = "neutral"

const DEFAULT_TEXTURE_PATH: String = "res://assets/sprites/npc_linus.png"
const NPC_TEXTURE_PATHS: Dictionary = {
	"SV001": "res://assets/sprites/npc_shane.png",
	"SV002": "res://assets/sprites/npc_sam.png",
	"SV003": "res://assets/sprites/npc_linus.png",
}
const ALLOWED_REACTION_ACTIONS: Dictionary = {
	"idle": true,
	"turn_toward": true,
	"step_back": true,
	"flinch": true,
	"nod": true,
	"shake_head": true,
	"gesture": true,
}
const ALLOWED_REACTION_EXPRESSIONS: Dictionary = {
	"neutral": true,
	"happy": true,
	"sad": true,
	"angry": true,
	"afraid": true,
	"surprised": true,
	"confused": true,
}
const REACTION_ACTION_ROTATIONS: Dictionary = {
	"idle": 0.0,
	"turn_toward": 0.0,
	"step_back": 0.04,
	"flinch": -0.08,
	"nod": 0.06,
	"shake_head": -0.06,
	"gesture": 0.1,
}
const REACTION_EXPRESSION_COLORS: Dictionary = {
	"neutral": Color(1.0, 1.0, 1.0, 1.0),
	"happy": Color(1.0, 0.95, 0.7, 1.0),
	"sad": Color(0.7, 0.8, 1.0, 1.0),
	"angry": Color(1.0, 0.65, 0.65, 1.0),
	"afraid": Color(0.8, 0.7, 1.0, 1.0),
	"surprised": Color(1.0, 0.85, 0.55, 1.0),
	"confused": Color(0.85, 1.0, 0.8, 1.0),
}

var reaction_generation: int = 0
var reaction_timer: Timer
var reaction_expression: String = ""
var reaction_bubble: String = ""
var _base_sprite_modulate: Color = Color.WHITE
var _base_sprite_rotation: float = 0.0


func _ready() -> void:
	add_to_group("npc")
	if has_node("Sprite2D"):
		_base_sprite_modulate = $Sprite2D.modulate
		_base_sprite_rotation = $Sprite2D.rotation
	_apply_texture()
	_refresh_labels()


func apply_reaction(action: String, expression: String, bubble: String, duration_ms: int) -> void:
	if not ALLOWED_REACTION_ACTIONS.has(action) or not ALLOWED_REACTION_EXPRESSIONS.has(expression):
		return
	if duration_ms <= 0:
		return
	reaction_generation += 1
	var generation := reaction_generation
	reaction_expression = expression
	reaction_bubble = bubble.left(120)
	if has_node("Sprite2D"):
		$Sprite2D.modulate = REACTION_EXPRESSION_COLORS.get(expression, Color.WHITE)
		$Sprite2D.rotation = float(REACTION_ACTION_ROTATIONS.get(action, 0.0))
	if has_node("StatusBubble"):
		$StatusBubble.text = reaction_bubble
	_refresh_labels()

	var reaction_timer_for_generation := Timer.new()
	reaction_timer_for_generation.one_shot = true
	reaction_timer_for_generation.name = "ReactionTimer_%s" % generation
	add_child(reaction_timer_for_generation)
	reaction_timer = reaction_timer_for_generation
	reaction_timer_for_generation.timeout.connect(func() -> void:
		_clear_reaction(generation)
		reaction_timer_for_generation.queue_free()
	)
	reaction_timer_for_generation.start(float(duration_ms) / 1000.0)


func _clear_reaction(generation: int) -> void:
	if generation != reaction_generation:
		return
	reaction_expression = ""
	reaction_bubble = ""
	if has_node("Sprite2D"):
		$Sprite2D.modulate = _base_sprite_modulate
		$Sprite2D.rotation = _base_sprite_rotation
	_refresh_labels()


func setup(profile: Dictionary, status_data: Dictionary) -> void:
	npc_id = str(profile.get("npc_id", npc_id))
	npc_name = str(profile.get("name", npc_name))
	_apply_texture()
	set_status(status_data)
	_refresh_labels()


func set_status(status_data: Dictionary) -> void:
	status = str(status_data.get("status", status))
	emotion = str(status_data.get("emotion", emotion))
	_refresh_labels()


func get_profile() -> Dictionary:
	return {
		"npc_id": npc_id,
		"name": npc_name,
		"status": status,
		"emotion": emotion,
	}


func _refresh_labels() -> void:
	if has_node("NameLabel"):
		$NameLabel.text = npc_name
	if has_node("StatusBubble"):
		if not reaction_bubble.is_empty():
			$StatusBubble.text = reaction_bubble
		elif status.is_empty():
			$StatusBubble.text = reaction_expression if not reaction_expression.is_empty() else emotion
		else:
			$StatusBubble.text = status


func _apply_texture() -> void:
	if not has_node("Sprite2D"):
		return
	var texture_path: String = str(NPC_TEXTURE_PATHS.get(npc_id, DEFAULT_TEXTURE_PATH))
	var texture: Texture2D = load(texture_path) as Texture2D
	if texture != null:
		$Sprite2D.texture = texture
