from backend.memory.curator import RuleBasedMemoryCurator
from backend.memory.phase2_models import NPCObservation


def _observation(text: str) -> NPCObservation:
    return NPCObservation(
        observation_id="obs-1",
        event_id="event-1",
        world_id="world-a",
        observer_npc_id="SV001",
        acquisition_mode="heard",
        source_actor_id="player-a",
        perceived_content=text,
        confidence=0.8,
        emotion={"curiosity": 0.2},
        created_at="2026-08-16T00:00:00+00:00",
    )


def test_rule_based_curator_skips_low_quality_observations():
    curator = RuleBasedMemoryCurator()

    assert curator.curate(_observation("Ok.")) == []
    assert curator.curate(_observation("Hello!")) == []
    assert curator.curate(_observation("Hello there!")) == []
    assert curator.curate(_observation("I can't help with that.")) == []


def test_rule_based_curator_emits_episodic_candidate_for_specific_content():
    curator = RuleBasedMemoryCurator()

    candidates = curator.curate(
        _observation("Mira said the east bridge closes during neon storms.")
    )

    assert len(candidates) == 1
    candidate = candidates[0]
    assert candidate.memory_type == "episodic"
    assert candidate.content == "Mira said the east bridge closes during neon storms."
    assert candidate.epistemic_status == "heard"
    assert candidate.source_actor_id == "player-a"
    assert candidate.confidence == 0.8
    assert candidate.emotion == {"curiosity": 0.2}
    assert (
        candidate.dedupe_key
        == "episodic:mira-said-the-east-bridge-closes-during-neon-storms"
    )


def test_rule_based_curator_adds_up_to_three_promise_candidates():
    curator = RuleBasedMemoryCurator()

    candidates = curator.curate(
        _observation(
            "I promise to bring a battery. I will repair your drone. "
            "I promise to return at midnight. I will sing loudly."
        )
    )

    assert [candidate.memory_type for candidate in candidates] == [
        "episodic",
        "promise",
        "promise",
    ]
    assert [
        candidate.content for candidate in candidates if candidate.memory_type == "promise"
    ] == [
        "I promise to bring a battery",
        "I will repair your drone",
    ]


def test_rule_based_curator_keeps_distinct_unicode_dedupe_keys():
    curator = RuleBasedMemoryCurator()

    first = curator.curate(_observation("阿岚说东桥今晚关闭。"))[0]
    second = curator.curate(_observation("阿岚说西桥今晚关闭。"))[0]

    assert first.dedupe_key
    assert second.dedupe_key
    assert first.dedupe_key != second.dedupe_key
    assert "阿岚说东桥今晚关闭" in first.dedupe_key


def test_rule_based_curator_detects_chinese_promises_without_word_boundary():
    curator = RuleBasedMemoryCurator()

    candidates = curator.curate(
        _observation("我答应明天带来电池。还答应帮你修好无人机。")
    )

    assert [candidate.memory_type for candidate in candidates] == [
        "episodic",
        "promise",
        "promise",
    ]
    assert [
        candidate.content for candidate in candidates if candidate.memory_type == "promise"
    ] == [
        "我答应明天带来电池",
        "还答应帮你修好无人机",
    ]
