"""
Day 32: LangGraph ①：状态与路由（StateGraph + Reducer + 条件边）
================================================================
本脚本为 Day 32 的闯关代码骨架（零剧透纯契约版）。
请根据各关卡的函数签名、I/O 契约与验收标准，独立完成代码实现：
1. 关卡 1：实现 merge_trace（状态归约器）与 parse_ticket_node（工单解析节点）
2. 关卡 2：实现 route_after_parse（主分支条件路由）与 route_after_specialist（P0 升级条件路由）
3. 关卡 3：实现 build_isp_routing_graph（装配并编译完整条件路由图）

【闯关打靶规则】：
- 骨架仅提供业务目标与 I/O 契约，不剧透具体实现步骤；
- 实现完成后删除对应的 raise NotImplementedError 行，运行脚本逐关验收；
- 如遇卡壳超过 20 分钟，可展开文末折叠区 `# region 🙈 官方参考实现` 对照思路。
"""

import copy
import sys
from typing import Annotated, Any, Dict, List, Literal, Optional, TypedDict

from collections import Counter
from langgraph.graph import StateGraph, START, END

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
# 0. 规则字典、测试工单与类型定义（开箱即用）
# ==========================================

DEFECT_KEYWORDS: Dict[str, List[str]] = {
    "halo": ["halo", "光晕", "白边", "伪影环", "overshoot"],
    "noise": ["noise", "噪声", "噪点", "颗粒", "暗部塌陷", "snr"],
    "color_cast": ["color", "偏色", "发绿", "发红", "白平衡", "awb", "色差"],
}

CHIP_CANDIDATES: List[str] = ["SA8155", "SA8295", "SM8650", "MTK9300"]

P0_KEYWORDS: List[str] = ["p0", "死机", "黑屏", "阻断", "量产", "严重溢出", "blocker"]

RouteTarget = Literal["halo_expert", "noise_expert", "color_expert", "manual_triage"]
EscalationTarget = Literal["escalate_alert", "compile_report"]


# ==========================================
# 关卡 1：State 归约器与节点局部更新（纯契约）
# ==========================================


def merge_trace(
    current: Optional[List[str]],
    incoming: Optional[List[str]],
) -> List[str]:
    """
    【关卡 1A】：实现执行轨迹（trace）字段的状态归约器（Reducer）。

    业务目标：
        在多节点串联与分支流转过程中，将新产生的轨迹项按顺序追加到既有轨迹末尾，
        同时过滤无效空白项，并确保不破坏历史状态列表的不可变性。

    输入/输出契约：
        - current: 既有轨迹列表（可能为 None 或包含空串/空白串）。
        - incoming: 新增轨迹列表（可能为 None 或包含空串/空白串）。
        - 返回: 新的 List[str]，按 current 在前、incoming 在后的顺序保留所有
          去除首尾空白后非空的字符串。

    边界与异常约束：
        - 绝不能原地修改 current 或 incoming；
        - 允许保留重复的非空轨迹字符串（忠实记录访问次序）；
        - current 与 incoming 均为 None 或全为空白时，返回空列表 []。
    """
    # TODO: 实现 merge_trace 归约契约

    current = [cur.strip() for cur in current if cur.strip()] if current else []
    incoming = (
        [income.strip() for income in incoming if income.strip()] if incoming else []
    )

    return current + incoming


class ISPTicketState(TypedDict, total=False):
    """ISP 画质故障初筛与多路路由工作流的共享状态契约（开箱即用）。"""

    ticket_id: str
    raw_text: str
    defect_type: str
    chip: str
    severity: str
    confidence: float
    suggested_module: str
    analysis: str
    escalated: bool
    final_report: str
    trace: Annotated[List[str], merge_trace]


