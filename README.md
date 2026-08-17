# Cyber Town NPC Agent System

> 一个由 Godot、FastAPI、本地 Pi Agent 与分层记忆驱动的可交互 AI NPC 小镇。

Cyber Town 让 NPC 不只会聊天，还能在严格的角色认知边界内记忆、判断，并对共同世界事件作出并行反应。项目使用本地 Pi JSON-RPC 直接编排模型调用，通过固定大小的进程池控制多角色推理负载，再将短时动作、表情和气泡实时推送到 Godot 世界。

| 本地优先 | 分层记忆 | 并行 Reaction | 实时世界反馈 | 可验证质量 |
| --- | --- | --- | --- | --- |
| Pi 与模型接口均运行在 loopback | 证据、Atom、场景与工作记忆分层 | 仅直接观察者参与，资源有界 | WebSocket 驱动动作、表情和气泡 | `274 passed` + Godot runtime harness |

## 为什么做这个项目

传统 NPC 对话系统容易遇到四类问题：历史越积越多、记忆缺少结构、角色获取了不该知道的信息，以及多个角色对同一事件无法同时作出可见反应。

Cyber Town 将这些问题拆成可独立治理的工程边界：

- **角色知道什么**：世界、NPC、可见范围、认知状态与来源证据在检索前进行硬过滤。
- **角色现在关注什么**：每个 NPC 使用独立的 Scene Blackboard 保存紧凑工作状态。
- **角色记住什么**：原始事件、Memory Atom 和 Perspective Scene 分层保存，并可回溯证据。
- **角色如何同时反应**：直接观察者进入受限 Pi Agent 进程池并行推理，超出容量时排队或受控降级。
- **玩家如何看见反应**：后端通过带 world token 的 WebSocket 推送，Godot 播放短时动作、表情和气泡。

## 系统架构

```mermaid
flowchart LR
    Event["世界事件"] --> Observer["直接观察者筛选"]
    Observer --> Context["NPC 独立认知上下文"]
    Memory["Scene Blackboard + 分层记忆"] --> Context
    Context --> Pool["受限 Pi Agent 进程池"]
    Pool --> Reaction["短时 Reaction"]
    Reaction --> Stream["HMAC + WebSocket"]
    Stream --> Godot["Godot 动作 / 表情 / 气泡"]

    Player["玩家对话"] --> Pipeline["Dialogue Pipeline"]
    Pipeline --> Context
    Context --> Reply["NPC 回复"]
    Reply --> Godot
```

Pi 进程池中的槽位是可复用的常驻本地子进程。NPC 在任务期间租用槽位，完成后归还；系统不会随着角色数量无限创建进程，也不要求某个 NPC 永久独占一个进程。

## 核心工程亮点

| 维度 | 实现与价值 |
| --- | --- |
| Agent 编排 | `backend/agents.py` 直接调用本地 Pi JSON-RPC，移除不必要的通用编排运行时依赖，调用边界更小、更容易审计和测试。 |
| 有界并发 | 固定大小的 Pi 进程池配合全局队列、排队等待超时、单任务超时和 fallback，防止 CPU、内存与本地模型负载失控。 |
| NPC 认知隔离 | 长期记忆先按 `world_id`、`npc_id`、生命周期和可见范围硬过滤；事件 Reaction 只分发给持久化记录中的直接观察者。 |
| 分层记忆 | L0 World Event / Observation 保留证据，L1 Memory Atom 保存结构化认知，L2 Perspective Scene 聚合角色视角，Scene Blackboard 承载当前工作状态。 |
| 实时前端链路 | 短时 world token、WebSocket 重连、batch 查询恢复、Reaction 去重和 world 切换隔离共同保证 Godot 端反馈稳定。 |
| 故障降级 | Pi 超时、进程退出、无效 JSON、容量等待超时和流连接中断都有受控路径；对话检索故障会降级为空记忆并留下审计信息。 |
| 自动化验证 | Python 完整测试集当前为 274 项；Godot headless runtime harness 覆盖 Reaction 校验、去重、世界切换和临时状态清理。 |

## 当前能力边界

> Reaction 是短时视觉反馈，不是持久化剧情状态。

