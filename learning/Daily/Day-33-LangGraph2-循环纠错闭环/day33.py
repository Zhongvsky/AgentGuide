"""
Day 33: LangGraph ②：循环纠错闭环（ToolNode + 回边 + 熔断护栏）
================================================================
本脚本为 Day 33 的闯关代码骨架（零剧透纯契约版）。
请根据各关卡的函数签名、I/O 契约与验收标准，独立完成代码实现：
1. 关卡 1：实现 make_agent_node（Agent 推理决策节点工厂，增量消息与步数推进）
2. 关卡 2：实现 route_after_agent（带 max_steps 熔断优先级的条件路由）
3. 关卡 3：实现 build_self_correcting_tool_graph（装配 agent ⇄ tools 纠错循环图）

【闯关打靶规则】：
- 骨架仅提供业务目标与 I/O 契约，不剧透具体实现步骤；
- 实现完成后删除对应的 raise NotImplementedError 行，运行脚本逐关验收；
- 如遇卡壳超过 20 分钟，可展开文末折叠区 `# region 🙈 官方参考实现` 对照思路。
"""

import copy
import sys
from typing import Annotated, Any, Callable, Dict, List, Literal, TypedDict

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langchain_core.tools import BaseTool, tool
from langgraph.graph import END, StateGraph, START
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode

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
# 0. 状态契约、确定性 ISP 工具集与模拟 LLM（开箱即用）
# ==========================================

VALID_CHIPS = {"SA8155", "SA8295", "SM8650"}


class ToolAgentState(TypedDict, total=False):
    """循环纠错 Tool Agent 的共享状态契约（add_messages 为内置消息归约器）。"""

    messages: Annotated[List[BaseMessage], add_messages]
    steps: int
    max_steps: int
    halted: bool


AgentRoute = Literal["tools", "halt", "__end__"]
LLMCallable = Callable[[List[BaseMessage]], AIMessage]


@tool
def calc_halo_score(chip: str, edge_gain: float) -> str:
    """计算指定芯片平台在给定边缘增益下的 Halo 风险评分（仅用于离线模拟验证）。"""
    chip_norm = chip.upper().strip()
    if chip_norm not in VALID_CHIPS:
        raise ValueError(
            f"不支持的芯片平台 '{chip}'，合法取值仅限: {sorted(VALID_CHIPS)}"
        )
    if edge_gain <= 0 or edge_gain > 10.0:
        raise ValueError(f"edge_gain={edge_gain} 越界，合法范围必须是 (0, 10.0]")
    risk = round(edge_gain * 1.35, 2)
    level = "HIGH" if risk >= 6.0 else "NORMAL"
    return f"chip={chip_norm}, edge_gain={edge_gain}, halo_risk={risk}, level={level}"


ISP_TOOLS: List[BaseTool] = [calc_halo_score]


def halt_node(state: ToolAgentState) -> Dict[str, Any]:
    """预置熔断兜底节点（开箱即用）。"""
    steps = state.get("steps", 0)
    max_steps = state.get("max_steps", 4)
    return {
        "halted": True,
        "messages": [
            AIMessage(
                content=(
                    f"【熔断终止】已达到最大推理步数上限 (steps={steps}, max_steps={max_steps})，"
                    "为防止无效重试死循环，已停止工具调用并转交人工排查。"
                )
            )
        ],
    }


# ==========================================
# 关卡 1：Agent 推理节点工厂（纯契约）
# ==========================================


