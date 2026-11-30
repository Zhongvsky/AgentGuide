# Day 19 学习复盘：Context Engineering 与轻量会话持久化

- **日期**：2026-11-30（周一）
- **代码文件**：[day19.py](file:///d:/Study/AgentGuide/learning/Daily/Day-19-ContextEngineering与记忆/day19.py)
- **任务卡**：[Day-19-ContextEngineering与记忆.md](file:///d:/Study/AgentGuide/learning/learning-cards/Day-19-ContextEngineering与记忆.md)

## 一、 核心架构收获

1. **工具输出首尾保留截断（`truncate_tool_output`）**
   - 日志/寄存器 dump 信息密度呈“两头高、中间低”分布（头部元信息 + 尾部汇总结论），采用 `Head + Marker + Tail` 策略比单纯前缀截断保留更多有效信号。
   - **关键防御**：当 `tail_limit == 0` 时，必须显式返回 `""`（防 `raw_output[-0:] == raw_output`）；当 `max_chars <= len(marker)` 时退化为 `raw_output[:max_chars]`，死守长度上限。
2. **协议安全的窗口裁剪与摘要（`manage_context_window`）**
   - OpenAI 协议要求 `assistant(tool_calls)` 与紧随的 `role: "tool"` 必须成对出现，绝不可从中间拆散。
   - 正确抽象：先拷贝隔离入参 → 抽离主 `system` 置顶 → 按“原子交互单元”分组 → 倒序贪心装包（至少保底留住最新 1 组）→ 反转恢复组级与组内顺序 → 对淘汰消息调用 `summarizer` 注入摘要 `system`。
   - **生产级洞见**：同步摘要会拉高 P99 且每轮重写前缀会击穿 Prompt Caching（KV Cache），工程上应采用“高/低水位线批量异步压缩”保持前缀稳定。
3. **SQLite 轻量持久化（`SessionStore`）**
   - 使用标准库 `sqlite3` + `INSERT ... ON CONFLICT(session_id) DO UPDATE SET ...` 实现幂等 Upsert。
   - `conn.execute(...)` 可直接省略显式 `conn.cursor()`；但 `with sqlite3.connect(...) as conn:` 仅负责事务提交/回滚，**不会自动 `close()`**，Windows 下需在 `with` 块外显式 `conn.close()` 避免文件锁冲突。

## 二、 实战踩坑清单

1. `raw_output[-0:]` 在 Python 中等价于 `raw_output[0:]`（全量返回），`tail_limit > 0` 守卫必不可少。
2. `messages.pop(0)` 原地修改了调用方传入的 `sample_messages`（7 条变 6 条），入口必须先浅拷贝。
3. 对展平后的 `messages_retain` 直接 `[::-1]` 会反转原子组内部消息顺序，必须在分组层面保持组内正序。
4. `cur.execute(sql, session_id)` 传裸字符串会被按字符拆分绑定，单参数必须写成 `(session_id,)`。
5. `conn.close()` 放在 `with sqlite3.connect(...)` 块内会导致退出 `with` 提交事务时报错 `Cannot operate on a closed database`。
