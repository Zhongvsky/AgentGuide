"""
Day 24: 性能 Profiling（cProfile / py-spy）与 Agent 链路耗时拆解
================================================================
本脚本为 Day 24 的闯关代码骨架（零剧透纯契约版）。
请根据各关卡的函数签名、I/O 契约与验收标准，独立完成代码实现：
1. 关卡 1：实现 profile_with_cprofile（确定性耗时采集与排序）
2. 关卡 2：实现 classify_pipeline_breakdown（LLM RTT vs 检索 vs 本地解析占比拆解）
3. 关卡 3：实现 optimize_local_parse_and_compare（等价热点优化与 A/B 量化对比）

【闯关打靶规则】：
- 骨架仅提供业务目标与 I/O 契约，不剧透具体实现步骤；
- 实现完成后删除对应的 raise NotImplementedError 行，运行脚本逐关验收；
- 如遇卡壳超过 20 分钟，可展开文末折叠区 `# region 🙈 官方参考实现` 对照思路。
"""

import cProfile  # noqa: F401
import io  # noqa: F401
import json
import math
import pstats  # noqa: F401
import re
import sys
import time
from typing import Any, Callable, Dict, List, Literal, Tuple
from pydantic import BaseModel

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
# 0. Pydantic 契约与模拟 ISP Agent 链路（开箱即用）
# ==========================================


class FunctionStat(BaseModel):
    """单个函数的 Profiling 统计指标"""

    name: str
    ncalls: int
    tottime_ms: float
    cumtime_ms: float


class StageBreakdown(BaseModel):
    """Agent 链路三阶段耗时拆解"""

    llm_rtt_ms: float
    retrieval_ms: float
    local_parse_ms: float
    total_ms: float
    bottleneck_stage: Literal["llm_rtt", "retrieval", "local_parse"]


class OptimizationReport(BaseModel):
    """局部热点优化前后的量化对比报告"""

    baseline_parse_ms: float
    optimized_parse_ms: float
    parse_reduction_pct: float
    baseline_total_ms: float
    optimized_total_ms: float
    speedup_ratio: float


def _build_mock_isp_logs(n_lines: int = 1200) -> List[str]:
    """生成用于性能剖析的模拟 ISP 调试日志（开箱即用）"""
    samples = [
        "[2026-12-05 19:00:01] [SA8155][FGF][P1] halo_score=0.82 guide_radius=9 edge_weight=0.12 msg=edge_halo_overflow",
        "[2026-12-05 19:00:02] [ORIN][TMC][P2] cast_deg=14.5 highlight_rolloff=0.95 chroma_ratio=0.25 msg=highlight_magenta",
        "[2026-12-05 19:00:03] [SA8155][MFNR][P1] ghost_iou=0.41 motion_thresh=0.85 dilate=1 msg=double_contour_ghost",
    ]
    return [samples[i % len(samples)] for i in range(n_lines)]


def _build_mock_corpus() -> List[Dict[str, str]]:
    """生成模拟 ISP 知识库文档（开箱即用）"""
    base = [
        {
            "id": "doc_1",
            "text": "SA8155 FGF Halo guide_radius edge_weight overflow fix",
        },
        {
            "id": "doc_2",
            "text": "ORIN TMC ColorCast highlight_rolloff chroma_ratio magenta",
        },
        {"id": "doc_3", "text": "SA8155 MFNR Ghosting motion_thresh dilate contour"},
        {"id": "doc_4", "text": "ANR dark noise variance snr envelope lowlight"},
    ]
    return [dict(base[i % len(base)], id=f"doc_{i}") for i in range(200)]


