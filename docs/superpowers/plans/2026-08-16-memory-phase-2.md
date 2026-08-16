# NPC 记忆管理 Phase 2 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**目标：** 实现 World Event、NPC Observation、持久化 outbox、Memory Atom 和 Perspective Scene 的 L0–L2 记忆闭环。

**架构：** `MemoryStore` 在同一 SQLite 事务中写入事件、观察和 outbox job。后台 `MemoryProcessor` 领取 job，通过可替换的确定性 `MemoryCurator` 生成/合并 Atom、向量化并聚合 NPC 视角 Scene。feature flag 保证关闭时保留 Phase 1 行为。

**技术栈：** Python、Pydantic v2、SQLite、Qdrant、FastAPI BackgroundTasks、pytest。

---

## 文件结构

- 新建 `backend/memory/phase2_models.py`：L0/L1/L2 枚举和 Pydantic 模型。
- 修改 `backend/memory/schema.py`、`backend/memory/store.py`：DDL、事务、outbox、Atom 和 Scene 仓储。
- 新建 `backend/memory/curator.py`、`backend/memory/processor.py`：门控、提取、合并、重试和聚合。
- 修改 `backend/memory/vector_store.py`：Atom/Scene payload。
- 修改 `backend/config.py`、`backend/core/pipeline.py`、`backend/core/service.py`、`backend/main.py`：feature flag 和响应后 worker。
- 修改 `backend/runtime/retriever.py`、`backend/agents.py`：带认知元数据的检索与提示词。
- 新增 `tests/test_memory_phase2_store.py`、`tests/test_memory_processor.py`，扩展既有测试。

### Task 1：模型和 Schema

**文件：**
- 创建：`backend/memory/phase2_models.py`
- 修改：`backend/memory/schema.py`
- 测试：`tests/test_memory_phase2_store.py`

- [x] **Step 1：先写失败测试。**

```python
def test_phase_two_models_validate_observation_and_atom():
    observation = NPCObservation(
        observation_id="obs-1", event_id="evt-1", world_id="world-a",
        observer_npc_id="SV001", acquisition_mode="heard",
        perceived_content="I heard a rumor.", confidence=0.6,
    )
    atom = MemoryAtom(
        memory_id="mem-1", world_id="world-a", npc_id="SV001",
        memory_type="episodic", content=observation.perceived_content,
        epistemic_status="heard", source_event_id="evt-1",
        source_observation_id="obs-1", confidence=0.6, importance=0.7,
    )
    assert atom.lifecycle_status == "active"
```

- [x] **Step 2：运行并确认 RED。**

运行：`python -m pytest tests/test_memory_phase2_store.py -q --basetemp .pytest-tmp-task-1 -p no:cacheprovider`

预期：因缺少 `backend.memory.phase2_models` 失败。

- [x] **Step 3：最小实现。**

定义 `WorldEvent`、`NPCObservation`、`MemoryProcessingJob`、`MemoryAtom`、`PerspectiveScene`、`AtomCandidate`；枚举和字段严格匹配规格。向 `SCHEMA_SQL` 增加 `world_events`、`npc_observations`、`memory_processing_jobs`、`memory_atoms`、`perspective_scenes`，以及 job 可用时间索引和 active Atom 的部分唯一 dedupe 索引。

- [x] **Step 4：运行 GREEN。**

运行：`python -m pytest tests/test_memory_phase2_store.py -q --basetemp .pytest-tmp-task-1 -p no:cacheprovider`

- [x] **Step 5：提交。**

```bash
git add backend/memory/phase2_models.py backend/memory/schema.py tests/test_memory_phase2_store.py
git commit -m "feat: define phase two memory records"
```

### Task 2：事件、Observation 与 outbox

**文件：**
- 修改：`backend/memory/store.py`
- 测试：`tests/test_memory_phase2_store.py`

- [x] **Step 1：先写失败测试。**

```python
def test_record_observation_enqueues_scoped_job(tmp_path):
    store = MemoryStore(tmp_path / "town.db", short_limit=10)
    event, observation, job = store.record_observation(
        world_id="world-a", npc_id="SV001", event_type="dialogue_turn",
        content={"player_message": "I saw a drone."}, location_id=None,
        participants=["player-a", "SV001"], acquisition_mode="experienced",
        perceived_content="The player said they saw a drone.", confidence=0.8,
    )
    assert observation.event_id == event.event_id
    assert job.observation_id == observation.observation_id
    assert store.get_observation("world-a", "SV002", observation.observation_id) is None
```

- [x] **Step 2：运行并确认 RED。**

运行：`python -m pytest tests/test_memory_phase2_store.py::test_record_observation_enqueues_scoped_job -q --basetemp .pytest-tmp-task-2 -p no:cacheprovider`

