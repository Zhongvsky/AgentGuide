# Day 20 · 容错与运行时熔断（重试、预算护栏与结构化降级）

> 第 20 / 60 个学习日｜第 3 周 · Agent 开发、Context Engineering 与 MCP  
> **工程防线**：大模型服务会限流抖动，Agent 循环也会因为工具死循环或长上下文失控烧光预算。今天我们用 `tenacity` + 运行时双熔断护栏 + 工具结构化降级，为原生 Agent 装上生产级“安全气囊”。

---

## 一、 承前启后与痛点剖析

在 Day 18–19 中，我们掌握了原生 Function Calling 状态机与 Context Engineering。但把 Agent 推向真实生产环境时，仅靠正常路径的 `while` 循环会遇到三大致命故障：

1. **雪崩式重试与无效重试**：API 偶发 `429 RateLimit` 或 `503` 时直接崩溃体验极差；但若对 `400 Bad Request`（如 Schema 非法）也盲目重试，只会白白浪费时间与配额；若不加随机抖动（Jitter），多并发同时退避重连还会制造“惊群效应”。
2. **工具报错炸穿主循环**：工具内部抛出 `ZeroDivisionError`、`KeyError` 或模型幻觉传错参数时，如果直接 `raise` 出去，整条诊断链路直接中断，模型连“换个参数重试”或“降级总结”的机会都没有。
3. **失控的死循环账单**：当模型陷入“反复调用同一工具却无法收敛”的死循环时，如果没有硬性的 **步数上限（`max_steps`）** 与 **累计 Token 预算上限（`max_total_tokens`）** 熔断，单次请求就能烧掉成百上千次调用预算。

---

## 二、 今日主题与核心目标

- **主题**：Agent 容错与运行时熔断护栏（Fault Tolerance & Runtime Guardrails）
- **核心目标**：
  1. 基于 `tenacity` 实现区分**暂态故障 vs 致命故障**的指数退避抖动重试包装器（`call_llm_with_retry`）；
  2. 实现**工具安全沙箱与结构化降级执行器**（`execute_tool_with_fallback`），将一切工具异常收敛为标准 JSON 错误契约反馈给模型；
  3. 构建带 **`max_steps` + `max_total_tokens` 双重熔断护栏** 的原生 Agent 调度闭环（`run_guarded_agent_loop`），输出强类型 `AgentRunResult`。

---

## 三、 精选参考资源（≤3 条）

1. **Tenacity Official Documentation**：<https://tenacity.readthedocs.io/en/latest/>
2. **OpenAI API Error Codes & Rate Limit Best Practices**：<https://platform.openai.com/docs/guides/rate-limits>
3. **Anthropic: Building Effective Agents (Guardrails & Stop Conditions)**：<https://www.anthropic.com/engineering/building-effective-agents>

---

## 四、 时间规划（提前预习 + 实操 ~2 小时，纯编码 ~90 分钟）

- **提前预习（15~25 分钟）**：
  - 区分哪些错误属于 **Transient（暂态可重试，如 429/503/超时）**，哪些属于 **Fatal（不可重试，如 400/鉴权失败）**；
  - 思考为什么指数退避必须叠加随机抖动（Exponential Backoff with Jitter），以及为什么 Token 预算熔断应当在每次 LLM 返回后累计真实消耗。
- **集中实操（总 ~2 小时，纯编码+调试 ~90 分钟）**：
  - 环境就绪（10min）→ 3 个紧凑关卡手撕（70min）：
    - 【关卡 1】：实现 `call_llm_with_retry`；
    - 【关卡 2】：实现 `execute_tool_with_fallback`；
    - 【关卡 3】：实现 `run_guarded_agent_loop`；
  - `uv run` 验收与复盘（15min）。

---

## 五、 今日动手清单（Checklist）

- [ ] **必做**：实现 `call_llm_with_retry`，仅对 `TransientLLMError` 执行指数退避+抖动重试，遇到 `FatalLLMError` 立即快速失败（Fail-Fast）；
- [ ] **必做**：实现 `execute_tool_with_fallback`，拦截未知工具与执行异常，返回统一结构化降级 JSON（含 `ok: False`、`error_type`、`message`、`hint`）；
- [ ] **必做**：实现 `run_guarded_agent_loop`，串联重试、工具降级与 `max_steps` / `max_total_tokens` 熔断护栏，返回 `AgentRunResult`；
- [ ] **进阶（读懂即可）**：思考生产环境下如何把 `AgentRunResult.stop_reason` 接入监控告警（第 4 周可观测性前置）。

---

## 六、 量化验收标准

在终端执行：
```powershell
uv run python learning/Daily/Day-20-容错与运行时熔断/day20.py
```
**判定标准**：
1. 关卡 1 在模拟“前 2 次 429 限流、第 3 次成功”场景下自动退避恢复；在模拟 `FatalLLMError` 时 **1 次都不重试** 直接抛出；
2. 关卡 2 面对未知工具名和内部异常的工具时，不崩溃并输出合法 JSON 降级体；
3. 关卡 3 跑通 4 组端到端防护用例（含工具自愈成功、步数熔断 `halted_max_steps`、Token 预算熔断 `halted_token_budget`、致命异常 `failed`），终端打印：
   `🎉 [PASSED]: Day 20 关卡全通！Agent 容错与运行时熔断护栏闭环通关！`

---

## 七、 阶段里程碑倒计时与前置物料预警

- **第 3 周里程碑**：搭建「ISP 研究助手」，并将 1 个本地查询工具封装为最小可运行 **MCP Server** 跑通调用（Day 21）；
- **距离本周里程碑日还差**：**1 个学习日**；
- **前置物料预警**：Day 20–21 均使用本地环境，无需额外外部物料；下一个需提前准备的云端物料为 **Day 27 的 Langfuse Cloud 免费版 API Key**。
