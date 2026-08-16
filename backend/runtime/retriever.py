from __future__ import annotations

import logging
import re
from collections import Counter
from collections.abc import Iterable

logger = logging.getLogger(__name__)

SPECIAL_GENERATIVE_SLOTS = {
    "past_story",
    "daily_status",
    "personal_pref",
    "small_talk",
}


def _normalize_terms(value) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        candidates = [value]
    elif isinstance(value, Iterable):
        candidates = list(value)
    else:
        return []

    normalized = []
    for item in candidates:
        if not isinstance(item, str):
            continue
        text = _normalize_phrase(item)
        if text:
            normalized.append(text)
    return normalized


def _normalize_phrase(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", text.lower()))


def _build_lore_index(row: dict) -> tuple[set[str], set[str], list[str]]:
    tokens: set[str] = set()
    tags: set[str] = set()
    row_tokens: list[str] = []

    for field in ("entity", "fact"):
        value = row.get(field, "")
        if isinstance(value, str):
            phrase = _normalize_phrase(value)
            if phrase:
                phrase_tokens = phrase.split()
                row_tokens.extend(phrase_tokens)
                tokens.update(phrase_tokens)

    raw_tags = row.get("tags", [])
    if isinstance(raw_tags, str):
        tag_values = [raw_tags]
    elif isinstance(raw_tags, Iterable):
        tag_values = list(raw_tags)
    else:
        tag_values = []

    for tag in tag_values:
        if not isinstance(tag, str):
            continue
        phrase = _normalize_phrase(tag)
        if phrase:
            tags.add(phrase)
            tokens.update(phrase.split())

    return tokens, tags, row_tokens


def _contains_phrase(row_tokens: list[str], term_tokens: list[str]) -> bool:
    if not term_tokens or len(term_tokens) > len(row_tokens):
        return False

    window_size = len(term_tokens)
    for index in range(len(row_tokens) - window_size + 1):
        if row_tokens[index : index + window_size] == term_tokens:
            return True
    return False


def _matches_term(term: str, tokens: set[str], tags: set[str], row_tokens: list[str]) -> bool:
    if term in tags:
        return True
    if " " in term:
        return _contains_phrase(row_tokens, term.split())
    return term in tokens


def _matches_lore(row: dict, must: list[str], forbid: list[str]) -> bool:
    tokens, tags, row_tokens = _build_lore_index(row)

    if any(_matches_term(term, tokens, tags, row_tokens) for term in forbid):
        return False

    if must:
        return all(_matches_term(term, tokens, tags, row_tokens) for term in must)

    return True


def _copy_evidence_rows(rows: list) -> list:
    copied = []
    for row in rows:
        if isinstance(row, dict):
            copied.append(dict(row))
        else:
            try:
                copied.append(dict(row))
            except (TypeError, ValueError):
                copied.append(row)
    return copied


def _count_record_kinds(rows: list) -> dict[str, int]:
    counts: Counter[str] = Counter()
    for row in rows:
        record_kind = None
        if isinstance(row, dict):
            record_kind = row.get("record_kind")
        if not isinstance(record_kind, str) or not record_kind.strip():
            record_kind = "unknown"
        counts[record_kind] += 1
    return dict(sorted(counts.items()))


def _safe_error(code: str, exc: Exception) -> dict[str, str]:
    return {"code": code, "type": type(exc).__name__}


def retrieve_evidence(
    message: str,
    player_id: str,
    npc_id: str,
    public_lore: list[dict],
    route: dict,
    memory_store,
    vector_store,
    world_id: str | None = None,
) -> dict:
    resolved_world_id = world_id or player_id
    slot = route.get("slot", "unmatched")
    must = _normalize_terms(route.get("must"))
    forbid = _normalize_terms(route.get("forbid"))

    lore = [dict(row) for row in public_lore if _matches_lore(row, must, forbid)]

    audit = {
        "slot": slot,
        "must": must,
        "forbid": forbid,
    }

    try:
        short_memory = _copy_evidence_rows(
            memory_store.get_short_memory(player_id, npc_id)
        )
    except Exception as exc:
        short_memory = []
        logger.exception(
            "Short memory retrieval failed: player_id=%s npc_id=%s",
            player_id,
            npc_id,
        )
        audit["short_memory_error"] = _safe_error("short_memory_unavailable", exc)

    search_memories = getattr(vector_store, "search_memories", None)
    if search_memories is None:
        try:
            long_memory = _copy_evidence_rows(
                vector_store.search(player_id, npc_id, message, limit=5)
            )
        except Exception as exc:
            long_memory = []
            logger.exception(
                "Legacy vector retrieval failed: player_id=%s npc_id=%s",
                player_id,
                npc_id,
            )
            audit["long_memory_error"] = _safe_error("long_memory_unavailable", exc)
    else:
        try:
            long_memory = _copy_evidence_rows(
                search_memories(
                    world_id=resolved_world_id,
                    npc_id=npc_id,
                    query=message,
                    allowed_scopes={"private_memory", "public_knowledge"},
                    limit=5,
                )
            )
        except Exception as exc:
            long_memory = []
            logger.exception(
                "Scoped vector retrieval failed: world_id=%s npc_id=%s",
                resolved_world_id,
                npc_id,
            )
            audit["long_memory_error"] = _safe_error("long_memory_unavailable", exc)

    missing_lore = not lore
    insufficient = (
        missing_lore
        and not short_memory
        and not long_memory
        and slot not in SPECIAL_GENERATIVE_SLOTS
    )

    audit.update(
        {
            "missing_lore": missing_lore,
            "lore_count": len(lore),
            "short_memory_count": len(short_memory),
            "long_memory_count": len(long_memory),
            "record_kind_counts": _count_record_kinds(long_memory),
            "knowledge_boundary": {
                "enforced": True,
                "world_id": resolved_world_id,
                "npc_id": npc_id,
                "allowed_scopes": ["private_memory", "public_knowledge"],
                "retrieved_memory_ids": [
                    row["memory_id"]
                    for row in long_memory
                    if isinstance(row, dict) and row.get("memory_id")
                ],
            },
        }
    )

    return {
        "flags": {"insufficient": insufficient},
        "evidence": {
            "lore": lore,
            "short_memory": short_memory,
            "long_memory": long_memory,
        },
        "audit": audit,
    }