def make_agent_node(llm_fn: LLMCallable) -> Callable[[ToolAgentState], Dict[str, Any]]:
    """
    【关卡 1】：构建并返回 Agent 推理节点函数。

    业务目标：
        将可替换的模型调用函数包装为 LangGraph 节点，每次执行时基于当前完整消息历史
        产出一条新的模型响应消息，并将已执行推理步数加 1。

    输入/输出契约：
        - llm_fn: 接收当前消息列表 List[BaseMessage]、返回一个 AIMessage 的可调用对象；
        - 返回的节点函数接收 ToolAgentState，返回**仅包含** {"messages", "steps"}
          这两个键的局部更新字典：
            - "messages": 仅包含本次新产出 AIMessage 的单元素列表（交由归约器追加）；
            - "steps": (state 中既有 steps，缺失时视为 0) + 1。

    边界与约束：
        - 绝不能原地修改传入的 state 或 state["messages"]；
        - 若 state 中缺少 "messages"，应以空列表传给 llm_fn。
    """
    # TODO: 实现 make_agent_node 节点工厂契约

    def _inference(state: ToolAgentState):
        messages = state.get("messages", [])
        steps = state.get("steps", 0)
        ai_message = llm_fn(messages)
        return {"messages": [ai_message], "steps": steps + 1}

    return _inference


# ==========================================
# 关卡 2：带步数熔断的条件路由（纯契约）
# ==========================================


def route_after_agent(state: ToolAgentState) -> AgentRoute:
    """
    【关卡 2】：实现 Agent 执行完成后的条件路由（集成 max_steps 熔断）。

    业务目标：
        在“调用工具继续循环”和“正常结束”之外引入运行时步数熔断护栏，
        防止模型因持续传错参数或幻觉陷入无限重试环。

    路由契约与优先级：
        1. 若 messages 缺失或为空：返回 END（即 "__end__"）；
        2. 读取最新一条消息：若该消息包含非空的 tool_calls 属性：
           - 若当前 steps（缺失时视为 0） >= max_steps（缺失时视为 4）：
             必须优先返回 "halt"（熔断抢占工具调用）；
           - 否则返回 "tools"；
        3. 若最新消息不包含非空 tool_calls：返回 END（即 "__end__"）。

    约束：
        - 纯只读决策函数，绝不修改 state。
    """
    # TODO: 实现 route_after_agent 条件路由契约

    messages = state.get("messages", [])
    if not messages:
        return "__end__"

    msg_latest = messages[-1]
    if getattr(msg_latest, "tool_calls", None):
        if state.get("steps", 0) >= state.get("max_steps", 4):
            return "halt"
        else:
            return "tools"
    else:
        return "__end__"


# ==========================================
# 关卡 3：装配 agent ⇄ tools 循环纠错图（纯契约）
# ==========================================


def build_self_correcting_tool_graph(
    llm_fn: LLMCallable,
    tools: List[BaseTool],
) -> Any:
    """
    【关卡 3】：装配并编译带工具错误自愈与步数熔断的循环状态图。

    拓扑契约（节点名必须严格一致，共 3 个业务节点）：
        - "agent" : 由 make_agent_node(llm_fn) 生成的推理节点
        - "tools" : 工具执行节点，且必须具备**异常安全捕获回流**能力——
                    当工具抛出异常（如 ValueError）时不得中断整张图，
                    而应把错误包装为 ToolMessage（status="error"）写回消息历史，
                    以便 agent 在下一轮观察错误并修正参数重试
        - "halt"  : 预置的 halt_node

    边与循环契约：
        - 入口边：起始锚点 -> "agent"；
        - 条件分流：从 "agent" 出发，依据 route_after_agent 分别路由至
          "tools"、"halt" 或结束锚点（END）；
        - 静态回边："tools" -> "agent"（形成纠错循环环）；
        - 收尾边："halt" -> 结束锚点（END）。

    输入/输出契约：
        - llm_fn: 注入的模型推理函数；
        - tools: 可供调用的工具列表；
        - 返回: 已编译的可执行图对象（支持 .invoke(initial_state) 与 .get_graph().draw_mermaid()）。
    """
    # TODO: 实现 build_self_correcting_tool_graph 循环图装配与编译契约

    builder = StateGraph(ToolAgentState)

    agent_node = make_agent_node(llm_fn)
    tools_node = ToolNode(tools, handle_tool_errors=True)

    builder.add_node("agent", agent_node)
    builder.add_node("tools", tools_node)
    builder.add_node("halt", halt_node)

    builder.add_edge(START, "agent")
    builder.add_conditional_edges(
        source="agent",
        path=route_after_agent,
        path_map={"tools": "tools", "halt": "halt", "__end__": END},
    )
    builder.add_edge("tools", "agent")
    builder.add_edge("halt", END)

    graph = builder.compile()

    return graph


