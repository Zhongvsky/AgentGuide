# Day 22 · 第 3 周深化①：真实 LLM + `tool_calls` 归一化 + Context 持久化闭环

> 第 22 / 62 个学习日（第 3 周深化加餐 1/2）｜第 3 周 · Agent 开发、Context Engineering 与 MCP  
> **承前启后**：在 Day 15–21 中，我们逐个击破了 Function Calling、Context 裁剪、熔断护栏与 MCP 协议，但部分关卡使用了离线模拟模型或单轮脚本。今天我们把 Day 18 的 **原生 `openai.OpenAI` SDK 真实调用** 与 Day 19 的 **大输出截断 + 原子组保护裁剪 + SQLite 会话持久化** 真正串联起来，打造一个支持“断线重连 / 多轮续聊”的真实 ISP 助手！

---

## 一、 今日主题与核心目标

- **主题**：真实 LLM + `tool_calls` 归一化 + Context 持久化多轮闭环
- **核心目标**（3 个紧凑关卡，纯编码 ~90 分钟）：
  1. **SDK 消息归一化与大输出截断**（`normalize_assistant_message` & `truncate_tool_output`）：将 `openai.OpenAI` 返回的 Pydantic `msg.tool_calls` 对象转为纯 JSON 可序列化字典，并对超长工具输出执行“首尾保留”截断；
  2. **原子组保护上下文裁剪**（`prune_messages_preserving_tool_groups`）：在保留首条 `system` 消息的前提下裁剪历史窗口，确保 `assistant(tool_calls)` 与其后续所有 `role="tool"` 消息**不被拆散**；
  3. **真实 LLM 多轮续聊 Agent 闭环**（`run_persistent_isp_agent`）：接入本地真实兼容模型（`http://127.0.0.1:3425/v1` 或 `OPENAI_BASE_URL`），结合开箱即用的 `SessionStore`（SQLite）跑通“第 1 轮工具排查 → 落盘 → 第 2 轮追问续聊”全链路。

---

## 二、 精选参考资源（≤3 条）

1. **OpenAI Function Calling Guide**：<https://platform.openai.com/docs/guides/function-calling>
2. **Anthropic: Effective Context Engineering for AI Agents**：<https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents>
3. **Python `sqlite3` Official Docs**：<https://docs.python.org/3/library/sqlite3.html>

---

## 三、 时间规划（提前预习 + 实操 ~2 小时，纯编码 ~90 分钟）

- **提前预习（15~25 分钟）**：
  - 复习为何 `openai.OpenAI` 返回的 `msg.tool_calls` 不能直接 `json.dumps` 存入 SQLite（需转为纯 `dict`）；
  - 复习为什么裁剪历史消息时一旦把 `assistant(tool_calls)` 删掉而留下孤立的 `role="tool"`，下一轮发给大模型会直接报错 `400 Bad Request`。
- **集中实操（总 ~2 小时，纯编码+调试 ~90 分钟）**：
  - 确认本地模型端点在线（10min）→ 3 个紧凑关卡手撕（70min）→ `uv run` 实测两轮真实对话与持久化闭环（15min）。

---

## 四、 今日动手清单（Checklist）

- [ ] **必做**：实现 `normalize_assistant_message` 与 `truncate_tool_output`，通过 Pydantic/JSON 序列化校验与零截断边界测试；
- [ ] **必做**：实现 `prune_messages_preserving_tool_groups`，通过“不拆散 `tool_calls` 原子组”专项测试；
- [ ] **必做**：实现 `run_persistent_isp_agent`，连接真实模型完成两轮续聊并验证 SQLite 持久化恢复；
- [ ] **进阶（读懂即可）**：观察第 2 轮续聊时，模型如何从恢复的 `messages` 中准确引用第 1 轮工具查出的参数基线。

---

## 五、 量化验收标准

在终端执行（确保本地模型端点在线）：
```powershell
uv run python learning/Daily/Day-22-第3周深化1-真实LLM与Context持久化/day22.py
```
**判定标准**：
1. 关卡 1 成功将 SDK 对象转为纯 `dict` 并通过 `json.dumps` 校验，大输出截断严格满足长度与首尾保留要求；
2. 关卡 2 裁剪后无孤立 `role="tool"` 消息，且 `system` 消息始终保留在首位；
3. 关卡 3 真实模型完成两轮交互（第 1 轮调用工具排查 `FGF Halo`，第 2 轮基于持久化历史回答追问），终端打印：
   `🎉 [PASSED]: Day 22 关卡全通！真实 LLM + Context 裁剪与持久化闭环达成！`

---

## 六、 阶段里程碑倒计时与前置物料预警

- **第 3 周深化进度**：今天是第 3 周深化加餐 **第 1 / 2 晚**；下一单元 **Day 23** 将把 **多工具 MCP Server + 真实 LLM + 超时/重试/熔断护栏** 融合成第 3 周终极实战！
- **前置物料预警**：Day 24 起进入第 4–5 周工程性能篇；**请在 Day 29 前的周末提前注册 Langfuse Cloud（免费版）账号并获取 Key**。