def parse_ticket_node(state: ISPTicketState) -> Dict[str, Any]:
    """
    【关卡 1B】：实现工单解析节点，仅返回增量状态补丁（Partial Update）。

    业务目标：
        从原始工单投诉文本中确定性地抽取缺陷类型、平台芯片、严重等级与置信度，
        供后续条件路由做决策，同时向 trace 追加本节点执行记录。

    判定契约（基于本模块顶部常量 DEFECT_KEYWORDS / CHIP_CANDIDATES / P0_KEYWORDS）：
        1. 匹配均不区分大小写（按子串包含判断），缺失或 None 的 raw_text 视为空串；
        2. 缺陷类型与置信度：
           - 统计 DEFECT_KEYWORDS 每个类别命中的关键词个数；
           - 全部为 0 命中：defect_type="unknown", confidence=0.0；
           - 最高命中数存在并列（平票）：defect_type="unknown", confidence=0.4；
           - 唯一最高命中类别（命中数 k >= 1）：
             defect_type 为该类别名，confidence = min(0.95, 0.70 + 0.12 * (k - 1))；
             （结果保留 2 位小数即可，如 round(..., 2)）
        3. chip: 按 CHIP_CANDIDATES 顺序取第一个命中的芯片型号，未命中则返回 "UNKNOWN"；
        4. severity: 若命中 P0_KEYWORDS 中任一关键词则返回 "P0"，否则返回 "P1"；
        5. trace: 返回单元素列表 [f"parse_ticket:{defect_type}:{confidence:.2f}"]。

    输入/输出契约：
        - state: 当前共享状态；
        - 返回: 仅包含 {"defect_type", "chip", "severity", "confidence", "trace"}
          这 5 个键的字典，绝不能原地修改传入的 state，也不要夹带无关旧字段。
    """
    # TODO: 实现 parse_ticket_node 增量更新契约
    hits = {}  # defect: num
    raw_text = state.get("raw_text", "").lower()

    for defect, keywords in DEFECT_KEYWORDS.items():
        counts = Counter({kw: raw_text.count(kw.lower()) for kw in keywords})
        hits[defect] = sum([1 for hit in counts.values() if hit > 0])

    hits_sorted = sorted(hits.items(), key=lambda x: x[1], reverse=True)

    if hits_sorted[0][1] == hits_sorted[-1][1] == 0:
        defect_type = "unknown"
        confidence = 0.0
    elif hits_sorted[0][1] == hits_sorted[1][1] and len(hits_sorted) > 1:
        defect_type = "unknown"
        confidence = 0.4
    else:
        defect_type = hits_sorted[0][0]
        confidence = min(0.95, round(0.70 + 0.12 * (hits_sorted[0][1] - 1), 2))

    chip = "UNKNOWN"
    idx = len(raw_text)
    for _chip in CHIP_CANDIDATES:
        _idx = raw_text.find(_chip.lower())
        if _idx != -1 and _idx < idx:
            idx = _idx
            chip = _chip

    p0_counts = 0
    for p0_kw in P0_KEYWORDS:
        p0_counts += raw_text.count(p0_kw.lower())
    severity = "P0" if p0_counts > 0 else "P1"

    trace = [f"parse_ticket:{defect_type}:{confidence:.2f}"]

    return {
        "defect_type": defect_type,
        "chip": chip,
        "severity": severity,
        "confidence": confidence,
        "trace": trace,
    }


# ==========================================
# 关卡 2：条件边路由函数（纯只读决策契约）
# ==========================================


def route_after_parse(state: ISPTicketState) -> RouteTarget:
    """
    【关卡 2A】：实现解析完成后的主分支条件路由函数。

    业务目标：
        根据初筛结果将工单分发给对应的领域专家节点；当识别不可靠或类型未知时，
        强制拦截至人工分诊兜底节点。

    路由契约与优先级：
        - 若 confidence < 0.6（缺失时视为 0.0）或 defect_type == "unknown"：
          必须优先返回 "manual_triage"；
        - 若 defect_type == "halo"：返回 "halo_expert"；
        - 若 defect_type == "noise"：返回 "noise_expert"；
        - 若 defect_type == "color_cast"：返回 "color_expert"；
        - 其他任何未预期取值：安全兜底返回 "manual_triage"。

    约束：
        - 纯决策函数，绝不修改 state。
    """
    # TODO: 实现 route_after_parse 条件路由契约

    confidence = state.get("confidence", 0.0)
    defect_type = state.get("defect_type", "unknown")

    if confidence < 0.6 or defect_type == "unknown":
        return "manual_triage"
    elif defect_type == "halo":
        return "halo_expert"
    elif defect_type == "noise":
        return "noise_expert"
    elif defect_type == "color_cast":
        return "color_expert"
    else:
        return "manual_triage"