- [x] **Step 3：最小实现。**

实现 `record_observation`，在一个连接事务内插入 World Event、NPC Observation、pending job。实现 `claim_next_job(now)`、`complete_job(job_id)`、`retry_job(job_id, error, available_at, max_attempts=3)`、`get_job`、`get_observation`。第三次失败必须标记 `failed`，且永不删除证据。

- [x] **Step 4：增加重试测试并运行 GREEN。**

```python
def test_retry_job_becomes_failed_after_third_attempt(tmp_path):
    store = MemoryStore(tmp_path / "town.db", short_limit=10)
    _, _, job = store.record_observation(...)
    for _ in range(3):
        store.retry_job(job.job_id, "vector down", "2099-01-01T00:00:00+00:00")
    assert store.get_job(job.job_id).status == "failed"
```

运行：`python -m pytest tests/test_memory_phase2_store.py -q --basetemp .pytest-tmp-task-2 -p no:cacheprovider`

- [x] **Step 5：提交。**

```bash
git add backend/memory/store.py tests/test_memory_phase2_store.py
git commit -m "feat: persist phase two memory outbox"
```

### Task 3：门控、Atom 提取与合并

**文件：**
- 创建：`backend/memory/curator.py`
- 修改：`backend/memory/store.py`
- 测试：`tests/test_memory_processor.py`

- [x] **Step 1：先写失败测试。**

```python
def test_curator_skips_greeting_and_limits_candidates():
    curator = RuleBasedMemoryCurator()
    assert curator.extract(observation("hello")) == []
    candidates = curator.extract(observation("I will meet Shane tonight."))
    assert 1 <= len(candidates) <= 3
    assert candidates[0].memory_type in {"episodic", "promise"}
```

- [x] **Step 2：运行并确认 RED。**

运行：`python -m pytest tests/test_memory_processor.py -q --basetemp .pytest-tmp-task-3 -p no:cacheprovider`

- [x] **Step 3：最小实现。**

`RuleBasedMemoryCurator` 跳过短文本、纯问候和拒答；其余生成一个 `episodic` candidate；命中 `will`、`promise` 或“答应”时增加 `promise`，总数切为三条。实现 `upsert_atom(candidate)`：按 active `(world_id,npc_id,dedupe_key)` store、skip 或 update；update 必须递增版本，不能跨 NPC 合并。

- [x] **Step 4：运行 GREEN。**

运行：`python -m pytest tests/test_memory_processor.py tests/test_memory_phase2_store.py -q --basetemp .pytest-tmp-task-3 -p no:cacheprovider`

- [x] **Step 5：提交。**

```bash
git add backend/memory/curator.py backend/memory/store.py tests/test_memory_processor.py tests/test_memory_phase2_store.py
git commit -m "feat: curate and merge npc memory atoms"
```

### Task 4：Atom 索引与 Perspective Scene

**文件：**
- 创建：`backend/memory/processor.py`
- 修改：`backend/memory/store.py`、`backend/memory/vector_store.py`
- 测试：`tests/test_memory_processor.py`、`tests/test_vector_store.py`

- [x] **Step 1：先写失败测试。**

```python
def test_processor_indexes_atom_and_updates_npc_scene(tmp_path):
    store, vector_store = build_stores(tmp_path)
    store.record_observation(..., world_id="world-a", npc_id="SV001", ...)
    processor = MemoryProcessor(store, vector_store, RuleBasedMemoryCurator())
    assert processor.drain_pending_jobs(max_jobs=1) == 1
    atoms = store.list_active_atoms("world-a", "SV001")
    scene = store.get_open_scene("world-a", "SV001")
    assert scene.evidence_memory_ids == [atoms[0].memory_id]
    assert vector_store.search_memories("world-a", "SV002", "drone", {"private_memory"}) == []
```

- [x] **Step 2：运行并确认 RED。**

运行：`python -m pytest tests/test_memory_processor.py::test_processor_indexes_atom_and_updates_npc_scene -q --basetemp .pytest-tmp-task-4 -p no:cacheprovider`

- [x] **Step 3：最小实现。**

为向量写入增加 `record_kind`、`memory_type`、`importance`、`source_event_id` payload，并新增稳定 ID 的 `upsert_phase2_record`。实现 worker drain：领取 job、提取、upsert Atom、索引 active Atom、更新 Scene、完成或重试 job。Scene 仅聚合同 NPC Atom；地点变化、30 分钟空闲或 10 个 Atom 时关闭；关闭 Scene 才索引，且 payload 为 `perspective_scene`。

- [x] **Step 4：运行 GREEN。**

运行：`python -m pytest tests/test_memory_processor.py tests/test_vector_store.py -q --basetemp .pytest-tmp-task-4 -p no:cacheprovider`

