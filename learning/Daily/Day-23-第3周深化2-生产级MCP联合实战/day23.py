"""
Day 23: 第 3 周深化② - 生产级 MCP 联合实战（多工具 + 超时降级 + 重试 + 双熔断）
================================================================================
本脚本为 Day 23 的闯关代码骨架（零剧透纯契约版）。
请根据各关卡的函数签名、I/O 契约与验收标准，独立完成架构设计与代码实现：
1. 关卡 1：在 isp_prod_mcp_server.py 中实现只读查库工具 query_isp_bug_db
2. 关卡 2：在本文件中实现 call_mcp_tool_guarded（超时降级）与 call_openai_with_retry（tenacity 重试）
3. 关卡 3：在本文件中实现 run_prod_mcp_agent（多工具 MCP + 真实 LLM + 双熔断闭环）

【闯关打靶规则】：
- 骨架仅提供业务目标与 I/O 契约，不剧透具体实现步骤；
- 实现完成后删除对应的 raise NotImplementedError 行，运行脚本逐关验收；
- 如遇卡壳超过 20 分钟，可展开文末折叠区 `# region 🙈 官方参考实现` 对照思路。
"""

import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Literal, Optional
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from openai import (
    APIConnectionError,
    APITimeoutError,
    InternalServerError,
    OpenAI,
    RateLimitError,
)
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
# 0. 环境配置、异常体系、契约与测试脚手架（开箱即用）
# ==========================================


def get_llm_config() -> Dict[str, str]:
    """返回统一的本地/兼容模型端点配置"""
    return {
        "base_url": os.getenv("OPENAI_BASE_URL", "http://127.0.0.1:3425/v1"),
        "api_key": os.getenv("OPENAI_API_KEY", "EMPTY"),
        "model": os.getenv("MODEL_NAME", "auto/hy4flash-free"),
    }


class TransientLLMError(Exception):
    """暂态可重试异常（用于离线验证 tenacity 重试机制）"""


class FatalLLMError(Exception):
    """致命不可重试异常（如 400/401，遇到后应 0 重试立即终止）"""


TRANSIENT_LLM_EXCEPTIONS = (
    TransientLLMError,
    APITimeoutError,
    APIConnectionError,
    RateLimitError,
    InternalServerError,
)


class ProdAgentResult(BaseModel):
    """生产级多工具 MCP Agent 执行结果契约"""

    status: Literal["completed", "halted_max_steps", "halted_token_budget", "failed"]
    final_answer: str
    discovered_tools: List[str] = Field(default_factory=list)
    called_tools: List[str] = Field(default_factory=list)
    steps_used: int = 0
    total_tokens: int = 0
    stop_reason: str = ""


def normalize_sdk_message(msg: Any) -> Dict[str, Any]:
    """将 OpenAI SDK message（或兼容对象）归一化为纯 JSON 可序列化 dict（开箱即用）"""
    raw_tool_calls = getattr(msg, "tool_calls", None)
    out: Dict[str, Any] = {
        "role": "assistant",
        "content": getattr(msg, "content", None) or "",
    }
    if raw_tool_calls:
        normalized_calls = []
        for tc in raw_tool_calls:
            if isinstance(tc, dict):
                normalized_calls.append(tc)
            else:
                normalized_calls.append(
                    {
                        "id": tc.id,
                        "type": getattr(tc, "type", "function"),
                        "function": {
                            "name": tc.function.name,
                            "arguments": tc.function.arguments,
                        },
                    }
                )
        out["tool_calls"] = normalized_calls
    return out


class _MockUsage:
    def __init__(self, total_tokens: int) -> None:
        self.prompt_tokens = total_tokens // 2
        self.completion_tokens = total_tokens - self.prompt_tokens
        self.total_tokens = total_tokens


class _MockFunc:
    def __init__(self, name: str, arguments: str) -> None:
        self.name = name
        self.arguments = arguments


class _MockToolCall:
    def __init__(self, cid: str, name: str, arguments: str) -> None:
        self.id = cid
        self.type = "function"
        self.function = _MockFunc(name, arguments)