def route_after_specialist(state: ISPTicketState) -> EscalationTarget:
    """
    【关卡 2B】：实现专家/人工分诊后的二次升级条件路由函数。

    业务目标：
        对高危量产故障触发升级告警，常规问题直接进入报告汇总。

    路由契约：
        - 当 severity == "P0" 时，返回 "escalate_alert"；
        - 其他任何情况（如 "P1" 或字段缺失），返回 "compile_report"。

    约束：
        - 纯决策函数，绝不修改 state。
    """
    # TODO: 实现 route_after_specialist 升级路由契约
    severity = state.get("severity", "Unknown")
    if severity == "P0":
        return "escalate_alert"
    else:
        return "compile_report"


# ==========================================
# 预置下游节点（开箱即用，避免重复脚手架）
# ==========================================


def halo_expert_node(state: ISPTicketState) -> Dict[str, Any]:
    return {
        "suggested_module": "FGF",
        "analysis": "疑似强边缘导向滤波 overshoot 引起 Halo 环带，建议复核边界抑制阈值。",
        "trace": ["halo_expert"],
    }


def noise_expert_node(state: ISPTicketState) -> Dict[str, Any]:
    return {
        "suggested_module": "NR/TemporalDenoise",
        "analysis": "疑似暗部 SNR 塌陷或时域去噪权重失衡，建议复核低照度噪声曲线。",
        "trace": ["noise_expert"],
    }


def color_expert_node(state: ISPTicketState) -> Dict[str, Any]:
    return {
        "suggested_module": "AWB/CCM",
        "analysis": "疑似白平衡统计区偏移或高光截断导致偏色，建议核验 AWB 增益边界。",
        "trace": ["color_expert"],
    }


def manual_triage_node(state: ISPTicketState) -> Dict[str, Any]:
    return {
        "suggested_module": "HUMAN_TRIAGE",
        "analysis": "自动初筛置信度不足或缺陷类型未知，已转人工值班工程师复核。",
        "trace": ["manual_triage"],
    }


def escalate_alert_node(state: ISPTicketState) -> Dict[str, Any]:
    return {
        "escalated": True,
        "trace": ["escalate_alert"],
    }


def compile_report_node(state: ISPTicketState) -> Dict[str, Any]:
    escalated = bool(state.get("escalated", False))
    tag = "【P0 已升级告警】" if escalated else "【常规流转】"
    report = (
        f"{tag} 工单={state.get('ticket_id', 'N/A')} | 芯片={state.get('chip', 'UNKNOWN')} | "
        f"缺陷={state.get('defect_type', 'unknown')} ({state.get('confidence', 0.0):.2f}) | "
        f"模块={state.get('suggested_module', 'UNKNOWN')} | 建议={state.get('analysis', '')}"
    )
    return {
        "escalated": escalated,
        "final_report": report,
        "trace": ["compile_report"],
    }


# ==========================================
# 关卡 3：装配并编译 LangGraph 状态图（纯契约）
# ==========================================


