"""
Day 20: 第 3 周进阶 - Agent 容错与运行时熔断护栏
===================================================================
本脚本为 Day 20 的闯关代码骨架（零剧透纯契约版）。
请根据各关卡的函数签名、I/O 契约与验收标准，独立完成架构设计与代码实现：
1. 关卡 1：基于 tenacity 的暂态故障指数退避重试（call_llm_with_retry）
2. 关卡 2：工具安全沙箱与结构化降级执行器（execute_tool_with_fallback）
3. 关卡 3：带 max_steps 与 Token 预算双熔断的 Agent 循环（run_guarded_agent_loop）

【闯关打靶规则】：
- 骨架仅提供业务目标与 I/O 契约，不剧透具体实现步骤；
- 实现完成后删除对应的 raise NotImplementedError 行，运行脚本逐关验收；
- 如遇卡壳超过 20 分钟，可展开文末折叠区 `# region 🙈 官方参考实现` 对照思路。
"""

import sys
import json
from typing import Any, Callable, Dict, List, Literal, Optional
from pydantic import BaseModel, Field
from tenacity import (  # noqa: F401
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential_jitter,
)

# Windows 控制台 UTF-8 防御
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
if hasattr(sys.stderr, "reconfigure"):
    try:
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


# ==========================================
# 0. 数据契约、异常体系与离线 Mock 环境（开箱即用）
# ==========================================


class TransientLLMError(Exception):
    """暂态可重试异常（如 429 RateLimit、503 Unavailable、网络超时）"""


class FatalLLMError(Exception):
    """致命不可重试异常（如 400 Schema 非法、401 鉴权失败）"""


class MockLLMResponse(BaseModel):
    """标准化离线模拟 LLM 响应对象"""

    content: str = ""
    tool_calls: List[Dict[str, Any]] = Field(default_factory=list)
    prompt_tokens: int = 0
    completion_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


class AgentRunResult(BaseModel):
    """带运行时护栏的 Agent 单次执行结果契约"""

    status: Literal["completed", "halted_max_steps", "halted_token_budget", "failed"]
    final_answer: str
    steps_used: int
    total_tokens: int
    stop_reason: str
    messages: List[Dict[str, Any]] = Field(default_factory=list)


class ScriptedLLMClient:
    """
    确定性剧本驱动的离线模拟 LLM 客户端（无需联网，稳定复现各类生产故障）：
    每调用一次 chat_completions(...)，按剧本返回 MockLLMResponse 或抛出预设异常。
    """

    def __init__(self, script: List[Any]) -> None:
        self._script = list(script)
        self.call_count = 0

    def chat_completions(self, messages: List[Dict[str, Any]]) -> MockLLMResponse:
        idx = self.call_count
        self.call_count += 1
        step_item = self._script[idx] if idx < len(self._script) else self._script[-1]
        if isinstance(step_item, Exception):
            raise step_item
        return step_item


def tool_lookup_isp_param(module_name: str, param_name: str) -> str:
    """模拟 ISP 参数查询工具（对非法模块名抛出 ValueError 以测试降级自愈）"""
    baselines = {
        "FGF": {
            "guide_radius": {"safe_range": [2, 6], "recommended": 4},
            "edge_weight": {"safe_range": [0.1, 0.8], "recommended": 0.45},
        }
    }
    if module_name not in baselines:
        raise ValueError(
            f"未知 ISP 模块 '{module_name}'，当前仅支持: {list(baselines.keys())}"
        )
    if param_name not in baselines[module_name]:
        raise KeyError(f"模块 '{module_name}' 下不存在参数 '{param_name}'")
    return json.dumps(
        {
            "ok": True,
            "module": module_name,
            "param": param_name,
            "data": baselines[module_name][param_name],
        },
        ensure_ascii=False,
    )


TOOL_REGISTRY: Dict[str, Callable[..., str]] = {
    "lookup_isp_param": tool_lookup_isp_param,
}


# ==========================================
# 1. 关卡 1：基于 tenacity 的暂态故障指数退避重试
# ==========================================