class _MockMessage:
    def __init__(
        self, content: str = "", tool_calls: Optional[List[Any]] = None
    ) -> None:
        self.content = content
        self.tool_calls = tool_calls or []


class _MockChoice:
    def __init__(self, message: _MockMessage) -> None:
        self.message = message


class _MockCompletion:
    def __init__(self, message: _MockMessage, total_tokens: int) -> None:
        self.choices = [_MockChoice(message)]
        self.usage = _MockUsage(total_tokens)


class ScriptedChatCompletions:
    """模拟 OpenAI client.chat.completions 接口，用于确定性验证 Token 熔断与工具超时自愈"""

    def __init__(self, script: List[Any]) -> None:
        self._script = list(script)
        self.call_count = 0

    def create(self, **kwargs: Any) -> Any:
        idx = self.call_count
        self.call_count += 1
        item = self._script[idx] if idx < len(self._script) else self._script[-1]
        if isinstance(item, Exception):
            raise item
        return item


class ScriptedOpenAIClient:
    """与 openai.OpenAI 兼容的离线测试替身"""

    def __init__(self, script: List[Any]) -> None:
        self.chat = type(
            "ChatNamespace", (), {"completions": ScriptedChatCompletions(script)}
        )()


# ==========================================
# 1. 关卡 2：MCP 工具超时降级与 LLM 暂态重试
# ==========================================


async def call_mcp_tool_guarded(
    session: ClientSession,
    tool_name: str,
    arguments: Dict[str, Any],
    timeout_sec: float = 1.5,
) -> str:
    """
    【关卡 2A 契约】：带异步超时边界与结构化降级的跨进程 MCP 工具调用器。

    输入契约：
    - session: 已完成 initialize() 握手的 MCP ClientSession。
    - tool_name: 目标工具名。
    - arguments: 参数字典。
    - timeout_sec: 单次跨进程工具调用允许的最大耗时（秒）。

    输出契约：
    - 正常完成时：提取并返回工具输出文本（拼接所有文本内容块）。
    - 发生超时时：绝不向上抛出未捕获异常，必须返回合法 JSON 字符串，至少包含：
      {"ok": false, "error_type": "timeout", "tool": tool_name, "message": "..."}。
    - 发生其他调用异常或工具返回 is_error 时：同样返回合法 JSON 字符串，至少包含：
      {"ok": false, "error_type": "tool_error", "tool": tool_name, "message": "..."}。
    """
    # TODO 2A: 实现带超时隔离与异常结构化降级的 MCP 工具调用封装
    try:
        res = await asyncio.wait_for(
            session.call_tool(tool_name, arguments), timeout_sec
        )
        msg_list = []
        for c in res.content:
            if getattr(c, "text", None):
                msg_list.append(c.text)
        return "\n".join(msg_list)

    except (asyncio.TimeoutError, TimeoutError) as e:
        return json.dumps(
            {
                "ok": False,
                "error_type": "timeout",
                "tool": tool_name,
                "message": str(e),
            },
            ensure_ascii=False,
        )
    except Exception as e:
        return json.dumps(
            {
                "ok": False,
                "error_type": "tool_error",
                "tool": tool_name,
                "message": str(e),
            },
            ensure_ascii=False,
        )


def call_openai_with_retry(
    llm_call_fn: Callable[[], Any],
    max_attempts: int = 3,
) -> Any:
    """
    【关卡 2B 契约】：基于 tenacity 的 LLM 暂态故障退避重试执行器。

    输入/异常契约：
    - llm_call_fn: 无参可调用对象（封装单次大模型请求），调用后返回响应对象或抛出异常。
    - max_attempts: 针对暂态异常的最大尝试总次数（含首次调用）。
    - 行为要求：
      1. 仅对 TRANSIENT_LLM_EXCEPTIONS（含 TransientLLMError、超时、连接错误、429、5xx）执行指数退避重试；
      2. 若连续失败达到 max_attempts 次，应将原始暂态异常向上抛出（不吞错）；
      3. 若遇到 FatalLLMError 或其他非暂态异常（如 400/401），必须 0 重试立即向上抛出。
    """
    # TODO 2B: 使用 tenacity 对暂态异常执行指数退避+抖动重试，对致命异常立即放行抛出

    @retry(
        retry=retry_if_exception_type(TRANSIENT_LLM_EXCEPTIONS),
        stop=stop_after_attempt(max_attempts),
        wait=wait_exponential_jitter(initial=0.2, max=5),
        reraise=True,
    )
    def _invoke():
        response = llm_call_fn()
        return response

    return _invoke()


