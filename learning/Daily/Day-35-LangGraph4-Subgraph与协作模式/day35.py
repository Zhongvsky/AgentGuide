"""
Day 35: LangGraph ④：Subgraph 与协作模式（Subgraph + Send 并行 + Supervisor）
================================================================================
本脚本为 Day 35 的闯关代码骨架（零剧透纯契约版）。
请根据各关卡的函数签名、I/O 契约与验收标准，独立完成代码实现：
1. 关卡 1：实现 build_roi_subgraph（构建并编译私有状态隔离的 ROI 诊断子图）
2. 关卡 2：实现 dispatch_roi_branches（基于 Send 的动态并发扇出分发与空列表兜底）
3. 关卡 3：实现 build_multi_roi_supervisor_graph（装配 Subgraph + Map-Reduce 父图）

【闯关打靶规则】：
- 骨架仅提供业务目标与 I/O 契约，不剧透具体实现步骤；
- 实现完成后删除对应的 raise NotImplementedError 行，运行脚本逐关验收；
- 如遇卡壳超过 20 分钟，可展开文末折叠区 `# region 🙈 官方参考实现` 对照思路。
"""

import operator
import sys
from typing import Annotated, Any, Dict, List, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import Send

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

_SIMULATED_METRICS_DB: Dict[str, Dict[str, float]] = {
    "Halo": {"halo_sdf_p95": 0.86, "edge_overshoot": 14.2},
    "DarkNoise": {"luma_snr_db": 15.4, "chroma_var": 38.6},
    "Ghost": {"motion_iou": 0.41, "double_edge_ratio": 0.33},
}


class ROISubgraphState(TypedDict, total=False):
    """ROI 诊断子图私有状态契约（仅 roi_reports / trace 与父图共享归约，其余均为子图私有字段）。"""

    roi_id: str
    target_chip: str
    defect_hint: str
    raw_metrics: Dict[str, float]
    roi_reports: Annotated[List[Dict[str, Any]], operator.add]
    trace: Annotated[List[str], operator.add]


class MultiROIDiagnosisState(TypedDict, total=False):
    """父图（Supervisor + Map-Reduce）主状态契约。"""

    image_id: str
    chip: str
    roi_tasks: List[Dict[str, str]]
    roi_reports: Annotated[List[Dict[str, Any]], operator.add]
    supervisor_summary: str
    trace: Annotated[List[str], operator.add]


def extract_roi_metrics_node(state: ROISubgraphState) -> Dict[str, Any]:
    """预置子图节点 1：根据缺陷提示提取确定性量化指标并写入子图私有字段 raw_metrics。"""
    roi_id = state.get("roi_id", "roi_unknown")
    hint = state.get("defect_hint", "Unknown")
    metrics = dict(_SIMULATED_METRICS_DB.get(hint, {"anomaly_score": 0.15}))
    return {
        "raw_metrics": metrics,
        "trace": [f"sub:extract:{roi_id}"],
    }


def diagnose_roi_node(state: ROISubgraphState) -> Dict[str, Any]:
    """预置子图节点 2：读取子图私有 raw_metrics 生成单条 ROI 诊断报告，回流至共享归约字段。"""
    roi_id = state.get("roi_id", "roi_unknown")
    chip = state.get("target_chip", "UNKNOWN")
    hint = state.get("defect_hint", "Unknown")
    metrics = state.get("raw_metrics", {})

    if hint == "Halo" and metrics.get("halo_sdf_p95", 0.0) > 0.7:
        severity, action = "HIGH", "下调 FGF_HALO_SUPPRESS 并复核边缘增益"
    elif hint == "DarkNoise" and metrics.get("luma_snr_db", 99.0) < 18.0:
        severity, action = "HIGH", "提升暗部时空降噪权重 NR_LUMA_WEIGHT"
    elif hint == "Ghost" and metrics.get("double_edge_ratio", 0.0) > 0.25:
        severity, action = "MEDIUM", "收紧多帧对齐运动检测阈值 DEGHOST_TH"
    else:
        severity, action = "LOW", "指标处于安全区间，维持当前参数"

    report = {
        "roi_id": roi_id,
        "chip": chip,
        "defect": hint,
        "severity": severity,
        "metrics": metrics,
        "recommendation": action,
    }
    return {
        "roi_reports": [report],
        "trace": [f"sub:diagnose:{roi_id}:{severity}"],
    }


