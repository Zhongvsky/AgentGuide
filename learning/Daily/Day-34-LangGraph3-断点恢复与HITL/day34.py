"""
Day 34: LangGraph ③：断点恢复与 HITL（Checkpointer + interrupt + Command）
==========================================================================
本脚本为 Day 34 的闯关代码骨架（零剧透纯契约版）。
请根据各关卡的函数签名、I/O 契约与验收标准，独立完成代码实现：
1. 关卡 1：实现 human_approval_node（低风险自动放行 + 高危调参 interrupt 人工中断与裁决解析）
2. 关卡 2：实现 build_hitl_tuning_graph（装配 4 节点审批拓扑并挂载 Checkpointer）
3. 关卡 3：实现 run_hitl_workflow（执行首轮运行 -> get_state 断点探测 -> Command 恢复闭环）

【闯关打靶规则】：
- 骨架仅提供业务目标与 I/O 契约，不剧透具体实现步骤；
- 实现完成后删除对应的 raise NotImplementedError 行，运行脚本逐关验收；
- 如遇卡壳超过 20 分钟，可展开文末折叠区 `# region 🙈 官方参考实现` 对照思路。
"""

import operator
import sys
from typing import Annotated, Any, Dict, List, Literal, Optional, TypedDict

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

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
# 0. 状态契约与预置业务节点（开箱即用）
# ==========================================

ApprovalStatus = Literal["pending", "approved", "rejected"]
RiskLevel = Literal["LOW", "HIGH"]


class TuningHITLState(TypedDict, total=False):
    """ISP 调参人工审批状态契约。"""

    ticket_id: str
    chip: str
    param_name: str
    proposed_value: float
    risk_level: RiskLevel
    approval_status: ApprovalStatus
    final_value: Optional[float]
    approval_note: str
    applied: bool
    result_summary: str
    trace: Annotated[List[str], operator.add]


def propose_tuning_node(state: TuningHITLState) -> Dict[str, Any]:
    """预置节点：依据参数名与目标值评估变更风险等级。"""
    param_name = state.get("param_name", "")
    proposed_value = float(state.get("proposed_value", 0.0))
    is_high_risk = param_name.startswith("FGF_") or abs(proposed_value) >= 5.0
    risk: RiskLevel = "HIGH" if is_high_risk else "LOW"
    return {
        "risk_level": risk,
        "approval_status": "pending",
        "applied": False,
        "trace": [f"propose:{param_name}={proposed_value}:{risk}"],
    }


def apply_tuning_node(state: TuningHITLState) -> Dict[str, Any]:
    """预置节点：将审批通过的参数值写入生效配置。"""
    chip = state.get("chip", "UNKNOWN")
    param_name = state.get("param_name", "")
    final_val = state.get("final_value")
    note = state.get("approval_note", "")
    return {
        "applied": True,
        "result_summary": f"已生效 [{chip}] {param_name}={final_val}（{note}）",
        "trace": [f"apply:{param_name}={final_val}"],
    }


def abort_tuning_node(state: TuningHITLState) -> Dict[str, Any]:
    """预置节点：审批驳回后中止变更，保持线上原配置不变。"""
    chip = state.get("chip", "UNKNOWN")
    param_name = state.get("param_name", "")
    note = state.get("approval_note", "人工驳回")
    return {
        "applied": False,
        "result_summary": f"已中止 [{chip}] {param_name} 变更（原因：{note}）",
        "trace": [f"abort:{param_name}"],
    }


# ==========================================
# 关卡 1：人工审批与 interrupt 节点（纯契约）
# ==========================================


