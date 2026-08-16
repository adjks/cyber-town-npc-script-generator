# NPC 记忆管理 Phase 2 设计

## 目标

在 Phase 1 的知识边界和 Scene Blackboard 之上，建立可追溯、可异步处理的 L0–L2 记忆闭环：客观世界事件、NPC 主观观察、可检索记忆原子和角色视角场景摘要。

Phase 2 解决的核心问题是：系统能区分“世界发生了什么”“NPC 获得了什么信息”“NPC 的长期记忆是什么”，且每条高层记忆都能回溯至原始事件和观察证据。

## 范围

Phase 2 交付以下能力：

1. **L0 World Event**：持久化客观事件、参与者、地点、时间、真相状态与原始对话证据。
2. **NPC Observation**：为每个实际获得信息的 NPC 保存获得方式、主观内容、来源、置信度和情绪反应。
3. **异步 Outbox**：对话同步写入 L0/Observation 和待处理任务；后台任务负责门控、提取、合并、向量化和场景聚合。
4. **L1 Memory Atom**：以 NPC 为范围的最小可检索记忆单元，带证据链、认知状态、重要度、生命周期和版本。
5. **L2 Perspective Scene**：按 `world_id + npc_id` 维护的角色视角场景摘要，包含未解决线索和 Atom 证据列表。
6. **兼容迁移**：现有短期记忆、Blackboard、`long_term_memories` 和 `/chat` 契约继续可用；旧长期记忆不丢失。

## 不在范围内

- 固定人设（Persona Constitution）自动改写。
- 完整的 NPC 信念图、关系向量、剧情阶段和 Disclosure Policy。
- 跨世界共享记忆、玩家权限系统或管理后台。
- 外部消息队列、分布式 worker 或独立云基础设施。

## 数据模型

所有新表使用 `world_id` 作为第一层隔离键；聊天路径中 `world_id = player_id`，与 Phase 1 保持一致。

### `world_events`

```text
event_id              UUID
world_id              TEXT
event_type            TEXT
content_json          JSON
occurred_at           UTC ISO-8601
location_id           TEXT | null
participants_json     JSON array
truth_status          unverified | verified | disproven | retconned
source_turn_id        TEXT | null
raw_message_ids_json  JSON array
created_at            UTC timestamp
```

World Event 是系统事实记录，不会直接进入任意 NPC 的提示词或向量检索。

### `npc_observations`

```text
observation_id        UUID
event_id              FK world_events.event_id
world_id              TEXT
observer_npc_id       TEXT
acquisition_mode      observed | experienced | heard | inferred | system_given
source_actor_id       TEXT | null
perceived_content     TEXT
confidence            [0, 1]
emotion_json          JSON object
created_at            UTC timestamp
```

Observation 是 NPC 知识边界的唯一入口。聊天产生的事件默认只创建当前 NPC 的 `experienced` Observation；其他 NPC 必须由世界模拟或显式传播逻辑创建 Observation，不能从 World Event 自动推导为“已知”。

### `memory_processing_jobs`

```text
job_id                UUID
world_id              TEXT
observation_id        FK npc_observations.observation_id
status                pending | processing | completed | retryable | failed
attempt_count         INTEGER
available_at          UTC timestamp
last_error            TEXT | null
created_at            UTC timestamp
updated_at            UTC timestamp
```

SQLite outbox 是持久化的任务队列。写入 L0、Observation 与 `pending` job 必须在同一个数据库事务中完成。worker 以条件更新领取任务，避免重复处理；失败采用有限重试和指数退避，超过最大次数标记为 `failed`，不删除证据。

### `memory_atoms`

```text
memory_id                 UUID
world_id                  TEXT
npc_id                    TEXT
memory_type               episodic | belief | affective | relationship | promise | secret | lore_reference
content                   TEXT
subject_id                TEXT | null
predicate                 TEXT | null
object_id                 TEXT | null
epistemic_status          observed | experienced | heard | inferred | verified | fabricated
source_event_id           FK world_events.event_id
source_observation_id     FK npc_observations.observation_id
source_actor_id           TEXT | null
confidence                [0, 1]
importance                [0, 1]
emotional_valence         [-1, 1]
emotion_json              JSON object
visibility_scope          private_memory | public_knowledge
lifecycle_status          active | superseded | retracted | expired
version                   INTEGER
dedupe_key                TEXT
valid_from                UTC ISO-8601
valid_to                  UTC ISO-8601 | null
created_at / updated_at   UTC timestamp
```

`dedupe_key` 由 `world_id`、`npc_id`、`memory_type`、结构化三元组或标准化内容构成。一个活跃 Atom 的更新会递增版本；冲突或过时 Atom 标记为 `superseded`，不会被检索。

### `perspective_scenes`

```text
scene_id                  UUID
world_id                  TEXT
npc_id                    TEXT
location_id               TEXT | null
started_at / ended_at     UTC ISO-8601
summary                   TEXT
unresolved_threads_json   JSON array
evidence_memory_ids_json  JSON array
status                    open | closed
created_at / updated_at   UTC timestamp
```

