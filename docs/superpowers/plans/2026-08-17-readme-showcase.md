# README 项目展示版重构实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 将仓库首页重构为突出本地 Pi Agent、多 NPC 并行 Reaction、分层记忆与 Godot 实时反馈的项目展示版 README，同时保留完整可执行的本地启动入口。

**Architecture:** README 按“项目定位 → 架构 → 工程亮点 → 当前边界 → 快速开始 → 验证与文档”的阅读路径组织。所有技术结论从当前代码、配置和测试中提取，使用 Mermaid 展示事件到前端反馈的主链路，不引入未经验证的性能数据。

**Tech Stack:** Markdown、Mermaid、PowerShell、pytest、Godot 4.6

---

## 文件结构

- Modify: `README.md` — GitHub 项目首页、架构展示、快速开始和验证入口。
- Reference: `backend/config.py` — Pi 进程池、Reaction 队列、认证和 TTL 的配置默认值。
- Reference: `backend/main.py` — Reaction HTTP/WebSocket 接口契约。
- Reference: `backend/reactions/` — 直接观察者筛选、进程池调度、fallback 和短时结果实现。
- Reference: `frontend/godot/scripts/` — WebSocket 恢复、去重以及 NPC 动作、表情和气泡展示。
- Reference: `docs/superpowers/specs/2026-08-17-readme-showcase-design.md` — 已确认的内容设计和验收标准。

### Task 1: 重构 README 首屏与架构展示

**Files:**
- Modify: `README.md`

- [ ] **Step 1: 建立展示型首屏**

将标题后的介绍改为一句话定位，并在首屏增加以下内容：

```markdown
> 一个由 Godot、FastAPI、本地 Pi Agent 与分层记忆驱动的可交互 AI NPC 小镇。

Cyber Town 让 NPC 不只会聊天，还能在严格的角色认知边界内记忆、判断并对共同世界事件作出并行反应。项目已将对话编排从 LangChain 迁移到本地 Pi JSON-RPC，并通过固定大小的进程池控制多角色推理的资源占用。
```

首屏能力卡片必须覆盖：本地优先、分层记忆、并行 Reaction、Godot 实时反馈，以及 `274 passed` 的验证基线。

- [ ] **Step 2: 添加主链路 Mermaid 架构图**

图中必须准确表达：

```mermaid
flowchart LR
    Event["世界事件"] --> Observer["直接观察者筛选"]
    Observer --> Context["NPC 独立认知上下文"]
    Context --> Pool["受限 Pi Agent 进程池"]
    Pool --> Reaction["短时 Reaction"]
    Reaction --> Stream["HMAC + WebSocket"]
    Stream --> Godot["Godot 动作 / 表情 / 气泡"]
    Memory["Scene Blackboard + 分层记忆"] --> Context
```

图下注明池槽是可复用的常驻本地 Pi 子进程，不宣称一个 NPC 永久独占一个进程。

- [ ] **Step 3: 重写工程亮点**

用简洁表格说明以下六个维度：

| 维度 | 必须表达的事实 |
| --- | --- |
| 编排 | `backend/agents.py` 通过本地 Pi JSON-RPC 工作，不依赖 LangChain 运行时 |
| 并发 | 固定大小进程池、全局队列上限、等待超时、单任务超时与 fallback |
| 认知 | 世界/NPC/可见范围硬过滤，直接观察者才能收到事件 Reaction |
| 记忆 | L0/L1/L2 式证据、Atom、Perspective Scene 与 Scene Blackboard |
| 前端 | world token、WebSocket 重连、batch 恢复、去重和短时视觉反馈 |
| 质量 | 完整测试集 274 项通过，另有 Godot headless runtime harness |

- [ ] **Step 4: 明确能力边界**

增加醒目的“当前边界”段落，明确 Reaction 只展示短时动作、表情与气泡；不修改位置、关系、剧情、世界事件或长期记忆。说明持久剧情状态和 K8s 调度属于后续演进方向。

### Task 2: 压缩快速开始并补齐本地配置

