# NPC 记忆管理 Phase 1 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**目标：** 为每个 NPC 建立场景工作记忆，并让向量检索在召回前强制执行世界、角色、生命周期和可见范围过滤。

**架构：** SQLite 负责持久化 Blackboard；Qdrant payload 承载记忆可见性元数据并使用服务端 filter。`DialoguePipeline` 在读取证据前加载 Blackboard，在回复后确定性更新 Blackboard，同时将审计信息写入既有 `ChatResponse.audit`。

**技术栈：** Python 3、FastAPI、Pydantic、SQLite、Qdrant、pytest。

---

## 文件结构

- 新建 `backend/memory/models.py`：Phase 1 枚举、Blackboard 与向量记忆元数据模型。
- 修改 `backend/memory/schema.py`：新增 `scene_blackboards` 表。
- 修改 `backend/memory/store.py`：读写 Blackboard，按 `(world_id, npc_id)` 隔离并限制集合长度。
- 修改 `backend/memory/vector_store.py`：元数据 payload 与 Qdrant 硬过滤。
- 修改 `backend/runtime/retriever.py`：传递世界与可见范围，返回检索审计。
- 修改 `backend/core/pipeline.py`：组装 Blackboard、调用新检索接口、写入状态和审计。
- 修改 `backend/agents.py`：在提示词中声明 Blackboard 和知识边界规则。
- 修改 `tests/test_memory_store.py`、`tests/test_vector_store.py`、`tests/test_retriever.py`、`tests/test_pipeline.py`：覆盖新行为。

### Task 1：定义 Blackboard 模型与持久化

**文件：**

- 新建：`backend/memory/models.py`
- 修改：`backend/memory/schema.py`
- 修改：`backend/memory/store.py`
- 测试：`tests/test_memory_store.py`

- [ ] **Step 1：写入失败测试，描述 Blackboard 的范围隔离和长度上限。**

```python
from backend.memory.models import SceneBlackboard


def test_scene_blackboard_is_scoped_and_bounded(tmp_path: Path):
    store = MemoryStore(tmp_path / "town.db", short_limit=10)
    board = SceneBlackboard(
        current_topic="rumor",
        emotions={"anger": 0.7},
        recent_actions=[str(index) for index in range(7)],
        unresolved_questions=[str(index) for index in range(5)],
    )

    store.save_scene_blackboard("world-a", "SV001", board)

    loaded = store.get_scene_blackboard("world-a", "SV001")
    assert loaded.current_topic == "rumor"
    assert loaded.recent_actions == ["2", "3", "4", "5", "6"]
    assert loaded.unresolved_questions == ["2", "3", "4"]
    assert store.get_scene_blackboard("world-b", "SV001") is None
```

- [ ] **Step 2：运行测试，确认因模块不存在而失败。**

运行：`python -m pytest tests/test_memory_store.py::test_scene_blackboard_is_scoped_and_bounded -q --basetemp .pytest-tmp-task-1`

预期：失败信息包含 `No module named 'backend.memory.models'`。

- [ ] **Step 3：实现最小模型、表和存储方法。**

```python
# backend/memory/models.py
class SceneBlackboard(BaseModel):
    current_topic: str | None = None
    immediate_goal: str | None = None
    current_intention: str | None = None
    emotions: dict[str, float] = Field(default_factory=dict)
    recent_actions: list[str] = Field(default_factory=list)
    unresolved_questions: list[str] = Field(default_factory=list)

    @field_validator("recent_actions")
    @classmethod
    def keep_recent_actions(cls, value: list[str]) -> list[str]:
        return value[-5:]

    @field_validator("unresolved_questions")
    @classmethod
    def keep_unresolved_questions(cls, value: list[str]) -> list[str]:
        return value[-3:]
```

```sql
CREATE TABLE IF NOT EXISTS scene_blackboards (
    world_id TEXT NOT NULL,
    npc_id TEXT NOT NULL,
    state_json TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (world_id, npc_id)
);
```

在 `MemoryStore` 增加 `save_scene_blackboard(world_id, npc_id, board)` 与 `get_scene_blackboard(world_id, npc_id)`，前者用 SQLite `ON CONFLICT` 覆盖 `state_json` 和 `updated_at`，后者在无记录时返回 `None`。

- [ ] **Step 4：运行 Task 1 测试，确认通过。**

运行：`python -m pytest tests/test_memory_store.py -q --basetemp .pytest-tmp-task-1`

预期：全部通过。

- [ ] **Step 5：提交。**