def supervisor_prepare_node(state: MultiROIDiagnosisState) -> Dict[str, Any]:
    """预置父图节点：Supervisor 前置工单接收与记录。"""
    image_id = state.get("image_id", "img_unknown")
    tasks = state.get("roi_tasks", [])
    return {
        "trace": [f"prepare:{image_id}:rois={len(tasks)}"],
    }


def supervisor_reduce_node(state: MultiROIDiagnosisState) -> Dict[str, Any]:
    """预置父图节点：汇聚所有并发子图输出的 roi_reports，生成总控诊断结论。"""
    image_id = state.get("image_id", "img_unknown")
    chip = state.get("chip", "UNKNOWN")
    reports = sorted(state.get("roi_reports", []), key=lambda r: r["roi_id"])
    if not reports:
        summary = f"[{chip}/{image_id}] 未检测到待排查异常 ROI（0 项）。"
    else:
        high_cnt = sum(1 for r in reports if r["severity"] == "HIGH")
        details = "；".join(
            f"{r['roi_id']}({r['defect']}/{r['severity']})" for r in reports
        )
        summary = (
            f"[{chip}/{image_id}] 共完成 {len(reports)} 个 ROI 并发诊断"
            f"（高危 {high_cnt} 项）：{details}"
        )
    return {
        "supervisor_summary": summary,
        "trace": [f"reduce:total={len(reports)}"],
    }


# ==========================================
# 关卡 1：构建并编译 ROI 诊断子图（纯契约）
# ==========================================


def build_roi_subgraph() -> Any:
    """
    【关卡 1】：装配并编译私有状态隔离的 2 节点 ROI 诊断子图。

    拓扑契约（节点名必须严格一致，共 2 个节点）：
        - "extract_metrics" : 预置的 extract_roi_metrics_node
        - "diagnose"        : 预置的 diagnose_roi_node

    边与状态契约：
        - 状态 Schema 必须使用 ROISubgraphState；
        - START -> "extract_metrics" -> "diagnose" -> END；
        - 返回已编译的子图对象（可直接用于 .invoke(...)，也可作为父图节点挂载）。
    """
    # TODO: 实现 build_roi_subgraph 子图装配与编译契约
    raise NotImplementedError(
        "【关卡 1 待实现】：请实现 build_roi_subgraph！完成后删除本行。"
    )


# ==========================================
# 关卡 2：基于 Send 的动态并发扇出分发（纯契约）
# ==========================================


def dispatch_roi_branches(state: MultiROIDiagnosisState) -> Any:
    """
    【关卡 2】：根据 roi_tasks 动态生成 Send 并行分支或空任务兜底路由。

    业务目标：
        作为父图 "prepare" 节点后的条件路由函数，将待排查 ROI 列表扇出到多个并发的
        "roi_worker" 子图实例中并行执行；当无待排查 ROI 时直接跳过并行阶段直达汇总节点。

    输入/输出契约：
        - 读取 state.get("roi_tasks", []) 与 state.get("chip", "UNKNOWN")；
        - 若 roi_tasks 为空列表：返回字符串 "reduce"；
        - 若 roi_tasks 非空：返回 List[Send]，每个任务对应一个 Send("roi_worker", payload)：
          其中 payload 为字典，必须包含：
          - "roi_id": task["roi_id"]
          - "defect_hint": task["defect_hint"]
          - "target_chip": 当前工单的 chip（注意：子图使用 target_chip 避免与父图无 Reducer 的 chip 通道并发写冲突）
    """
    # TODO: 实现 dispatch_roi_branches 动态 Send 分发契约
    raise NotImplementedError(
        "【关卡 2 待实现】：请实现 dispatch_roi_branches！完成后删除本行。"
    )


# ==========================================
# 关卡 3：装配 Supervisor + Subgraph Map-Reduce 父图（纯契约）
# ==========================================