# ==========================================
# 确定性模拟 LLM 场景与验收套具（开箱即用）
# ==========================================


def make_normal_llm() -> LLMCallable:
    """场景 A：首轮直接传对参数调用 calc_halo_score，次轮总结返回。"""

    def _llm(messages: List[BaseMessage]) -> AIMessage:
        has_tool_result = any(isinstance(m, ToolMessage) for m in messages)
        if not has_tool_result:
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "calc_halo_score",
                        "args": {"chip": "SA8155", "edge_gain": 5.0},
                        "id": "call_ok_1",
                    }
                ],
            )
        last_tool = [m for m in messages if isinstance(m, ToolMessage)][-1]
        return AIMessage(content=f"诊断完成，工具实测：{last_tool.content}")

    return _llm


def make_self_correcting_llm() -> LLMCallable:
    """场景 B：首轮传错参数触发 ValueError -> 观察 error ToolMessage -> 次轮纠错成功。"""

    def _llm(messages: List[BaseMessage]) -> AIMessage:
        tool_msgs = [m for m in messages if isinstance(m, ToolMessage)]
        if len(tool_msgs) == 0:
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "calc_halo_score",
                        "args": {"chip": "SA9999", "edge_gain": -2.0},
                        "id": "call_bad_1",
                    }
                ],
            )
        if len(tool_msgs) == 1 and getattr(tool_msgs[0], "status", "") == "error":
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "calc_halo_score",
                        "args": {"chip": "SA8295", "edge_gain": 6.0},
                        "id": "call_fixed_2",
                    }
                ],
            )
        return AIMessage(content=f"已自动纠错重试并完成诊断：{tool_msgs[-1].content}")

    return _llm


def make_infinite_retry_llm() -> LLMCallable:
    """场景 C：顽固死循环模型，一直传错参数，测试 max_steps 熔断护栏。"""
    counter = {"n": 0}

    def _llm(messages: List[BaseMessage]) -> AIMessage:
        counter["n"] += 1
        return AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "calc_halo_score",
                    "args": {"chip": "BAD_CHIP", "edge_gain": -1.0},
                    "id": f"call_loop_{counter['n']}",
                }
            ],
        )

    return _llm


def run_level_1_tests() -> None:
    print("▶ [关卡 1] 校验 make_agent_node...")
    fake_ai = AIMessage(content="hello from fake llm")
    seen_counts: List[int] = []

    def stub_llm(msgs: List[BaseMessage]) -> AIMessage:
        seen_counts.append(len(msgs))
        return fake_ai

    agent_node = make_agent_node(stub_llm)
    state_in: ToolAgentState = {"messages": [HumanMessage(content="hi")], "steps": 2}
    state_snap = copy.deepcopy(state_in)
    delta = agent_node(state_in)
    assert set(delta.keys()) == {
        "messages",
        "steps",
    }, f"应仅返回 {{'messages', 'steps'}}，实际: {set(delta.keys())}"
    assert delta["messages"] == [fake_ai], f"messages 增量异常: {delta['messages']}"
    assert delta["steps"] == 3, f"steps 应递增为 3，实际: {delta['steps']}"
    assert seen_counts == [1], f"传入 llm_fn 的消息数应为 1，实际: {seen_counts}"
    assert state_in == state_snap, "make_agent_node 不可原地修改入参 state！"

    delta_empty = agent_node({})
    assert (
        delta_empty["steps"] == 1 and seen_counts[-1] == 0
    ), "缺失 messages/steps 时兜底异常！"
    print("  ✅ 关卡 1 通过！Agent 节点增量更新与不可变契约达标。")


