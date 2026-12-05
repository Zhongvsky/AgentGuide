# Day 23 学习复盘：第 3 周深化② · 生产级 MCP 联合实战

> 日期：2026-12-05 周六  
> 阶段：第 3 周全栈收官（Agent 开发、Context Engineering 与 MCP）

## 一、核心架构与三层防御纵深

今天将第 3 周的几个核心模块（只读 Text-to-SQL、原生 `tool_calls` 归一化、`tenacity` 重试、双熔断护栏、多工具 MCP Server）整合成一个生产级闭环：

1. **MCP Server 层（`isp_prod_mcp_server.py`）**：
   - 同时挂载 `search_isp_knowledge`、`slow_diag_probe`、`query_isp_bug_db` 三个工具；
   - `query_isp_bug_db` 通过**词法校验（仅允许 `SELECT`/`WITH`、拦截多语句）+ SQLite 物理只读连接（`mode=ro`）**实现双保险，且任何 SQL 异常均结构化返回 JSON，严禁 `print()` 污染 `stdio` 通道。
2. **容错隔离层（`day23.py`）**：
   - `call_mcp_tool_guarded`：用 `asyncio.wait_for` 限制跨进程调用耗时，超时或报错时统一降级为 `{"ok": false, "error_type": "timeout" | "tool_error", ...}` 喂回模型自愈；
   - `call_openai_with_retry`：用 `tenacity` 对 `TRANSIENT_LLM_EXCEPTIONS` 做指数退避+抖动重试，对 `FatalLLMError` 等非暂态异常 **0 重试快速失败**。
3. **主循环与双熔断（`run_prod_mcp_agent`）**：
   - 在 `max_steps` 与 `token_budget` 双重上限约束下驱动真实大模型完成多工具联合诊断；
   - 测试 3B 连接本地模型端点（`auto/hy4flash-free`），2 步（`2706` tokens）联合调用 `query_isp_bug_db` 与 `search_isp_knowledge`，精准定位 `SA8155` / `FGF` `Halo` 参数越界并输出调参建议。

## 二、实战踩坑与修复记录

1. **`typing.List` 误用**：`List(set(...))` 触发 `TypeError`，应使用内置 `list(...)`。
2. **重试包裹失效**：将 `client.chat.completions.create(...)` 的返回值直接传给 `call_openai_with_retry` 导致请求在进入 `tenacity` 前就已发出，需传入无参 `lambda` 延迟执行。
3. **兼容端点 `usage` 判空**：需防御 `response.usage` 为 `None` 的边界。
4. **归一化后字典访问**：`normalize_sdk_message` 返回 `dict`，不能用 `.content` / `.tool_calls` 点号访问。
5. **异步协程与参数解析**：`call_mcp_tool_guarded` 需 `await`，`tc["function"]["arguments"]` 需 `json.loads` 解析为字典传入，且需记录 `called_tools`。
6. **Pydantic 契约对齐**：`ProdAgentResult.final_answer` 为 `str`，失败分支不能传 `None`。
