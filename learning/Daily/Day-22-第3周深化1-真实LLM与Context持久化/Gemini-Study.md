# Day 22 学习复盘：真实 LLM + `tool_calls` 归一化 + Context 持久化闭环

> **完成日期**：2026-12-04  
> **代码入口**：`learning/Daily/Day-22-第3周深化1-真实LLM与Context持久化/day22.py`

## 1. 核心收获
1. **SDK 消息归一化（`normalize_assistant_message`）**：`openai.OpenAI` 返回的 `choices[0].message` 与 `msg.tool_calls` 为 SDK/Pydantic 对象，无法直接 `json.dumps` 写入 SQLite；需显式转为纯字典列表，并将 `content=None` 归一化为 `""`。
2. **首尾保留截断（`truncate_tool_output`）**：超长工具输出仅保留 `head_chars` 与 `tail_chars` 并插入省略标记，且需防御 `tail_chars == 0` / `head_chars == 0` 时的 Python `[-0:]` 负零切片陷阱。
3. **原子组保护裁剪（`prune_messages_preserving_tool_groups`）**：先将 `(assistant[tool_calls] + 对应 tool 结果)` 打包为不可分割的原子单元再按窗口切片，确保首条 `system` 始终在第 0 位且不留下孤立 `role="tool"`。
4. **真实 LLM + SQLite 两轮续聊**：Turn 1 并发调用 `search_isp_spec` 与 `lookup_chip_baseline` 查出 `ISP-FGF-001`（`[2, 6]`）与 `SA8155` 基线（`guide_radius=4`）并落盘（`history_length=6`）；Turn 2 从 SQLite 恢复历史后无需重复查库，直接给出准确结论（`history_length=8`）。

## 2. 实战踩坑实录
1. `tool_calls = {}` 误初始化为字典，调用 `.append()` 触发 `AttributeError`。
2. `role="tool"` 消息误写为 `"tool_id"`，OpenAI 协议要求必须为 `"tool_call_id"`。
3. 删除外部 `history_length` 初始化后，遗留了 `try` 块内的 `history_length += len(tool_res)`，触发 `UnboundLocalError` 被 `except` 兜底转成错误 JSON 发给模型——反而直观验证了模型收到工具报错 JSON 后的诚实汇报能力。
