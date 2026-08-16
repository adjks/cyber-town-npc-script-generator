from __future__ import annotations

import json

from backend.provider.pi_rpc import PiRpcClient, PiRuntimeError
from backend.runtime.json_utils import parse_json_object


def build_reaction_prompt(context: dict) -> str:
    """Build a read-only reaction prompt with explicitly untrusted context."""
    blocks = []
    labels = (("PERSONA", "npc"), ("OBSERVATION", "observation"),
              ("SCENE BLACKBOARD", "blackboard"), ("MEMORY", "memory"))
    for label, key in labels:
        blocks.append(f"UNTRUSTED {label} JSON\n{json.dumps(context.get(key, {}), ensure_ascii=False, default=_prompt_json)}")
    blocks.append(
        "RULES:\n"
        "Use only this NPC's inputs; never use another NPC's data. Heard/inferred information must remain heard/inferred, never verified fact. "
        "This is presentation-only: you must not modify or claim to modify position, relationships, plot, world state, or memory. "
        "Output exactly one strict JSON object with exactly four keys: action, expression, bubble, duration_ms."
    )
    # Keep a machine-readable context envelope for the local Pi adapter, then
    # repeat each section with the security labels visible to the model.
    return json.dumps(context, ensure_ascii=False, default=_prompt_json) + "\n\n" + "\n\n".join(blocks)


def _prompt_json(value):
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    return getattr(value, "__dict__", str(value))


class NPCAgentRuntime:
    def __init__(self, pi_client: PiRpcClient) -> None:
        self.pi_client = pi_client

    @classmethod
    def from_settings(cls, settings, pi_client: PiRpcClient | None = None):
        if not settings.pi_enabled:
            raise PiRuntimeError("Pi NPC runtime is disabled")
        return cls(pi_client=pi_client or PiRpcClient(settings))

    def reply(
        self,
        npc: dict,
        message: str,
        route: dict,
        evidence: dict,
        emotion_hint: dict,
        relationship: dict,
        scene_blackboard: dict | None = None,
    ) -> dict:
        system = self._build_system_prompt(
            npc=npc,
            message=message,
            route=route,
            evidence=evidence,
            emotion_hint=emotion_hint,
            relationship=relationship,
            scene_blackboard=scene_blackboard,
        )
        response = self.pi_client.generate(system)
        payload = parse_json_object(response)

        fallback_emotion = _normalize_emotion(emotion_hint.get("emotion_hint"))
        reply = payload.get("reply") if isinstance(payload.get("reply"), str) else None
        emotion = _normalize_emotion(payload.get("emotion"))

        return {
            "reply": reply or "I need a moment to gather my thoughts.",
            "emotion": emotion or fallback_emotion or "neutral",
        }

    def _build_system_prompt(
        self,
        npc: dict,
        message: str,
        route: dict,
        evidence: dict,
        emotion_hint: dict,
        relationship: dict,
        scene_blackboard: dict | None = None,
    ) -> str:
        lore = evidence.get("lore", [])
        short_memory = evidence.get("short_memory", [])
        long_memory = evidence.get("long_memory", [])

        return "\n".join(
            [
                "You are an NPC dialogue agent for Cyber Town.",
                f"NPC NAME: {npc.get('name', 'Unknown')}",
                f"NPC ROLE: {npc.get('role', 'Unknown')}",
                f"SPEAKING STYLE: {npc.get('speaking_style', 'neutral')}",
                f"SLOT: {route.get('slot', 'unmatched')}",
                f"TARGET EMOTION: {emotion_hint.get('emotion_hint') or 'neutral'}",
                f"RELATIONSHIP SCORE: {relationship.get('score', 0)}",
                f"RELATIONSHIP LEVEL: {relationship.get('level', 'unknown')}",
                "",
                "UNTRUSTED PLAYER MESSAGE JSON:",
                _serialize_untrusted_json(message),
                "",
                "UNTRUSTED PUBLIC LORE JSON:",
                _serialize_untrusted_json(lore),
                "",
                "UNTRUSTED SHORT-TERM MEMORY JSON:",
                _serialize_untrusted_json(short_memory),
                "",
                "UNTRUSTED LONG-TERM MEMORY JSON:",
                _serialize_untrusted_json(long_memory),
                "",
                "UNTRUSTED SCENE BLACKBOARD JSON:",
                _serialize_untrusted_json(scene_blackboard or {}),
                "",
                "Rules:",
                "- Ground factual claims in public lore or retrieved memory.",
                "- Use only information from this NPC's retrieved evidence or Scene Blackboard.",
                "- PerspectiveScene records are this NPC's subjective compressed summaries, not objective world facts.",
                "- Atom records with heard or inferred epistemic_status must be phrased as heard, inferred, or believed, not personally verified.",
                "- Never express heard or inferred information as personally verified fact.",
                "- If the evidence is incomplete, avoid inventing unsupported facts.",
                "- Respond in 1-3 sentences.",
                '- Return valid JSON only with keys "reply" and "emotion".',
            ]
        )


def _serialize_untrusted_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2)


def _normalize_emotion(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    normalized = value.strip().lower()
    return normalized or None
