# Day 21 复盘笔记：ISP 研究助手与 MCP 初探（第 3 周里程碑收官）

> 日期：2026-12-02 周三  
> 核心文件：[isp_mcp_server.py](isp_mcp_server.py)、[day21.py](day21.py)

---

## 一、 核心架构心智模型

1. **为什么需要 MCP（Model Context Protocol）**：
   - 解决“$M$ 个 Agent 应用 $\times$ $N$ 个底层工具”集成爆炸问题，把**能力提供方（MCP Server）**与**推理编排方（Host / Client）**通过标准化 JSON-RPC 2.0 协议彻底解耦。
   - **三层角色**：`Host`（研究助手主应用）↔ `Client`（`ClientSession`，1:1 有状态协议会话）↔ `Server`（独立进程/服务，通过 `Tools` / `Resources` / `Prompts` 暴露能力）。
2. **为什么 MCP Tools 能无缝对接 Function Calling**：
   - 两者底层共同使用 **JSON Schema** 规范：`mcp` SDK 自动从 Python 类型注解与 Docstring 推导 `input_schema`，Host 端只需做一次轻量字段映射（`name` / `description` / `input_schema` → `parameters`）即可喂给 LLM。
3. **长会话复用（Session Reuse）**：
   - 在多轮推理 `run_isp_research_assistant` 中，将 `for step in range(max_steps)` 嵌套在 `async with stdio_client(...)` + `async with ClientSession(...)` 内部；只在进门时做 1 次 `initialize()` 与 `list_tools()`，循环内复用同一个活跃 `session` 执行 `call_tool()`，避免每轮重复拉起子进程。

---

## 二、 实战踩坑与调试实录

1. **`stdio` 通道污染红线**：本地 `stdio` 模式直接复用子进程的 `stdin/stdout` 传输 JSON-RPC 2.0 协议帧，Server 内严禁使用 `print()`，调试日志必须定向到 `sys.stderr` 或日志文件。
2. **字典排序与类型转换陷阱**：`sorted(hits, ...)` 遍历的是字典 key（`int`），需用 `sorted(hits.items(), key=lambda x: x[1], reverse=True)` 才能按命中次数排序。
3. **大小写与空格分词对齐**：检索端 `q_words` 做了 `.lower()`，知识库文本拼接也必须统一 `.lower()`；用无参 `.split()` 替代 `.split(" ")`，防止连续空格产生空串 `""` 误命中。
4. **`mcp` v2 SDK 的属性命名**：`list_tools()` 返回的 `Tool` Pydantic 对象使用蛇形命名 **`tool.input_schema`**（而非协议 JSON 驼峰 `inputSchema`）。
5. **`AssistantRunResult` 与 `role="tool"` 契约对齐**：`discovered_tools` 需传工具名列表 `List[str]`（区分传给 LLM 的 `openai_tools` 字典列表）；`call_tool()` 返回的 `CallToolResult` 对象需从 `.content` 提取文本块拼接成 `str` 后再写入 `role="tool"` 消息。

---

## 三、 验收结果

```powershell
uv run python learning/Daily/Day-21-ISP研究助手与MCP初探/day21.py
```

- 关卡 1 & 2：跨进程发现 `['search_isp_knowledge']`，命中 1 条 FGF 知识；
- 关卡 3：研究助手 2 步完成跨进程 MCP 调用并输出结构化研究结论；
- 第 3 周里程碑圆满收官！