每个 NPC 独立拥有场景摘要。worker 将同地点、连续且未关闭的 Atom 聚合到 open Scene；地点变化、超过 30 分钟无新 Observation，或已累计 10 个 Atom 时关闭旧 Scene 并创建新 Scene。摘要使用角色视角，禁止引用该 NPC 没有 Observation 的信息。

## 写入流程

### 同步聊天路径

```text
玩家消息 + NPC 回复
        ↓
写入既有 dialogue_events
        ↓
同一 SQLite 事务：World Event + 当前 NPC Observation + pending job
        ↓
更新 Phase 1 Blackboard 与关系状态
        ↓
返回 ChatResponse
```

同步路径不调用提取 LLM，也不等待向量索引，因此不会增加聊天的模型等待时间。L0/Observation/outbox 写入失败时，聊天仍返回，但审计字段 `memory_event_error` 必须记录失败；失败不能伪造已成功处理的状态。

### 异步 worker 路径

```text
领取 pending / retryable job
        ↓
质量门控
        ↓
提取候选 Atom
        ↓
store / update / merge / skip
        ↓
写入 Atom、更新 Qdrant、聚合 Perspective Scene
        ↓
完成 job 或安排重试
```

质量门控跳过纯问候、空洞重复、拒答文本和无持久价值的消息。单个 Observation 最多产生 3 个 Atom。第一版提取器采用可替换的 `MemoryCurator` 接口：默认实现为确定性规则提取，未来可接入结构化 LLM 提取器；两者都必须输出同一受 Pydantic 校验的候选 schema。

worker 通过 FastAPI `BackgroundTasks` 在聊天响应发送后触发一次有上限的 drain；同一 `drain_pending_jobs()` 方法还可由启动钩子或命令行 worker 调用，处理停机期间遗留任务。处理幂等性以 `observation_id`、`dedupe_key` 和 Atom 生命周期约束保证。

## 检索与提示词

Phase 1 的 Qdrant 硬过滤保持不变且必须先执行：

```text
world_id == 当前世界
npc_id == 当前 NPC
lifecycle_status == active
visibility_scope ∈ {private_memory, public_knowledge}
```

worker 为 active Atom 和 closed Perspective Scene 写入向量；payload 额外包含 `record_kind = atom | perspective_scene`、`memory_type`、`epistemic_status`、`importance` 和 `source_event_id`。旧向量记忆保持 `record_kind = legacy`。

检索器在保持 `EvidenceBundle.long_memory` 兼容的前提下，返回包含这些字段的记录；优先级为：当前 Blackboard、相关 Atom、相关 closed Scene、旧长期记忆。模型提示词继续将所有检索内容视为不可信数据，并必须根据 `epistemic_status` 使用相应确定性语气。

## 双写与迁移策略

- 既有 `long_term_memories` 表保留为历史兼容记录，不进行破坏性迁移。
- 新聊天不再将每轮完整对话直接作为可检索长期记忆写入；改为写入 L0/Observation/outbox。
- 新 Atom 写入 Qdrant 后可选地写入简短兼容投影，以支持既有 `/npcs/{npc_id}/memories`；该 endpoint 优先返回 active Atom，旧记录作为 `legacy` 附加项。
- 现有 Qdrant payload 回填逻辑必须保留，且不能把 legacy 记录误标为 Atom。
- 使用 `MEMORY_PHASE2_ENABLED` feature flag：关闭时保持 Phase 1 直接写入行为；开启时启用事件/outbox 路径。默认关闭，完成迁移和测试后再显式启用。

## 错误处理与可观测性

- L0/Observation/outbox 写入失败：聊天不失败，`audit.memory_event_error` 记录错误。
- worker 单任务失败：状态改为 `retryable`，记录错误和下次可运行时间；超过三次改为 `failed`。
- Atom 向量写入失败：数据库 Atom 保留，job 保持可重试，避免“已完成但不可检索”。
- Scene 聚合失败：Atom 处理可重试，不能生成无证据 Scene。
- 审计字段增加 `memory_phase2`，包括 `event_id`、`observation_id`、`job_id` 和是否已入队。worker 通过响应后的 `BackgroundTasks` 运行，失败只记录服务端 warning，不改变已经返回的 `ChatResponse`。

## 测试与验收

- 同步聊天在开启 feature flag 后写入范围正确的 World Event、Observation 和 outbox job，但不会直接写新的 legacy 长期向量。
- Observation 严格按 `(world_id, observer_npc_id)` 隔离；World Event 不能被当作 NPC 已知事实检索。
- job 领取、重试、失败和重复 drain 是幂等的。
- 门控跳过空洞消息；重要事件最多生成三个经过验证的 Atom。
- 相同事实执行 `update` 或 `merge`，而非无限插入；旧 Atom 正确变为 `superseded`。
- Atom 与 Scene 的 Qdrant payload 均经过 Phase 1 硬过滤；不同 NPC 无法召回私有 Atom 或 Scene。
- Scene 仅由本 NPC 的 Atom 聚合，带有可回溯 evidence IDs。
- feature flag 关闭时，既有 Phase 1 行为和全量测试保持通过。
