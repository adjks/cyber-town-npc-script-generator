from __future__ import annotations

import hashlib
import math
import re
import uuid
from pathlib import Path
from typing import Any, Protocol

from qdrant_client import QdrantClient, models


class EmbeddingProvider(Protocol):
    size: int

    def embed(self, text: str) -> list[float]:
        ...


class HashEmbeddingProvider:
    def __init__(self, size: int = 128):
        if size <= 0:
            raise ValueError("Embedding size must be positive")
        self.size = size

    def embed(self, text: str) -> list[float]:
        vector = [0.0] * self.size
        for token in re.findall(r"\w+", text.lower()):
            digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
            bucket = int.from_bytes(digest[:4], "big") % self.size
            sign = 1.0 if digest[4] & 1 == 0 else -1.0
            vector[bucket] += sign

        norm = math.sqrt(sum(value * value for value in vector))
        if norm == 0:
            return vector
        return [value / norm for value in vector]


class VectorMemoryStore:
    def __init__(
        self,
        qdrant_path: Path,
        collection_name: str,
        embedding_provider: EmbeddingProvider,
    ):
        self.client = QdrantClient(path=str(qdrant_path))
        self.collection_name = collection_name
        self.embedding_provider = embedding_provider
        self._ensure_collection()
        self._backfill_legacy_payloads()

    def upsert_memory(
        self,
        memory_id: str,
        player_id: str,
        npc_id: str,
        text: str,
        *,
        world_id: str | None = None,
        visibility_scope: str = "private_memory",
        epistemic_status: str = "experienced",
        confidence: float = 0.6,
        lifecycle_status: str = "active",
    ) -> None:
        resolved_world_id = player_id if world_id is None else world_id
        self.client.upsert(
            collection_name=self.collection_name,
            points=[
                models.PointStruct(
                    id=self._point_id(player_id, npc_id, memory_id),
                    vector=self.embedding_provider.embed(text),
                    payload={
                        "memory_id": memory_id,
                        "player_id": player_id,
                        "npc_id": npc_id,
                        "world_id": resolved_world_id,
                        "visibility_scope": visibility_scope,
                        "epistemic_status": epistemic_status,
                        "confidence": confidence,
                        "lifecycle_status": lifecycle_status,
                        "record_kind": "legacy",
                        "text": text,
                    },
                )
            ],
            wait=True,
        )

    def upsert_phase2_record(
        self,
        *,
        memory_id: str,
        world_id: str,
        npc_id: str,
        text: str,
        record_kind: str,
        memory_type: str,
        visibility_scope: str = "private_memory",
        epistemic_status: str = "experienced",
        confidence: float = 0.6,
        importance: float = 0.0,
        lifecycle_status: str = "active",
        source_event_id: str | None = None,
        source_observation_id: str | None = None,
        source_actor_id: str | None = None,
        subject_id: str | None = None,
        predicate: str | None = None,
        object_id: str | None = None,
        emotional_valence: float | None = None,
        emotion: dict[str, object] | None = None,
        dedupe_key: str | None = None,
        valid_from: str | None = None,
        valid_to: str | None = None,
        created_at: str | None = None,
        updated_at: str | None = None,
        version: int | None = None,
    ) -> None:
        self.client.upsert(
            collection_name=self.collection_name,
            points=[
                models.PointStruct(
                    id=self._point_id(world_id, npc_id, memory_id),
                    vector=self.embedding_provider.embed(text),
                    payload={
                        "memory_id": memory_id,
                        "player_id": world_id,
                        "npc_id": npc_id,
                        "world_id": world_id,
                        "visibility_scope": visibility_scope,
                        "epistemic_status": epistemic_status,
                        "confidence": confidence,
                        "importance": importance,
                        "lifecycle_status": lifecycle_status,
                        "record_kind": record_kind,
                        "memory_type": memory_type,
                        "source_event_id": source_event_id,
                        "source_observation_id": source_observation_id,
                        "source_actor_id": source_actor_id,
                        "subject_id": subject_id,
                        "predicate": predicate,
                        "object_id": object_id,
                        "emotional_valence": emotional_valence,
                        "emotion": emotion or {},
                        "dedupe_key": dedupe_key,
                        "valid_from": valid_from,
                        "valid_to": valid_to,
                        "created_at": created_at,
                        "updated_at": updated_at,
                        "version": version,
                        "text": text,
                    },
                )
            ],
            wait=True,
        )

    def search(
        self,
        player_id: str,
        npc_id: str,
        query: str,
        limit: int = 5,
    ) -> list[dict[str, Any]]:
        return self.search_memories(
            world_id=player_id,
            npc_id=npc_id,
            query=query,
            allowed_scopes={"private_memory", "public_knowledge"},
            limit=limit,
        )

    def search_memories(
        self,
        world_id: str,
        npc_id: str,
        query: str,
        allowed_scopes: set[str],
        limit: int = 5,
    ) -> list[dict[str, Any]]:
        if not self._has_searchable_content(query):
            return []

        query_filter = models.Filter(
            must=[
                models.FieldCondition(
                    key="world_id",
                    match=models.MatchValue(value=world_id),
                ),
                models.FieldCondition(
                    key="npc_id",
                    match=models.MatchValue(value=npc_id),
                ),
                models.FieldCondition(
                    key="lifecycle_status",
                    match=models.MatchValue(value="active"),
                ),
                models.FieldCondition(
                    key="visibility_scope",
                    match=models.MatchAny(any=list(allowed_scopes)),
                ),
            ]
        )
        points = self._search_points(
            query_vector=self.embedding_provider.embed(query),
            query_filter=query_filter,
            limit=limit,
        )

        results = []
        for point in points:
            payload = dict(point.payload or {})
            payload["score"] = point.score
            results.append(payload)
        return results

    def _ensure_collection(self) -> None:
        if self.client.collection_exists(self.collection_name):
            self._validate_collection()
            return

        self.client.create_collection(
            collection_name=self.collection_name,
            vectors_config=models.VectorParams(
                size=self.embedding_provider.size,
                distance=models.Distance.COSINE,
            ),
        )

    def _validate_collection(self) -> None:
        collection_info = self.client.get_collection(self.collection_name)
        vector_params = self._extract_vector_params(collection_info.config.params.vectors)
        actual_size = vector_params.size
        actual_distance = vector_params.distance

        if actual_size != self.embedding_provider.size:
            raise ValueError(
                "Existing Qdrant collection vector size mismatch: "
                f"expected {self.embedding_provider.size}, found {actual_size}."
            )
        if actual_distance != models.Distance.COSINE:
            raise ValueError(
                "Existing Qdrant collection distance mismatch: "
                f"expected {models.Distance.COSINE}, found {actual_distance}."
            )

    def _backfill_legacy_payloads(self) -> None:
        offset = None
        while True:
            points, next_offset = self.client.scroll(
                collection_name=self.collection_name,
                limit=256,
                offset=offset,
                with_payload=True,
                with_vectors=False,
            )
            for point in points:
                payload = point.payload or {}
                backfill = {
                    "visibility_scope": "private_memory",
                    "epistemic_status": "experienced",
                    "confidence": 0.6,
                    "lifecycle_status": "active",
                    "record_kind": "legacy",
                }
                if "player_id" in payload:
                    backfill["world_id"] = payload["player_id"]

                missing_fields = {
                    key: value for key, value in backfill.items() if key not in payload
                }
                if missing_fields:
                    self.client.set_payload(
                        collection_name=self.collection_name,
                        payload=missing_fields,
                        points=[point.id],
                        wait=True,
                    )

            if next_offset is None:
                return
            offset = next_offset

    def _search_points(
        self,
        query_vector: list[float],
        query_filter: models.Filter,
        limit: int,
    ) -> list[Any]:
        if hasattr(self.client, "search"):
            return self.client.search(
                collection_name=self.collection_name,
                query_vector=query_vector,
                query_filter=query_filter,
                limit=limit,
                with_payload=True,
            )

        response = self.client.query_points(
            collection_name=self.collection_name,
            query=query_vector,
            query_filter=query_filter,
            limit=limit,
            with_payload=True,
        )
        return response.points

    @staticmethod
    def _extract_vector_params(vectors_config: Any) -> models.VectorParams:
        if isinstance(vectors_config, models.VectorParams):
            return vectors_config

        if isinstance(vectors_config, dict) and len(vectors_config) == 1:
            candidate = next(iter(vectors_config.values()))
            if isinstance(candidate, models.VectorParams):
                return candidate

        raise ValueError(
            "Existing Qdrant collection uses an unsupported vector configuration."
        )

    @staticmethod
    def _has_searchable_content(query: str) -> bool:
        return bool(re.search(r"\w", query))

    @staticmethod
    def _point_id(player_id: str, npc_id: str, memory_id: str) -> str:
        composite_key = "\x1f".join((player_id, npc_id, memory_id))
        return str(uuid.uuid5(uuid.NAMESPACE_URL, composite_key))

    def close(self) -> None:
        close_client = getattr(self.client, "close", None)
        if callable(close_client):
            close_client()
