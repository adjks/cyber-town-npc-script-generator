from __future__ import annotations

import json
from urllib.parse import urlparse

from backend.runtime.json_utils import parse_json_object

try:
    from langchain_core.messages import HumanMessage, SystemMessage
except ModuleNotFoundError:
    class SystemMessage:
        def __init__(self, content: str) -> None:
            self.content = content


    class HumanMessage:
        def __init__(self, content: str) -> None:
            self.content = content


class NPCAgentRuntime:
    def __init__(self, llm) -> None:
        self.llm = llm

    @classmethod
    def from_settings(cls, settings):
        try:
            from langchain_openai import ChatOpenAI
        except ModuleNotFoundError as exc:
            raise RuntimeError(
                "langchain_openai is required for NPCAgentRuntime.from_settings(). "
                "Install it with: pip install langchain-openai"
            ) from exc

        llm = ChatOpenAI(
            model=settings.llm_model_id,
            api_key=settings.llm_api_key or None,
            base_url=_normalize_base_url(settings.llm_base_url),
            temperature=0.7,
        )
        return cls(llm=llm)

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
            route=route,
            evidence=evidence,
            emotion_hint=emotion_hint,
            relationship=relationship,
            scene_blackboard=scene_blackboard,
        )
        response = self.llm.invoke(
            [SystemMessage(content=system), HumanMessage(content=message)]
        )
        payload = parse_json_object(getattr(response, "content", ""))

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


def _normalize_base_url(value: str | None) -> str | None:
    if not value:
        return None

    normalized = value.strip().rstrip("/")
    parsed = urlparse(normalized)
    if parsed.netloc == "api.deepseek.com" and parsed.path in ("", "/"):
        return f"{normalized}/v1"
    return normalized
