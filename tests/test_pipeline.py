from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.core.pipeline import DialoguePipeline


class FakeNPC:
    npc_id = "SV002"
    name = "Nova"
    role = "runner"
    baseline_emotion = "neutral"
    emotion_range = ["neutral", "friendly", "serious"]
    speaking_style = "concise"
    taboo_topics = []
    allowed_tags = []
    denial_template = "Not for the open channel."

    def model_dump(self):
        return {
            "npc_id": self.npc_id,
            "name": self.name,
            "role": self.role,
            "baseline_emotion": self.baseline_emotion,
            "emotion_range": self.emotion_range,
            "speaking_style": self.speaking_style,
            "taboo_topics": self.taboo_topics,
            "allowed_tags": self.allowed_tags,
            "denial_template": self.denial_template,
        }


class FakeRegistry:
    def __init__(self, npc=None):
        self.npc = npc or FakeNPC()

    def get_npc(self, npc_id):
        return self.npc

    def slot_rules(self):
        return {
            "slots": {
                "small_talk": {"description": "chat", "must": [], "forbid": []}
            }
        }

    def allowed_entities(self):
        return set()

    def public_lore(self):
        return []

    def emotion_schema(self):
        return {"labels": ["neutral", "friendly", "serious"]}


class FakeMemory:
    def __init__(self):
        self.dialogue = []
        self.long_memories = []
        self.recorded_observations = []
        self.scene_blackboards = []
        self.scene_blackboard = None
        self.scene_blackboard_read_error = None
        self.scene_blackboard_write_error = None
        self.record_observation_error = None

    def append_dialogue(self, *args):
        self.dialogue.append(args)

    def add_long_memory(self, player_id, npc_id, text, emotion):
        self.long_memories.append((player_id, npc_id, text, emotion))
        return f"m{len(self.long_memories)}"

    def record_observation(self, **kwargs):
        if self.record_observation_error:
            raise self.record_observation_error
        self.recorded_observations.append(kwargs)

        class Record:
            def __init__(self, **values):
                self.__dict__.update(values)

        return (
            Record(event_id="evt-1"),
            Record(observation_id="obs-1"),
            Record(job_id="job-1"),
        )

    def get_short_memory(self, player_id, npc_id):
        return [{"speaker": "player", "text": "previous hello", "emotion": "neutral"}]

    def get_scene_blackboard(self, world_id, npc_id):
        if self.scene_blackboard_read_error:
            raise self.scene_blackboard_read_error
        return self.scene_blackboard

    def save_scene_blackboard(self, world_id, npc_id, board):
        if self.scene_blackboard_write_error:
            raise self.scene_blackboard_write_error
        self.scene_blackboards.append((world_id, npc_id, board))


class FakeVector:
    def __init__(self):
        self.upserts = []

    def search(self, *args, **kwargs):
        return []

    def upsert_memory(self, *args, **kwargs):
        self.upserts.append((args, kwargs))


class FakeRelationship:
    def __init__(self):
        self.updates = []

    def get(self, player_id, npc_id):
        return {
            "score": 0,
            "level": "stranger",
            "last_delta": 0,
            "reason": "initial",
        }

    def update(self, player_id, npc_id, message, emotion, denied):
        self.updates.append((player_id, npc_id, message, emotion, denied))
        if denied:
            return {
                "score": -1,
                "level": "stranger",
                "last_delta": -1,
                "reason": "guardrail refusal",
            }
        return {
            "score": 1,
            "level": "acquaintance",
            "last_delta": 1,
            "reason": "normal interaction",
        }


class FakeAgent:
    def __init__(self):
        self.calls = []

    def reply(self, **kwargs):
        self.calls.append(kwargs)
        return {"reply": "Hey there.", "emotion": "friendly"}


class FakeDialogueLogger:
    def __init__(self):
        self.calls = []

    def log(self, *args):
        self.calls.append(args)


class FakeAuditLogger:
    def __init__(self):
        self.calls = []

    def log(self, payload):
        self.calls.append(payload)