def parse_isp_log_batch(log_lines: List[str]) -> List[Dict[str, str]]:
    """
    【基线本地解析函数（故意包含低效写法，待 Profiling 暴露）】
    解析 ISP 日志行，提取 timestamp / chip / module / severity / metrics。
    """
    parsed: List[Dict[str, str]] = []
    for line in log_lines:
        # 故意在循环内重复编译复杂正则并多次序列化验证
        header_pat = r"^\[(?P<ts>[^\]]+)\]\s+\[(?P<chip>[A-Z0-9]+)\]\[(?P<module>[A-Z0-9]+)\]\[(?P<sev>P\d)\]\s+(?P<body>.+)$"
        m = re.match(header_pat, line)
        if not m:
            continue
        kv_pairs: Dict[str, str] = {}
        for token in re.split(r"\s+", m.group("body").strip()):
            kv_m = re.match(r"^([a-zA-Z0-9_]+)=([^\s]+)$", token)
            if kv_m:
                kv_pairs[kv_m.group(1)] = kv_m.group(2)
        payload = json.dumps(
            {
                "ts": m.group("ts"),
                "chip": m.group("chip"),
                "module": m.group("module"),
                "severity": m.group("sev"),
                "metrics": kv_pairs,
            },
            ensure_ascii=False,
        )
        parsed.append(json.loads(payload))
    return parsed


def retrieve_isp_docs(queries: List[str], corpus: List[Dict[str, str]]) -> List[str]:
    """模拟本地检索打分阶段"""
    hits: List[str] = []
    for q in queries:
        q_tokens = set(q.lower().split())
        best_id = ""
        best_score = -1.0
        for doc in corpus:
            d_tokens = doc["text"].lower().split()
            overlap = sum(1 for t in d_tokens if t in q_tokens)
            score = overlap / math.sqrt(len(d_tokens) + 1)
            if score > best_score:
                best_score = score
                best_id = doc["id"]
        hits.append(best_id)
    return hits


def call_llm_rtt(prompt_count: int = 2, rtt_per_call_sec: float = 0.08) -> List[str]:
    """模拟 LLM 网络往返等待（I/O RTT）"""
    outputs: List[str] = []
    for idx in range(prompt_count):
        time.sleep(rtt_per_call_sec)
        outputs.append(f"llm_diagnosis_{idx}")
    return outputs


def run_isp_diag_pipeline_baseline(
    log_lines: List[str],
    queries: List[str],
    corpus: List[Dict[str, str]],
    parse_fn: Callable[[List[str]], List[Dict[str, str]]] = parse_isp_log_batch,
) -> Dict[str, Any]:
    """模拟完整 ISP 诊断 Agent 单次请求链路"""
    parsed = parse_fn(log_lines)
    hits = retrieve_isp_docs(queries, corpus)
    llm_out = call_llm_rtt(prompt_count=2, rtt_per_call_sec=0.08)
    return {"parsed_count": len(parsed), "hits": hits, "llm_out": llm_out}


# ==========================================
# 1. 关卡 1：cProfile 确定性剖析封装
# ==========================================


def profile_with_cprofile(
    target_fn: Callable[[], Any],
    top_n: int = 10,
) -> Tuple[Any, List[FunctionStat], str]:
    """
    【关卡 1 契约】：使用 cProfile 对无参目标函数进行确定性性能剖析。

    输入契约：
    - target_fn: 无参可调用对象，执行待剖析的业务逻辑并返回结果。
    - top_n: 返回按累计耗时（cumtime）降序排列的前 N 个函数统计。

    输出契约：
    - 返回三元组 `(result, top_stats, report_text)`：
      1. `result`: target_fn() 的原始返回值；
      2. `top_stats`: 长度不超过 `top_n` 的 `FunctionStat` 列表，按 `cumtime_ms` 降序排列；
         `name` 应为清晰可读的函数名（如 `func_name` 或 `filename:line(func_name)`），
         `tottime_ms` 与 `cumtime_ms` 单位必须为毫秒（ms）；
      3. `report_text`: 可读的 pstats 文本汇总字符串。
    - 异常安全：即使 target_fn 内部抛出异常，也必须正确关闭 profiler 避免全局剖析状态泄漏。
    """
    # TODO 1: 实现 cProfile 采集、pstats 排序提取与毫秒级 FunctionStat 转换

    pr = cProfile.Profile()
    result = pr.runcall(target_fn)

    buf = io.StringIO()
    ps = pstats.Stats(pr, stream=buf)

    ps.sort_stats("cumtime")
    ps.print_stats(top_n)

    ps_stats_sorted: List = sorted(
        ps.stats.items(), key=lambda x: x[1][3], reverse=True
    )[:top_n]

    top_stats = []
    for k, v in ps_stats_sorted:
        filename, lineno, funcname = k
        _, total_calls, tottime, cumtime, _ = v
        top_stats.append(
            FunctionStat(
                name=f"{filename}:{lineno}({funcname})",
                ncalls=total_calls,
                tottime_ms=tottime * 1000,
                cumtime_ms=cumtime * 1000,
            )
        )
    report_text = buf.getvalue()

    return (result, top_stats, report_text)


