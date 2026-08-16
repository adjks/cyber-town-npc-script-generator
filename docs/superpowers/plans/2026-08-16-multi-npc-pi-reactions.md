# 多 NPC Pi Reaction 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 为同一 World Event 的直接观察者并行生成短时、受控、可在前端显示的 Pi Reaction。

**Architecture:** 新增内存 TTL Reaction Store、受限 PiAgentPool 与 ReactionOrchestrator。编排器为每个观察者创建任务，通过固定数量的本地 PiRpcClient 并行执行；结果经 schema 校验后写入 TTL Store 并通过 WebSocket 广播，失败时生成规则 fallback。

**Tech Stack:** Python、FastAPI WebSocket、asyncio、Pydantic、现有本地 Pi stdio JSON-RPC、pytest。

## 实施状态（2026-08-17）

Task 1–5 已在当前分支实现。以下两个后续任务也已完成，并以实际提交为准：

- [x] **Task 6：后端 hardening、受限访问与生命周期收口。** 已完成。相关提交包括 `46c631a`（reaction lifecycle/client access hardening）、`96f2336`（fail-closed stream auth）、`e4fa890`（token expiry boundary）、`ee5baa0`（token signature validation）、`222f31d`（统一 token auth settings）、`7e793c8`（shutdown isolation）、`dac97f7`（future expiry）、`9963a7c`（batch lifecycle）及 `55b31f8`（scoped reaction context/trigger tests）。
- [x] **Task 7：Godot reaction stream 接入。** 已完成。`d911a16` 接入 Godot NPC reaction stream；`ecd1287`、`d4c42db`、`926dc3f`、`d08626d`、`d14b9b6`、`64ef74d` 分别补强重连、生命周期、去重、恢复 generation 序列化与 harness 资源收尾。

本次文档收尾验证：`python -m pytest tests/test_reaction_store.py tests/test_reaction_pool.py tests/test_reaction_orchestrator.py tests/test_reaction_api.py tests/test_task6_hardening.py tests/test_godot_frontend.py -q -p no:cacheprovider -k "not runtime_harness"` 收到 76 passed、1 deselected；另有 2 个测试因本机 pytest 临时目录 `C:\Users\30574\AppData\Local\Temp\pytest-of-30574` 权限不足而在 fixture setup 阶段报错，非实现断言失败。Godot runtime harness 需在具备临时目录权限的环境单独运行。

---

## 文件结构

- `backend/reactions/models.py`：Reaction batch/task/result 的 Pydantic 模型和白名单。
- `backend/reactions/store.py`：线程安全 TTL 内存存储。
- `backend/reactions/pool.py`：固定上限的 PiRpcClient 租用池。
- `backend/reactions/orchestrator.py`：观察者筛选、并行调度、超时和 fallback。
- `backend/reactions/broker.py`：WebSocket 连接与安全广播。
- `backend/core/service.py`：持有 orchestrator，并提供事件触发入口。
- `backend/main.py`：WebSocket 与 batch 查询 API。
- `backend/config.py`、`backend/.env.example`：Reaction 配置。

### Task 1：Reaction 模型、TTL Store 与配置

**Files:** Create `backend/reactions/__init__.py`, `backend/reactions/models.py`, `backend/reactions/store.py`, `tests/test_reaction_store.py`; modify `backend/config.py`, `backend/.env.example`, `tests/test_config.py`.

- [ ] **Step 1: Write failing model/store tests.**

```python
def test_reaction_store_expires_results():
    store = EphemeralReactionStore(clock=lambda: 10.0)
    reaction = make_reaction(expires_at=9.0)
    store.put(reaction)
    assert store.get(reaction.reaction_id) is None
```

- [ ] **Step 2: Run RED.** Run `python -m pytest tests/test_reaction_store.py -q`; expected import failure.
- [ ] **Step 3: Implement models and store.** Define `ReactionBatch`, `EphemeralReaction`, allowed actions/expressions, Pydantic text/duration bounds, and a locked store that purges expired records on every read/write.
- [ ] **Step 4: Add config.** Add pool size, queue size, task timeout, TTL and fallback settings with the documented defaults.
- [ ] **Step 5: Run GREEN and commit.** Run config/store tests; commit `feat: add ephemeral reaction models`.

### Task 2：受限 Pi Agent 进程池

**Files:** Create `backend/reactions/pool.py`, `tests/test_reaction_pool.py`.

- [ ] **Step 1: Write failing pool tests.**

```python
def test_pool_never_leases_more_than_configured_clients():
    pool = PiAgentPool(size=2, client_factory=FakeClient)
    assert pool.available == 2
    first, second = pool.acquire(), pool.acquire()
    assert pool.try_acquire() is None
    pool.release(first); pool.release(second)
```