**Files:**
- Modify: `README.md`
- Reference: `backend/config.py`
- Reference: `backend/pi_agent/models.json.example`

- [ ] **Step 1: 保留最短可运行路径**

按以下顺序组织命令：克隆与虚拟环境、安装 Python 依赖、在 `backend/pi_agent` 执行 `npm ci --ignore-scripts`、复制 `models.json.example`、创建 `backend/.env`、启动 Uvicorn、打开 Godot 项目。

- [ ] **Step 2: 补齐 `.env` 示例**

示例必须包含：

```env
PI_ENABLED=true
PI_MODEL=local-model-id
PI_BASE_URL=http://127.0.0.1:11434/v1
PI_API_KEY=local
PI_AGENT_DIR=pi_agent

PI_REACTION_POOL_SIZE=4
REACTION_QUEUE_MAX_SIZE=32
REACTION_QUEUE_WAIT_TIMEOUT_SECONDS=0.25
REACTION_TASK_TIMEOUT_SECONDS=8
REACTION_TTL_SECONDS=6
REACTION_FALLBACK_ENABLED=true
REACTION_STREAM_SECRET=replace-with-a-local-secret
REACTION_STREAM_TOKEN_TTL_SECONDS=60
REACTION_CLIENT_API_KEY=local-desktop-key

MEMORY_PHASE2_ENABLED=false
MEMORY_WORKER_MAX_JOBS=4
```

说明 `PI_BASE_URL` 必须是 loopback，本地 `models.json`、密钥和 `.env` 不应提交。

- [ ] **Step 3: 简化 Reaction 接口说明**

保留三类入口及用途：

```text
POST /reaction-access/{world_id}
POST /world-events/{event_id}/reactions
WS   /ws/reactions/{world_id}?token=...
GET  /reaction-batches/{batch_id}?world_id=...&token=...
```

将 HMAC、TTL、幂等和异常生命周期的完整细节指向 `docs/superpowers/specs/2026-08-16-multi-npc-pi-reaction-design.md`，避免首页被实现细节淹没。

### Task 3: 整理深入文档、路线图并验证

**Files:**
- Modify: `README.md`

- [ ] **Step 1: 整理文档导航**

按主题链接以下现有文档：

```text
Pi Agent 本地运行时设计
多 NPC Pi Reaction 设计
Memory Phase 1 设计与计划
Memory Phase 2 设计与计划
README 展示版设计
```

- [ ] **Step 2: 更新路线图**

路线图只保留尚未实现的能力：持久剧情状态、Disclosure Policy、NPC-to-NPC 自主交互、跨世界生产部署、可选 K8s worker 调度。不得把已完成的 World Event、Observation 或并行 Reaction 列为未来事项。

- [ ] **Step 3: 运行静态检查**

Run:

```powershell
git diff --check
rg -n "TBD|TODO|待定|LangChain 调用|每个 NPC.*独占" README.md
```

Expected: `git diff --check` 无输出；占位符和错误架构描述无匹配。

- [ ] **Step 4: 验证 README 中的本地链接**

Run:

```powershell
$content = Get-Content -Raw README.md
$links = [regex]::Matches($content, '\]\((?!https?://|#)([^)]+)\)')
$missing = foreach ($link in $links) {
    $path = [uri]::UnescapeDataString($link.Groups[1].Value)
    if (-not (Test-Path -LiteralPath $path)) { $path }
}
if ($missing) { $missing; exit 1 }
```

Expected: exit code 0，无缺失路径。

- [ ] **Step 5: 运行完整测试和 Godot harness**

Run:

```powershell
python -m pytest tests -q --basetemp .pytest-readme -p no:cacheprovider
D:\tools\Godot_v4.6.3-stable_win64.exe --headless --path frontend/godot --script res://tests/reaction_harness.gd
```

Expected: pytest 输出 `274 passed`；Godot 输出 `REACTION_HARNESS_OK` 且退出码为 0。

- [ ] **Step 6: 提交 README 重构**

```powershell
git add README.md docs/superpowers/plans/2026-08-17-readme-showcase.md
git commit -m "docs: showcase local multi npc architecture"
```