```bash
git add backend/memory/models.py backend/memory/schema.py backend/memory/store.py tests/test_memory_store.py
git commit -m "feat: persist npc scene blackboards"
```

### Task 2：为 Qdrant 写入和检索增加硬性认知边界

**文件：**

- 修改：`backend/memory/vector_store.py`
- 测试：`tests/test_vector_store.py`

- [ ] **Step 1：写入失败测试，要求检索 filter 必须含四类硬约束。**

```python
def test_vector_search_hard_filters_world_npc_scope_and_lifecycle(tmp_path: Path):
    store = VectorMemoryStore(tmp_path / "qdrant", "memories", HashEmbeddingProvider())
    store.upsert_memory(
        memory_id="private-a",
        player_id="P1",
        npc_id="SV001",
        text="private clue",
        world_id="world-a",
        visibility_scope="private_memory",
        epistemic_status="observed",
        confidence=0.9,
    )

    assert store.search_memories(
        world_id="world-a", npc_id="SV002", query="private clue",
        allowed_scopes={"private_memory", "public_knowledge"},
    ) == []
```

- [ ] **Step 2：运行测试，确认因 `search_memories` 不存在而失败。**

运行：`python -m pytest tests/test_vector_store.py::test_vector_search_hard_filters_world_npc_scope_and_lifecycle -q --basetemp .pytest-tmp-task-2`

预期：失败信息包含 `AttributeError` 和 `search_memories`。

- [ ] **Step 3：实现最小向量接口。**

保留 `upsert_memory` 的既有四个必需参数，新增 keyword-only 参数：

```python
def upsert_memory(
    self, memory_id: str, player_id: str, npc_id: str, text: str, *,
    world_id: str | None = None,
    visibility_scope: str = "private_memory",
    epistemic_status: str = "experienced",
    confidence: float = 0.6,
    lifecycle_status: str = "active",
) -> None:
    resolved_world_id = world_id or player_id
```

新增 `search_memories(world_id, npc_id, query, allowed_scopes, limit=5)`；其 Qdrant `Filter.must` 必须包含：

```python
FieldCondition(key="world_id", match=MatchValue(value=world_id))
FieldCondition(key="npc_id", match=MatchValue(value=npc_id))
FieldCondition(key="lifecycle_status", match=MatchValue(value="active"))
FieldCondition(key="visibility_scope", match=MatchAny(any=list(allowed_scopes)))
```

保留 `search(player_id, npc_id, query, limit=5)` 作为兼容包装器，并使其调用：

```python
return self.search_memories(
    world_id=player_id,
    npc_id=npc_id,
    query=query,
    allowed_scopes={"private_memory", "public_knowledge"},
    limit=limit,
)
```

- [ ] **Step 4：运行向量存储测试，确认通过。**

运行：`python -m pytest tests/test_vector_store.py -q --basetemp .pytest-tmp-task-2`

预期：全部通过。

- [ ] **Step 5：提交。**

```bash
git add backend/memory/vector_store.py tests/test_vector_store.py
git commit -m "feat: harden vector memory visibility filters"
```

### Task 3：通过检索器和 Agent Runtime 传递 Blackboard

**文件：**

- 修改：`backend/runtime/retriever.py`
- 修改：`backend/agents.py`
- 测试：`tests/test_retriever.py`

- [ ] **Step 1：写入失败测试，要求检索器报告边界审计。**

```python
def test_retriever_passes_world_and_visibility_to_vector_store():
    vector_store = CapturingVectorStore()
    result = retrieve_evidence(
        message="music", player_id="P1", npc_id="SV002", public_lore=[],
        route={"slot": "small_talk", "must": [], "forbid": []},
        memory_store=FakeMemoryStore(records=[]), vector_store=vector_store,
        world_id="world-a",
    )

    assert vector_store.calls[0]["world_id"] == "world-a"
    assert vector_store.calls[0]["allowed_scopes"] == {"private_memory", "public_knowledge"}
    assert result["audit"]["knowledge_boundary"]["enforced"] is True
```

- [ ] **Step 2：运行测试，确认因 `world_id` 参数不支持而失败。**

运行：`python -m pytest tests/test_retriever.py::test_retriever_passes_world_and_visibility_to_vector_store -q --basetemp .pytest-tmp-task-3`

预期：失败信息包含 `unexpected keyword argument 'world_id'`。

- [ ] **Step 3：实现检索和提示词接线。**