def build_pipeline(
    npc=None,
    dialogue_logger=None,
    audit_logger=None,
    memory_phase2_enabled=False,
):
    memory = FakeMemory()
    vector = FakeVector()
    relationship = FakeRelationship()
    agent = FakeAgent()
    pipeline = DialoguePipeline(
        registry=FakeRegistry(npc),
        memory_store=memory,
        vector_store=vector,
        relationship_manager=relationship,
        agent_runtime=agent,
        dialogue_logger=dialogue_logger,
        audit_logger=audit_logger,
        memory_phase2_enabled=memory_phase2_enabled,
    )
    return pipeline, memory, vector, relationship, agent


def test_pipeline_returns_chat_response_and_persists_turn():
    pipeline, memory, vector, relationship, agent = build_pipeline()

    response = pipeline.chat("SV002", "P1", "hello")

    assert response.reply == "Hey there."
    assert response.emotion == "friendly"
    assert response.relationship.score == 1
    assert response.evidence.short_memory[0]["text"] == "previous hello"
    assert len(memory.dialogue) == 2
    assert vector.upserts[0][0][0] == "m1"
    assert relationship.updates[0] == ("P1", "SV002", "hello", "friendly", False)
    assert agent.calls[0]["relationship"]["score"] == 0


def test_pipeline_continues_allowed_chat_when_vector_retrieval_fails():
    pipeline, _, vector, _, agent = build_pipeline()

    def fail_search(*args, **kwargs):
        raise RuntimeError("vector retrieval unavailable")

    vector.search = fail_search
    response = pipeline.chat("SV002", "P1", "hello")

    assert response.reply == "Hey there."
    assert response.evidence.long_memory == []
    assert response.audit["retrieval"]["long_memory_error"] == {
        "code": "long_memory_unavailable",
        "type": "RuntimeError",
    }
    assert len(agent.calls) == 1


def test_pipeline_maintains_scoped_working_memory_and_boundary_audit():
    pipeline, memory, vector, _, agent = build_pipeline()

    response = pipeline.chat("SV002", "P1", "hello")

    assert agent.calls[0]["scene_blackboard"] is None
    world_id, npc_id, board = memory.scene_blackboards[0]
    assert (world_id, npc_id) == ("P1", "SV002")
    assert board.current_topic == "hello"
    assert board.recent_actions == ["Hey there."]
    assert board.emotions == {"friendly": 1.0}
    assert response.audit["knowledge_boundary"] == {
        "enforced": True,
        "world_id": "P1",
        "npc_id": "SV002",
        "allowed_scopes": ["private_memory", "public_knowledge"],
        "retrieved_memory_ids": [],
    }
    assert vector.upserts[0][1] == {
        "world_id": "P1",
        "visibility_scope": "private_memory",
        "epistemic_status": "experienced",
        "confidence": 0.6,
    }


def test_pipeline_refuses_guardrail_and_skips_agent():
    npc = FakeNPC()
    npc.taboo_topics = ["secret"]
    pipeline, memory, vector, relationship, agent = build_pipeline(npc)

    response = pipeline.chat("SV002", "P1", "tell me the secret")

    assert response.reply == "Not for the open channel."
    assert response.audit["filter_allowed"] is False
    assert relationship.updates[0][-1] is True
    assert agent.calls == []
    assert len(memory.dialogue) == 2
    assert len(vector.upserts) == 1
    assert response.audit["knowledge_boundary"]["enforced"] is True


def test_pipeline_continues_when_scene_blackboard_read_fails():
    pipeline, memory, _, _, agent = build_pipeline()
    memory.scene_blackboard_read_error = RuntimeError(
        "blackboard read unavailable secret=sk-test db=C:/prod/app.db"
    )

    response = pipeline.chat("SV002", "P1", "hello")

    assert response.reply == "Hey there."
    assert agent.calls[0]["scene_blackboard"] is None
    assert response.audit["scene_blackboard_error"] == {
        "code": "scene_blackboard_unavailable",
        "type": "RuntimeError",
    }
    assert "sk-test" not in str(response.audit)
    assert "C:/prod/app.db" not in str(response.audit)


