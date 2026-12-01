# Day 20 学习复盘：Agent 容错与运行时熔断护栏

> **日期**：2026-12-01 周二  
> **主题**：`tenacity` 指数退避重试、工具安全沙箱降级、`max_steps` + Token 预算双熔断  
> **代码实现**：[day20.py](file:///d:/Study/AgentGuide/learning/Daily/Day-20-容错与运行时熔断/day20.py)  
> **验收结果**：`🎉 [PASSED]: Day 20 关卡全通！Agent 容错与运行时熔断护栏闭环通关！`

---

## 一、 核心架构与工程设计决策

1. **防线 1：错误分级 + 指数退避抖动（`call_llm_with_retry`）**
   - **Transient vs Fatal**：仅对 `TransientLLMError`（429/503/超时）执行重试；`FatalLLMError`（400/401）必须 **Fail-Fast（0 重试）**。
   - **Jitter（随机抖动）**：打散并发请求在退避窗口后的同步唤醒波峰，防止“惊群效应”造成网关二次雪崩。
   - **异常透传（`reraise=True`）**：重试耗尽后原样抛出原始异常，由外层状态机统一收敛为 `status="failed"`。

2. **防线 2：工具安全沙箱与结构化降级（`execute_tool_with_fallback`）**
   - 将未注册工具、JSON 解析异常、参数签名不匹配（`TypeError`）以及工具内部异常全部隔离收敛为标准 JSON：`{"ok": False, "error_type": ..., "message": ..., "hint": ...}`。
   - 让大模型能够根据错误信息在下一轮 **自我纠偏（Tool Self-Healing）**，而不是让单次工具异常炸穿整条诊断链路。

3. **防线 3：双熔断护栏与时序（`run_guarded_agent_loop`）**
   - **`max_steps` 放在调用 LLM 之前**：每轮步数增量事前确定（+1），前置检查可直接拦截第 `max_steps + 1` 次无效调用。
   - **`max_total_tokens` 放在调用 LLM 之后**：单轮真实 Token 账单只有响应返回后才能确定；紧贴 LLM 返回后立即检查，可在超支瞬间熔断，避免继续执行多余的下游工具调用。
   - **累计 Token 口径**：标准 Chat Completions API 无状态，每轮都会对全量上下文重新计费，因此必须用 `total_tokens += resp.total_tokens` 累加（如场景 A 3 步共消耗 `110 + 150 + 200 = 460 tok`），本地工具执行本身不额外扣减 Token。

---

## 二、 实战踩坑与修复实录

| 问题点 | 根因分析 | 修复方式 |
|---|---|---|
| `_invoke()` 返回 `None` | 闭包函数内赋了 `response = ...` 但漏写 `return response` | 补全 `return response` |
| 工具消息协议键名错误 | 将 `"tool_call_id"` 误写为 `"tool_id"`（Mock 未校验但真实 API 会 400） | 修正为标准 `"tool_call_id": tool_call["id"]` |
| `AgentRunResult` 校验失败 | 构造返回值时漏传必填字段 `total_tokens` | 补全 `total_tokens=total_tokens` |

---

## 三、 高频面试复盘（待思考沉淀）

1. **优雅降级总结（Graceful Finalization）**：触发 `halted_max_steps` 或 `halted_token_budget` 时，如何利用已有 `messages` 摘出部分有效诊断结论，同时防止总结请求本身再次陷入循环？
2. **从单次重试升级到全局韧性**：当上游模型连续雪崩时，如何结合 **断路器（Circuit Breaker）** 与 **多模型 Fallback 路由** 保护线上 P99 延迟？