def run_level_2_tests() -> None:
    print("▶ [关卡 2] 校验 route_after_agent...")
    ai_with_call = AIMessage(
        content="",
        tool_calls=[
            {
                "name": "calc_halo_score",
                "args": {"chip": "SA8155", "edge_gain": 2.0},
                "id": "c1",
            }
        ],
    )
    ai_plain = AIMessage(content="done")
    cases = [
        ({}, END),
        ({"messages": []}, END),
        ({"messages": [ai_plain], "steps": 1, "max_steps": 4}, END),
        ({"messages": [ai_with_call], "steps": 1, "max_steps": 4}, "tools"),
        ({"messages": [ai_with_call], "steps": 3, "max_steps": 4}, "tools"),
        ({"messages": [ai_with_call], "steps": 4, "max_steps": 4}, "halt"),
        ({"messages": [ai_with_call], "steps": 5, "max_steps": 4}, "halt"),
        ({"messages": [ai_with_call], "steps": 4}, "halt"),  # max_steps 缺失默认 4
        ({"messages": [ai_with_call]}, "tools"),  # steps 缺失默认 0, max_steps 默认 4
    ]
    for inp, expected in cases:
        snap = copy.deepcopy(inp)
        got = route_after_agent(inp)  # type: ignore[arg-type]
        assert got == expected, f"route_after_agent({inp}) 期望 {expected}，实际 {got}"
        assert inp == snap, "route_after_agent 不可修改 state！"
    print("  ✅ 关卡 2 通过！工具路由与 max_steps 熔断优先级达标。")


def run_level_3_tests() -> None:
    print("▶ [关卡 3] 校验 build_self_correcting_tool_graph 三大端到端场景...")

    # 场景 A：正常单轮工具调用
    app_ok = build_self_correcting_tool_graph(make_normal_llm(), ISP_TOOLS)
    res_ok = app_ok.invoke(
        {
            "messages": [HumanMessage(content="评估 SA8155 增益 5.0 的 Halo 风险")],
            "steps": 0,
            "max_steps": 4,
            "halted": False,
        }
    )
    assert res_ok["halted"] is False, "场景 A 不应触发熔断！"
    assert res_ok["steps"] == 2, f"场景 A 期望 steps=2，实际 {res_ok['steps']}"
    assert (
        "halo_risk=6.75" in res_ok["messages"][-1].content
    ), f"场景 A 输出异常: {res_ok['messages'][-1].content}"

    # 场景 B：首轮参数错误 -> ToolMessage(status='error') 回流 -> 次轮自愈成功
    app_fix = build_self_correcting_tool_graph(make_self_correcting_llm(), ISP_TOOLS)
    res_fix = app_fix.invoke(
        {
            "messages": [HumanMessage(content="帮我核验 SA8295 增益 6.0")],
            "steps": 0,
            "max_steps": 4,
            "halted": False,
        }
    )
    tool_msgs_b = [m for m in res_fix["messages"] if isinstance(m, ToolMessage)]
    assert res_fix["halted"] is False, "场景 B 自愈后不应触发熔断！"
    assert (
        res_fix["steps"] == 3
    ), f"场景 B 期望 steps=3（报错1+修正1+总结1），实际 {res_fix['steps']}"
    assert (
        len(tool_msgs_b) == 2
    ), f"场景 B 期望 2 条 ToolMessage，实际 {len(tool_msgs_b)}"
    assert (
        getattr(tool_msgs_b[0], "status", "") == "error"
    ), "首轮工具异常必须转为 status='error' 的 ToolMessage 回流！"
    assert "SA9999" in str(tool_msgs_b[0].content) or "不支持" in str(
        tool_msgs_b[0].content
    )
    assert "halo_risk=8.1" in str(
        tool_msgs_b[1].content
    ), f"次轮纠错未成功: {tool_msgs_b[1].content}"

    # 场景 C：持续错误触发 max_steps 熔断
    app_halt = build_self_correcting_tool_graph(make_infinite_retry_llm(), ISP_TOOLS)
    res_halt = app_halt.invoke(
        {
            "messages": [HumanMessage(content="不断尝试错误参数")],
            "steps": 0,
            "max_steps": 3,
            "halted": False,
        }
    )
    assert res_halt["halted"] is True, "场景 C 必须触发 halt 熔断！"
    assert (
        res_halt["steps"] == 3
    ), f"场景 C 期望在 steps=3 时熔断，实际 {res_halt['steps']}"
    assert (
        "熔断终止" in res_halt["messages"][-1].content
    ), f"场景 C 末尾缺少熔断说明: {res_halt['messages'][-1].content}"

    mermaid_src = app_fix.get_graph().draw_mermaid()
    assert (
        "agent" in mermaid_src and "tools" in mermaid_src and "halt" in mermaid_src
    ), "Mermaid 拓扑缺少关键节点！"

    print("\n--- 三大场景实测汇总 ---")
    print(f"{'场景':<18} {'steps':<6} {'halted':<7} {'工具消息数':<8} 最终输出摘要")
    print("-" * 100)
    print(
        f"{'A: 正常单轮调用':<18} {res_ok['steps']:<6} {str(res_ok['halted']):<7} {1:<8} {res_ok['messages'][-1].content}"
    )
    print(
        f"{'B: 报错自动纠错':<18} {res_fix['steps']:<6} {str(res_fix['halted']):<7} {len(tool_msgs_b):<8} {res_fix['messages'][-1].content}"
    )
    print(
        f"{'C: 死循环熔断':<18} {res_halt['steps']:<6} {str(res_halt['halted']):<7} {len([m for m in res_halt['messages'] if isinstance(m, ToolMessage)]):<8} {res_halt['messages'][-1].content}"
    )

    print("\n--- 编译后 Mermaid 拓扑 ---")
    print(mermaid_src)
    print("  ✅ 关卡 3 通过！agent ⇄ tools 循环纠错与 max_steps 熔断闭环 100% 达标。")