# ==========================================
# 2. 关卡 3：多工具 MCP + 真实 LLM + 双熔断闭环
# ==========================================


async def run_prod_mcp_agent(
    client: Any,
    model: str,
    user_query: str,
    server_script: str,
    max_steps: int = 6,
    token_budget: int = 6000,
    tool_timeout_sec: float = 2.0,
) -> ProdAgentResult:
    """
    【关卡 3 契约】：生产级多工具 MCP Agent 主闭环。

    行为与状态机契约：
    1. 通过 stdio 协议拉起并连接 server_script，执行 initialize() 与 list_tools()，
       将所有发现的工具转换为 OpenAI Function Calling 的 tools 声明格式（注意 mcp v2 的 input_schema 字段）。
    2. 初始化对话消息（包含清晰的 system 提示词与 user_query）。
    3. 在循环中受 max_steps 与 token_budget 双熔断护栏约束：
       - 每轮通过 call_openai_with_retry 调用 client.chat.completions.create(model=model, messages=..., tools=..., temperature=0.0)；
       - 若 LLM 调用最终抛出异常（重试耗尽或致命错误），返回 status="failed" 的 ProdAgentResult（不崩溃）；
       - 累计本轮响应的 usage.total_tokens（注意 usage 可能为 None，需安全防御）；
         若累计 total_tokens > token_budget，立即触发预算熔断，返回 status="halted_token_budget"；
       - 通过 normalize_sdk_message 归一化回复并追加到历史；
       - 若无 tool_calls：返回 status="completed" 的 ProdAgentResult；
       - 若有 tool_calls：逐个解析 JSON 参数并调用 call_mcp_tool_guarded(..., timeout_sec=tool_timeout_sec)，
         将工具文本或降级 JSON 以 role="tool"（含 tool_call_id）追加回历史，继续下一轮。
    4. 若耗尽 max_steps 仍未给出最终回答，返回 status="halted_max_steps" 的 ProdAgentResult。
    """
    # TODO 3: 实现多工具 MCP + 真实 LLM + 重试与双熔断全栈闭环

    _tools = []
    discovered_tools = []
    called_tools = []
    server_params = StdioServerParameters(command=sys.executable, args=[server_script])
    async with stdio_client(server_params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools_result = await session.list_tools()
            for tool in tools_result.tools:
                _tools.append(
                    {
                        "type": "function",
                        "function": {
                            "name": tool.name,
                            "description": tool.description or "",
                            "parameters": tool.input_schema,
                        },
                    }
                )
                discovered_tools.append(tool.name)

            discovered_tools = list(set(discovered_tools))

            messages = [
                {"role": "system", "content": "You are a helpful isp assistant."},
                {"role": "user", "content": user_query},
            ]

            total_tokens = 0
            for step in range(max_steps):

                try:
                    response = call_openai_with_retry(
                        lambda: client.chat.completions.create(
                            model=model,
                            messages=messages,
                            tools=_tools,
                            temperature=0.0,
                        )
                    )

                    if getattr(response.usage, "total_tokens", None):
                        total_tokens += response.usage.total_tokens
                    if total_tokens > token_budget:
                        return ProdAgentResult(
                            status="halted_token_budget",
                            final_answer=f"Not get final answer within {token_budget} tokens",
                            discovered_tools=discovered_tools,
                            called_tools=called_tools,
                            steps_used=step + 1,
                            total_tokens=total_tokens,
                            stop_reason=f"total_tokens: {total_tokens} > token_budget: {token_budget}",
                        )

                    msg_assit: Dict = normalize_sdk_message(response.choices[0].message)
                    messages.append(msg_assit)

                    if "tool_calls" not in msg_assit:
                        return ProdAgentResult(
                            status="completed",
                            final_answer=msg_assit["content"],
                            discovered_tools=discovered_tools,
                            called_tools=called_tools,
                            steps_used=step + 1,
                            total_tokens=total_tokens,
                            stop_reason=f"'tool_calls' not in msg_assit",
                        )
                    else:
                        for tc in msg_assit["tool_calls"]:
                            tool_id = tc["id"]
                            tool_name = tc["function"]["name"]
                            tool_args = tc["function"]["arguments"]

                            tool_output = await call_mcp_tool_guarded(
                                session,
                                tool_name,
                                json.loads(tool_args),
                                tool_timeout_sec,
                            )

                            messages.append(
                                {
                                    "role": "tool",
                                    "tool_call_id": tool_id,
                                    "content": tool_output,
                                }
                            )
                            called_tools.append(tool_name)

                except Exception as e:
                    return ProdAgentResult(
                        status="failed",
                        final_answer="",
                        discovered_tools=discovered_tools,
                        called_tools=called_tools,
                        steps_used=step + 1,
                        total_tokens=total_tokens,
                        stop_reason=str(e),
                    )

            return ProdAgentResult(
                status="halted_max_steps",
                final_answer=f"Not get final answer within {max_steps} steps",
                discovered_tools=discovered_tools,
                called_tools=called_tools,
                steps_used=max_steps,
                total_tokens=total_tokens,
                stop_reason=f"Not get final answer within {max_steps} steps",
            )


# ==========================================
# 3. 验收测试主循环（开箱即用）
# ==========================================


async def main() -> None:
    print("=" * 80)
    print("【Day 23 实战】：第 3 周深化② - 多工具 MCP + 超时降级 + 重试 + 双熔断")
    print("=" * 80)

    server_path = str(Path(__file__).with_name("isp_prod_mcp_server.py"))

    # ------------------------------------------
    # 测试 1：关卡 1 多工具 MCP Server 发现与只读 SQLite 查库
    # ------------------------------------------
    print("\n🔍 【测试 1：关卡 1 多工具 MCP 发现 & 只读 SQLite 查库】")
    server_params = StdioServerParameters(command=sys.executable, args=[server_path])
    async with stdio_client(server_params) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            tools_resp = await session.list_tools()
            tool_names = {t.name for t in tools_resp.tools}
            print(f"   - 发现 MCP 工具: {sorted(tool_names)}")
            assert {
                "search_isp_knowledge",
                "query_isp_bug_db",
                "slow_diag_probe",
            }.issubset(tool_names), f"MCP 工具清单不完整: {tool_names}"

            ok_res = await session.call_tool(
                "query_isp_bug_db",
                arguments={
                    "sql": "SELECT id, chip, module, defect, severity FROM isp_bug_records WHERE chip='SA8155';"
                },
            )
            ok_text = "".join(getattr(c, "text", "") for c in ok_res.content)
            if ok_res.is_error or not ok_text.lstrip().startswith("{"):
                raise NotImplementedError(
                    f"【关卡 1 尚未通过】：query_isp_bug_db 未返回合法 JSON：{ok_text}"
                )
            ok_json = json.loads(ok_text)
            assert (
                ok_json.get("ok") is True and ok_json.get("row_count") >= 2
            ), f"合法查询失败: {ok_json}"
            print(f"   - 合法 SELECT 命中行数: {ok_json['row_count']}")

            bad_res = await session.call_tool(
                "query_isp_bug_db",
                arguments={"sql": "DELETE FROM isp_bug_records WHERE id=1"},
            )
            bad_text = "".join(getattr(c, "text", "") for c in bad_res.content)
            bad_json = json.loads(bad_text)
            assert bad_json.get("ok") is False, f"非法写操作未被拦截: {bad_json}"
            print(f"   - 写操作拦截响应: {bad_json['error']}")

            # 测试 2A：超时结构化降级
            print("\n" + "=" * 80)
            print("🔍 【测试 2A：关卡 2A MCP 工具异步超时结构化降级】")
            timeout_out = await call_mcp_tool_guarded(
                session=session,
                tool_name="slow_diag_probe",
                arguments={"delay_sec": 1.2},
                timeout_sec=0.25,
            )
            timeout_json = json.loads(timeout_out)
            assert (
                timeout_json.get("ok") is False
                and timeout_json.get("error_type") == "timeout"
            ), f"超时降级契约不符: {timeout_json}"
            print(f"   - 超时降级返回: {timeout_json}")
    print("✅ 关卡 1 与 关卡 2A 通过！")

    # ------------------------------------------
    # 测试 2B：tenacity 暂态重试 vs 致命 0 重试
    # ------------------------------------------
    print("\n" + "=" * 80)
    print("🔍 【测试 2B：关卡 2B tenacity 暂态退避重试 vs 致命直抛】")
    transient_attempts = {"n": 0}

    def flaky_call() -> str:
        transient_attempts["n"] += 1
        if transient_attempts["n"] < 3:
            raise TransientLLMError("429 Rate Limit 模拟限流")
        return "recovered_ok"

    assert call_openai_with_retry(flaky_call, max_attempts=3) == "recovered_ok"
    assert (
        transient_attempts["n"] == 3
    ), f"期望尝试 3 次，实际 {transient_attempts['n']}"

    fatal_attempts = {"n": 0}

    def fatal_call() -> str:
        fatal_attempts["n"] += 1
        raise FatalLLMError("401 Invalid API Key")

    try:
        call_openai_with_retry(fatal_call, max_attempts=3)
        raise AssertionError("致命异常未被抛出！")
    except FatalLLMError:
        assert (
            fatal_attempts["n"] == 1
        ), f"致命异常不应重试！实际尝试 {fatal_attempts['n']} 次"
    print("✅ 关卡 2B 通过：暂态 3 次自愈、致命 1 次快速失败")

    # ------------------------------------------
    # 测试 3A：离线确定性验收（超时自愈 + Token 预算熔断）
    # ------------------------------------------
    print("\n" + "=" * 80)
    print("🔍 【测试 3A：关卡 3 离线验证（工具超时自愈 & Token 预算熔断）】")
    timeout_heal_client = ScriptedOpenAIClient(
        [
            _MockCompletion(
                _MockMessage(
                    tool_calls=[
                        _MockToolCall(
                            "tc_slow", "slow_diag_probe", '{"delay_sec": 1.0}'
                        )
                    ]
                ),
                total_tokens=200,
            ),
            _MockCompletion(
                _MockMessage(content="探针调用超时，已安全降级并记录告警。"),
                total_tokens=180,
            ),
        ]
    )
    heal_res = await run_prod_mcp_agent(
        client=timeout_heal_client,
        model="mock",
        user_query="运行慢探针并汇报结果",
        server_script=server_path,
        max_steps=4,
        token_budget=2000,
        tool_timeout_sec=0.25,
    )
    assert (
        heal_res.status == "completed" and heal_res.total_tokens == 380
    ), f"自愈失败: {heal_res}"
    print(
        f"   - 工具超时自愈通过: status={heal_res.status}, tokens={heal_res.total_tokens}"
    )

    budget_client = ScriptedOpenAIClient(
        [
            _MockCompletion(
                _MockMessage(
                    tool_calls=[
                        _MockToolCall(
                            "tc_k1",
                            "search_isp_knowledge",
                            '{"query": "Halo", "module": "FGF"}',
                        )
                    ]
                ),
                total_tokens=600,
            ),
            _MockCompletion(
                _MockMessage(content="本轮将超出预算"),
                total_tokens=500,
            ),
        ]
    )
    budget_res = await run_prod_mcp_agent(
        client=budget_client,
        model="mock",
        user_query="查一下 Halo",
        server_script=server_path,
        max_steps=5,
        token_budget=900,
    )
    assert (
        budget_res.status == "halted_token_budget"
    ), f"未触发 Token 预算熔断: {budget_res}"
    print(
        f"   - Token 预算熔断通过: status={budget_res.status}, tokens={budget_res.total_tokens}"
    )

    # ------------------------------------------
    # 测试 3B：真实 LLM + 多工具 MCP Server 全栈闭环
    # ------------------------------------------
    print("\n" + "=" * 80)
    print("🔍 【测试 3B：关卡 3 真实 LLM + 多工具 MCP Server 联合诊断】")
    cfg = get_llm_config()
    print(f"📡 连接模型端点: {cfg['base_url']} (model={cfg['model']})")
    real_client = OpenAI(base_url=cfg["base_url"], api_key=cfg["api_key"])

    real_res = await run_prod_mcp_agent(
        client=real_client,
        model=cfg["model"],
        user_query=(
            "请使用数据库工具查询 SA8155 平台上 FGF 模块的历史缺陷记录（isp_bug_records 表），"
            "并检索 ISP 知识库中 FGF Halo 的规范，最后对比历史故障参数给出明确的参数修复建议。"
        ),
        server_script=server_path,
        max_steps=6,
        token_budget=12000,
        tool_timeout_sec=5.0,
    )
    print(
        f"   - 状态: {real_res.status} | 步数: {real_res.steps_used} | Tokens: {real_res.total_tokens}"
    )
    print(f"   - 调用工具轨迹: {real_res.called_tools}")
    print(f"   - 诊断结论摘要: {real_res.final_answer[:220]}...")
    assert real_res.status == "completed", f"真实 LLM 闭环未正常完成: {real_res}"
    assert (
        "query_isp_bug_db" in real_res.called_tools
    ), "真实 LLM 应调用数据库查询工具！"
    assert (
        "search_isp_knowledge" in real_res.called_tools
    ), "真实 LLM 应调用知识库检索工具！"

    print("\n" + "=" * 80)
    print("🎉 [PASSED]: Day 23 关卡全通！第 3 周生产级 MCP + 重试 + 双熔断全栈收官！")
    print("=" * 80)


if __name__ == "__main__":
    asyncio.run(main())


# region 🙈 官方参考实现（建议卡壳20分钟或写完后再展开对照）
# async def call_mcp_tool_guarded(
#     session: ClientSession,
#     tool_name: str,
#     arguments: Dict[str, Any],
#     timeout_sec: float = 1.5,
# ) -> str:
#     try:
#         call_resp = await asyncio.wait_for(
#             session.call_tool(tool_name, arguments=arguments),
#             timeout=timeout_sec,
#         )
#         texts = [
#             getattr(c, "text", str(c))
#             for c in call_resp.content
#             if getattr(c, "text", None) is not None
#         ]
#         output = "\n".join(texts)
#         if getattr(call_resp, "is_error", False):
#             return json.dumps(
#                 {
#                     "ok": False,
#                     "error_type": "tool_error",
#                     "tool": tool_name,
#                     "message": output or "MCP 工具返回 is_error=True",
#                 },
#                 ensure_ascii=False,
#             )
#         return output
#     except asyncio.TimeoutError:
#         return json.dumps(
#             {
#                 "ok": False,
#                 "error_type": "timeout",
#                 "tool": tool_name,
#                 "message": f"工具 {tool_name} 调用超过 {timeout_sec}s 超时，已触发安全降级",
#             },
#             ensure_ascii=False,
#         )
#     except Exception as exc:
#         return json.dumps(
#             {
#                 "ok": False,
#                 "error_type": "tool_error",
#                 "tool": tool_name,
#                 "message": f"工具 {tool_name} 调用异常: {exc}",
#             },
#             ensure_ascii=False,
#         )
#
#
# def call_openai_with_retry(
#     llm_call_fn: Callable[[], Any],
#     max_attempts: int = 3,
# ) -> Any:
#     @retry(
#         retry=retry_if_exception_type(TRANSIENT_LLM_EXCEPTIONS),
#         stop=stop_after_attempt(max_attempts),
#         wait=wait_exponential_jitter(initial=0.1, max=1.0),
#         reraise=True,
#     )
#     def _invoke() -> Any:
#         return llm_call_fn()
#
#     return _invoke()
#
#
# async def run_prod_mcp_agent(
#     client: Any,
#     model: str,
#     user_query: str,
#     server_script: str,
#     max_steps: int = 6,
#     token_budget: int = 6000,
#     tool_timeout_sec: float = 2.0,
# ) -> ProdAgentResult:
#     server_params = StdioServerParameters(
#         command=sys.executable,
#         args=[server_script],
#     )
#     async with stdio_client(server_params) as (read_stream, write_stream):
#         async with ClientSession(read_stream, write_stream) as session:
#             await session.initialize()
#             list_resp = await session.list_tools()
#             discovered_names = [t.name for t in list_resp.tools]
#             openai_tools = [
#                 {
#                     "type": "function",
#                     "function": {
#                         "name": t.name,
#                         "description": t.description or "",
#                         "parameters": t.input_schema or {"type": "object", "properties": {}},
#                     },
#                 }
#                 for t in list_resp.tools
#             ]
#
#             messages: List[Dict[str, Any]] = [
#                 {
#                     "role": "system",
#                     "content": (
#                         "你是资深计算摄影与 ISP 诊断专家。善用 MCP 提供的知识检索与只读 SQLite 数据库工具"
#                         "（表名 isp_bug_records，列含 id, chip, module, defect, params_json, severity, root_cause）"
#                         "交叉核验历史故障与规范后给出精准结论。"
#                     ),
#                 },
#                 {"role": "user", "content": user_query},
#             ]
#             called_tools: List[str] = []
#             total_tokens = 0
#             steps_used = 0
#
#             while steps_used < max_steps:
#                 steps_used += 1
#                 try:
#                     resp = call_openai_with_retry(
#                         lambda: client.chat.completions.create(
#                             model=model,
#                             messages=messages,
#                             tools=openai_tools,
#                             temperature=0.0,
#                         ),
#                         max_attempts=3,
#                     )
#                 except Exception as exc:
#                     return ProdAgentResult(
#                         status="failed",
#                         final_answer=f"模型请求失败: {exc}",
#                         discovered_tools=discovered_names,
#                         called_tools=called_tools,
#                         steps_used=steps_used,
#                         total_tokens=total_tokens,
#                         stop_reason=f"llm_error: {exc}",
#                     )
#
#                 usage = getattr(resp, "usage", None)
#                 if usage is not None:
#                     total_tokens += getattr(usage, "total_tokens", 0) or 0
#                 if total_tokens > token_budget:
#                     return ProdAgentResult(
#                         status="halted_token_budget",
#                         final_answer="Token 消耗超出预算上限，已安全熔断停止。",
#                         discovered_tools=discovered_names,
#                         called_tools=called_tools,
#                         steps_used=steps_used,
#                         total_tokens=total_tokens,
#                         stop_reason="token_budget_exceeded",
#                     )
#
#                 raw_msg = resp.choices[0].message
#                 norm_msg = normalize_sdk_message(raw_msg)
#                 messages.append(norm_msg)
#
#                 tool_calls = norm_msg.get("tool_calls") or []
#                 if not tool_calls:
#                     return ProdAgentResult(
#                         status="completed",
#                         final_answer=norm_msg.get("content", ""),
#                         discovered_tools=discovered_names,
#                         called_tools=called_tools,
#                         steps_used=steps_used,
#                         total_tokens=total_tokens,
#                         stop_reason="completed",
#                     )
#
#                 for tc in tool_calls:
#                     fn = tc["function"]
#                     t_name = fn["name"]
#                     try:
#                         t_args = json.loads(fn.get("arguments") or "{}")
#                     except json.JSONDecodeError:
#                         t_args = {}
#                     called_tools.append(t_name)
#                     output_text = await call_mcp_tool_guarded(
#                         session=session,
#                         tool_name=t_name,
#                         arguments=t_args,
#                         timeout_sec=tool_timeout_sec,
#                     )
#                     messages.append(
#                         {
#                             "role": "tool",
#                             "tool_call_id": tc["id"],
#                             "content": output_text,
#                         }
#                     )
#
#             return ProdAgentResult(
#                 status="halted_max_steps",
#                 final_answer="达到最大推演步数限制，已安全熔断停止。",
#                 discovered_tools=discovered_names,
#                 called_tools=called_tools,
#                 steps_used=steps_used,
#                 total_tokens=total_tokens,
#                 stop_reason="max_steps_exceeded",
#             )
# endregion