def call_llm_with_retry(
    client: Any,
    messages: List[Dict[str, Any]],
    max_attempts: int = 3,
    initial_wait: float = 0.02,
    max_wait: float = 0.1,
) -> MockLLMResponse:
    """
    【关卡 1 契约】：调用 client.chat_completions(messages)，为暂态故障提供指数退避 + 抖动重试。

    输入契约：
    - client: 具备 chat_completions(messages) -> MockLLMResponse 方法的对象。
    - messages: 当前对话上下文列表。
    - max_attempts: 最大总尝试次数（含首次，必须 >= 1）。
    - initial_wait / max_wait: 退避等待下界与上界（秒）。

    行为与输出契约：
    - 仅当抛出 TransientLLMError 时触发重试，最多尝试 max_attempts 次；
    - 若抛出 FatalLLMError（或其他非暂态业务异常），必须立即向上抛出，绝不重试；
    - 重试耗尽仍失败时，重新抛出原始异常（reraise=True）；成功则返回 MockLLMResponse。
    """

    # TODO 1: 使用 tenacity 实现仅针对 TransientLLMError 的指数退避+抖动重试
    @retry(
        retry=retry_if_exception_type(TransientLLMError),
        stop=stop_after_attempt(max_attempts),
        wait=wait_exponential_jitter(initial_wait, max_wait),
        reraise=True,
    )
    def _invoke():
        response = client.chat_completions(messages)
        return response

    return _invoke()


# ==========================================
# 2. 关卡 2：工具安全沙箱与结构化降级执行器
# ==========================================


def execute_tool_with_fallback(
    tool_name: str,
    raw_arguments: str,
    registry: Dict[str, Callable[..., str]],
) -> str:
    """
    【关卡 2 契约】：安全调度本地工具，将所有可预见故障收敛为标准 JSON 字符串，绝不抛异常炸断循环。

    输入契约：
    - tool_name: 模型请求调用的工具名称。
    - raw_arguments: JSON 格式的参数字符串（可能存在非法 JSON 或缺少必要参数）。
    - registry: 工具名 -> 可调用函数的映射表。

    输出契约：
    - 若执行成功且返回字符串，直接返回工具结果（或合法 JSON 字符串）；
    - 若发生未注册工具、JSON 解析失败、参数签名不匹配（TypeError）或工具内部异常，
      必须捕获异常并返回包含以下键的合法 JSON 字符串：
      {"ok": False, "error_type": "<异常类别或错误码>", "message": "<错误详情>", "hint": "<给模型的修复建议>"}
    """
    # TODO 2: 实现工具安全沙箱与结构化降级
    if tool_name not in registry:
        return json.dumps(
            {
                "ok": False,
                "error_type": "non_existent_tool",
                "message": f"Tool '{tool_name}' Not Found in registry: {list(registry.keys())}",
                "hint": "Check the tool_name or registried tools.",
            },
            ensure_ascii=False,
        )

    tool = registry[tool_name]

    try:
        args = json.loads(raw_arguments)
    except Exception as e:
        return json.dumps(
            {
                "ok": False,
                "error_type": type(e).__name__,
                "message": str(e),
                "hint": "Check the raw_arguments.",
            },
            ensure_ascii=False,
        )

    try:
        tool_res = tool(**args)
    except Exception as e:
        return json.dumps(
            {
                "ok": False,
                "error_type": type(e).__name__,
                "message": str(e),
                "hint": "Check the tool inner logics.",
            },
            ensure_ascii=False,
        )

    return tool_res


# ==========================================
# 3. 关卡 3：带双熔断护栏的原生 Agent 调度闭环
# ==========================================


