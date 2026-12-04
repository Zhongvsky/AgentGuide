# Day 23 · 第 3 周深化②：生产级 MCP 联合实战（第 3 周全栈收官）

> 第 23 / 62 个学习日（第 3 周深化加餐 2/2）｜第 3 周 · Agent 开发、Context Engineering 与 MCP  
> **承前启后**：在 Day 17–22 中，我们分别攻克了只读 Text-to-SQL、原生 `tool_calls`、Context 裁剪持久化、`tenacity` 重试与双熔断，以及单工具 MCP Server。今天作为 **第 3 周全栈收官日**，我们要把它们全部拧成一股绳：**多工具 MCP Server（知识检索 + 只读 SQLite 查库）+ 跨进程超时降级 + `tenacity` 暂态重试 + `max_steps`/Token 双熔断 + 真实 LLM**，打通生产级 Agent 工具底座！

---

## 一、 今日主题与核心目标

- **主题**：多工具生产级 MCP Server + 异步超时降级 + 重试与双熔断闭环
- **核心架构与 I/O Schema 设计（预习直通车）**：
  - **Server 端（`isp_prod_mcp_server.py`）**：
    - 已开箱内置：`search_isp_knowledge`（ISP 知识库检索）、`slow_diag_probe`（用于测试超时的模拟慢工具）以及预置故障库 `isp_bugs.db`（表 `isp_bug_records(id, chip, module, defect, params_json, severity, root_cause)`）；
    - **关卡 1 手撕**：实现 `query_isp_bug_db(sql: str)` 只读查库工具——词法防写拦截 + SQLite 只读物理连接 + 异常结构化 JSON 返回（`{"ok": True/False, "rows": [...], "error": "..."}`）。
  - **Client 端（`day23.py`）**：
    - **关卡 2 手撕**：
      - `call_mcp_tool_guarded(session, tool_name, arguments, timeout_sec)`：为跨进程 `call_tool` 套上异步超时与异常保护壳，超时或报错时返回结构化降级 JSON（`{"ok": False, "error_type": "timeout" | "tool_error", "message": ...}`），绝不打断主循环；
      - `call_openai_with_retry(llm_call_fn)`：利用 `tenacity` 对暂态异常（如限流/超时/连接抖动）做指数退避+随机抖动重试，遇到致命异常（如鉴权/参数错误）零重试直接抛出。
    - **关卡 3 手撕**：
      - `run_prod_mcp_agent(...)`：连接多工具 MCP Server，发现工具并转为 OpenAI `tools` 格式，在 `max_steps` 与 `token_budget` 双熔断护栏下，驱动真实大模型完成多工具联合诊断，输出 `ProdAgentResult`。

---

## 二、 精选参考资源（≤3 条）

1. **Model Context Protocol Python SDK (`mcp`)**：<https://github.com/modelcontextprotocol/python-sdk>
2. **Tenacity Documentation (Retry & Backoff)**：<https://tenacity.readthedocs.io/>
3. **Python `asyncio` Subroutines & Timeouts (`asyncio.wait_for`)**：<https://docs.python.org/3/library/asyncio-task.html#timeouts>

---

## 三、 时间规划（提前预习 + 实操 ~2 小时，纯编码 ~90 分钟）

- **提前预习（15~25 分钟）**：
  - 思考为什么跨进程 MCP 调用必须设超时边界（`stdio` 子进程一旦阻塞，若无超时就会永久挂死整个 Agent 请求）；
  - 梳理清楚三层异常边界的职责划分：**LLM 通信层**（`tenacity` 重试暂态错、直抛致命错） vs **MCP 工具层**（超时/执行错转为结构化 JSON 喂回给模型自愈） vs **循环控制层**（`max_steps` 与 `token_budget` 硬熔断）。
- **集中实操（总 ~2 小时，纯编码+调试 ~90 分钟）**：
  - 确认本地模型端点在线（10min）→ 3 个紧凑关卡手撕（70min）→ `uv run` 全栈验收与第 3 周复盘（15min）。

---

## 四、 今日动手清单（Checklist）

- [ ] **必做（关卡 1）**：在 `isp_prod_mcp_server.py` 中实现 `query_isp_bug_db`，完成词法防注入与 SQLite 只读 URI 隔离；
- [ ] **必做（关卡 2）**：在 `day23.py` 中实现 `call_mcp_tool_guarded`（超时与异常降级）及 `call_openai_with_retry`（暂态退避重试 vs 致命直抛）；
- [ ] **必做（关卡 3）**：在 `day23.py` 中实现 `run_prod_mcp_agent`，跑通离线熔断验证与真实大模型跨进程调用双工具全链路；
- [ ] **进阶（读懂即可）**：观察在 `slow_diag_probe` 故意超时后，结构化降级 JSON 是如何防止 Agent 会话崩溃并引导模型调整策略的。

---

## 五、 量化验收标准

在终端执行（确保本地兼容模型端点在线）：
```powershell
uv run python learning/Daily/Day-23-第3周深化2-生产级MCP联合实战/day23.py
```
**判定标准**：
1. 关卡 1 成功通过 `stdio` 发现 Server 上全部 3 个工具，合法 `SELECT` 查询返回 `SA8155`/`FGF` 历史记录，写操作（如 `DELETE`）被拦截返回 `ok=False`；
2. 关卡 2 实测 `slow_diag_probe` 触发异步超时并返回含 `"timeout"` 的降级 JSON；`tenacity` 对暂态异常自动重试成功、对致命异常 0 重试立即失败；
3. 关卡 3 离线单测验证 `halted_token_budget` 熔断生效，且真实大模型结合 `search_isp_knowledge` + `query_isp_bug_db` 双工具输出完整诊断结论，终端打印：
   `🎉 [PASSED]: Day 23 关卡全通！第 3 周生产级 MCP + 重试 + 双熔断全栈收官！`

---

## 六、 阶段里程碑倒计时与前置物料预警

- **第 3 周里程碑**：**今日（Day 23）为第 3 周全栈收官日！** 通关后即正式迈入 **第 4–5 周 · 工程性能、流式交互、可观测与部署（Day 24–31）**。
- **前置物料预警**：
  - Day 25 将使用 **Redis** 做高频检索与工具缓存，请提前确认本地 Redis 或 Docker 可用；
  - **Day 29 将接入 Langfuse Cloud（免费版）**，请提前在空闲时间注册账号并获取 `LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY`，避免占用工作日编码时间。
