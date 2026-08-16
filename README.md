# Cyber Town NPC Agent System

Cyber Town 是一个可游玩的、具备长期记忆的 AI NPC 小镇。项目以 Godot 2D 前端和 FastAPI 后端为核心：玩家可在场景中接近 NPC、发起对话，并获得受角色设定、关系状态、场景工作记忆和可检索历史记忆约束的回复。

## 主要能力

- Godot 4.6 像素风小镇、角色移动与邻近 NPC 交互。
- 基于本地 Pi JSON-RPC bridge 的 NPC 对话生成。
- 槽位路由、安全过滤、情绪推断和关系状态更新。
- SQLite 短期记忆、长期记忆与关系状态持久化。
- Qdrant 本地向量检索，支持历史对话语义召回。
- NPC Memory Phase 1：向量记忆带有世界、NPC、可见范围、认知状态、置信度和生命周期元数据；检索前执行硬过滤；每个 NPC 拥有独立的 Scene Blackboard；检索失败会降级为空记忆并记录审计信息。
- NPC Memory Phase 2：可选启用 World Event、NPC Observation、持久化 outbox、Memory Atom 和 Perspective Scene；关闭时保持 Phase 1 直接写入长期记忆的行为。

## 项目结构

```text
backend/              FastAPI、NPC Agent、记忆、检索与城镇状态
frontend/godot/       Godot 项目、场景、脚本和美术资源
tests/                后端与 Godot 前端结构测试
docs/superpowers/     Phase 1 中文设计文档与实施计划
Report.pdf            项目报告
```

## 技术栈

| 层级 | 技术 |
| --- | --- |
| 前端 | Godot 4.6、GDScript、Godot HTTPRequest |
| API | Python 3.10+、FastAPI、Uvicorn、Pydantic v2 |
| Agent | 本地 Pi coding agent、JSON-RPC、loopback OpenAI 兼容模型接口 |
| 存储 | SQLite、Qdrant 本地向量库 |
| 测试 | pytest |

## 快速开始

### 1. 克隆并创建虚拟环境

```bash
git clone https://github.com/adjks/cyber-town-npc-script-generator.git
cd cyber-town-npc-script-generator
python -m venv .venv
```

Windows：

```powershell
.venv\Scripts\Activate.ps1
```

macOS / Linux：

```bash
source .venv/bin/activate
```

### 2. 安装后端依赖

```bash
pip install -r backend/requirements.txt
```

### 3. 配置本地 Pi 模型服务

Pi 运行时需要 Node.js 22.19.0 或更新版本。先在 `backend/pi_agent` 使用锁文件安装 Pi 依赖：

```powershell
cd backend\pi_agent
npm ci --ignore-scripts
Copy-Item models.json.example models.json
cd ..\..
```

`models.json` 只应填写本地模型 ID、loopback 端口和本机占位密钥；项目不提供远程默认模型，不需要提交该文件。

在 `backend/.env` 中创建本地配置：

```env
PI_ENABLED=true
PI_MODEL=local-model-id
PI_BASE_URL=http://127.0.0.1:11434/v1
PI_API_KEY=local
PI_AGENT_DIR=pi_agent
MEMORY_PHASE2_ENABLED=false
MEMORY_WORKER_MAX_JOBS=4
```

`PI_AGENT_DIR` 是相对 `backend/.env` 所在目录解析的路径；默认运行命令会解析为该目录下的 `node_modules/.bin/pi`，Windows 上为 `node_modules/.bin/pi.cmd`。`PI_BASE_URL` 必须指向本机 loopback 的 OpenAI 兼容服务，例如 `http://127.0.0.1:11434/v1`。不要提交真实 API 密钥、本地 `models.json` 或任何 Pi 凭据。

Python 后端会将锁文件安装的本地 Pi 作为本机子进程启动，并通过 stdin/stdout JSON-RPC 调用 `pi --mode rpc --no-session --no-tools --no-extensions --no-skills --no-prompt-templates --no-themes --no-context-files`；不会启动远程 bridge，也不会监听 Pi 网络端口。Pi 是本地受信任进程而不是沙箱，仍会继承启动用户权限；生产环境应使用权限受限的 OS 用户、容器或等效隔离。Pi 不可用、配置错误、超时、子进程退出或返回无效 JSON 时，`POST /chat` 返回 HTTP 503 和脱敏后的 `Pi runtime unavailable` 错误。