def run_guarded_agent_loop(
    client: Any,
    user_query: str,
    registry: Dict[str, Callable[..., str]],
    system_prompt: str = "你是严谨的 ISP 算法排障助手。",
    max_steps: int = 5,
    max_total_tokens: int = 1000,
    max_retry_attempts: int = 3,
) -> AgentRunResult:
    """
    【关卡 3 契约】：整合重试与工具降级，运行受 max_steps 与 max_total_tokens 双重护栏保护的 Agent 循环。

    行为与状态机契约：
    1. 初始化 messages（system + user），累计 steps_used=0, total_tokens=0；
    2. 每轮循环前检查步数护栏：若 steps_used >= max_steps，立即熔断返回 status="halted_max_steps"；
    3. 调用 call_llm_with_retry 获取响应，并累加 resp.total_tokens；
       - 若在重试后仍抛出 FatalLLMError / TransientLLMError，捕获并返回 status="failed"（不崩溃退出）；
    4. 检查 Token 预算护栏：若累计 total_tokens > max_total_tokens，立即熔断返回 status="halted_token_budget"；
    5. 若 resp.tool_calls 为空，说明模型给出最终答复，返回 status="completed"；
    6. 若 resp.tool_calls 非空，将带 tool_calls 的 assistant 消息追加到 messages，
       逐个通过 execute_tool_with_fallback 执行并将对应 role="tool"（含 tool_call_id）追加到 messages，进入下一轮。
    """
    # TODO 3: 实现带双重熔断护栏的 Agent 调度闭环

    messages: List[Dict] = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_query},
    ]
    step_used = 0
    total_tokens = 0
    final_answer = ""
    stop_reason = ""

    while 1:
        if step_used >= max_steps:
            status = "halted_max_steps"
            stop_reason = "step_used >= max_steps"
            break

        step_used += 1

        try:
            response = call_llm_with_retry(client, messages, max_retry_attempts)
        except (FatalLLMError, TransientLLMError) as e:
            status = "failed"
            stop_reason = f"call_llm_with_retry raise error: {str(e)}"
            break

        total_tokens += response.total_tokens
        if total_tokens > max_total_tokens:
            status = "halted_token_budget"
            stop_reason = "total_tokens > max_total_tokens"
            break

        if not response.tool_calls:
            final_answer = response.content
            status = "completed"
            stop_reason = "got final answer"
            messages.append(
                {
                    "role": "assistant",
                    "content": response.content,
                    "tool_calls": response.tool_calls,
                }
            )
            break
        else:
            messages.append(
                {
                    "role": "assistant",
                    "content": response.content,
                    "tool_calls": response.tool_calls,
                }
            )
            for tool_call in response.tool_calls:
                tool_res = execute_tool_with_fallback(
                    tool_call["function"]["name"],
                    tool_call["function"]["arguments"],
                    registry,
                )
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tool_call["id"],
                        "content": tool_res,
                    }
                )

    return AgentRunResult(
        status=status,
        final_answer=final_answer,
        steps_used=step_used,
        total_tokens=total_tokens,
        stop_reason=stop_reason,
        messages=messages,
    )


# ==========================================
# 4. 验收测试主循环（开箱即用）
# ==========================================