def build_isp_routing_graph() -> Any:
    """
    【关卡 3】：装配并编译 ISP 画质故障初筛与多路路由状态图。

    拓扑契约（节点名必须严格一致，共 7 个业务节点）：
        - 节点集合：
          "parse_ticket"        -> parse_ticket_node
          "halo_expert"         -> halo_expert_node
          "noise_expert"        -> noise_expert_node
          "color_expert"        -> color_expert_node
          "manual_triage"       -> manual_triage_node
          "escalate_alert"      -> escalate_alert_node
          "compile_report"      -> compile_report_node
        - 入口边：起始节点连接至 "parse_ticket"；
        - 第一次条件分流：从 "parse_ticket" 出发，依据 route_after_parse 分发至
          上述 4 个专家/人工节点之一；
        - 第二次条件分流（汇聚升级判定）：上述 4 个专家/人工节点各自完成后，均依据
          route_after_specialist 选择进入 "escalate_alert" 或直接进入 "compile_report"；
        - 收尾边："escalate_alert" 完成后进入 "compile_report"；
          "compile_report" 完成后结束流程。

    输入/输出契约：
        - 无参数；
        - 返回: 已编译的可执行图对象（支持 .invoke(initial_state) 与 .get_graph().draw_mermaid()）。
    """
    # TODO: 实现 build_isp_routing_graph 图装配与编译契约

    builder = StateGraph(ISPTicketState)

    builder.add_node("parse_ticket", parse_ticket_node)
    builder.add_node("halo_expert", halo_expert_node)
    builder.add_node("noise_expert", noise_expert_node)
    builder.add_node("color_expert", color_expert_node)
    builder.add_node("manual_triage", manual_triage_node)
    builder.add_node("escalate_alert", escalate_alert_node)
    builder.add_node("compile_report", compile_report_node)

    builder.add_edge(START, "parse_ticket")
    builder.add_conditional_edges(
        "parse_ticket",
        route_after_parse,
        {
            "halo_expert": "halo_expert",
            "noise_expert": "noise_expert",
            "color_expert": "color_expert",
            "manual_triage": "manual_triage",
        },
    )
    for node in ["halo_expert", "noise_expert", "color_expert", "manual_triage"]:
        builder.add_conditional_edges(
            node,
            route_after_specialist,
            {
                "escalate_alert": "escalate_alert",
                "compile_report": "compile_report",
            },
        )
    builder.add_edge("escalate_alert", "compile_report")
    builder.add_edge("compile_report", END)

    graph = builder.compile()

    return graph


# ==========================================
# 验收测试套具（开箱即用，一键运行校验）
# ==========================================

ISP_TEST_CASES: List[Dict[str, Any]] = [
    {
        "ticket_id": "ISP-101",
        "raw_text": "SA8155 夜间人像边缘出现明显 Halo 光晕和白边 overshoot",
        "expect_defect": "halo",
        "expect_chip": "SA8155",
        "expect_severity": "P1",
        "expect_module": "FGF",
        "expect_escalated": False,
        "expect_route_node": "halo_expert",
    },
    {
        "ticket_id": "ISP-102",
        "raw_text": "P0 量产阻断：SA8295 暗部噪声严重塌陷，颗粒感强，SNR 低于阈值",
        "expect_defect": "noise",
        "expect_chip": "SA8295",
        "expect_severity": "P0",
        "expect_module": "NR/TemporalDenoise",
        "expect_escalated": True,
        "expect_route_node": "noise_expert",
    },
    {
        "ticket_id": "ISP-103",
        "raw_text": "SM8650 室内荧光灯下白平衡偏色发绿，AWB 色差超标",
        "expect_defect": "color_cast",
        "expect_chip": "SM8650",
        "expect_severity": "P1",
        "expect_module": "AWB/CCM",
        "expect_escalated": False,
        "expect_route_node": "color_expert",
    },
    {
        "ticket_id": "ISP-104",
        "raw_text": "MTK9300 逆光抓拍画面边缘有光晕，同时暗部也有噪点",
        "expect_defect": "unknown",
        "expect_chip": "MTK9300",
        "expect_severity": "P1",
        "expect_module": "HUMAN_TRIAGE",
        "expect_escalated": False,
        "expect_route_node": "manual_triage",
    },
    {
        "ticket_id": "ISP-105",
        "raw_text": "用户反馈昨天拍的照片整体观感不太舒服",
        "expect_defect": "unknown",
        "expect_chip": "UNKNOWN",
        "expect_severity": "P1",
        "expect_module": "HUMAN_TRIAGE",
        "expect_escalated": False,
        "expect_route_node": "manual_triage",
    },
    {
        "ticket_id": "ISP-106",
        "raw_text": "blocker 严重溢出！黑屏前最后一帧出现白边光晕，原因待排查",
        "expect_defect": "halo",
        "expect_chip": "UNKNOWN",
        "expect_severity": "P0",
        "expect_module": "FGF",
        "expect_escalated": True,
        "expect_route_node": "halo_expert",
    },
]