`MEMORY_PHASE2_ENABLED` 默认关闭。关闭时，聊天仍按 Phase 1 路径同步写入 `long_term_memories` 并更新 Qdrant；开启时，聊天响应只同步写入 World Event、当前 NPC 的 Observation 和 outbox job，随后由 FastAPI `BackgroundTasks` 调用内置 worker drain，最多处理 `MEMORY_WORKER_MAX_JOBS` 个待处理任务。

Godot 前端的短时 Reaction 流使用本机环境变量读取客户端配置（不要把真实 key 提交到项目）：

```env
REACTION_CLIENT_API_KEY=local-desktop-key
REACTION_WORLD_ID=world-1
```

`REACTION_CLIENT_API_KEY` 必须与后端 `REACTION_CLIENT_API_KEY` 相同；客户端会通过 `POST /reaction-access/{world_id}` 换取短时 world token，再连接 Reaction WebSocket。未配置 key 时前端保持断线重试，但不会发送未认证的 WS 请求。

Reaction 使用固定上限的本地 Pi 进程池：每个池槽对应一个常驻的 loopback stdio Pi 子进程，多个直接观察者可以并行调度，但同时运行的 Pi 任务不会超过 `PI_REACTION_POOL_SIZE`；不会为每个 NPC 无限创建进程。队列、排队等待和单任务超时由下列配置共同限制，超时、进程故障或非法 JSON 会按 `REACTION_FALLBACK_ENABLED` 生成受控 fallback。建议在受限的本机用户/容器中运行 Pi，并按 CPU、内存和并行世界数调小 pool/queue；Reaction 不是安全沙箱，仍继承启动用户权限。

### 多 NPC PI 反应触发（只读）

`POST /world-events/{event_id}/reactions` 只接受可信 server 生成的 world HMAC token（不要让浏览器自行生成或保存 secret），并要求 `world_id` 与 token 匹配。服务从该 `world_id` 下持久化的 World Event 和 direct observer Observation 读取上下文；未知事件、跨世界事件或没有 observer 时安全返回 404，不会枚举其他 NPC 数据。响应为 HTTP 202，立即返回 `running` batch；实际 orchestrator 在 FastAPI `BackgroundTasks` 中运行，审计字段不包含 prompt 或 token，并广播 `reaction.batch.completed`（`status=failed`）。运行异常可能由日志记录 traceback；生产部署必须配置日志脱敏。batch 有 timezone-aware `expires_at`：running 包含 timeout+TTL，terminal 刷新为 TTL；过期 batch 会在 trigger/lookup/get 前清理，GET 返回 404。对同一事件，未过期的 running batch 会被幂等复用；完成或过期后才允许新 batch。

配置项如下：`PI_REACTION_POOL_SIZE`（Pi worker pool）、`REACTION_QUEUE_MAX_SIZE`（队列容量）、`REACTION_QUEUE_WAIT_TIMEOUT_SECONDS`（容量满时等待槽位的上限，默认 0.25 秒）、`REACTION_TASK_TIMEOUT_SECONDS`（单任务超时）、`REACTION_TTL_SECONDS`（反应结果 TTL）、`REACTION_FALLBACK_ENABLED`（失败时是否生成 idle fallback）、`REACTION_STREAM_SECRET` 和 `REACTION_STREAM_TOKEN_TTL_SECONDS`（HMAC secret/token TTL）。桌面 Godot 客户端可先通过 `POST /reaction-access/{world_id}` 携带 `X-Reaction-Client-Key` 获取 world token；`REACTION_CLIENT_API_KEY` 为空时接口 fail-closed。该 key 仅适用于本地受信任桌面客户端，K8s/公网部署必须替换为正式身份认证系统。测试使用 fake pool/client，不连接真实 Pi。

四类事件生命周期通过 `WS /ws/reactions/{world_id}?token=...` 推送：`reaction.batch.started`、`reaction.ready`/`reaction.fallback`、`reaction.batch.completed`。前端也可用 `GET /reaction-batches/{batch_id}?world_id=...&token=...` 查询仍在 TTL 内的只读结果。

Godot 启动时会读取本地环境变量，调用 `POST /reaction-access/{world_id}` 获取短时 token，连接 WebSocket，并在重连后用 batch 查询恢复尚未过期的结果。收到 `reaction.ready` 或 `reaction.fallback` 后，前端按 `npc_id` 播放白名单动作和表情、显示气泡，并在 `duration_ms` 到期后清除；因此地图上可见的是短时视觉反馈，不是持久化剧情状态。后端通过内存 TTL 管理 batch/reaction（reaction store + service batch purge）；服务重启、TTL 到期或 batch 查询过期后自然不可见；不会写入位置、关系、世界事件、剧情或长期记忆。