if __name__ == "__main__":
    print("=" * 80)
    print("【Day 20 实战】：Agent 容错与运行时熔断护栏")
    print("=" * 80)

    # ------------------------------------------
    # 测试 1：tenacity 指数退避重试（区分暂态 vs 致命）
    # ------------------------------------------
    print("\n🔍 【测试 1：暂态重试 vs 致命 Fail-Fast】")
    flaky_client = ScriptedLLMClient(
        [
            TransientLLMError("HTTP 429 Too Many Requests"),
            TransientLLMError("HTTP 503 Service Unavailable"),
            MockLLMResponse(
                content="第 3 次重试成功！", prompt_tokens=20, completion_tokens=10
            ),
        ]
    )
    resp1 = call_llm_with_retry(
        flaky_client, [{"role": "user", "content": "ping"}], max_attempts=3
    )
    assert resp1.content == "第 3 次重试成功！"
    assert (
        flaky_client.call_count == 3
    ), f"预期调用 3 次，实际 {flaky_client.call_count}"

    fatal_client = ScriptedLLMClient([FatalLLMError("HTTP 400 Invalid Schema")])
    try:
        call_llm_with_retry(
            fatal_client, [{"role": "user", "content": "ping"}], max_attempts=3
        )
        raise AssertionError("FatalLLMError 不应被吞掉")
    except FatalLLMError:
        assert (
            fatal_client.call_count == 1
        ), f"FatalLLMError 绝不能重试！实际调用 {fatal_client.call_count} 次"
    print("✅ 关卡 1 通过：暂态异常 3 次退避自愈，致命异常 0 重试快速失败")

    # ------------------------------------------
    # 测试 2：工具安全沙箱与结构化降级
    # ------------------------------------------
    print("\n" + "=" * 80)
    print("🔍 【测试 2：工具异常结构化降级】")
    ok_res = json.loads(
        execute_tool_with_fallback(
            "lookup_isp_param",
            '{"module_name": "FGF", "param_name": "guide_radius"}',
            TOOL_REGISTRY,
        )
    )
    assert ok_res["ok"] is True and ok_res["data"]["recommended"] == 4

    unknown_res = json.loads(
        execute_tool_with_fallback("non_existent_tool", "{}", TOOL_REGISTRY)
    )
    assert (
        unknown_res["ok"] is False
        and "error_type" in unknown_res
        and "hint" in unknown_res
    )

    bad_arg_res = json.loads(
        execute_tool_with_fallback(
            "lookup_isp_param",
            '{"module_name": "TMC", "param_name": "x"}',
            TOOL_REGISTRY,
        )
    )
    assert bad_arg_res["ok"] is False and "TMC" in bad_arg_res["message"]

    bad_json_res = json.loads(
        execute_tool_with_fallback("lookup_isp_param", "{not_valid_json", TOOL_REGISTRY)
    )
    assert bad_json_res["ok"] is False and "error_type" in bad_json_res
    print("✅ 关卡 2 通过：未知工具、非法 JSON 与业务异常均已收敛为标准降级 JSON")

    # ------------------------------------------
    # 测试 3：双熔断护栏与工具报错自愈闭环
    # ------------------------------------------
    print("\n" + "=" * 80)
    print("🔍 【测试 3：Agent 运行时护栏全场景验收】")

    # 场景 A：LLM 首次传错模块名 -> 收到结构化降级 JSON -> 第 2 轮改对参数自愈完成（含 1 次 429 抖动）
    self_heal_client = ScriptedLLMClient(
        [
            MockLLMResponse(
                tool_calls=[
                    {
                        "id": "call_bad",
                        "type": "function",
                        "function": {
                            "name": "lookup_isp_param",
                            "arguments": '{"module_name": "WRONG_MOD", "param_name": "guide_radius"}',
                        },
                    }
                ],
                prompt_tokens=80,
                completion_tokens=30,
            ),
            TransientLLMError("HTTP 429 transient glitch"),
            MockLLMResponse(
                tool_calls=[
                    {
                        "id": "call_good",
                        "type": "function",
                        "function": {
                            "name": "lookup_isp_param",
                            "arguments": '{"module_name": "FGF", "param_name": "guide_radius"}',
                        },
                    }
                ],
                prompt_tokens=120,
                completion_tokens=30,
            ),
            MockLLMResponse(
                content="已修正模块为 FGF，建议将 guide_radius 设为 4。",
                prompt_tokens=160,
                completion_tokens=40,
            ),
        ]
    )
    res_a = run_guarded_agent_loop(
        self_heal_client,
        "查一下 guide_radius 基线",
        TOOL_REGISTRY,
        max_steps=5,
        max_total_tokens=1000,
    )
    assert res_a.status == "completed" and res_a.steps_used == 3
    assert "FGF" in res_a.final_answer

    # 场景 B：死循环调用工具 -> 触发 max_steps 熔断
    loop_client = ScriptedLLMClient(
        [
            MockLLMResponse(
                tool_calls=[
                    {
                        "id": "call_loop",
                        "type": "function",
                        "function": {
                            "name": "lookup_isp_param",
                            "arguments": '{"module_name": "FGF", "param_name": "guide_radius"}',
                        },
                    }
                ],
                prompt_tokens=50,
                completion_tokens=20,
            )
        ]
    )
    res_b = run_guarded_agent_loop(
        loop_client, "无限循环测试", TOOL_REGISTRY, max_steps=2, max_total_tokens=5000
    )
    assert res_b.status == "halted_max_steps" and res_b.steps_used == 2

    # 场景 C：单轮 Token 暴涨 -> 触发 max_total_tokens 预算熔断
    heavy_client = ScriptedLLMClient(
        [
            MockLLMResponse(
                tool_calls=[
                    {
                        "id": "call_heavy",
                        "type": "function",
                        "function": {
                            "name": "lookup_isp_param",
                            "arguments": '{"module_name": "FGF", "param_name": "edge_weight"}',
                        },
                    }
                ],
                prompt_tokens=450,
                completion_tokens=150,
            )
        ]
    )
    res_c = run_guarded_agent_loop(
        heavy_client,
        "高 Token 预算熔断测试",
        TOOL_REGISTRY,
        max_steps=5,
        max_total_tokens=500,
    )
    assert res_c.status == "halted_token_budget" and res_c.total_tokens == 600

    # 场景 D：致命异常 -> 安全收口 status="failed"
    broken_client = ScriptedLLMClient([FatalLLMError("Invalid API Key")])
    res_d = run_guarded_agent_loop(broken_client, "鉴权失败测试", TOOL_REGISTRY)
    assert res_d.status == "failed"

    print(
        f"✅ 关卡 3 通过：自愈闭环({res_a.steps_used}步/{res_a.total_tokens}tok) + "
        f"步数熔断({res_b.status}) + 预算熔断({res_c.status}) + 致命收口({res_d.status})"
    )
    print("\n" + "=" * 80)
    print("🎉 [PASSED]: Day 20 关卡全通！Agent 容错与运行时熔断护栏闭环通关！")
    print("=" * 80)