将 `retrieve_evidence` 增加可选 `world_id: str | None = None`，并使用 `world_id or player_id`。优先调用 `vector_store.search_memories`；为旧测试替身保留对 `search` 的回退。审计新增：

```python
"knowledge_boundary": {
    "enforced": True,
    "world_id": resolved_world_id,
    "npc_id": npc_id,
    "allowed_scopes": ["private_memory", "public_knowledge"],
    "retrieved_memory_ids": [...],
}
```

将 `NPCAgentRuntime.reply` 增加可选 `scene_blackboard: dict | None = None` 参数；系统提示词序列化该对象，并加入两条规则：只能使用本 NPC 的已召回信息；`heard` 和 `inferred` 信息不得表达为亲眼确认的事实。

- [ ] **Step 4：运行检索器测试，确认通过。**

运行：`python -m pytest tests/test_retriever.py -q --basetemp .pytest-tmp-task-3`

预期：全部通过。

- [ ] **Step 5：提交。**

```bash
git add backend/runtime/retriever.py backend/agents.py tests/test_retriever.py
git commit -m "feat: expose bounded memory context to npc prompts"
```

### Task 4：接入流水线、更新 Blackboard 并扩展审计

**文件：**

- 修改：`backend/core/pipeline.py`
- 修改：`tests/test_pipeline.py`

- [ ] **Step 1：写入失败测试，描述读取、传递和确定性更新行为。**

```python
def test_pipeline_loads_and_updates_scene_blackboard():
    pipeline, memory, _, _, agent = build_pipeline()

    response = pipeline.chat("SV002", "P1", "Tell me about the rumor")

    assert agent.calls[0]["scene_blackboard"] is None
    saved_world_id, saved_npc_id, saved_board = memory.saved_blackboards[0]
    assert (saved_world_id, saved_npc_id) == ("P1", "SV002")
    assert saved_board.current_topic == "Tell me about the rumor"
    assert saved_board.recent_actions == ["Hey there."]
    assert saved_board.emotions == {"friendly": 1.0}
    assert response.audit["knowledge_boundary"]["enforced"] is True
```

- [ ] **Step 2：运行测试，确认 FakeMemory 缺少 Blackboard API 而失败。**

运行：`python -m pytest tests/test_pipeline.py::test_pipeline_loads_and_updates_scene_blackboard -q --basetemp .pytest-tmp-task-4`

预期：失败信息包含 `AttributeError` 和 `get_scene_blackboard`。

- [ ] **Step 3：实现流水线接线。**

在 `DialoguePipeline.chat` 的证据读取前：

```python
world_id = player_id
scene_blackboard = self.memory_store.get_scene_blackboard(world_id, npc_id)
```

将 `world_id` 传给 `retrieve_evidence`，将 `scene_blackboard.model_dump()`（无 Blackboard 时为 `None`）传给 `agent_runtime.reply`。在成功或拒答回复后写入：

```python
SceneBlackboard(
    current_topic=message,
    emotions={emotion: 1.0},
    recent_actions=(scene_blackboard.recent_actions if scene_blackboard else []) + [reply],
    unresolved_questions=(scene_blackboard.unresolved_questions if scene_blackboard else []),
)
```

用 `try/except Exception` 包裹 Blackboard 读写；读写失败时继续聊天并在 `audit` 设置 `scene_blackboard_error`。将检索器的 `knowledge_boundary` 直接映射到最终审计。

同时将现有 `vector_store.upsert_memory` 的调用补上：

```python
world_id=world_id,
visibility_scope="private_memory",
epistemic_status="experienced",
confidence=0.6,
```

- [ ] **Step 4：运行流水线测试，确认通过。**

运行：`python -m pytest tests/test_pipeline.py -q --basetemp .pytest-tmp-task-4`

预期：全部通过。

- [ ] **Step 5：运行全量回归并提交。**

运行：`python -m pytest tests -q --basetemp .pytest-tmp-final`

预期：全部通过。

```bash
git add backend/core/pipeline.py tests/test_pipeline.py
git commit -m "feat: maintain npc working memory in dialogue pipeline"
```

## 计划自检

- 规格覆盖：Task 1 实现 Blackboard，Task 2 实现硬检索边界，Task 3 实现读取链路与提示词约束，Task 4 实现写入链路与审计。
- 未包含占位符或未定义的实施项；每个生产行为都有先失败、后实现、再验证的步骤。
- 接口一致性：`world_id` 在流水线、检索器和向量存储中均为字符串；默认值始终回退到 `player_id`。