# ==========================================
# 2. 关卡 2：三阶段耗时归因拆解
# ==========================================


def classify_pipeline_breakdown(
    stats: List[FunctionStat],
    total_ms: float,
) -> StageBreakdown:
    """
    【关卡 2 契约】：将函数级 Profiling 结果归因为三大工程阶段并识别主瓶颈。

    阶段映射规则：
    - `llm_rtt`: 匹配函数名包含 `call_llm_rtt` 的记录，取其 `cumtime_ms`；
    - `retrieval`: 匹配函数名包含 `retrieve_isp_docs` 的记录，取其 `cumtime_ms`；
    - `local_parse`: 匹配函数名包含 `parse_isp_log_batch`（含 `_fast` 变体）的记录，取其 `cumtime_ms`。

    输出契约：
    - 返回 `StageBreakdown`，其中 `total_ms` 为传入的端到端总耗时（ms）；
    - `bottleneck_stage` 必须为三阶段中耗时最高者（`"llm_rtt"` | `"retrieval"` | `"local_parse"`）。
    """
    # TODO 2: 实现三阶段耗时归因与瓶颈判定

    llm_rtt = 0
    retrieval = 0
    local_parse = 0

    for stat in stats:
        if "call_llm_rtt" in stat.name:
            llm_rtt += stat.cumtime_ms
        elif "retrieve_isp_docs" in stat.name:
            retrieval += stat.cumtime_ms
        elif "parse_isp_log_batch" in stat.name:
            local_parse += stat.cumtime_ms

    max_time = max(llm_rtt, retrieval, local_parse)
    if max_time == llm_rtt:
        bottleneck_stage = "llm_rtt"
    elif max_time == retrieval:
        bottleneck_stage = "retrieval"
    elif max_time == local_parse:
        bottleneck_stage = "local_parse"

    return StageBreakdown(
        llm_rtt_ms=llm_rtt,
        retrieval_ms=retrieval,
        local_parse_ms=local_parse,
        total_ms=total_ms,
        bottleneck_stage=bottleneck_stage,
    )


# ==========================================
# 3. 关卡 3：热点等价优化与 A/B 量化对比
# ==========================================


def parse_isp_log_batch_fast(log_lines: List[str]) -> List[Dict[str, str]]:
    """
    【关卡 3A 契约】：等价优化版的本地 ISP 日志解析器。

    要求：
    - 输出结构与语义必须与 `parse_isp_log_batch` 100% 一致；
    - 消除循环内重复正则编译与无意义的 JSON 往返序列化/反序列化开销。
    """
    # TODO 3A: 实现等价优化版日志解析函数

    parsed: List[Dict[str, str]] = []
    pat1 = re.compile(
        r"^\[(?P<ts>[^\]]+)\]\s+\[(?P<chip>[A-Z0-9]+)\]\[(?P<module>[A-Z0-9]+)\]\[(?P<sev>P\d)\]\s+(?P<body>.+)$"
    )
    pat2 = re.compile(r"^([a-zA-Z0-9_]+)=([^\s]+)$")
    for line in log_lines:

        m = pat1.match(line)
        if not m:
            continue
        kv_pairs: Dict[str, str] = {}
        for token in m.group("body").strip().split():
            kv_m = pat2.match(token)
            if kv_m:
                kv_pairs[kv_m.group(1)] = kv_m.group(2)

        parsed.append(
            {
                "ts": m.group("ts"),
                "chip": m.group("chip"),
                "module": m.group("module"),
                "severity": m.group("sev"),
                "metrics": kv_pairs,
            },
        )
    return parsed