def human_approval_node(state: TuningHITLState) -> Dict[str, Any]:
    """
    【关卡 1】：实现支持低风险自动放行与高风险 interrupt 挂起的审批节点。

    业务目标：
        - 当 risk_level == "LOW" 时无需人工介入，直接批准通过；
        - 当 risk_level == "HIGH" 时挂起等待人工工程师裁决，并在恢复后将裁决结果
          （批准原值 / 批准并覆写数值 / 驳回）写入状态增量。

    输入/输出契约：
        - LOW 风险分支返回值必须包含：
          - "approval_status": "approved"
          - "final_value": state["proposed_value"]
          - "approval_note": 非空字符串说明（如 "低风险自动放行"）
          - "trace": ["approval:auto"]
        - HIGH 风险分支挂起时向外暴露的 interrupt payload 必须为字典，且至少包含：
          - "ticket_id", "chip", "param_name", "proposed_value", "risk_level", "prompt"
        - HIGH 风险恢复后接收的人工裁决 decision 字典格式为：
          {"approved": bool, "override_value": Optional[float], "comment": str}
          对应返回增量：
          - 若 approved 为 True：
            - "approval_status": "approved"
            - "final_value": 若 decision 中 override_value 不为 None 则采用它，否则采用 proposed_value
            - "approval_note": decision 中的 comment（若为空字符串则给出默认非空说明）
            - "trace": ["approval:approved"]
          - 若 approved 为 False：
            - "approval_status": "rejected"
            - "final_value": None
            - "approval_note": decision 中的 comment（若为空字符串则给出默认说明如 "人工驳回"）
            - "trace": ["approval:rejected"]

    约束：
        - 绝不能原地修改入参 state 或 state["trace"]。
    """
    # TODO: 实现 human_approval_node 人工审批与中断契约

    risk_level = state.get("risk_level", "HIGH").upper()
    if risk_level == "LOW":
        return {
            "approval_status": "approved",
            "final_value": state.get("proposed_value"),
            "approval_note": "低风险自动放行",
            "trace": ["approval:auto"],
        }
    elif risk_level == "HIGH":
        payload = {
            "ticket_id": state.get("ticket_id"),
            "chip": state.get("chip"),
            "param_name": state.get("param_name"),
            "proposed_value": state.get("proposed_value"),
            "risk_level": state.get("risk_level"),
            "prompt": f"ticket_id={state.get("ticket_id")},  chip={state.get("chip")},  param_name={state.get("param_name")},  proposed_value={state.get("proposed_value")},  trigger high-risk mannual approval.",
        }
        decision = interrupt(payload)

        if decision.get("approved"):
            return {
                "approval_status": "approved",
                "final_value": (
                    decision.get("override_value")
                    if decision.get("override_value") is not None
                    else state.get("proposed_value")
                ),
                "approval_note": (decision.get("comment") or "审批通过放行").strip(),
                "trace": ["approval:approved"],
            }
        else:
            return {
                "approval_status": "rejected",
                "final_value": None,
                "approval_note": (decision.get("comment") or "人工驳回").strip(),
                "trace": ["approval:rejected"],
            }


# ==========================================
# 关卡 2：装配带 Checkpointer 的 HITL 状态图（纯契约）
# ==========================================


def build_hitl_tuning_graph(checkpointer: BaseCheckpointSaver) -> Any:
    """
    【关卡 2】：装配并编译带持久化 Checkpointer 的 4 节点 HITL 调参审批图。

    拓扑契约（节点名必须严格一致，共 4 个业务节点）：
        - "propose"  : 预置的 propose_tuning_node
        - "approval" : 关卡 1 实现的 human_approval_node
        - "apply"    : 预置的 apply_tuning_node
        - "abort"    : 预置的 abort_tuning_node

    边与路由契约：
        - START -> "propose" -> "approval"
        - 从 "approval" 出发按审批结果条件分流：
          - approval_status == "approved" -> "apply"
          - 其余情况 -> "abort"
        - "apply" -> END，"abort" -> END

    输入/输出契约：
        - checkpointer: LangGraph Checkpointer 实例（如 InMemorySaver）
        - 返回: 绑定了该 checkpointer 的已编译图对象
          （支持 .invoke(..., config)、.get_state(config) 与 .get_graph().draw_mermaid()）。
    """
    # TODO: 实现 build_hitl_tuning_graph 装配与持久化编译契约

    builder = StateGraph(TuningHITLState)

    builder.add_node("propose", propose_tuning_node)
    builder.add_node("approval", human_approval_node)
    builder.add_node("apply", apply_tuning_node)
    builder.add_node("abort", abort_tuning_node)

    builder.add_edge(START, "propose")
    builder.add_edge("propose", "approval")
    builder.add_conditional_edges(
        "approval",
        lambda state: (
            "approved" if state.get("approval_status") == "approved" else "others"
        ),
        {"approved": "apply", "others": "abort"},
    )
    builder.add_edge("apply", END)
    builder.add_edge("abort", END)

    graph = builder.compile(checkpointer)

    return graph