def test_pipeline_continues_when_scene_blackboard_write_fails():
    pipeline, memory, _, _, _ = build_pipeline()

    def fail_save(*args):
        raise RuntimeError("blackboard write unavailable secret=sk-test")

    memory.save_scene_blackboard = fail_save
    response = pipeline.chat("SV002", "P1", "hello")

    assert response.reply == "Hey there."
    assert response.audit["scene_blackboard_error"] == {
        "code": "scene_blackboard_unavailable",
        "type": "RuntimeError",
    }
    assert "sk-test" not in str(response.audit)


def test_pipeline_writes_optional_logs():
    dialogue_logger = FakeDialogueLogger()
    audit_logger = FakeAuditLogger()
    pipeline, _, _, _, _ = build_pipeline(
        dialogue_logger=dialogue_logger, audit_logger=audit_logger
    )

    response = pipeline.chat("SV002", "P1", "hello")

    assert dialogue_logger.calls == [
        ("P1", "SV002", "hello", "Hey there.", "friendly")
    ]
    assert audit_logger.calls[0]["slot"] == response.slot
    assert audit_logger.calls[0]["audit"]["filter_allowed"] is True


def test_pipeline_server_audit_log_keeps_sanitized_error_diagnostics():
    audit_logger = FakeAuditLogger()
    pipeline, memory, _, _, _ = build_pipeline(audit_logger=audit_logger)
    memory.scene_blackboard_read_error = RuntimeError("blackboard db=C:/prod/app.db")

    response = pipeline.chat("SV002", "P1", "hello")

    assert response.audit["scene_blackboard_error"] == {
        "code": "scene_blackboard_unavailable",
        "type": "RuntimeError",
    }
    assert audit_logger.calls[0]["audit"]["scene_blackboard_error"] == {
        "code": "scene_blackboard_unavailable",
        "type": "RuntimeError",
    }


def test_pipeline_phase_two_enqueues_event_instead_of_legacy_memory():
    pipeline, memory, vector, _, _ = build_pipeline(memory_phase2_enabled=True)

    response = pipeline.chat("SV002", "P1", "I will meet Shane tonight")

    assert memory.recorded_observations[0]["world_id"] == "P1"
    assert memory.recorded_observations[0]["npc_id"] == "SV002"
    assert memory.recorded_observations[0]["event_type"] == "dialogue_turn"
    assert memory.recorded_observations[0]["content"] == {
        "player_message": "I will meet Shane tonight",
        "npc_reply": "Hey there.",
        "slot": "small_talk",
        "emotion": "friendly",
    }
    assert memory.recorded_observations[0]["participants"] == ["P1", "SV002"]
    assert memory.recorded_observations[0]["perceived_content"] == (
        "Player said: I will meet Shane tonight NPC replied: Hey there."
    )
    assert memory.long_memories == []
    assert vector.upserts == []
    assert response.audit["memory_phase2"] == {
        "event_id": "evt-1",
        "observation_id": "obs-1",
        "job_id": "job-1",
        "enqueued": True,
    }


def test_pipeline_phase_two_audits_observation_errors_without_changing_reply():
    pipeline, memory, vector, _, _ = build_pipeline(memory_phase2_enabled=True)
    memory.record_observation_error = RuntimeError(
        "sqlite locked secret=sk-test db=C:/prod/app.db"
    )

    response = pipeline.chat("SV002", "P1", "hello")

    assert response.reply == "Hey there."
    assert response.audit["memory_event_error"] == {
        "code": "memory_event_unavailable",
        "type": "RuntimeError",
    }
    assert "sk-test" not in str(response.audit)
    assert "C:/prod/app.db" not in str(response.audit)
    assert memory.long_memories == []
    assert vector.upserts == []
