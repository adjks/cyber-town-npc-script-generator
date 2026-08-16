# 本地 Pi Agent 迁移实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development to implement task-by-task.

**目标：** 将 Python 后端的 LangChain NPC Runtime 替换为完全本地配置的 Pi JSON-RPC 子进程 bridge。

**架构：** Python 保留 API 和记忆层；PiRpcClient 通过 stdin/stdout 调用本地 pi --mode rpc --no-session。配置、模型端点与凭据全部限制在仓库 backend/pi_agent 和 backend/.env。

**技术栈：** Python、FastAPI、Node 22.19+、@earendil-works/pi-coding-agent、pytest。

---

### Task 0：修复 Phase 2 外键执行

**文件：**
- 修改：backend/memory/store.py
- 测试：tests/test_memory_phase2_store.py

- [ ] 写失败测试：直接插入引用不存在 Observation 的 job 必须抛出 sqlite3.IntegrityError。
- [ ] 运行 RED：python -m pytest tests/test_memory_phase2_store.py -q --basetemp .pytest-tmp-pi-0 -p no:cacheprovider
- [ ] 在 MemoryStore._connect() 创建连接后执行 connection.execute("PRAGMA foreign_keys = ON")。
- [ ] 运行 GREEN 并提交：fix: enforce phase two memory foreign keys

### Task 1：本地 Pi 项目与配置

**文件：**
- 创建：backend/pi_agent/package.json、backend/pi_agent/models.json.example、backend/pi_agent/README.md
- 修改：backend/config.py、backend/requirements.txt、.gitignore
- 测试：tests/test_config.py

- [ ] 写失败测试：Settings 默认 Pi 配置只使用 loopback 地址和 backend/pi_agent 路径。
- [ ] 运行 RED。
- [ ] 增加 PI_ENABLED、PI_COMMAND、PI_TIMEOUT_SECONDS、PI_MODEL、PI_BASE_URL、PI_API_KEY、PI_AGENT_DIR；默认值遵循迁移规格。
- [ ] 移除 langchain 与 langchain-openai 依赖；模板锁定 Pi package 且 Node engine 为 >=22.19.0；忽略实际 models.json 和本地凭据。
- [ ] 运行 GREEN 并提交：chore: add local pi agent configuration

### Task 2：Pi RPC 客户端

**文件：**
- 创建：backend/provider/pi_rpc.py
- 测试：tests/test_pi_rpc.py

- [ ] 写失败测试：fake process transport 验证关联 ID、请求序列化、超时、无效 JSON、EOF 后重启。
- [ ] 运行 RED。
- [ ] 实现 PiRpcClient 和 PiRuntimeError；启动命令仅使用本地 PI_COMMAND、PI_AGENT_DIR 和 stdio；不得监听端口或加载工具。
- [ ] 运行 GREEN 并提交：feat: add local pi rpc client

### Task 3：替换 Agent Runtime

**文件：**
- 修改：backend/agents.py、backend/core/service.py、backend/main.py
- 测试：tests/test_agents.py、tests/test_api.py

- [ ] 写失败测试：PiAgentRuntime 保持 reply 契约并把现有安全 Prompt 发给 RPC client；PiRuntimeError 在 chat 路由映射 HTTP 503。
- [ ] 运行 RED。
- [ ] 删除 LangChain imports/ChatOpenAI；实现 PiAgentRuntime，保留 scene_blackboard 和 epistemic prompt 规则；服务延迟创建 runtime 并可关闭。
- [ ] 运行 GREEN 并提交：feat: route npc replies through local pi runtime

### Task 4：回归与文档

**文件：**
- 修改：README.md、backend/.env.example（如存在）
- 测试：全部 tests

- [ ] 增加本地 Node/Pi 安装、模型配置与运行说明，不包含真实密钥。
- [ ] 执行 python -m pytest tests -q --basetemp .pytest-tmp-pi-final -p no:cacheprovider。
- [ ] 提交：docs: document local pi agent runtime

