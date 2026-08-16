# Pi Agent 本地运行时迁移设计

## 目标

将 backend/agents.py 的旧对话生成实现迁移到本机 Pi Agent JSON-RPC bridge，同时保持 FastAPI、现有 reply 调用契约和 Phase 1/2 记忆链路不变。

## 本地化约束

- Pi 仅作为本机子进程启动，不监听网络端口。
- Python 与 Pi 只通过 stdin/stdout JSON-RPC 通信。
- Pi 的安装和模型模板位于 backend/pi_agent/；PI_AGENT_DIR 示例值为 pi_agent，并相对 backend/.env 所在的 backend_dir 解析。
- 默认模型端点为本机 OpenAI 兼容服务：http://127.0.0.1:11434/v1。
- API key 仅从未跟踪的 backend/.env 读取；本地模型可使用 local 占位键。
- RPC 启动命令使用 --no-tools、--no-extensions、--no-skills、--no-prompt-templates、--no-themes 和 --no-context-files，禁用 Pi 工具和自动发现资源；Pi 只接收 Python 组装完成的 NPC Prompt。
- 本次不支持远程 Pi bridge、远程配置同步或默认公网模型。
- 项目不提供远程默认模型；部署者必须先提供明确的本地 loopback 模型服务。

## 组件

Python 中的 PiAgentRuntime 替换旧对话生成实现，继续提供 reply(npc, message, route, evidence, emotion_hint, relationship, scene_blackboard) 到 reply/emotion 字典的稳定契约。

新增 backend/provider/pi_rpc.py。PiRpcClient 管理可重用本地子进程：backend/pi_agent/node_modules/.bin/pi --mode rpc --no-session --no-tools --no-extensions --no-skills --no-prompt-templates --no-themes --no-context-files。Windows 使用 backend/pi_agent/node_modules/.bin/pi.cmd。它负责请求关联 ID、stdin/stdout JSON-RPC、30 秒超时、无效响应检测、子进程退出后的惰性重启，以及 close() 清理。

新增 backend/pi_agent/：
- package.json 和 package-lock.json，固定 Pi 版本并要求 Node 22.19.0 或更高版本。
- 部署时在 backend/pi_agent 运行 npm ci --ignore-scripts，使用锁文件安装并避免 lifecycle scripts。
- models.json.example，只示例本地 OpenAI 兼容 provider，不含密钥；部署时复制为 models.json 后只修改本地模型 ID 或 loopback 端口。
- README.md，说明本地安装和启动方式。

实际 models.json 和凭据文件加入 gitignore。

## 配置

新增 PI_ENABLED、PI_COMMAND、PI_TIMEOUT_SECONDS、PI_MODEL、PI_BASE_URL、PI_API_KEY、PI_AGENT_DIR。默认 PI_ENABLED 为 true，PI_AGENT_DIR 为 backend_dir/pi_agent，PI_COMMAND 解析为 PI_AGENT_DIR/node_modules/.bin/pi 或 Windows 的 pi.cmd，PI_BASE_URL 为本地 loopback 地址。显式绝对 PI_COMMAND 可覆盖默认值；默认和相对命令不回退到全局裸 pi。PI_ENABLED 为 false 时服务报告明确配置错误，不回退到 LangChain。

迁移完成后从 backend/requirements.txt 删除 langchain 和 langchain-openai。

## 错误处理与安全

Pi 子进程不在应用导入时启动，只在第一次生成回复时惰性启动。Pi 不可执行、Node 版本不匹配、配置缺失、超时、进程退出或无效 JSON 都映射为受控 PiRuntimeError，并由 chat API 映射为 503。失败后的下一次请求可惰性重启。

Pi 默认继承启动用户权限，不是沙箱。因此 bridge 使用已验证的 CLI 禁用参数关闭工具和自动发现资源，但生产环境仍应使用受限 OS 用户、容器或等效隔离边界。

## 验收

- 代码库不再导入 LangChain 或 langchain_openai。
- fake transport 覆盖请求、超时、无效响应、进程重启和 503 映射。
- Phase 1/2 Agent Runtime 调用契约测试保持通过。
- 默认配置和模板只使用本地路径与 loopback 模型端点。
