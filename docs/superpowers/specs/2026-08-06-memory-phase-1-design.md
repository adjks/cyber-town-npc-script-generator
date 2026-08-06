# NPC 记忆管理 Phase 1 设计

## 目标

在不改变既有 `POST /chat` 请求或响应契约的前提下，为 NPC 增加硬性知识边界和紧凑的场景工作记忆。

## 范围

Phase 1 交付四项能力：

1. 每条向量化记忆都带有明确的 `world_id`、`npc_id`、`visibility_scope`、`epistemic_status`、`confidence` 和 `lifecycle_status` 元数据。
2. 向量检索在语义搜索前，使用上述字段构造 Qdrant 硬过滤条件。
3. 每个 NPC 在每个世界中拥有一个紧凑的 Scene Blackboard，保存当前话题、即时目标、当前意图、情绪、最近动作和未解决问题。
4. 聊天审计数据记录被召回的记忆 ID、所用可见范围、Blackboard 是否可用以及知识边界检查结果。

## 兼容性

`world_id` 默认等于当前 `player_id`。这保留现有“一位玩家对应一个世界”的存档行为，也为后续多人共享城镇提供稳定扩展点。既有 `EvidenceBundle` 字段保持不变；其 `long_memory` 内的记录只增加元数据字段。

本阶段不修改既有 `long_term_memories` SQLite 表。新对话仍写入兼容的长期记忆记录，但对应的向量 payload 使用新的元数据。

## 数据模型

新增 SQLite 表 `scene_blackboards`，以 `(world_id, npc_id)` 为主键。持久化状态必须可 JSON 序列化且受长度约束：

- `current_topic`、`immediate_goal`、`current_intention`：可空字符串。
- `emotions`：情绪标签到 `[0, 1]` 数值的对象。
- `recent_actions`：最多五条字符串。
- `unresolved_questions`：最多三条字符串。
- `updated_at`：UTC 时间戳。

新增内部 Pydantic 模型 `SceneBlackboard` 与 `MemoryVisibility`。Phase 1 支持 `private_memory` 与 `public_knowledge` 两种范围；支持 `observed`、`experienced`、`heard`、`inferred`、`verified` 五种认知状态。

## 读取链路

1. 对话流水线计算 `world_id = player_id`。
2. 在检索证据前读取当前 Blackboard。
3. 检索器以 `world_id`、`npc_id` 和允许范围（`private_memory`、`public_knowledge`）调用向量检索。
4. Qdrant 查询必须包含世界、NPC、活跃生命周期和允许可见范围的 `must` 过滤；不得先召回其他 NPC 的私有记忆，再在 Python 中删除。
5. 流水线将 Blackboard 与既有证据一起传入 LLM 提示词。
6. 响应审计记录硬过滤上下文和被召回的 ID。

## 写入链路

1. 保持既有对话事件和兼容长期记忆写入逻辑。
2. 向量写入使用 `world_id=player_id`、`visibility_scope=private_memory`、`epistemic_status=experienced`、`confidence=0.6`、`lifecycle_status=active`。
3. NPC 回复后，以确定性规则更新 Blackboard：玩家消息成为当前话题，NPC 回复加入最近动作，回复情绪成为当前情绪。本阶段不使用 LLM 推断秘密或目标。

## 错误处理

若 Blackboard 存储失败，对话仍可完成，且在审计中写入 `scene_blackboard_error`。若向量检索失败，沿用既有行为：返回空的长期记忆并记录检索错误。任何失败都不得放宽可见范围过滤。

## 测试

- Qdrant 过滤条件包含 `world_id`、`npc_id`、活跃生命周期和允许范围。
- 一个 NPC 的私有记忆不能被另一个 NPC 检索。
- 写入 payload 含有 Phase 1 元数据；流水线默认使用 `player_id` 作为 `world_id`。
- Blackboard 可经 SQLite 往返读取、限制列表长度，并按世界和 NPC 隔离。
- 流水线向 Agent Runtime 传入 Blackboard，并输出知识边界审计字段，同时保持既有 `ChatResponse` 字段。

## 不在本阶段范围内

- World Event、Observation、Atom 表。
- 自动提取、冲突合并和记忆摘要。
- NPC 信念图、披露策略及关系向量迁移。
- Blackboard 检查 API。