def optimize_local_parse_and_compare(
    log_lines: List[str],
    queries: List[str],
) -> OptimizationReport:
    """
    【关卡 3B 契约】：对基线链路与优化链路执行 Profiling A/B 对照并生成量化报告。

    行为契约：
    1. 先验证 `parse_isp_log_batch_fast(log_lines) == parse_isp_log_batch(log_lines)`（语义等价断言）；
    2. 分别使用 `profile_with_cprofile` 剖析：
       - 基线链路（`parse_fn=parse_isp_log_batch`）
       - 优化链路（`parse_fn=parse_isp_log_batch_fast`）
       并用 `classify_pipeline_breakdown` 提取两者的 `local_parse_ms` 与总耗时；
    3. 计算并返回 `OptimizationReport`：
       - `parse_reduction_pct = (baseline_parse_ms - optimized_parse_ms) / baseline_parse_ms * 100`
       - `speedup_ratio = baseline_total_ms / optimized_total_ms`
    """
    # TODO 3B: 实现语义等价校验与优化前后 A/B Profiling 对照

    assert parse_isp_log_batch_fast(log_lines) == parse_isp_log_batch(log_lines), "Fuck"

    corpus = _build_mock_corpus()

    t0 = time.perf_counter()
    _, stats_base, _ = profile_with_cprofile(
        lambda: run_isp_diag_pipeline_baseline(
            log_lines, queries, corpus, parse_fn=parse_isp_log_batch
        ),
        30,
    )
    t1 = time.perf_counter()
    _, stats_fast, _ = profile_with_cprofile(
        lambda: run_isp_diag_pipeline_baseline(
            log_lines, queries, corpus, parse_fn=parse_isp_log_batch_fast
        ),
        30,
    )
    t2 = time.perf_counter()

    tt_base = (t1 - t0) * 1000
    tt_fast = (t2 - t1) * 1000

    sb_base = classify_pipeline_breakdown(stats_base, tt_base)
    sb_fast = classify_pipeline_breakdown(stats_fast, tt_fast)

    return OptimizationReport(
        baseline_parse_ms=sb_base.local_parse_ms,
        optimized_parse_ms=sb_fast.local_parse_ms,
        parse_reduction_pct=(sb_base.local_parse_ms - sb_fast.local_parse_ms)
        / sb_base.local_parse_ms
        * 100,
        baseline_total_ms=tt_base,
        optimized_total_ms=tt_fast,
        speedup_ratio=(tt_base / tt_fast),
    )


# ==========================================
# 4. 验收测试主循环（开箱即用）
# ==========================================