- [x] **Step 5：提交。**

```bash
git add backend/memory/processor.py backend/memory/store.py backend/memory/vector_store.py tests/test_memory_processor.py tests/test_vector_store.py
git commit -m "feat: process npc memory atoms into scenes"
```

### Task 5：feature flag 与聊天写入链路

**文件：**
- 修改：`backend/config.py`、`backend/core/pipeline.py`、`backend/core/service.py`、`backend/main.py`
- 测试：`tests/test_config.py`、`tests/test_pipeline.py`、`tests/test_api.py`

- [x] **Step 1：先写失败测试。**

```python
def test_pipeline_phase_two_enqueues_event_instead_of_legacy_memory():
    pipeline, memory, vector, _, _ = build_pipeline(memory_phase2_enabled=True)
    response = pipeline.chat("SV002", "P1", "I will meet Shane tonight")
    assert memory.recorded_observations[0]["world_id"] == "P1"
    assert memory.long_memories == []
    assert vector.upserts == []
    assert response.audit["memory_phase2"]["enqueued"] is True
```

- [x] **Step 2：运行并确认 RED。**

运行：`python -m pytest tests/test_pipeline.py::test_pipeline_phase_two_enqueues_event_instead_of_legacy_memory -q --basetemp .pytest-tmp-task-5 -p no:cacheprovider`

- [x] **Step 3：最小实现。**

增加 `MEMORY_PHASE2_ENABLED=false` 和 `MEMORY_WORKER_MAX_JOBS=4` 设置。flag 开启时 pipeline 调用 `record_observation`，审计写入 event/observation/job ID，且跳过 `add_long_memory` 与 legacy 向量写入；错误写入 `memory_event_error`。Service 创建 processor；FastAPI `POST /chat` 在响应后以 `BackgroundTasks` 调用有上限的 `drain_memory_jobs`。worker 异常不得改变 ChatResponse。

- [x] **Step 4：运行 GREEN。**

运行：`python -m pytest tests/test_config.py tests/test_pipeline.py tests/test_api.py -q --basetemp .pytest-tmp-task-5 -p no:cacheprovider`

- [x] **Step 5：提交。**

```bash
git add backend/config.py backend/core/pipeline.py backend/core/service.py backend/main.py tests/test_config.py tests/test_pipeline.py tests/test_api.py
git commit -m "feat: enqueue phase two memory events after chat"
```

### Task 6：检索、提示词与兼容 memories API

**文件：**
- 修改：`backend/runtime/retriever.py`、`backend/agents.py`、`backend/core/service.py`
- 测试：`tests/test_retriever.py`、`tests/test_agents.py`、`tests/test_api.py`

- [x] **Step 1：先写失败测试。**

```python
def test_retriever_keeps_phase_two_record_metadata():
    vector = FakeVectorStore(records=[{
        "memory_id": "atom-1", "record_kind": "atom",
        "memory_type": "episodic", "epistemic_status": "heard",
        "source_event_id": "evt-1", "text": "A rumor.",
    }])
    result = retrieve_evidence(..., vector_store=vector, world_id="world-a")
    assert result["evidence"]["long_memory"][0]["record_kind"] == "atom"
    assert result["audit"]["knowledge_boundary"]["retrieved_memory_ids"] == ["atom-1"]
```

- [x] **Step 2：运行并确认 RED。**

运行：`python -m pytest tests/test_retriever.py::test_retriever_keeps_phase_two_record_metadata -q --basetemp .pytest-tmp-task-6 -p no:cacheprovider`

- [x] **Step 3：最小实现。**

检索器保留所有 Qdrant payload 元数据，并在 audit 增加 record kind 计数。提示词明确 `perspective_scene` 是 NPC 的压缩主观摘要，Atom 仍受 `heard`/`inferred` 表达约束。Service 的 memories 方法优先返回 active Atom，随后返回标记为 `legacy` 的旧记录；路由和 JSON 契约不变。

- [x] **Step 4：全量验证并提交。**

运行：`python -m pytest tests -q --basetemp .pytest-tmp-final -p no:cacheprovider`

预期：全部通过。

```bash
git add backend/runtime/retriever.py backend/agents.py backend/core/service.py tests/test_retriever.py tests/test_agents.py tests/test_api.py
git commit -m "feat: retrieve phase two npc memory records"
```

## 计划自检

- Task 1–2 覆盖 L0、Observation、Schema 与持久化 outbox。
- Task 3–4 覆盖门控、L1 Atom、合并、向量化和 L2 Scene。
- Task 5 覆盖 feature flag、同步写入和响应后 worker。
- Task 6 覆盖检索、提示词、兼容 endpoint 和回归。