# region 🙈 官方参考实现（建议卡壳20分钟或写完后再展开对照）
# def call_llm_with_retry(
#     client: Any,
#     messages: List[Dict[str, Any]],
#     max_attempts: int = 3,
#     initial_wait: float = 0.02,
#     max_wait: float = 0.1,
# ) -> MockLLMResponse:
#     @retry(
#         retry=retry_if_exception_type(TransientLLMError),
#         stop=stop_after_attempt(max_attempts),
#         wait=wait_exponential_jitter(initial=initial_wait, max=max_wait),
#         reraise=True,
#     )
#     def _invoke() -> MockLLMResponse:
#         return client.chat_completions(messages)
#
#     return _invoke()
#
#
# def execute_tool_with_fallback(
#     tool_name: str,
#     raw_arguments: str,
#     registry: Dict[str, Callable[..., str]],
# ) -> str:
#     if tool_name not in registry:
#         return json.dumps(
#             {
#                 "ok": False,
#                 "error_type": "UnknownToolError",
#                 "message": f"未注册的工具: {tool_name}",
#                 "hint": f"请仅从可用工具列表中选择: {list(registry.keys())}",
#             },
#             ensure_ascii=False,
#         )
#     try:
#         kwargs = json.loads(raw_arguments) if raw_arguments else {}
#         if not isinstance(kwargs, dict):
#             raise TypeError("工具参数 JSON 必须是一个对象 (dict)")
#         return registry[tool_name](**kwargs)
#     except Exception as exc:
#         return json.dumps(
#             {
#                 "ok": False,
#                 "error_type": type(exc).__name__,
#                 "message": str(exc),
#                 "hint": "请检查工具参数名、值域或格式后重试，或基于已有信息直接给出保守结论。",
#             },
#             ensure_ascii=False,
#         )
#
#
# def run_guarded_agent_loop(
#     client: Any,
#     user_query: str,
#     registry: Dict[str, Callable[..., str]],
#     system_prompt: str = "你是严谨的 ISP 算法排障助手。",
#     max_steps: int = 5,
#     max_total_tokens: int = 1000,
#     max_retry_attempts: int = 3,
# ) -> AgentRunResult:
#     messages: List[Dict[str, Any]] = [
#         {"role": "system", "content": system_prompt},
#         {"role": "user", "content": user_query},
#     ]
#     steps_used = 0
#     total_tokens = 0
#
#     while True:
#         if steps_used >= max_steps:
#             return AgentRunResult(
#                 status="halted_max_steps",
#                 final_answer="已达到最大推理步数上限，任务安全熔断。",
#                 steps_used=steps_used,
#                 total_tokens=total_tokens,
#                 stop_reason=f"steps_used ({steps_used}) >= max_steps ({max_steps})",
#                 messages=messages,
#             )
#
#         steps_used += 1
#         try:
#             resp = call_llm_with_retry(client, messages, max_attempts=max_retry_attempts)
#         except (FatalLLMError, TransientLLMError) as exc:
#             return AgentRunResult(
#                 status="failed",
#                 final_answer=f"模型调用失败并已终止: {exc}",
#                 steps_used=steps_used,
#                 total_tokens=total_tokens,
#                 stop_reason=f"{type(exc).__name__}: {exc}",
#                 messages=messages,
#             )
#
#         total_tokens += resp.total_tokens
#         if total_tokens > max_total_tokens:
#             return AgentRunResult(
#                 status="halted_token_budget",
#                 final_answer="累计 Token 消耗超出单次预算上限，任务安全熔断。",
#                 steps_used=steps_used,
#                 total_tokens=total_tokens,
#                 stop_reason=f"total_tokens ({total_tokens}) > max_total_tokens ({max_total_tokens})",
#                 messages=messages,
#             )
#
#         if not resp.tool_calls:
#             messages.append({"role": "assistant", "content": resp.content})
#             return AgentRunResult(
#                 status="completed",
#                 final_answer=resp.content,
#                 steps_used=steps_used,
#                 total_tokens=total_tokens,
#                 stop_reason="completed",
#                 messages=messages,
#             )
#
#         messages.append({"role": "assistant", "content": resp.content, "tool_calls": resp.tool_calls})
#         for tc in resp.tool_calls:
#             fn = tc["function"]
#             tool_result = execute_tool_with_fallback(fn["name"], fn.get("arguments", "{}"), registry)
#             messages.append({"role": "tool", "tool_call_id": tc["id"], "content": tool_result})
# endregion