示例：

```text
WS  /ws/reactions/world-1?token=<trusted-world-token>
GET /reaction-batches/rb_xxx?world_id=world-1&token=<trusted-world-token>
POST /world-events/evt_xxx/reactions?world_id=world-1&token=<trusted-world-token>
```

建议按 pool、queue、timeout、TTL 和世界数设置资源上限；反应不得修改 NPC 状态、记忆、关系或世界事件。未来可把同一接口映射到 K8s worker/queue，保持 HTTP 触发器和 WS 生命周期契约不变。

### 4. 启动后端

从仓库根目录执行：

```powershell
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000 --reload
```

常用端点：

- `GET /health`
- `GET /npcs`
- `GET /npcs/status`
- `GET /npcs/{npc_id}/memories?player_id=player_001`
- `GET /npcs/{npc_id}/relationship?player_id=player_001`
- `POST /chat`

启动后可在 <http://127.0.0.1:8000/docs> 查看 Swagger UI。

### 5. 运行 Godot 前端

使用 Godot 4.6 打开：

```text
frontend/godot/project.godot
```

前端默认连接 `http://127.0.0.1:8000`；如需修改，编辑：

```text
frontend/godot/scripts/config/api_config.gd
```

游戏中靠近 NPC 后按 `E` 打开对话面板。

## 记忆架构

### Phase 1 默认路径

```text
固定 NPC 人设
      ↓
Scene Blackboard（当前场景工作记忆）
      ↓
短期对话历史 + 受权限约束的向量记忆
      ↓
Memory Pack → NPC 回复 → 审计与状态更新
```

`world_id` 当前默认等于 `player_id`，因此同一玩家的存档构成一个隔离世界。检索时，Qdrant 必须同时满足：

```text
world_id == 当前世界
npc_id == 当前 NPC
lifecycle_status == active
visibility_scope ∈ {private_memory, public_knowledge}
```

这保证其他 NPC 的私有记忆不会在召回后才被过滤，也不会影响排序或提示词上下文。旧 Qdrant 记忆会在初始化时安全回填必要的边界元数据。

详细设计见：

- [Phase 1 中文设计文档](docs/superpowers/specs/2026-08-06-memory-phase-1-design.md)
- [Phase 1 实施计划](docs/superpowers/plans/2026-08-06-memory-phase-1.md)

### Phase 2 可选路径

```text
玩家消息 + NPC 回复
      ↓
World Event + NPC Observation + pending job
      ↓
MemoryProcessor
      ↓
Memory Atom + closed Perspective Scene 向量索引
```

Phase 2 仍然使用 `world_id = player_id` 作为默认隔离世界。`POST /chat` 的 JSON 契约保持不变；开启 Phase 2 后，响应审计会包含 `memory_phase2` 的 `event_id`、`observation_id`、`job_id` 和 `enqueued` 标记。`GET /npcs/{npc_id}/memories` 优先返回 active Atom，并把旧长期记忆标记为 `legacy` 后附加返回。

详细设计见：

- [Phase 2 中文设计文档](docs/superpowers/specs/2026-08-16-memory-phase-2-design.md)
- [Phase 2 实施计划](docs/superpowers/plans/2026-08-16-memory-phase-2.md)

## 测试

运行全部测试：

```powershell
python -m pytest tests -q
```

运行 Godot 无界面加载检查：

```powershell
godot --headless --path frontend/godot --quit
```

如果 Windows 环境的 pytest 默认临时目录权限受限，可指定项目内临时目录：

```powershell
python -m pytest tests -q --basetemp .pytest-tmp -p no:cacheprovider
```

## 后续方向

- 世界事件、NPC Observation 和 Memory Atom 分层。
- NPC 信念图、关系向量和剧情阶段状态。
- “知道”与“愿意说出”分离的 Disclosure Policy。
- NPC-to-NPC 对话、日程、移动、任务和多智能体城镇模拟。
- 生产环境 Qdrant 部署与记忆治理任务。

## 许可证

[MIT License](LICENSE)

## 致谢

本项目的早期 NPC 对话引擎源自 Random Game NPC Script Generator；Godot 场景结构与像素风资源组织参考了 Helloagents-AI-Town。