def run_level_1_tests() -> None:
    print("▶ [关卡 1] 校验 merge_trace 与 parse_ticket_node...")
    cur = ["init", "  ", "step0"]
    inc = ["", "step1", "step0", "\t\n", "  step2  "]
    cur_snap = list(cur)
    inc_snap = list(inc)
    merged = merge_trace(cur, inc)
    assert merged == [
        "init",
        "step0",
        "step1",
        "step0",
        "step2",
    ], f"merge_trace 结果异常: {merged}"
    assert cur == cur_snap and inc == inc_snap, "merge_trace 不可原地修改输入列表！"
    assert merge_trace(None, ["  ", "a"]) == [
        "a"
    ], "merge_trace 未正确处理 current=None！"
    assert merge_trace(["x"], None) == ["x"], "merge_trace 未正确处理 incoming=None！"
    assert merge_trace(None, None) == [], "merge_trace 双方 None 时应返回 []！"

    # parse_ticket_node 单命中 / 多命中 / 平票 / 零命中 / 增量键集 / 不可变性
    s_multi: ISPTicketState = {
        "ticket_id": "T1",
        "raw_text": "SA8155 Halo 光晕 白边 overshoot",
        "trace": ["seed"],
    }
    s_multi_snap = copy.deepcopy(s_multi)
    delta = parse_ticket_node(s_multi)
    expected_keys = {"defect_type", "chip", "severity", "confidence", "trace"}
    assert (
        set(delta.keys()) == expected_keys
    ), f"应仅返回增量键 {expected_keys}，实际: {set(delta.keys())}"
    assert s_multi == s_multi_snap, "parse_ticket_node 不可原地修改输入 state！"
    assert delta["defect_type"] == "halo", f"期望 halo，实际: {delta['defect_type']}"
    assert delta["chip"] == "SA8155", f"期望 SA8155，实际: {delta['chip']}"
    assert delta["severity"] == "P1", f"期望 P1，实际: {delta['severity']}"
    assert (
        abs(delta["confidence"] - 0.95) < 1e-6
    ), f"4 命中置信度应封顶 0.95，实际: {delta['confidence']}"
    assert delta["trace"] == ["parse_ticket:halo:0.95"], f"trace 异常: {delta['trace']}"

    delta_single = parse_ticket_node({"raw_text": "暗部有颗粒"})
    assert (
        delta_single["defect_type"] == "noise"
        and abs(delta_single["confidence"] - 0.70) < 1e-6
    )
    assert delta_single["chip"] == "UNKNOWN"

    delta_tie = parse_ticket_node({"raw_text": "既有光晕又有偏色"})
    assert (
        delta_tie["defect_type"] == "unknown"
        and abs(delta_tie["confidence"] - 0.40) < 1e-6
    )

    delta_empty = parse_ticket_node({"raw_text": ""})
    assert (
        delta_empty["defect_type"] == "unknown"
        and abs(delta_empty["confidence"] - 0.0) < 1e-6
    )

    print("  ✅ 关卡 1 通过！归约器不可变性与节点增量补丁契约全部达标。")


