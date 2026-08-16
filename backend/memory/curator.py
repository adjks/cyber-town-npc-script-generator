from __future__ import annotations

import re

from backend.memory.phase2_models import (
    AtomCandidate,
    NPCObservation,
    stable_dedupe_key,
)


class RuleBasedMemoryCurator:
    _GREETING_RE = re.compile(
        r"^(hi|hello|hey|yo|good morning|good afternoon|good evening)"
        r"(?:\s+there)?[.!?\s]*$",
        re.IGNORECASE,
    )
    _REFUSAL_RE = re.compile(
        r"\b(i\s+can'?t\s+help|i\s+cannot\s+help|sorry,\s*i\s+can'?t|"
        r"unable\s+to\s+help)\b",
        re.IGNORECASE,
    )
    _PROMISE_RE = re.compile(
        r"(?:\bi\s+(?:will|promise(?:\s+to)?)|(?:我|还)?答应)([^.!?。！？]*)",
        re.IGNORECASE,
    )

    def __init__(self, *, min_text_length: int = 8, max_candidates: int = 3):
        self.min_text_length = min_text_length
        self.max_candidates = max_candidates

    def curate(self, observation: NPCObservation) -> list[AtomCandidate]:
        text = observation.perceived_content.strip()
        if self._should_skip(text):
            return []

        candidates = [
            self._candidate(
                observation,
                memory_type="episodic",
                content=text,
                importance=0.4,
            )
        ]
        remaining_slots = max(0, self.max_candidates - len(candidates))
        for promise in self._extract_promises(text, limit=remaining_slots):
            candidates.append(
                self._candidate(
                    observation,
                    memory_type="promise",
                    content=promise,
                    importance=0.7,
                )
            )
        return candidates

    def _should_skip(self, text: str) -> bool:
        return (
            len(text) < self.min_text_length
            or self._GREETING_RE.match(text) is not None
            or self._REFUSAL_RE.search(text) is not None
        )

    def _candidate(
        self,
        observation: NPCObservation,
        *,
        memory_type: str,
        content: str,
        importance: float,
    ) -> AtomCandidate:
        return AtomCandidate(
            memory_type=memory_type,
            content=content,
            epistemic_status=observation.acquisition_mode,
            source_actor_id=observation.source_actor_id,
            confidence=observation.confidence,
            importance=importance,
            emotional_valence=self._emotional_valence(observation),
            emotion=observation.emotion,
            dedupe_key=stable_dedupe_key(memory_type, content),
        )

    def _extract_promises(self, text: str, *, limit: int) -> list[str]:
        promises: list[str] = []
        if limit <= 0:
            return promises
        for match in self._PROMISE_RE.finditer(text):
            promise = match.group(0).strip(" .!?。！？")
            if promise:
                promises.append(promise)
            if len(promises) >= limit:
                break
        return promises

    @staticmethod
    def _emotional_valence(observation: NPCObservation) -> float:
        valence = observation.emotion.get("valence")
        if isinstance(valence, int | float):
            return max(-1.0, min(1.0, float(valence)))
        return 0.0
