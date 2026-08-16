from __future__ import annotations

import logging
from typing import Any

from backend.memory.models import SceneBlackboard
from backend.models import ChatResponse, EvidenceBundle, RelationshipState
from backend.runtime.emotion_engine import post_infer, pre_hint
from backend.runtime.filters import precheck_guardrails
from backend.runtime.retriever import retrieve_evidence
from backend.runtime.router import route_message
from backend.runtime.safety import build_refusal

logger = logging.getLogger(__name__)


class DialoguePipeline:
    def __init__(
        self,
        registry: Any,
        memory_store: Any,
        vector_store: Any,
        relationship_manager: Any,
        agent_runtime: Any,
        dialogue_logger: Any | None = None,
        audit_logger: Any | None = None,
        memory_phase2_enabled: bool = False,
    ):
        self.registry = registry
        self.memory_store = memory_store
        self.vector_store = vector_store
        self.relationship_manager = relationship_manager
        self.agent_runtime = agent_runtime
        self.dialogue_logger = dialogue_logger
        self.audit_logger = audit_logger
        self.memory_phase2_enabled = memory_phase2_enabled

    def chat(self, npc_id: str, player_id: str, message: str) -> ChatResponse:
        world_id = player_id
        scene_blackboard_error = None
        try:
            scene_blackboard = self.memory_store.get_scene_blackboard(world_id, npc_id)
        except Exception as exc:
            scene_blackboard = None
            logger.exception(
                "Scene blackboard read failed: world_id=%s npc_id=%s",
                world_id,
                npc_id,
            )
            scene_blackboard_error = _safe_error(
                "scene_blackboard_unavailable", exc
            )

        npc_model = self.registry.get_npc(npc_id)
        npc = npc_model.model_dump()
        route = route_message(message, _registry_value(self.registry, "slot_rules"))
        guard = precheck_guardrails(
            message, npc, set(_registry_value(self.registry, "allowed_entities"))
        )

        evidence_result = {
            "flags": {"insufficient": False},
            "evidence": {"lore": [], "short_memory": [], "long_memory": []},
            "audit": {},
        }
        denied = not guard["allow"]

        if denied:
            reply = build_refusal(guard)
            emotion = "serious"
        else:
            evidence_result = retrieve_evidence(
                message=message,
                player_id=player_id,
                npc_id=npc_id,
                public_lore=_registry_value(self.registry, "public_lore"),
                route=route,
                memory_store=self.memory_store,
                vector_store=self.vector_store,
                world_id=world_id,
            )
            hint = pre_hint(
                message=message,
                npc=npc,
                route=route,
                last_emotion=None,
                emotion_schema=_registry_value(self.registry, "emotion_schema"),
            )
            if evidence_result["flags"]["insufficient"]:
                reply = (
                    "I only know what is openly shared around town, "
                    "and I do not have enough to answer that."
                )
                emotion = "neutral"
            else:
                relationship = self.relationship_manager.get(player_id, npc_id)
                generated = self.agent_runtime.reply(
                    npc=npc,
                    message=message,
                    route=route,
                    evidence=evidence_result["evidence"],
                    emotion_hint=hint,
                    relationship=relationship,
                    scene_blackboard=(
                        scene_blackboard.model_dump() if scene_blackboard else None
                    ),
                )
                reply = generated["reply"]
                emotion = post_infer(reply, generated["emotion"], npc)["emotion"]

        self.memory_store.append_dialogue(
            player_id, npc_id, "player", message, "neutral", route["slot"]
        )
        self.memory_store.append_dialogue(
            player_id, npc_id, "npc", reply, emotion, route["slot"]
        )
        memory_text = f"Player said: {message} NPC replied: {reply}"
        memory_phase2_audit = None
        memory_event_error = None
        if self.memory_phase2_enabled:
            try:
                event, observation, job = self.memory_store.record_observation(
                    world_id=world_id,
                    npc_id=npc_id,
                    event_type="dialogue_turn",
                    content={
                        "player_message": message,
                        "npc_reply": reply,
                        "slot": route["slot"],
                        "emotion": emotion,
                    },
                    location_id=None,
                    participants=[player_id, npc_id],
                    acquisition_mode="experienced",
                    perceived_content=memory_text,
                    confidence=0.6,
                )
                memory_phase2_audit = {
                    "event_id": event.event_id,
                    "observation_id": observation.observation_id,
                    "job_id": job.job_id,
                    "enqueued": True,
                }
            except Exception as exc:
                logger.exception(
                    "Memory phase two observation enqueue failed: world_id=%s npc_id=%s",
                    world_id,
                    npc_id,
                )
                memory_event_error = _safe_error("memory_event_unavailable", exc)
        else:
            memory_id = self.memory_store.add_long_memory(
                player_id, npc_id, memory_text, emotion
            )
            self.vector_store.upsert_memory(
                memory_id,
                player_id,
                npc_id,
                memory_text,
                world_id=world_id,
                visibility_scope="private_memory",
                epistemic_status="experienced",
                confidence=0.6,
            )
        relationship_state = self.relationship_manager.update(
            player_id, npc_id, message, emotion, denied
        )
        next_scene_blackboard = SceneBlackboard(
            current_topic=message,
            emotions={emotion: 1.0},
            recent_actions=(scene_blackboard.recent_actions if scene_blackboard else [])
            + [reply],
            unresolved_questions=(
                scene_blackboard.unresolved_questions if scene_blackboard else []
            ),
        )
        try:
            self.memory_store.save_scene_blackboard(
                world_id, npc_id, next_scene_blackboard
            )
        except Exception as exc:
            logger.exception(
                "Scene blackboard write failed: world_id=%s npc_id=%s",
                world_id,
                npc_id,
            )
            scene_blackboard_error = _combine_errors(
                scene_blackboard_error,
                _safe_error("scene_blackboard_unavailable", exc),
            )

        knowledge_boundary = evidence_result["audit"].get("knowledge_boundary")
        if denied:
            knowledge_boundary = {
                "enforced": True,
                "world_id": world_id,
                "npc_id": npc_id,
                "allowed_scopes": ["private_memory", "public_knowledge"],
                "retrieved_memory_ids": [],
            }

        response = ChatResponse(
            npc_id=npc_id,
            player_id=player_id,
            reply=reply,
            emotion=emotion,
            slot=route["slot"],
            relationship=RelationshipState(**relationship_state),
            evidence=EvidenceBundle(**evidence_result["evidence"]),
            audit={
                "filter_allowed": guard["allow"],
                "filter_reason": guard["reason"],
                "retrieval_insufficient": evidence_result["flags"]["insufficient"],
                "retrieval": evidence_result["audit"],
                "knowledge_boundary": knowledge_boundary,
            },
        )
        if scene_blackboard_error is not None:
            response.audit["scene_blackboard_error"] = scene_blackboard_error
        if memory_phase2_audit is not None:
            response.audit["memory_phase2"] = memory_phase2_audit
        if memory_event_error is not None:
            response.audit["memory_event_error"] = memory_event_error
        if self.dialogue_logger:
            self.dialogue_logger.log(player_id, npc_id, message, reply, emotion)
        if self.audit_logger:
            self.audit_logger.log(
                {
                    "player_id": player_id,
                    "npc_id": npc_id,
                    "slot": route["slot"],
                    "emotion": emotion,
                    "audit": response.audit,
                }
            )
        return response


def _registry_value(registry: Any, name: str) -> Any:
    value = getattr(registry, name)
    if callable(value):
        return value()
    return value


def _safe_error(code: str, exc: Exception) -> dict[str, str]:
    return {"code": code, "type": type(exc).__name__}


def _combine_errors(
    existing: dict[str, str] | None, error: dict[str, str]
) -> dict[str, str]:
    return error if existing is None else existing