- [ ] **Step 2: Run RED.** Run `python -m pytest tests/test_reaction_pool.py -q`; expected import failure.
- [ ] **Step 3: Implement pool.** Create exactly `size` lazy `PiRpcClient` slots, use a bounded queue, expose acquire/release/close, and permanently shutdown all clients on service close. Do not create one process per NPC.
- [ ] **Step 4: Test timeout and close.** Assert exhausted pool waits only to configured deadline and shutdown makes future lease attempts fail safely.
- [ ] **Step 5: Run GREEN and commit.** Commit `feat: add bounded pi reaction pool`.

### Task 3：Reaction 编排、权限包与 fallback

**Files:** Create `backend/reactions/orchestrator.py`, `tests/test_reaction_orchestrator.py`; modify `backend/agents.py` only to add a reaction-specific JSON prompt builder.

- [ ] **Step 1: Write failing orchestration tests.**

```python
def test_observers_react_in_parallel_and_non_observers_do_not():
    batch = orchestrator.react(event(observers=["SV001", "SV002"]))
    assert batch.observer_npc_ids == ["SV001", "SV002"]
    assert fake_pool.max_active == 2
```

- [ ] **Step 2: Run RED.** Run `python -m pytest tests/test_reaction_orchestrator.py -q`.
- [ ] **Step 3: Implement observation-scoped tasks.** Create one task per `event.observers`; build each prompt only from that NPC's Persona, matching Observation, scoped memory and Blackboard. Parse strict JSON `{action, expression, bubble, duration_ms}`.
- [ ] **Step 4: Implement bounded scheduling/fallback.** Queue up to configured limit; pool/queue timeout, Pi failure, parse failure, or invalid action emits deterministic fallback with `origin="fallback"`; one failure never cancels siblings.
- [ ] **Step 5: Test no persistent mutation.** Assert reaction execution never invokes relationship, world-state, long-memory or position writes.
- [ ] **Step 6: Run GREEN and commit.** Commit `feat: orchestrate observer npc reactions`.

### Task 4：WebSocket 广播和只读 API

**Files:** Create `backend/reactions/broker.py`, `tests/test_reaction_api.py`; modify `backend/main.py`, `backend/core/service.py`.

- [ ] **Step 1: Write failing API tests.**

```python
def test_websocket_receives_reaction_ready(client):
    with client.websocket_connect("/ws/reactions/world-a") as socket:
        service.publish_ready(make_reaction(world_id="world-a"))
        assert socket.receive_json()["type"] == "reaction.ready"
```

- [ ] **Step 2: Run RED.** Run `python -m pytest tests/test_reaction_api.py -q`.
- [ ] **Step 3: Implement broker.** Track connections by world, broadcast only schema-validated event payloads, remove disconnected sockets, and never expose internal errors.
- [ ] **Step 4: Implement API.** Add `GET /reaction-batches/{batch_id}` returning only unexpired reactions and a WebSocket endpoint scoped by `world_id`.
- [ ] **Step 5: Wire service lifecycle.** Construct pool/orchestrator/broker lazily; `NPCService.close()` closes the pool. Ensure normal `/chat` remains unchanged.
- [ ] **Step 6: Run GREEN and commit.** Commit `feat: stream npc reactions to clients`.

### Task 5：World Event 触发、文档与验收

**Files:** Modify `backend/core/service.py`, `backend/main.py`, `README.md`, `backend/.env.example`; add integration tests.

- [ ] **Step 1: Write failing integration test.**

```python
def test_event_trigger_returns_batch_before_reactions_finish(client):
    response = client.post("/world-events/evt-1/reactions")
    assert response.status_code == 202
    assert response.json()["status"] == "running"
```

- [ ] **Step 2: Run RED.** Run the named integration test; expected 404.
- [ ] **Step 3: Implement trigger.** Load the persisted event and direct observations; create batch and schedule orchestration without delaying API response. Reject unknown event/world scopes safely.
- [ ] **Step 4: Document local operation.** Document local Pi pool resource guidance, all config values, WebSocket event types, TTL behavior and the explicit no-world-state-mutation boundary.
- [ ] **Step 5: Full verification.** Run `python -m pytest tests -q -p no:cacheprovider --basetemp .pytest-reactions-final` and `git diff --check`.
- [ ] **Step 6: Commit.** Commit `feat: trigger multi npc pi reactions`.

## Plan self-check

- Task 1 covers schema validation, TTL and configuration.
- Task 2 covers bounded local Pi process lifecycle.
- Task 3 covers observer-only parallel decisions, memory boundary and fallback.
- Task 4 covers frontend visibility without mutable world-state APIs.
- Task 5 covers event entry point, documentation and end-to-end validation.