# ==========================================
# 关卡 3：断点探测与 Command 恢复驱动器（纯契约）
# ==========================================


def run_hitl_workflow(
    app: Any,
    thread_id: str,
    initial_state: TuningHITLState,
    human_decision: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    【关卡 3】：基于 thread_id 执行图、探测 Checkpointer 中断状态并按需恢复。

    业务目标：
        模拟真实服务端“首次请求触发 -> 检查是否暂停待审 -> 收到人工裁决后恢复执行”的完整闭环。

    输入契约：
        - app: 已绑定 Checkpointer 编译的图对象；
        - thread_id: 会话线程唯一标识（用于组装 {"configurable": {"thread_id": thread_id}}）；
        - initial_state: 初始工单状态；
        - human_decision: 可选的人工裁决字典；若为 None 且图在审批处暂停，则仅停留在挂起态返回现场。

    输出字典契约（必须包含以下 4 个键）：
        - "paused": bool，首轮 invoke 结束后图是否处于等待人工恢复的暂停状态；
        - "interrupt_payload": 若曾暂停，则为 interrupt 暴露的字典 payload；若未暂停则为 None；
        - "next_nodes": tuple，全部执行结束（或仅首轮暂停未传 human_decision）后
                        通过 get_state(config).next 获取的待执行节点元组；
        - "final_state": dict，最终（或当前暂停时刻）图状态结果。

    边界与约束：
        - 首轮未触发暂停时（如 LOW 风险），绝不能误发恢复指令；
        - 首轮触发暂停且 human_decision 不为 None 时，必须基于同一个 thread_id
          发送恢复指令跑完剩余节点，使返回的 next_nodes 为空元组 ()。
    """
    # TODO: 实现 run_hitl_workflow 断点探测与恢复驱动契约

    config = {"configurable": {"thread_id": thread_id}}
    paused = False
    interrupt_payload = None

    state = app.invoke(initial_state, config)

    if state.get("__interrupt__"):
        paused = True
        interrupt_payload = state.get("__interrupt__")[0].value
        if human_decision is not None:
            state = app.invoke(Command(resume=human_decision), config)

    return {
        "paused": paused,
        "interrupt_payload": interrupt_payload,
        "next_nodes": app.get_state(config).next,
        "final_state": state,
    }


# ==========================================
# 自动化验收测试套具（开箱即用）
# ==========================================


def _make_single_approval_app() -> Any:
    """为关卡 1 提供独立的单节点可中断测试外壳。"""
    g = StateGraph(TuningHITLState)
    g.add_node("approval", human_approval_node)
    g.add_edge(START, "approval")
    g.add_edge("approval", END)
    return g.compile(checkpointer=InMemorySaver())


def run_level_1_tests() -> None:
    print("▶ [关卡 1] 校验 human_approval_node...")
    app = _make_single_approval_app()

    # 1) LOW 风险自动放行
    cfg_low = {"configurable": {"thread_id": "lvl1-low"}}
    res_low = app.invoke(
        {
            "ticket_id": "T-1",
            "chip": "SA8155",
            "param_name": "AWB_GAIN_R",
            "proposed_value": 1.25,
            "risk_level": "LOW",
            "trace": [],
        },
        cfg_low,
    )
    assert res_low.get("__interrupt__") is None, "LOW 风险不应触发 interrupt！"
    assert res_low["approval_status"] == "approved"
    assert res_low["final_value"] == 1.25
    assert bool(res_low.get("approval_note"))
    assert res_low["trace"] == ["approval:auto"]

    # 2) HIGH 风险挂起 + 人工改值批准
    cfg_high = {"configurable": {"thread_id": "lvl1-high"}}
    paused_res = app.invoke(
        {
            "ticket_id": "T-2",
            "chip": "SA8295",
            "param_name": "FGF_HALO_SUPPRESS",
            "proposed_value": 8.5,
            "risk_level": "HIGH",
            "trace": [],
        },
        cfg_high,
    )
    intr_list = paused_res.get("__interrupt__")
    assert intr_list and len(intr_list) == 1, "HIGH 风险必须触发 interrupt！"
    payload = intr_list[0].value
    for k in (
        "ticket_id",
        "chip",
        "param_name",
        "proposed_value",
        "risk_level",
        "prompt",
    ):
        assert k in payload, f"interrupt payload 缺少字段 '{k}': {payload}"

    res_approved = app.invoke(
        Command(
            resume={
                "approved": True,
                "override_value": 6.2,
                "comment": "微调为 6.2 稳妥",
            }
        ),
        cfg_high,
    )
    assert res_approved["approval_status"] == "approved"
    assert (
        res_approved["final_value"] == 6.2
    ), f"应采用 override_value=6.2，实际: {res_approved['final_value']}"
    assert "6.2" in res_approved["approval_note"]
    assert res_approved["trace"] == ["approval:approved"]

    # 3) HIGH 风险挂起 + 人工驳回
    cfg_rej = {"configurable": {"thread_id": "lvl1-rej"}}
    app.invoke(
        {
            "ticket_id": "T-3",
            "chip": "SM8650",
            "param_name": "FGF_EDGE_TH",
            "proposed_value": 9.0,
            "risk_level": "HIGH",
            "trace": [],
        },
        cfg_rej,
    )
    res_rej = app.invoke(
        Command(
            resume={
                "approved": False,
                "override_value": None,
                "comment": "过高易伤细节",
            }
        ),
        cfg_rej,
    )
    assert res_rej["approval_status"] == "rejected"
    assert res_rej["final_value"] is None
    assert res_rej["trace"] == ["approval:rejected"]
    print("  ✅ 关卡 1 通过！LOW 自动放行与 HIGH interrupt 挂起/改值/驳回达标。")


def run_level_2_tests() -> None:
    print("▶ [关卡 2] 校验 build_hitl_tuning_graph...")
    saver = InMemorySaver()
    app = build_hitl_tuning_graph(saver)
    mermaid_src = app.get_graph().draw_mermaid()
    for node_name in ("propose", "approval", "apply", "abort"):
        assert node_name in mermaid_src, f"Mermaid 拓扑缺少节点 '{node_name}'！"

    # 用最小调用核实路由分流
    res_low = app.invoke(
        {
            "ticket_id": "T-L2-1",
            "chip": "SA8155",
            "param_name": "AWB_OFFSET",
            "proposed_value": 1.1,
            "trace": [],
        },
        {"configurable": {"thread_id": "lvl2-low"}},
    )
    assert res_low["applied"] is True and "已生效" in res_low["result_summary"]
    assert res_low["trace"][-1].startswith("apply:")
    print("  ✅ 关卡 2 通过！4 节点 HITL 拓扑装配与 Checkpointer 挂载达标。")


def run_level_3_tests() -> None:
    print("▶ [关卡 3] 校验 run_hitl_workflow 四大端到端场景...")
    saver = InMemorySaver()
    app = build_hitl_tuning_graph(saver)

    # 场景 A：LOW 风险直接放行
    out_a = run_hitl_workflow(
        app,
        thread_id="thread-a-low",
        initial_state={
            "ticket_id": "ISP-201",
            "chip": "SA8155",
            "param_name": "CCM_SAT",
            "proposed_value": 1.08,
            "trace": [],
        },
        human_decision={
            "approved": False,
            "override_value": None,
            "comment": "不应被用到",
        },
    )
    assert out_a["paused"] is False and out_a["interrupt_payload"] is None
    assert out_a["next_nodes"] == ()
    assert out_a["final_state"]["applied"] is True

    # 场景 B：HIGH 风险挂起 -> 人工微调数值批准恢复
    out_b = run_hitl_workflow(
        app,
        thread_id="thread-b-override",
        initial_state={
            "ticket_id": "ISP-202",
            "chip": "SA8295",
            "param_name": "FGF_HALO_SUPPRESS",
            "proposed_value": 8.0,
            "trace": [],
        },
        human_decision={
            "approved": True,
            "override_value": 5.5,
            "comment": "实测 5.5 兼顾抑光晕与锐度",
        },
    )
    assert (
        out_b["paused"] is True
        and out_b["interrupt_payload"]["param_name"] == "FGF_HALO_SUPPRESS"
    )
    assert out_b["next_nodes"] == ()
    assert out_b["final_state"]["applied"] is True
    assert out_b["final_state"]["final_value"] == 5.5

    # 场景 C：HIGH 风险挂起 -> 人工驳回走向 abort
    out_c = run_hitl_workflow(
        app,
        thread_id="thread-c-reject",
        initial_state={
            "ticket_id": "ISP-203",
            "chip": "SM8650",
            "param_name": "TMC_STRENGTH",
            "proposed_value": 9.5,
            "trace": [],
        },
        human_decision={
            "approved": False,
            "override_value": None,
            "comment": "夜间高光易发灰，驳回",
        },
    )
    assert out_c["paused"] is True
    assert out_c["next_nodes"] == ()
    assert out_c["final_state"]["applied"] is False
    assert out_c["final_state"]["trace"][-1].startswith("abort:")

    # 场景 D：双 thread_id 并发隔离（thread-d1 先挂起，thread-d2 跑完，thread-d1 再恢复）
    paused_d1 = run_hitl_workflow(
        app,
        thread_id="thread-d1",
        initial_state={
            "ticket_id": "ISP-204",
            "chip": "SA8155",
            "param_name": "FGF_RING_GAIN",
            "proposed_value": 7.2,
            "trace": [],
        },
        human_decision=None,
    )
    assert paused_d1["paused"] is True
    assert paused_d1["next_nodes"] == (
        "approval",
    ), f"挂起时 next_nodes 应为 ('approval',)，实际: {paused_d1['next_nodes']}"

    done_d2 = run_hitl_workflow(
        app,
        thread_id="thread-d2",
        initial_state={
            "ticket_id": "ISP-205",
            "chip": "SA8295",
            "param_name": "NR_CHROMA_TH",
            "proposed_value": 2.0,
            "trace": [],
        },
        human_decision=None,
    )
    assert done_d2["paused"] is False and done_d2["final_state"]["applied"] is True

    resumed_d1 = app.invoke(
        Command(
            resume={
                "approved": True,
                "override_value": None,
                "comment": "核查通过，按原值生效",
            }
        ),
        {"configurable": {"thread_id": "thread-d1"}},
    )
    assert app.get_state({"configurable": {"thread_id": "thread-d1"}}).next == ()
    assert resumed_d1["applied"] is True and resumed_d1["final_value"] == 7.2

    print("\n--- 四大场景实测汇总 ---")
    print(f"{'场景':<22} {'paused':<8} {'applied':<9} {'final_value':<12} 轨迹")
    print("-" * 96)
    print(
        f"{'A: LOW 自动放行':<22} {str(out_a['paused']):<8} {str(out_a['final_state']['applied']):<9} {str(out_a['final_state'].get('final_value')):<12} {' -> '.join(out_a['final_state']['trace'])}"
    )
    print(
        f"{'B: HIGH 改值批准':<22} {str(out_b['paused']):<8} {str(out_b['final_state']['applied']):<9} {str(out_b['final_state'].get('final_value')):<12} {' -> '.join(out_b['final_state']['trace'])}"
    )
    print(
        f"{'C: HIGH 人工驳回':<22} {str(out_c['paused']):<8} {str(out_c['final_state']['applied']):<9} {str(out_c['final_state'].get('final_value')):<12} {' -> '.join(out_c['final_state']['trace'])}"
    )
    print(
        f"{'D: 隔离后恢复 d1':<22} {'True->False':<8} {str(resumed_d1['applied']):<9} {str(resumed_d1.get('final_value')):<12} {' -> '.join(resumed_d1['trace'])}"
    )
    print(
        "  ✅ 关卡 3 通过！Checkpointer 断点持久化、thread_id 隔离与 HITL 闭环 100% 达标。"
    )


def main() -> None:
    try:
        run_level_1_tests()
        run_level_2_tests()
        run_level_3_tests()
        print(
            "\n🎉 [PASSED]: Day 34 关卡全通！LangGraph Checkpointer 断点恢复与 HITL 人工审批闭环完成！"
        )
    except NotImplementedError as e:
        print(f"\n🚧 当前进度停在待实现关卡：{e}")
    except AssertionError as e:
        print(f"\n❌ 验收未通过：{e}")
        raise


if __name__ == "__main__":
    main()


# region 🙈 官方参考实现（建议卡壳20分钟或写完后再展开对照）
# def human_approval_node(state: TuningHITLState) -> Dict[str, Any]:
#     risk = state.get("risk_level", "HIGH")
#     proposed = float(state.get("proposed_value", 0.0))
#     if risk == "LOW":
#         return {
#             "approval_status": "approved",
#             "final_value": proposed,
#             "approval_note": "低风险自动放行",
#             "trace": ["approval:auto"],
#         }
#     payload = {
#         "ticket_id": state.get("ticket_id", ""),
#         "chip": state.get("chip", ""),
#         "param_name": state.get("param_name", ""),
#         "proposed_value": proposed,
#         "risk_level": risk,
#         "prompt": f"高危 ISP 调参待审批：{state.get('param_name')} -> {proposed}，请确认是否批准或微调。",
#     }
#     decision = interrupt(payload)
#     approved = bool(decision.get("approved", False))
#     comment = str(decision.get("comment") or "").strip()
#     if approved:
#         override = decision.get("override_value")
#         final_val = float(override) if override is not None else proposed
#         return {
#             "approval_status": "approved",
#             "final_value": final_val,
#             "approval_note": comment or "人工批准通过",
#             "trace": ["approval:approved"],
#         }
#     return {
#         "approval_status": "rejected",
#         "final_value": None,
#         "approval_note": comment or "人工驳回",
#         "trace": ["approval:rejected"],
#     }
#
#
# def build_hitl_tuning_graph(checkpointer: BaseCheckpointSaver) -> Any:
#     def _route_after_approval(state: TuningHITLState) -> Literal["apply", "abort"]:
#         return "apply" if state.get("approval_status") == "approved" else "abort"
#
#     builder = StateGraph(TuningHITLState)
#     builder.add_node("propose", propose_tuning_node)
#     builder.add_node("approval", human_approval_node)
#     builder.add_node("apply", apply_tuning_node)
#     builder.add_node("abort", abort_tuning_node)
#     builder.add_edge(START, "propose")
#     builder.add_edge("propose", "approval")
#     builder.add_conditional_edges(
#         "approval",
#         _route_after_approval,
#         {"apply": "apply", "abort": "abort"},
#     )
#     builder.add_edge("apply", END)
#     builder.add_edge("abort", END)
#     return builder.compile(checkpointer=checkpointer)
#
#
# def run_hitl_workflow(
#     app: Any,
#     thread_id: str,
#     initial_state: TuningHITLState,
#     human_decision: Optional[Dict[str, Any]] = None,
# ) -> Dict[str, Any]:
#     config = {"configurable": {"thread_id": thread_id}}
#     first_result = app.invoke(initial_state, config)
#     snapshot = app.get_state(config)
#     is_paused = bool(snapshot.next)
#     if not is_paused:
#         return {
#             "paused": False,
#             "interrupt_payload": None,
#             "next_nodes": snapshot.next,
#             "final_state": first_result,
#         }
#     interrupt_payload = None
#     for task in snapshot.tasks:
#         if getattr(task, "interrupts", None):
#             interrupt_payload = task.interrupts[0].value
#             break
#     if interrupt_payload is None and first_result.get("__interrupt__"):
#         interrupt_payload = first_result["__interrupt__"][0].value
#     if human_decision is None:
#         return {
#             "paused": True,
#             "interrupt_payload": interrupt_payload,
#             "next_nodes": snapshot.next,
#             "final_state": first_result,
#         }
#     resumed_result = app.invoke(Command(resume=human_decision), config)
#     final_snapshot = app.get_state(config)
#     return {
#         "paused": True,
#         "interrupt_payload": interrupt_payload,
#         "next_nodes": final_snapshot.next,
#         "final_state": resumed_result,
#     }
# endregion