当前 Reaction 只在 TTL 内展示白名单动作、表情和对话气泡，不修改 NPC 位置、关系、剧情阶段、世界事件或长期记忆。服务重启或 TTL 到期后结果自然失效。持久剧情状态、跨场景行为和 K8s worker 调度属于后续演进方向。

## 技术栈

| 层级 | 技术 |
| --- | --- |
| 游戏前端 | Godot 4.6、GDScript、HTTPRequest、WebSocketPeer |
| 后端 API | Python 3.10+、FastAPI、Uvicorn、Pydantic v2 |
| Agent 运行时 | 本地 Pi coding agent、stdio JSON-RPC、loopback OpenAI 兼容模型接口 |
| 记忆与检索 | SQLite、Qdrant、本地混合记忆管线 |
| 测试 | pytest、Godot headless runtime harness |

## 项目结构

```text
backend/
├── agents.py              NPC 对话与 Reaction 提示词边界
├── core/                  对话管线、状态与服务编排
├── memory/                Phase 1/2 记忆模型、存储与处理器
├── provider/              本地 Pi JSON-RPC 客户端
├── reactions/             进程池、调度、TTL store 与 WebSocket broker
└── pi_agent/              锁定版本的本地 Pi 运行时

frontend/godot/            Godot 场景、NPC 控制器、API 与 Reaction 客户端
tests/                     后端、接口、记忆、调度和前端结构测试
docs/superpowers/           中文设计文档与实施计划
```

## 快速开始

### 1. 准备 Python 环境

```powershell
git clone https://github.com/adjks/cyber-town-npc-script-generator.git
cd cyber-town-npc-script-generator
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r backend\requirements.txt
```

macOS / Linux 可使用 `source .venv/bin/activate` 激活虚拟环境。

### 2. 安装本地 Pi 运行时

Pi 需要 Node.js 22.19.0 或更新版本。

```powershell
cd backend\pi_agent
npm ci --ignore-scripts
Copy-Item models.json.example models.json
cd ..\..
```

`backend/pi_agent/models.json` 只填写本地模型 ID、loopback 地址和本机占位密钥，不要提交该文件。

Python 后端会把锁文件安装的 Pi 作为本机子进程启动，通过 stdin/stdout JSON-RPC 调用 `pi --mode rpc --no-session --no-tools --no-extensions --no-skills --no-prompt-templates --no-themes --no-context-files`。Pi 不监听网络端口，但它是继承启动用户权限的本地受信任进程，不是沙箱；建议使用权限受限的 OS 用户或容器运行。Pi 未安装、配置错误、超时、意外退出或返回无效 JSON 时，`POST /chat` 会返回 HTTP 503 和脱敏的 `Pi runtime unavailable` 错误。

### 3. 配置后端

复制 `backend/.env.example` 为 `backend/.env`，或创建包含以下内容的本地配置：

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

- `PI_BASE_URL` 必须指向本机 loopback 的 OpenAI 兼容服务，例如 Ollama 提供的 `http://127.0.0.1:11434/v1`。
- `PI_AGENT_DIR` 相对 `backend/.env` 解析；Windows 默认执行 `node_modules/.bin/pi.cmd`。
- `PI_REACTION_POOL_SIZE` 是所有世界共享的 Pi 并发上限，队列与 timeout 配置共同形成资源边界。
- `REACTION_CLIENT_API_KEY` 用于本地受信任 Godot 客户端换取短时 world token；公网部署必须替换为正式身份系统。
- 不要提交 `.env`、真实密钥、本地 `models.json` 或其他 Pi 凭据。

Godot 客户端读取同一台机器上的环境变量：

```env
REACTION_CLIENT_API_KEY=local-desktop-key
REACTION_WORLD_ID=world-1
```

### 4. 启动后端

从仓库根目录运行：

```powershell
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000 --reload
```