def run_level_2_tests() -> None:
    print("▶ [关卡 2] 校验 route_after_parse 与 route_after_specialist...")
    cases_parse = [
        (
            {"defect_type": "halo", "confidence": 0.45},
            "manual_triage",
        ),  # 低置信度优先拦截
        ({"defect_type": "halo", "confidence": 0.59}, "manual_triage"),  # 阈值边界
        ({"defect_type": "halo", "confidence": 0.60}, "halo_expert"),  # 达到阈值
        ({"defect_type": "noise", "confidence": 0.82}, "noise_expert"),
        ({"defect_type": "color_cast", "confidence": 0.70}, "color_expert"),
        ({"defect_type": "unknown", "confidence": 0.99}, "manual_triage"),
        (
            {"defect_type": "ghost", "confidence": 0.95},
            "manual_triage",
        ),  # 未预期类型兜底
        ({"defect_type": "halo"}, "manual_triage"),  # confidence 缺失视为 0.0
    ]
    for inp, expected in cases_parse:
        snap = copy.deepcopy(inp)
        got = route_after_parse(inp)  # type: ignore[arg-type]
        assert got == expected, f"route_after_parse({inp}) 期望 {expected}，实际 {got}"
        assert inp == snap, "route_after_parse 不可修改 state！"

    assert route_after_specialist({"severity": "P0"}) == "escalate_alert"
    assert route_after_specialist({"severity": "P1"}) == "compile_report"
    assert route_after_specialist({}) == "compile_report"
    print("  ✅ 关卡 2 通过！条件路由优先级与安全兜底契约全部达标。")


def run_level_3_tests() -> None:
    print("▶ [关卡 3] 校验 build_isp_routing_graph 端到端闭环...")
    app = build_isp_routing_graph()
    mermaid_src = app.get_graph().draw_mermaid()
    assert (
        "parse_ticket" in mermaid_src and "compile_report" in mermaid_src
    ), "Mermaid 图缺少关键节点！"

    print("\n--- ISP 工单多路路由实测汇总 ---")
    print(
        f"{'工单':<9} {'芯片':<9} {'缺陷':<11} {'级别':<4} {'置信度':<6} {'路由模块':<20} {'升级':<5} 轨迹"
    )
    print("-" * 110)

    for tc in ISP_TEST_CASES:
        seed_trace = ["  ", "intake"]
        init_state: ISPTicketState = {
            "ticket_id": tc["ticket_id"],
            "raw_text": tc["raw_text"],
            "trace": seed_trace,
        }
        result = app.invoke(init_state)
        assert seed_trace == [
            "  ",
            "intake",
        ], "图执行不应原地篡改外部传入的 seed_trace！"
        assert (
            result["defect_type"] == tc["expect_defect"]
        ), f"{tc['ticket_id']} defect 不符: {result}"
        assert (
            result["chip"] == tc["expect_chip"]
        ), f"{tc['ticket_id']} chip 不符: {result}"
        assert (
            result["severity"] == tc["expect_severity"]
        ), f"{tc['ticket_id']} severity 不符: {result}"
        assert (
            result["suggested_module"] == tc["expect_module"]
        ), f"{tc['ticket_id']} module 不符: {result}"
        assert (
            result["escalated"] == tc["expect_escalated"]
        ), f"{tc['ticket_id']} escalated 不符: {result}"
        assert (
            tc["ticket_id"] in result["final_report"]
        ), f"{tc['ticket_id']} final_report 缺失工单号！"

        expected_trace = [
            "intake",
            f"parse_ticket:{tc['expect_defect']}:{result['confidence']:.2f}",
            tc["expect_route_node"],
        ]
        if tc["expect_escalated"]:
            expected_trace.append("escalate_alert")
        expected_trace.append("compile_report")
        assert (
            result["trace"] == expected_trace
        ), f"{tc['ticket_id']} trace 异常:\n  期望: {expected_trace}\n  实际: {result['trace']}"

        print(
            f"{tc['ticket_id']:<9} {result['chip']:<9} {result['defect_type']:<11} "
            f"{result['severity']:<4} {result['confidence']:<6.2f} {result['suggested_module']:<20} "
            f"{str(result['escalated']):<5} {' -> '.join(result['trace'])}"
        )

    print("\n--- 编译后 Mermaid 拓扑 ---")
    print(mermaid_src)
    print("  ✅ 关卡 3 通过！7 节点条件路由图与 6 条工单轨迹 100% 达标。")


def main() -> None:
    try:
        run_level_1_tests()
        run_level_2_tests()
        run_level_3_tests()
        print(
            "\n🎉 [PASSED]: Day 32 关卡全通！LangGraph StateGraph 状态归约与条件路由闭环完成！"
        )
    except NotImplementedError as exc:
        print(f"\n🚧 当前进度停在待实现关卡：{exc}")
    except AssertionError as exc:
        print(f"\n❌ 验收未通过：{exc}")
        raise