def main() -> None:
    print("=" * 80)
    print("【Day 24 实战】：性能 Profiling（cProfile）与 Agent 链路耗时拆解")
    print("=" * 80)

    logs = _build_mock_isp_logs(1500)
    queries = ["SA8155 FGF Halo", "ORIN TMC ColorCast", "SA8155 MFNR Ghosting"] * 10
    corpus = _build_mock_corpus()

    # ------------------------------------------
    # 测试 1：关卡 1 cProfile 剖析封装
    # ------------------------------------------
    print("\n🔍 【测试 1：关卡 1 cProfile 确定性剖析】")
    t0 = time.perf_counter()
    res, top_stats, report_text = profile_with_cprofile(
        lambda: run_isp_diag_pipeline_baseline(logs, queries, corpus),
        top_n=12,
    )
    total_ms = (time.perf_counter() - t0) * 1000.0
    assert res["parsed_count"] == len(logs), f"基线返回异常: {res}"
    assert 1 <= len(top_stats) <= 12, f"top_stats 数量异常: {len(top_stats)}"
    assert all(
        top_stats[i].cumtime_ms >= top_stats[i + 1].cumtime_ms
        for i in range(len(top_stats) - 1)
    ), "top_stats 未按 cumtime_ms 降序排列！"
    print(f"   - 端到端实测总耗时: {total_ms:.2f} ms | 采集函数数: {len(top_stats)}")
    print("   - Top 5 热点函数:")
    for st in top_stats[:5]:
        print(
            f"     · {st.name:<40} | calls={st.ncalls:<5} | tot={st.tottime_ms:7.2f}ms | cum={st.cumtime_ms:7.2f}ms"
        )
    print("✅ 关卡 1 通过！")

    # ------------------------------------------
    # 测试 2：关卡 2 三阶段耗时拆解
    # ------------------------------------------
    print("\n" + "=" * 80)
    print("🔍 【测试 2：关卡 2 三阶段耗时归因拆解】")
    breakdown = classify_pipeline_breakdown(top_stats, total_ms=total_ms)
    print(
        f"   - LLM RTT: {breakdown.llm_rtt_ms:.2f} ms | "
        f"Retrieval: {breakdown.retrieval_ms:.2f} ms | "
        f"Local Parse: {breakdown.local_parse_ms:.2f} ms"
    )
    print(f"   - 最大瓶颈阶段: {breakdown.bottleneck_stage}")
    assert breakdown.llm_rtt_ms > 100.0, f"LLM RTT 提取异常: {breakdown}"
    assert breakdown.local_parse_ms > 0.0, f"Local Parse 提取异常: {breakdown}"
    print("✅ 关卡 2 通过！")

    # ------------------------------------------
    # 测试 3：关卡 3 等价优化与 A/B 量化对比
    # ------------------------------------------
    print("\n" + "=" * 80)
    print("🔍 【测试 3：关卡 3 本地解析等价优化与 A/B 对比】")
    opt_report = optimize_local_parse_and_compare(logs, queries)
    print(
        f"   - 本地解析耗时: {opt_report.baseline_parse_ms:.2f} ms -> {opt_report.optimized_parse_ms:.2f} ms "
        f"(下降 {opt_report.parse_reduction_pct:.1f}%)"
    )
    print(
        f"   - 端到端总耗时: {opt_report.baseline_total_ms:.2f} ms -> {opt_report.optimized_total_ms:.2f} ms "
        f"(加速比 {opt_report.speedup_ratio:.2f}x)"
    )
    assert (
        opt_report.parse_reduction_pct >= 40.0
    ), f"解析优化幅度未达 40% 门槛: {opt_report.parse_reduction_pct:.1f}%"
    assert opt_report.speedup_ratio > 1.0, f"端到端未见加速: {opt_report}"

    print("\n" + "=" * 80)
    print("🎉 [PASSED]: Day 24 关卡全通！cProfile 耗时拆解与热点优化验证完成！")
    print("=" * 80)


if __name__ == "__main__":
    main()