def build_multi_roi_supervisor_graph() -> Any:
    """
    【关卡 3】：装配「Supervisor 分发 -> Subgraph 并发 -> Reduce 汇总」多角色协作父图。

    拓扑契约（节点名必须严格一致，共 3 个父图节点）：
        - "prepare"    : 预置的 supervisor_prepare_node
        - "roi_worker" : 关卡 1 编译返回的 Subgraph 实例（build_roi_subgraph()）
        - "reduce"     : 预置的 supervisor_reduce_node

    边与路由契约：
        - 状态 Schema 必须使用 MultiROIDiagnosisState；
        - START -> "prepare"
        - 从 "prepare" 出发通过关卡 2 的 dispatch_roi_branches 条件路由，
          合法目标节点集合为 ["roi_worker", "reduce"]；
        - "roi_worker" -> "reduce" -> END；
        - 返回编译后的父图对象（支持 .invoke(...) 与 .get_graph(xray=True).draw_mermaid()）。
    """
    # TODO: 实现 build_multi_roi_supervisor_graph 父图装配与编译契约
    raise NotImplementedError(
        "【关卡 3 待实现】：请实现 build_multi_roi_supervisor_graph！完成后删除本行。"
    )


# ==========================================
# 自动化验收测试套具（开箱即用）
# ==========================================


def run_level_1_tests() -> None:
    print("▶ [关卡 1] 校验 build_roi_subgraph...")
    sub_app = build_roi_subgraph()
    mermaid_sub = sub_app.get_graph().draw_mermaid()
    for node_name in ("extract_metrics", "diagnose"):
        assert node_name in mermaid_sub, f"子图 Mermaid 缺少节点 '{node_name}'！"

    res = sub_app.invoke(
        {"roi_id": "roi_01", "target_chip": "SA8155", "defect_hint": "Halo", "trace": []}
    )
    assert res["raw_metrics"]["halo_sdf_p95"] == 0.86
    assert len(res["roi_reports"]) == 1
    assert res["roi_reports"][0]["chip"] == "SA8155"
    assert res["roi_reports"][0]["severity"] == "HIGH"
    assert res["trace"] == ["sub:extract:roi_01", "sub:diagnose:roi_01:HIGH"]
    print("  ✅ 关卡 1 通过！ROI 诊断子图装配与私有状态计算达标。")


def run_level_2_tests() -> None:
    print("▶ [关卡 2] 校验 dispatch_roi_branches...")
    empty_route = dispatch_roi_branches(
        {"image_id": "IMG-0", "chip": "SA8155", "roi_tasks": []}
    )
    assert empty_route == "reduce", f"空 ROI 列表应返回 'reduce'，实际: {empty_route}"

    sends = dispatch_roi_branches(
        {
            "image_id": "IMG-1",
            "chip": "SA8295",
            "roi_tasks": [
                {"roi_id": "roi_a", "defect_hint": "Halo"},
                {"roi_id": "roi_b", "defect_hint": "DarkNoise"},
            ],
        }
    )
    assert isinstance(sends, list) and len(sends) == 2
    assert all(isinstance(item, Send) and item.node == "roi_worker" for item in sends)
    assert sends[0].arg == {
        "roi_id": "roi_a",
        "defect_hint": "Halo",
        "target_chip": "SA8295",
    }
    assert sends[1].arg == {
        "roi_id": "roi_b",
        "defect_hint": "DarkNoise",
        "target_chip": "SA8295",
    }
    print("  ✅ 关卡 2 通过！Send 动态并发扇出与空任务兜底路由达标。")


