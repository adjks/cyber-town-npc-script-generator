# 多 NPC 并发 Pi Reaction 设计

## 目标

当一个 World Event 被多个直接观察者感知到时，为每位观察者并行生成短时 Reaction，并在前端地图/场景中展示动作、表情和对话气泡。

第一阶段 Reaction 仅为临时视觉表现：不得修改角色位置、关系、剧情、世界真相或长期记忆。

## 范围与约束

- 仅处理 `WorldEvent.observers` 中的直接观察者。
- 每个 NPC 使用独立 reaction 任务和独立上下文；任务租用固定上限的 `PiAgentPool` 槽位，并可复用本地 Pi 子进程。
- Pi Agent 只读取该 NPC 的 Persona、Observation、受限 Scene Blackboard 和经既有 world/NPC/scope 过滤的记忆。
- 沿用本地 Pi stdio JSON-RPC、loopback 模型端点和禁工具参数；不引入远程 Pi 服务。
- 第一阶段不引入 Kubernetes。后续可将同一 Worker/Pool 接口部署到 K8s Deployment 并按队列指标扩缩容。

## 架构

```text
World Event
  -> Reaction Orchestrator
  -> ReactionTask (one per direct observer)
  -> bounded PiAgentPool
  -> Reaction Validator
  -> Ephemeral Reaction Store + WebSocket Event Stream
  -> frontend map / scene presentation
```

`PiAgentPool` 管理固定数量的 `PiRpcClient`。每个 client 对应一个常驻本地 Pi 子进程，同一 client 同时只运行一个任务。调度器从池中租用 client，完成后归还。

## 并发与降级

- 使用有界任务队列和固定进程池，默认配置为：
  - `PI_REACTION_POOL_SIZE=4`
  - `REACTION_QUEUE_MAX_SIZE=32`
  - `REACTION_TASK_TIMEOUT_SECONDS=8`
  - `REACTION_TTL_SECONDS=6`
  - `REACTION_FALLBACK_ENABLED=true`
- 超出池上限的任务在队列中等待。
- 队列满、排队超时、Pi 超时、Pi 子进程故障或输出校验失败时，产生确定性规则 fallback。
- 单个 NPC 失败不得阻塞同一 batch 中的其他 NPC。

## 数据模型

```json
{
  "reaction_batch_id": "rb_...",
  "world_id": "world-a",
  "source_event_id": "evt_102",
  "status": "running",
  "observer_npc_ids": ["SV001", "SV002"],
  "created_at": "..."
}
```

```json
{
  "reaction_id": "rx_...",
  "reaction_batch_id": "rb_...",
  "npc_id": "SV001",
  "action": "turn_toward",
  "expression": "surprised",
  "bubble": "刚才那是什么？",
  "duration_ms": 3500,
  "origin": "pi",
  "status": "ready",
  "expires_at": "..."
}
```

Pi 输出必须通过 Pydantic schema 校验。`action`、`expression` 为白名单，气泡文本限制长度，`duration_ms` 限制范围。非法输出改用 fallback。

## 前端协议

使用 WebSocket 广播：

- `reaction.batch.started`
- `reaction.ready`
- `reaction.fallback`
- `reaction.batch.completed`

前端根据 `npc_id` 定位角色，播放动作与表情、展示对话气泡，并在 `duration_ms` 后移除。重连时，前端可通过 `GET /reaction-batches/{id}` 拉取尚未过期的 reaction。

Reaction 仅由内存 TTL 管理（reaction store + service batch purge）；服务重启后允许自然失效。

## 安全与可观测性

- Reaction 不具有工具、位置写入、剧情写入或长期记忆写入权限。
- 现有 memory hard filter 保持不变；不能因池化而共享 NPC 私有上下文。
- 审计记录 batch、world、状态、观察者数量、reaction 来源、展示 `duration_ms` 和异常类型；不得记录密钥、prompt 或 token。运行异常可能由日志记录 traceback，生产环境需配置日志脱敏。

## 实施状态

核心设计与后端触发/广播链路已实现；Task 6 的后端访问控制、token 生命周期和关闭流程 hardening，以及 Task 7 的 Godot WebSocket、短时动作/表情/气泡展示与断线恢复已完成。详细提交和验证记录见[实施计划](../plans/2026-08-16-multi-npc-pi-reactions.md)。Reaction 仍严格是内存 TTL 的临时视觉状态，不持久化剧情或世界状态。

## 验收标准

- 一个事件的多个直接观察者可以并行获得 reaction。
- 同时运行的 Pi 进程不超过 pool 上限。
- 队列满、超时和 Pi 故障可稳定降级，且不影响其他 NPC。
- 前端能经 WebSocket 感知并展示动作、表情和气泡。
- Reaction TTL 到期后不再可见。
- 不发生位置、关系、剧情、世界状态或长期记忆写入。
- 自动化测试覆盖进程池、队列、超时、fallback、WebSocket、TTL 与知识边界。