def main() -> None:
    try:
        run_level_1_tests()
        run_level_2_tests()
        run_level_3_tests()
        print(
            "\n🎉 [PASSED]: Day 33 关卡全通！LangGraph ToolNode 循环纠错与熔断闭环完成！"
        )
    except NotImplementedError as exc:
        print(f"\n🚧 当前进度停在待实现关卡：{exc}")
    except AssertionError as exc:
        print(f"\n❌ 验收未通过：{exc}")
        raise


if __name__ == "__main__":
    main()


# region 🙈 官方参考实现（建议卡壳20分钟或写完后再展开对照）
# def make_agent_node(llm_fn: LLMCallable) -> Callable[[ToolAgentState], Dict[str, Any]]:
#     def _agent_node(state: ToolAgentState) -> Dict[str, Any]:
#         msgs = state.get("messages") or []
#         ai_msg = llm_fn(list(msgs))
#         next_steps = int(state.get("steps", 0) or 0) + 1
#         return {
#             "messages": [ai_msg],
#             "steps": next_steps,
#         }
#
#     return _agent_node
#
#
# def route_after_agent(state: ToolAgentState) -> AgentRoute:
#     msgs = state.get("messages") or []
#     if not msgs:
#         return END
#     last_msg = msgs[-1]
#     tool_calls = getattr(last_msg, "tool_calls", None)
#     if tool_calls:
#         steps = int(state.get("steps", 0) or 0)
#         max_steps = int(state.get("max_steps", 4) or 4)
#         if steps >= max_steps:
#             return "halt"
#         return "tools"
#     return END
#
#
# def build_self_correcting_tool_graph(
#     llm_fn: LLMCallable,
#     tools: List[BaseTool],
# ) -> Any:
#     from langgraph.graph import START, StateGraph
#     from langgraph.prebuilt import ToolNode
#
#     builder = StateGraph(ToolAgentState)
#     builder.add_node("agent", make_agent_node(llm_fn))
#     builder.add_node("tools", ToolNode(tools, handle_tool_errors=True))
#     builder.add_node("halt", halt_node)
#
#     builder.add_edge(START, "agent")
#     builder.add_conditional_edges(
#         "agent",
#         route_after_agent,
#         {
#             "tools": "tools",
#             "halt": "halt",
#             END: END,
#         },
#     )
#     builder.add_edge("tools", "agent")
#     builder.add_edge("halt", END)
#     return builder.compile()
# endregion