if __name__ == "__main__":
    main()


# region 🙈 官方参考实现（建议卡壳20分钟或写完后再展开对照）
# def merge_trace(
#     current: Optional[List[str]],
#     incoming: Optional[List[str]],
# ) -> List[str]:
#     combined: List[str] = []
#     for seq in (current, incoming):
#         if not seq:
#             continue
#         for item in seq:
#             cleaned = item.strip()
#             if cleaned:
#                 combined.append(cleaned)
#     return combined
#
#
# def parse_ticket_node(state: ISPTicketState) -> Dict[str, Any]:
#     raw_text = (state.get("raw_text") or "").lower()
#     scores: Dict[str, int] = {
#         defect: sum(1 for kw in kws if kw.lower() in raw_text)
#         for defect, kws in DEFECT_KEYWORDS.items()
#     }
#     max_hits = max(scores.values()) if scores else 0
#     if max_hits == 0:
#         defect_type = "unknown"
#         confidence = 0.0
#     else:
#         winners = [d for d, cnt in scores.items() if cnt == max_hits]
#         if len(winners) > 1:
#             defect_type = "unknown"
#             confidence = 0.40
#         else:
#             defect_type = winners[0]
#             confidence = round(min(0.95, 0.70 + 0.12 * (max_hits - 1)), 2)
#
#     chip = "UNKNOWN"
#     for candidate in CHIP_CANDIDATES:
#         if candidate.lower() in raw_text:
#             chip = candidate
#             break
#
#     severity = "P0" if any(kw.lower() in raw_text for kw in P0_KEYWORDS) else "P1"
#     return {
#         "defect_type": defect_type,
#         "chip": chip,
#         "severity": severity,
#         "confidence": confidence,
#         "trace": [f"parse_ticket:{defect_type}:{confidence:.2f}"],
#     }
#
#
# def route_after_parse(state: ISPTicketState) -> RouteTarget:
#     confidence = float(state.get("confidence", 0.0) or 0.0)
#     defect_type = state.get("defect_type", "unknown")
#     if confidence < 0.6 or defect_type == "unknown":
#         return "manual_triage"
#     mapping: Dict[str, RouteTarget] = {
#         "halo": "halo_expert",
#         "noise": "noise_expert",
#         "color_cast": "color_expert",
#     }
#     return mapping.get(defect_type, "manual_triage")
#
#
# def route_after_specialist(state: ISPTicketState) -> EscalationTarget:
#     if state.get("severity") == "P0":
#         return "escalate_alert"
#     return "compile_report"
#
#
# def build_isp_routing_graph() -> Any:
#     from langgraph.graph import END, START, StateGraph
#
#     builder = StateGraph(ISPTicketState)
#     builder.add_node("parse_ticket", parse_ticket_node)
#     builder.add_node("halo_expert", halo_expert_node)
#     builder.add_node("noise_expert", noise_expert_node)
#     builder.add_node("color_expert", color_expert_node)
#     builder.add_node("manual_triage", manual_triage_node)
#     builder.add_node("escalate_alert", escalate_alert_node)
#     builder.add_node("compile_report", compile_report_node)
#
#     builder.add_edge(START, "parse_ticket")
#     builder.add_conditional_edges(
#         "parse_ticket",
#         route_after_parse,
#         {
#             "halo_expert": "halo_expert",
#             "noise_expert": "noise_expert",
#             "color_expert": "color_expert",
#             "manual_triage": "manual_triage",
#         },
#     )
#     for specialist in ("halo_expert", "noise_expert", "color_expert", "manual_triage"):
#         builder.add_conditional_edges(
#             specialist,
#             route_after_specialist,
#             {
#                 "escalate_alert": "escalate_alert",
#                 "compile_report": "compile_report",
#             },
#         )
#     builder.add_edge("escalate_alert", "compile_report")
#     builder.add_edge("compile_report", END)
#     return builder.compile()
# endregion