启动后访问 [Swagger UI](http://127.0.0.1:8000/docs) 或检查 `GET /health`。

### 5. 启动 Godot

使用 Godot 4.6 打开 `frontend/godot/project.godot` 并运行。前端默认连接 `http://127.0.0.1:8000`；游戏中靠近 NPC 后按 `E` 发起对话。

## 多 NPC Reaction 数据流

| 入口 | 用途 |
| --- | --- |
| `POST /reaction-access/{world_id}` | 本地受信任客户端用 API key 换取短时 world token |
| `POST /world-events/{event_id}/reactions` | 为事件的直接观察者创建幂等 Reaction batch |
| `WS /ws/reactions/{world_id}?token=...` | 推送 batch started、reaction ready/fallback 和 batch completed |
| `GET /reaction-batches/{batch_id}?world_id=...&token=...` | 重连后恢复 TTL 内的 batch 结果 |

Reaction 服务按 `world_id` 读取已持久化的 World Event 与直接观察者 Observation。未知事件、跨世界事件或无观察者事件不会泄露其他 NPC 数据。认证、幂等、TTL 和异常生命周期详见[多 NPC Pi Reaction 设计](docs/superpowers/specs/2026-08-16-multi-npc-pi-reaction-design.md)。

## 记忆架构

### Phase 1：认知边界与工作记忆

```text
Persona Constitution
        ↓
Scene Blackboard
        ↓
短期历史 + 硬过滤后的向量记忆
        ↓
Memory Pack → NPC 回复 → 审计与状态更新
```

Qdrant 检索前必须同时满足当前世界、当前 NPC、`active` 生命周期以及允许的可见范围。旧向量记录会在初始化时安全回填边界元数据；向量服务故障时对话继续运行，并在审计中记录错误。

### Phase 2：事件、观察与场景聚合

```text
World Event + NPC Observation + outbox job
                    ↓
              MemoryProcessor
                    ↓
       Memory Atom + Perspective Scene
```

Phase 2 默认关闭。开启后，对话先同步保存世界事件、当前 NPC 的观察记录和 outbox job，再由有限 worker drain 异步提取 Atom 与场景摘要；关闭时保持 Phase 1 的直接长期记忆路径。

## 验证

运行完整 Python 测试：

```powershell
python -m pytest tests -q --basetemp .pytest-tmp -p no:cacheprovider
```

当前基线：

```text
274 passed
```

运行 Godot Reaction runtime harness：

```powershell
D:\tools\Godot_v4.6.3-stable_win64.exe --headless --path frontend/godot --script res://tests/reaction_harness.gd
```

成功时输出 `REACTION_HARNESS_OK`。

## 深入文档

- [Pi Agent 本地运行时设计](docs/superpowers/specs/2026-08-16-pi-agent-runtime-design.md)
- [Pi Agent 迁移实施计划](docs/superpowers/plans/2026-08-16-pi-agent-migration.md)
- [多 NPC Pi Reaction 设计](docs/superpowers/specs/2026-08-16-multi-npc-pi-reaction-design.md)
- [多 NPC Pi Reaction 实施计划](docs/superpowers/plans/2026-08-16-multi-npc-pi-reactions.md)
- [Memory Phase 1 设计](docs/superpowers/specs/2026-08-06-memory-phase-1-design.md) / [实施计划](docs/superpowers/plans/2026-08-06-memory-phase-1.md)
- [Memory Phase 2 设计](docs/superpowers/specs/2026-08-16-memory-phase-2-design.md) / [实施计划](docs/superpowers/plans/2026-08-16-memory-phase-2.md)
- [README 展示版设计](docs/superpowers/specs/2026-08-17-readme-showcase-design.md) / [实施计划](docs/superpowers/plans/2026-08-17-readme-showcase.md)

## 路线图

- 将短时 Reaction 接入持久剧情阶段、跨场景动作与可恢复世界状态。
- 引入 Disclosure Policy，分离“NPC 知道什么”和“NPC 愿意说什么”。
- 支持 NPC-to-NPC 自主对话、日程、移动、任务与城镇模拟。
- 建立跨世界生产级身份认证、Qdrant 部署、审计和记忆治理。
- 在保持现有 HTTP/WS 契约的前提下，可选接入 K8s worker 与外部任务队列。

## 许可证

[MIT License](LICENSE)

## 致谢

本项目的早期 NPC 对话引擎源自 Random Game NPC Script Generator；Godot 场景结构与像素风资源组织参考了 Helloagents-AI-Town。