def run_level_3_tests() -> None:
    print("▶ [关卡 3] 校验 build_multi_roi_supervisor_graph 三大端到端场景...")
    app = build_multi_roi_supervisor_graph()

    # 1) 拓扑与 xray 穿透检验
    mermaid_top = app.get_graph().draw_mermaid()
    for name in ("prepare", "roi_worker", "reduce"):
        assert name in mermaid_top, f"父图拓扑缺少节点 '{name}'！"
    mermaid_xray = app.get_graph(xray=True).draw_mermaid()
    for inner_name in ("extract_metrics", "diagnose"):
        assert inner_name in mermaid_xray, f"xray=True 拓扑未展开子图节点 '{inner_name}'！"

    # 2) 场景 A：3 个异构 ROI 并发 Map-Reduce 诊断 + 私有状态隔离验证
    out_multi = app.invoke(
        {
            "image_id": "NIGHT-2026-01",
            "chip": "SA8295",
            "roi_tasks": [
                {"roi_id": "roi_3_lamp", "defect_hint": "Ghost"},
                {"roi_id": "roi_1_face", "defect_hint": "Halo"},
                {"roi_id": "roi_2_sky", "defect_hint": "DarkNoise"},
            ],
            "roi_reports": [],
            "trace": [],
        }
    )
    assert "raw_metrics" not in out_multi, "子图私有状态 raw_metrics 不应泄漏到父图 State！"
    assert "target_chip" not in out_multi, "子图私有状态 target_chip 不应泄漏到父图 State！"
    assert len(out_multi["roi_reports"]) == 3
    report_ids = {r["roi_id"] for r in out_multi["roi_reports"]}
    assert report_ids == {"roi_1_face", "roi_2_sky", "roi_3_lamp"}
    assert all(r["chip"] == "SA8295" for r in out_multi["roi_reports"])
    assert "共完成 3 个 ROI 并发诊断（高危 2 项）" in out_multi["supervisor_summary"]
    assert out_multi["trace"][0] == "prepare:NIGHT-2026-01:rois=3"
    assert out_multi["trace"][-1] == "reduce:total=3"

    # 3) 场景 B：空 ROI 列表直接跳过并发子图直达 reduce
    out_empty = app.invoke(
        {
            "image_id": "DAY-CLEAN-02",
            "chip": "SA8155",
            "roi_tasks": [],
            "roi_reports": [],
            "trace": [],
        }
    )
    assert out_empty["roi_reports"] == []
    assert "0 项" in out_empty["supervisor_summary"]
    assert out_empty["trace"] == ["prepare:DAY-CLEAN-02:rois=0", "reduce:total=0"]

    print("\n--- 多 ROI 并发诊断实测汇总 ---")
    print(f"场景 A 汇总：{out_multi['supervisor_summary']}")
    print(f"场景 A 报告数：{len(out_multi['roi_reports'])} | 私有字段隔离：{'raw_metrics' not in out_multi}")
    print(f"场景 B 汇总：{out_empty['supervisor_summary']}")
    print("  ✅ 关卡 3 通过！Subgraph 封装隔离、Send 并发 Map-Reduce 与 Supervisor 汇总 100% 达标。")


def main() -> None:
    try:
        run_level_1_tests()
        run_level_2_tests()
        run_level_3_tests()
        print("\n🎉 [PASSED]: Day 35 关卡全通！LangGraph Subgraph 隔离与 Send 动态并发协作闭环完成！")
    except NotImplementedError as e:
        print(f"\n🚧 当前进度停在待实现关卡：{e}")
    except AssertionError as e:
        print(f"\n❌ 验收未通过：{e}")
        raise


if __name__ == "__main__":
    main()


# region 🙈 官方参考实现（建议卡壳20分钟或写完后再展开对照）
# def build_roi_subgraph() -> Any:
#     sub = StateGraph(ROISubgraphState)
#     sub.add_node("extract_metrics", extract_roi_metrics_node)
#     sub.add_node("diagnose", diagnose_roi_node)
#     sub.add_edge(START, "extract_metrics")
#     sub.add_edge("extract_metrics", "diagnose")
#     sub.add_edge("diagnose", END)
#     return sub.compile()
#
#
# def dispatch_roi_branches(state: MultiROIDiagnosisState) -> Any:
#     tasks = state.get("roi_tasks", [])
#     if not tasks:
#         return "reduce"
#     chip = state.get("chip", "UNKNOWN")
#     return [
#         Send(
#             "roi_worker",
#             {
#                 "roi_id": task["roi_id"],
#                 "defect_hint": task["defect_hint"],
#                 "target_chip": chip,
#             },
#         )
#         for task in tasks
#     ]
#
#
# def build_multi_roi_supervisor_graph() -> Any:
#     builder = StateGraph(MultiROIDiagnosisState)
#     builder.add_node("prepare", supervisor_prepare_node)
#     builder.add_node("roi_worker", build_roi_subgraph())
#     builder.add_node("reduce", supervisor_reduce_node)
#     builder.add_edge(START, "prepare")
#     builder.add_conditional_edges(
#         "prepare",
#         dispatch_roi_branches,
#         ["roi_worker", "reduce"],
#     )
#     builder.add_edge("roi_worker", "reduce")
#     builder.add_edge("reduce", END)
#     return builder.compile()
# endregion