# region 🙈 官方参考实现（建议卡壳20分钟或写完后再展开对照）
# def profile_with_cprofile(
#     target_fn: Callable[[], Any],
#     top_n: int = 10,
# ) -> Tuple[Any, List[FunctionStat], str]:
#     pr = cProfile.Profile()
#     pr.enable()
#     try:
#         result = target_fn()
#     finally:
#         pr.disable()
#
#     buf = io.StringIO()
#     ps = pstats.Stats(pr, stream=buf).sort_stats("cumtime")
#     ps.print_stats(top_n)
#
#     stats_list: List[FunctionStat] = []
#     for (filename, lineno, func_name), (cc, nc, tt, ct, callers) in ps.stats.items():
#         short_file = filename.split("\\")[-1].split("/")[-1]
#         stats_list.append(
#             FunctionStat(
#                 name=f"{short_file}:{lineno}({func_name})",
#                 ncalls=nc,
#                 tottime_ms=round(tt * 1000.0, 3),
#                 cumtime_ms=round(ct * 1000.0, 3),
#             )
#         )
#     stats_list.sort(key=lambda s: s.cumtime_ms, reverse=True)
#     return result, stats_list[:top_n], buf.getvalue()
#
#
# def classify_pipeline_breakdown(
#     stats: List[FunctionStat],
#     total_ms: float,
# ) -> StageBreakdown:
#     def _match_stage(keyword: str) -> float:
#         for st in stats:
#             if keyword in st.name:
#                 return st.cumtime_ms
#         return 0.0
#
#     llm_rtt_ms = _match_stage("call_llm_rtt")
#     retrieval_ms = _match_stage("retrieve_isp_docs")
#     local_parse_ms = _match_stage("parse_isp_log_batch")
#     stage_map: Dict[Literal["llm_rtt", "retrieval", "local_parse"], float] = {
#         "llm_rtt": llm_rtt_ms,
#         "retrieval": retrieval_ms,
#         "local_parse": local_parse_ms,
#     }
#     bottleneck = max(stage_map, key=lambda k: stage_map[k])
#     return StageBreakdown(
#         llm_rtt_ms=llm_rtt_ms,
#         retrieval_ms=retrieval_ms,
#         local_parse_ms=local_parse_ms,
#         total_ms=round(total_ms, 3),
#         bottleneck_stage=bottleneck,
#     )
#
#
# _HEADER_RE = re.compile(
#     r"^\[(?P<ts>[^\]]+)\]\s+\[(?P<chip>[A-Z0-9]+)\]\[(?P<module>[A-Z0-9]+)\]\[(?P<sev>P\d)\]\s+(?P<body>.+)$"
# )
# _KV_RE = re.compile(r"([a-zA-Z0-9_]+)=([^\s]+)")
#
#
# def parse_isp_log_batch_fast(log_lines: List[str]) -> List[Dict[str, str]]:
#     parsed: List[Dict[str, str]] = []
#     for line in log_lines:
#         m = _HEADER_RE.match(line)
#         if not m:
#             continue
#         kv_pairs = {k: v for k, v in _KV_RE.findall(m.group("body"))}
#         parsed.append(
#             {
#                 "ts": m.group("ts"),
#                 "chip": m.group("chip"),
#                 "module": m.group("module"),
#                 "severity": m.group("sev"),
#                 "metrics": kv_pairs,
#             }
#         )
#     return parsed
#
#
# def optimize_local_parse_and_compare(
#     log_lines: List[str],
#     queries: List[str],
# ) -> OptimizationReport:
#     assert parse_isp_log_batch_fast(log_lines) == parse_isp_log_batch(log_lines), "优化版输出与基线不一致！"
#     corpus = _build_mock_corpus()
#
#     t0 = time.perf_counter()
#     _, base_stats, _ = profile_with_cprofile(
#         lambda: run_isp_diag_pipeline_baseline(log_lines, queries, corpus, parse_fn=parse_isp_log_batch),
#         top_n=15,
#     )
#     base_total_ms = (time.perf_counter() - t0) * 1000.0
#     base_bd = classify_pipeline_breakdown(base_stats, base_total_ms)
#
#     t1 = time.perf_counter()
#     _, opt_stats, _ = profile_with_cprofile(
#         lambda: run_isp_diag_pipeline_baseline(log_lines, queries, corpus, parse_fn=parse_isp_log_batch_fast),
#         top_n=15,
#     )
#     opt_total_ms = (time.perf_counter() - t1) * 1000.0
#     opt_bd = classify_pipeline_breakdown(opt_stats, opt_total_ms)
#
#     reduction = (
#         (base_bd.local_parse_ms - opt_bd.local_parse_ms) / base_bd.local_parse_ms * 100.0
#         if base_bd.local_parse_ms > 0
#         else 0.0
#     )
#     speedup = base_total_ms / opt_total_ms if opt_total_ms > 0 else 1.0
#     return OptimizationReport(
#         baseline_parse_ms=round(base_bd.local_parse_ms, 3),
#         optimized_parse_ms=round(opt_bd.local_parse_ms, 3),
#         parse_reduction_pct=round(reduction, 2),
#         baseline_total_ms=round(base_total_ms, 3),
#         optimized_total_ms=round(opt_total_ms, 3),
#         speedup_ratio=round(speedup, 3),
#     )
# endregion
