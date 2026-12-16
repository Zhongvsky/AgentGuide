"""
Day 29: 可观测性（Langfuse Cloud 全链路追踪 + Prometheus `/metrics`）
=======================================================================
本脚本为 Day 29 的闯关代码骨架（零剧透纯契约版）。
请根据各关卡的函数签名、I/O 契约与验收标准，独立完成代码实现：
1. 关卡 1：实现 compute_token_cost 与 traced_isp_diagnosis（Langfuse Trace/Span 嵌套追踪与成本核算）
2. 关卡 2：实现 summarize_otel_trace_spans（解析真实 OTel Span 树与用量账本）
3. 关卡 3：实现 create_observable_isp_app 与 parse_prometheus_text_metric（Prometheus 指标暴露与解析）

【闯关打靶规则】：
- 骨架仅提供业务目标与 I/O 契约，不剧透具体实现步骤；
- 实现完成后删除对应的 raise NotImplementedError 行，运行脚本逐关验收；
- 如遇卡壳超过 20 分钟，可展开文末折叠区 `# region 🙈 官方参考实现` 对照思路。
"""

import asyncio
import json
import os
import sys
import time
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from langfuse import Langfuse, propagate_attributes
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from prometheus_client import CollectorRegistry, Counter, Histogram
from prometheus_fastapi_instrumentator import Instrumentator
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

load_dotenv()


# ==========================================
# 0. Pydantic 契约、定价表与开箱即用 Mock 诊断组件
# ==========================================


DEFAULT_MODEL_PRICES: Dict[str, Tuple[float, float]] = {
    # model_name: (input_usd_per_1m_tokens, output_usd_per_1m_tokens)
    "qwen-plus": (0.40, 1.20),
    "gpt-4o-mini": (0.15, 0.60),
    "hy4flash-free": (0.05, 0.15),
}


class CostBreakdown(BaseModel):
    """单次 LLM 调用的 Token 成本核算明细"""

    model_name: str
    input_tokens: int
    output_tokens: int
    total_tokens: int
    input_cost_usd: float
    output_cost_usd: float
    total_cost_usd: float


class LLMCallOutput(BaseModel):
    """模拟或真实 LLM 推理输出契约"""

    model_name: str
    answer: str
    input_tokens: int
    output_tokens: int


class TracedDiagnosisResult(BaseModel):
    """带全链路 Trace 凭证的 ISP 诊断响应"""

    query: str
    answer: str
    docs_count: int
    tool_summary: str
    cost: CostBreakdown
    trace_id: Optional[str] = None


class TraceAuditSummary(BaseModel):
    """从 OpenTelemetry Span 树中解析出的观测审计摘要"""

    trace_id: str
    root_name: str
    total_spans: int
    child_span_names: List[str]
    observation_types: List[str]
    user_id: Optional[str] = None
    session_id: Optional[str] = None
    tags: List[str] = []
    model_name: Optional[str] = None
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    total_cost_usd: float = 0.0
    root_duration_ms: float = 0.0


class DiagnoseRequest(BaseModel):
    """FastAPI 诊断接口请求体"""

    query: str
    user_id: str = "isp_eng_01"
    session_id: str = "sess_default"


class DiagnoseResponse(BaseModel):
    """FastAPI 诊断接口响应体"""

    answer: str
    input_tokens: int
    output_tokens: int
    cost_usd: float


def mock_retriever(query: str) -> List[str]:
    """开箱即用的模拟 ISP 知识检索"""
    time.sleep(0.015)
    return [
        f"[Doc 1] SA8155 FGF 规范：针对「{query}」，检查 guide_radius 与 edge_weight 衰减曲线。",
        "[Doc 2] 逆光高反差场景需校验 Halo 法向环带 SDF P95 指标是否超限。",
    ]


def mock_isp_tool(query: str, docs: List[str]) -> Dict[str, Any]:
    """开箱即用的模拟确定性图像/配置算子"""
    time.sleep(0.01)
    return {
        "module": "FGF",
        "halo_sdf_p95": 4.35,
        "matched_docs": len(docs),
        "recommended_param": "edge_weight=0.42",
    }


def mock_llm_generate(query: str, docs: List[str], tool_out: Dict[str, Any]) -> LLMCallOutput:
    """开箱即用的模拟大模型推理输出"""
    time.sleep(0.02)
    return LLMCallOutput(
        model_name="qwen-plus",
        answer=(
            f"诊断结论：检测到 {tool_out['module']} 模块 Halo P95={tool_out['halo_sdf_p95']} 偏高，"
            f"结合 {len(docs)} 篇规程建议调整 {tool_out['recommended_param']}。"
        ),
        input_tokens=420,
        output_tokens=135,
    )


def build_isolated_langfuse() -> Tuple[Langfuse, InMemorySpanExporter, TracerProvider]:
    """构建带内存 Span 导出器的隔离 Langfuse 客户端（本地零网络耗时验证）"""
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    client = Langfuse(
        public_key="pk-lf-local-test",
        secret_key="sk-lf-local-test",
        tracer_provider=provider,
        span_exporter=exporter,
    )
    return client, exporter, provider


# ==========================================
# 1. 关卡 1：Token 成本精算与 Langfuse 全链路追踪
# ==========================================


def compute_token_cost(
    model_name: str,
    input_tokens: int,
    output_tokens: int,
    price_table: Dict[str, Tuple[float, float]] = DEFAULT_MODEL_PRICES,
) -> CostBreakdown:
    """
    【关卡 1A 契约】：根据模型每百万 Token 单价表计算精确美元成本。

    输入与边界契约：
    - `input_tokens < 0` 或 `output_tokens < 0` 时抛出 `ValueError`；
    - `model_name` 不在 `price_table` 中时抛出 `ValueError`；
    - 单价表值为 `(input_usd_per_1m, output_usd_per_1m)`。

    输出契约：
    - 返回 `CostBreakdown`，其中：
      `total_tokens = input_tokens + output_tokens`；
      `input_cost_usd = input_tokens / 1_000_000.0 * in_price`；
      `output_cost_usd = output_tokens / 1_000_000.0 * out_price`；
      `total_cost_usd = input_cost_usd + output_cost_usd`。
    """
    # TODO 1A: 实现 Token 成本核算
    raise NotImplementedError(
        "【关卡 1A 待实现】：请实现 compute_token_cost！完成后删除本行。"
    )


def traced_isp_diagnosis(
    langfuse_client: Langfuse,
    query: str,
    user_id: str,
    session_id: str,
    retriever_fn: Callable[[str], List[str]],
    tool_fn: Callable[[str, List[str]], Dict[str, Any]],
    llm_fn: Callable[[str, List[str], Dict[str, Any]], LLMCallOutput],
    price_table: Dict[str, Tuple[float, float]] = DEFAULT_MODEL_PRICES,
    tags: Optional[List[str]] = None,
) -> TracedDiagnosisResult:
    """
    【关卡 1B 契约】：使用 Langfuse 客户端编排带完整父子层级、属性透传与成本记录的 ISP 诊断链路。

    行为与结构契约：
    1. 在顶层开启一个 `as_type="agent"`（名称 `"isp_diagnosis_agent"`）的当前观测作为 Root Span，
       记录输入参数并在内部透传 `user_id`、`session_id` 与 `tags`（默认 `["isp", "day29"]`）；
    2. 在 Root 上下文内依次开启并完成 3 个子级观测：
       - `as_type="retriever"`（名称 `"isp_rag_retrieve"`）：执行 `retriever_fn(query)`，记录检索结果；
       - `as_type="tool"`（名称 `"isp_metric_tool"`）：执行 `tool_fn(query, docs)`，记录工具输出；
       - `as_type="generation"`（名称 `"isp_llm_synthesis"`）：执行 `llm_fn(query, docs, tool_out)`，
         调用 `compute_token_cost` 计算成本，并在该 Generation 节点上记录：
         `model`、`output`、`usage_details={"input": ..., "output": ..., "total": ...}`
         以及 `cost_details={"total": ...}`；
    3. 成功完成后更新 Root 节点输出，读取当前 `trace_id`，返回 `TracedDiagnosisResult`；
    4. 异常与 Flush 契约：
       - 若任意子步骤抛出异常，需在对应当前节点记录错误级别（`level="ERROR"` 与 `status_message`）并将异常继续向上抛出；
       - 无论成功或异常，退出前都必须执行 `langfuse_client.flush()` 确保已结束的 Span 刷新导出。
    """
    # TODO 1B: 实现基于 Langfuse 的全链路追踪诊断闭环
    raise NotImplementedError(
        "【关卡 1B 待实现】：请实现 traced_isp_diagnosis！完成后删除本行。"
    )


# ==========================================
# 2. 关卡 2：OpenTelemetry Span 树结构解析与成本审计
# ==========================================


def summarize_otel_trace_spans(spans: Sequence[Any]) -> TraceAuditSummary:
    """
    【关卡 2 契约】：从 Langfuse OTel 导出的 Finished Spans 中提取完整追踪树与用量审计摘要。

    输入与边界契约：
    - `spans` 为空时抛出 `ValueError`；
    - 必须存在至少一个无父节点（`span.parent is None`）的 Root Span，否则抛出 `ValueError`；
    - 注意：子 Span 可能先于 Root Span 结束，因此不能假定 `spans[0]` 就是 Root Span。

    提取与输出契约：
    - 从 Root Span 提取 `trace_id`（32 位十六进制小写字符串，如 `f"{span.context.trace_id:032x}"`）、
      `root_name`、`root_duration_ms`（`(end_time - start_time) / 1_000_000.0`），
      以及属性中的 `user.id`、`session.id`、`langfuse.trace.tags`；
    - 按 `start_time` 升序排列所有非 Root 子节点，提取 `child_span_names`；
    - 按 `start_time` 升序排列全部 Span，提取属性 `langfuse.observation.type` 形成 `observation_types` 列表；
    - 定位类型为 `"generation"` 的 Span，提取 `langfuse.observation.model.name`，
      并解析 JSON 字符串属性 `langfuse.observation.usage_details` 与 `langfuse.observation.cost_details`
      得到 `input_tokens`、`output_tokens`、`total_tokens` 与 `total_cost_usd`。
    """
    # TODO 2: 实现 OTel Span 树解析与成本账本审计
    raise NotImplementedError(
        "【关卡 2 待实现】：请实现 summarize_otel_trace_spans！完成后删除本行。"
    )


# ==========================================
# 3. 关卡 3：Prometheus 指标暴露与文本格式解析
# ==========================================


def create_observable_isp_app(
    diag_fn: Callable[[str, str, str], DiagnoseResponse],
    registry: Optional[CollectorRegistry] = None,
) -> FastAPI:
    """
    【关卡 3A 契约】：构建接入 Prometheus HTTP RED 指标与自定义 AI 业务指标的 FastAPI 应用。

    核心契约：
    1. 指标注册隔离：若传入 `registry`，所有自定义指标与 `Instrumentator` 均必须绑定到该 `registry`，
       避免测试中重复建 App 报指标名冲突；若未传则新建独立 `CollectorRegistry()`；
    2. 自定义业务指标（均绑定同一 `registry`）：
       - `Counter("isp_diagnosis_requests_total", ..., ["status"], registry=...)`：记录 `"success"` 与 `"error"` 次数；
       - `Counter("isp_llm_tokens_total", ..., ["token_type"], registry=...)`：分别累加 `"input"` 与 `"output"` Token 数；
       - `Histogram("isp_diagnosis_duration_seconds", ..., registry=...)`：记录每次诊断耗时（秒）；
    3. 暴露 `POST /diagnose`（接收 `DiagnoseRequest`，返回 `DiagnoseResponse`）：
       - 正常完成时：记录耗时、递增 `status="success"` 计数及 `input`/`output` Token 计数并返回结果；
       - 若 `diag_fn` 抛出异常：仍记录耗时并递增 `status="error"` 计数，随后抛出 `HTTPException(status_code=500, detail=str(exc))`；
    4. 使用 `Instrumentator(registry=...)` 挂载监控中间件并暴露 `GET /metrics` 端点。
    """
    # TODO 3A: 实现带 Prometheus 监控的 FastAPI 服务
    raise NotImplementedError(
        "【关卡 3A 待实现】：请实现 create_observable_isp_app！完成后删除本行。"
    )


def parse_prometheus_text_metric(metrics_text: str, metric_name: str) -> float:
    """
    【关卡 3B 契约】：从 Prometheus `/metrics` 文本格式响应中提取并汇总指定指标的数值。

    输入与解析契约：
    - `metric_name` 为空字符串时抛出 `ValueError`；
    - 忽略空行与 `#` 开头的元数据注释行（`# HELP` / `# TYPE`）；
    - 精确匹配指标名：样本行必须以 `metric_name` 开头，且紧随其后的字符必须是空格/制表符（无标签样本）或 `{`（带标签样本），
      防止误匹配同名长前缀指标（如查 `isp_req` 误命中 `isp_req_total`）；
    - 对匹配到的所有标签组合样本值求和并返回 `float`（若未出现则返回 `0.0`）。
    """
    # TODO 3B: 实现 Prometheus 文本格式指标解析器
    raise NotImplementedError(
        "【关卡 3B 待实现】：请实现 parse_prometheus_text_metric！完成后删除本行。"
    )


# ==========================================
# 4. 验收测试主循环（开箱即用）
# ==========================================


async def main() -> None:
    print("=" * 80)
    print("【Day 29 实战】：Langfuse 全链路追踪与 Prometheus 指标可观测闭环验证")
    print("=" * 80)

    # ------------------------------------------
    # 测试 1：关卡 1 Token 成本 & Langfuse 嵌套追踪
    # ------------------------------------------
    print("\n🔍 【测试 1：关卡 1 Token 成本核算 & Langfuse 嵌套追踪】")
    cost = compute_token_cost("qwen-plus", input_tokens=420, output_tokens=135)
    print(
        f"   - [qwen-plus] in={cost.input_tokens}, out={cost.output_tokens}, "
        f"total={cost.total_tokens}, cost=${cost.total_cost_usd:.6f}"
    )
    assert cost.total_tokens == 555
    assert abs(cost.total_cost_usd - 0.00033) < 1e-9

    lf_client, exporter, provider = build_isolated_langfuse()
    try:
        res = traced_isp_diagnosis(
            langfuse_client=lf_client,
            query="SA8155 FGF 人像逆光 Halo",
            user_id="alice_isp",
            session_id="sess_20261216",
            retriever_fn=mock_retriever,
            tool_fn=mock_isp_tool,
            llm_fn=mock_llm_generate,
            tags=["isp", "halo", "day29"],
        )
        print(f"   - 诊断完成: trace_id={res.trace_id} | answer={res.answer[:36]}...")
        assert res.docs_count == 2
        assert res.cost.total_tokens == 555
        assert res.trace_id and len(res.trace_id) == 32

        # 异常追踪测试
        def failing_tool(q: str, d: List[str]) -> Dict[str, Any]:
            raise RuntimeError("模拟算子超时异常")

        err_caught = False
        try:
            traced_isp_diagnosis(
                langfuse_client=lf_client,
                query="触发异常场景",
                user_id="bob_isp",
                session_id="sess_err",
                retriever_fn=mock_retriever,
                tool_fn=failing_tool,
                llm_fn=mock_llm_generate,
            )
        except RuntimeError:
            err_caught = True
        assert err_caught, "异常必须向上抛出并记录在 Trace 中！"
        print("✅ 关卡 1 通过！")

        # ------------------------------------------
        # 测试 2：关卡 2 OTel Span 树结构与用量账本审计
        # ------------------------------------------
        print("\n" + "=" * 80)
        print("🔍 【测试 2：关卡 2 OTel Span 树结构解析与成本账本审计】")
        all_spans = exporter.get_finished_spans()
        first_trace_spans = [
            s for s in all_spans if f"{s.context.trace_id:032x}" == res.trace_id
        ]
        audit = summarize_otel_trace_spans(first_trace_spans)
        print(
            f"   - Root: {audit.root_name} | 总 Span 数: {audit.total_spans} | "
            f"子链路: {audit.child_span_names}"
        )
        print(
            f"   - 节点类型: {audit.observation_types} | user={audit.user_id} | "
            f"model={audit.model_name} | tokens={audit.total_tokens} | cost=${audit.total_cost_usd:.6f}"
        )
        assert audit.total_spans == 4
        assert audit.root_name == "isp_diagnosis_agent"
        assert audit.child_span_names == [
            "isp_rag_retrieve",
            "isp_metric_tool",
            "isp_llm_synthesis",
        ]
        assert audit.observation_types == ["agent", "retriever", "tool", "generation"]
        assert audit.user_id == "alice_isp"
        assert audit.session_id == "sess_20261216"
        assert set(["isp", "halo", "day29"]).issubset(set(audit.tags))
        assert audit.model_name == "qwen-plus"
        assert audit.input_tokens == 420 and audit.output_tokens == 135
        assert abs(audit.total_cost_usd - 0.00033) < 1e-9
        assert audit.root_duration_ms > 0.0
        print("✅ 关卡 2 通过！")
    finally:
        provider.shutdown()

    # ------------------------------------------
    # 测试 3：关卡 3 Prometheus FastAPI 服务与指标解析
    # ------------------------------------------
    print("\n" + "=" * 80)
    print("🔍 【测试 3：关卡 3 FastAPI Prometheus /metrics 暴露与指标解析】")

    def api_diag_handler(query: str, user_id: str, session_id: str) -> DiagnoseResponse:
        if "FAIL" in query:
            raise RuntimeError("Injected ISP failure")
        c = compute_token_cost("qwen-plus", 300, 100)
        return DiagnoseResponse(
            answer=f"OK: {query}",
            input_tokens=c.input_tokens,
            output_tokens=c.output_tokens,
            cost_usd=c.total_cost_usd,
        )

    reg = CollectorRegistry()
    app = create_observable_isp_app(api_diag_handler, registry=reg)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        r1 = await client.post("/diagnose", json={"query": "SA8155 Halo"})
        r2 = await client.post("/diagnose", json={"query": "TMC 色偏"})
        r3 = await client.post("/diagnose", json={"query": "FAIL 测试"})
        assert r1.status_code == 200 and r2.status_code == 200
        assert r3.status_code == 500

        m_resp = await client.get("/metrics")
        assert m_resp.status_code == 200
        m_text = m_resp.text

    http_total = parse_prometheus_text_metric(m_text, "http_requests_total")
    biz_reqs = parse_prometheus_text_metric(m_text, "isp_diagnosis_requests_total")
    biz_tokens = parse_prometheus_text_metric(m_text, "isp_llm_tokens_total")
    biz_dur_cnt = parse_prometheus_text_metric(m_text, "isp_diagnosis_duration_seconds_count")

    print(
        f"   - HTTP 请求总计: {http_total:.0f} | 业务诊断计数: {biz_reqs:.0f} | "
        f"Token 累计: {biz_tokens:.0f} | 时延样本数: {biz_dur_cnt:.0f}"
    )
    assert http_total >= 3.0
    assert biz_reqs == 3.0
    assert biz_tokens == 800.0  # 2 次成功 * (300 + 100)
    assert biz_dur_cnt == 3.0
    print("✅ 关卡 3 通过！")

    # ------------------------------------------
    # 可选探针：若已配置 Langfuse Cloud Key，实测上传一条真实 Trace
    # ------------------------------------------
    pk = os.getenv("LANGFUSE_PUBLIC_KEY", "").strip()
    sk = os.getenv("LANGFUSE_SECRET_KEY", "").strip()
    if pk.startswith("pk-lf-") and sk.startswith("sk-lf-") and "local" not in pk:
        print("\n☁️ 检测到 Langfuse Cloud 凭证，正在推送一条真实云端 Trace...")
        cloud_lf = Langfuse()
        if cloud_lf.auth_check():
            cloud_res = traced_isp_diagnosis(
                langfuse_client=cloud_lf,
                query="SA8155 实机云端 Trace 探针",
                user_id="day29_live",
                session_id="cloud_probe",
                retriever_fn=mock_retriever,
                tool_fn=mock_isp_tool,
                llm_fn=mock_llm_generate,
                tags=["isp", "cloud-probe", "day29"],
            )
            print(f"   - 云端 Trace 上传成功！Trace ID: {cloud_res.trace_id}")
            try:
                print(f"   - 控制台链接: {cloud_lf.get_trace_url(trace_id=cloud_res.trace_id)}")
            except Exception:
                pass
        else:
            print("   - ⚠️ Langfuse Cloud auth_check() 未通过，请核查 Key 与 LANGFUSE_HOST。")
    else:
        print("\nℹ️ 未检测到真实 Langfuse Cloud Key（不影响本地全量通关，配置 .env 后可实时上云查看瀑布流）。")

    print("\n" + "=" * 80)
    print("🎉 [PASSED]: Day 29 关卡全通！Langfuse 全链路追踪与 Prometheus 指标可观测闭环完成！")
    print("=" * 80)


if __name__ == "__main__":
    asyncio.run(main())


# region 🙈 官方参考实现（建议卡壳20分钟或写完后再展开对照）
# def compute_token_cost(
#     model_name: str,
#     input_tokens: int,
#     output_tokens: int,
#     price_table: Dict[str, Tuple[float, float]] = DEFAULT_MODEL_PRICES,
# ) -> CostBreakdown:
#     if input_tokens < 0 or output_tokens < 0:
#         raise ValueError("Token counts must be non-negative.")
#     if model_name not in price_table:
#         raise ValueError(f"Unknown model in price_table: {model_name}")
#     in_price, out_price = price_table[model_name]
#     in_cost = input_tokens / 1_000_000.0 * in_price
#     out_cost = output_tokens / 1_000_000.0 * out_price
#     return CostBreakdown(
#         model_name=model_name,
#         input_tokens=input_tokens,
#         output_tokens=output_tokens,
#         total_tokens=input_tokens + output_tokens,
#         input_cost_usd=in_cost,
#         output_cost_usd=out_cost,
#         total_cost_usd=in_cost + out_cost,
#     )
#
#
# def traced_isp_diagnosis(
#     langfuse_client: Langfuse,
#     query: str,
#     user_id: str,
#     session_id: str,
#     retriever_fn: Callable[[str], List[str]],
#     tool_fn: Callable[[str, List[str]], Dict[str, Any]],
#     llm_fn: Callable[[str, List[str], Dict[str, Any]], LLMCallOutput],
#     price_table: Dict[str, Tuple[float, float]] = DEFAULT_MODEL_PRICES,
#     tags: Optional[List[str]] = None,
# ) -> TracedDiagnosisResult:
#     active_tags = tags if tags is not None else ["isp", "day29"]
#     try:
#         with langfuse_client.start_as_current_observation(
#             name="isp_diagnosis_agent",
#             as_type="agent",
#             input={"query": query},
#         ) as root_obs:
#             with propagate_attributes(
#                 user_id=user_id,
#                 session_id=session_id,
#                 tags=active_tags,
#             ):
#                 with langfuse_client.start_as_current_observation(
#                     name="isp_rag_retrieve",
#                     as_type="retriever",
#                     input={"query": query},
#                 ) as ret_obs:
#                     try:
#                         docs = retriever_fn(query)
#                         ret_obs.update(output={"docs_count": len(docs), "docs": docs})
#                     except Exception as exc:
#                         ret_obs.update(level="ERROR", status_message=str(exc))
#                         raise
#
#                 with langfuse_client.start_as_current_observation(
#                     name="isp_metric_tool",
#                     as_type="tool",
#                     input={"query": query, "docs_count": len(docs)},
#                 ) as tool_obs:
#                     try:
#                         tool_out = tool_fn(query, docs)
#                         tool_obs.update(output=tool_out)
#                     except Exception as exc:
#                         tool_obs.update(level="ERROR", status_message=str(exc))
#                         raise
#
#                 with langfuse_client.start_as_current_observation(
#                     name="isp_llm_synthesis",
#                     as_type="generation",
#                     input={"query": query, "tool_out": tool_out},
#                 ) as gen_obs:
#                     try:
#                         llm_out = llm_fn(query, docs, tool_out)
#                         cost = compute_token_cost(
#                             llm_out.model_name,
#                             llm_out.input_tokens,
#                             llm_out.output_tokens,
#                             price_table=price_table,
#                         )
#                         gen_obs.update(
#                             model=llm_out.model_name,
#                             output=llm_out.answer,
#                             usage_details={
#                                 "input": cost.input_tokens,
#                                 "output": cost.output_tokens,
#                                 "total": cost.total_tokens,
#                             },
#                             cost_details={"total": cost.total_cost_usd},
#                         )
#                     except Exception as exc:
#                         gen_obs.update(level="ERROR", status_message=str(exc))
#                         raise
#
#                 root_obs.update(output={"answer": llm_out.answer, "cost_usd": cost.total_cost_usd})
#                 trace_id = langfuse_client.get_current_trace_id()
#                 return TracedDiagnosisResult(
#                     query=query,
#                     answer=llm_out.answer,
#                     docs_count=len(docs),
#                     tool_summary=json.dumps(tool_out, ensure_ascii=False),
#                     cost=cost,
#                     trace_id=trace_id,
#                 )
#     finally:
#         langfuse_client.flush()
#
#
# def summarize_otel_trace_spans(spans: Sequence[Any]) -> TraceAuditSummary:
#     if not spans:
#         raise ValueError("spans must not be empty.")
#     roots = [s for s in spans if getattr(s, "parent", None) is None]
#     if not roots:
#         raise ValueError("No root span found.")
#     root = roots[0]
#     root_attrs = dict(getattr(root, "attributes", {}) or {})
#     trace_id = f"{root.context.trace_id:032x}"
#     sorted_all = sorted(spans, key=lambda s: getattr(s, "start_time", 0))
#     children = [s for s in sorted_all if getattr(s, "parent", None) is not None]
#     observation_types = [
#         str((getattr(s, "attributes", {}) or {}).get("langfuse.observation.type", "unknown"))
#         for s in sorted_all
#     ]
#     model_name: Optional[str] = None
#     in_tok = out_tok = tot_tok = 0
#     tot_cost = 0.0
#     for s in sorted_all:
#         attrs = dict(getattr(s, "attributes", {}) or {})
#         if attrs.get("langfuse.observation.type") == "generation":
#             model_name = attrs.get("langfuse.observation.model.name")
#             usage_raw = attrs.get("langfuse.observation.usage_details")
#             if isinstance(usage_raw, str):
#                 u = json.loads(usage_raw)
#                 in_tok += int(u.get("input", 0))
#                 out_tok += int(u.get("output", 0))
#                 tot_tok += int(u.get("total", in_tok + out_tok))
#             cost_raw = attrs.get("langfuse.observation.cost_details")
#             if isinstance(cost_raw, str):
#                 c = json.loads(cost_raw)
#                 tot_cost += float(c.get("total", 0.0))
#     tags_raw = root_attrs.get("langfuse.trace.tags", ())
#     duration_ms = (getattr(root, "end_time", 0) - getattr(root, "start_time", 0)) / 1_000_000.0
#     return TraceAuditSummary(
#         trace_id=trace_id,
#         root_name=root.name,
#         total_spans=len(spans),
#         child_span_names=[s.name for s in children],
#         observation_types=observation_types,
#         user_id=root_attrs.get("user.id"),
#         session_id=root_attrs.get("session.id"),
#         tags=list(tags_raw) if tags_raw else [],
#         model_name=model_name,
#         input_tokens=in_tok,
#         output_tokens=out_tok,
#         total_tokens=tot_tok,
#         total_cost_usd=tot_cost,
#         root_duration_ms=duration_ms,
#     )
#
#
# def create_observable_isp_app(
#     diag_fn: Callable[[str, str, str], DiagnoseResponse],
#     registry: Optional[CollectorRegistry] = None,
# ) -> FastAPI:
#     reg = registry if registry is not None else CollectorRegistry()
#     app = FastAPI(title="Observable ISP Diagnosis API")
#     req_counter = Counter(
#         "isp_diagnosis_requests_total",
#         "Total ISP diagnosis requests",
#         ["status"],
#         registry=reg,
#     )
#     tok_counter = Counter(
#         "isp_llm_tokens_total",
#         "Total LLM tokens consumed by ISP diagnosis",
#         ["token_type"],
#         registry=reg,
#     )
#     dur_hist = Histogram(
#         "isp_diagnosis_duration_seconds",
#         "ISP diagnosis latency in seconds",
#         registry=reg,
#     )
#
#     @app.post("/diagnose", response_model=DiagnoseResponse)
#     def diagnose_endpoint(req: DiagnoseRequest) -> DiagnoseResponse:
#         t0 = time.perf_counter()
#         try:
#             resp = diag_fn(req.query, req.user_id, req.session_id)
#             req_counter.labels(status="success").inc()
#             tok_counter.labels(token_type="input").inc(resp.input_tokens)
#             tok_counter.labels(token_type="output").inc(resp.output_tokens)
#             return resp
#         except Exception as exc:
#             req_counter.labels(status="error").inc()
#             raise HTTPException(status_code=500, detail=str(exc)) from exc
#         finally:
#             dur_hist.observe(time.perf_counter() - t0)
#
#     Instrumentator(registry=reg).instrument(app).expose(
#         app, endpoint="/metrics", include_in_schema=False
#     )
#     return app
#
#
# def parse_prometheus_text_metric(metrics_text: str, metric_name: str) -> float:
#     if not metric_name:
#         raise ValueError("metric_name must not be empty.")
#     total = 0.0
#     for raw_line in metrics_text.splitlines():
#         line = raw_line.strip()
#         if not line or line.startswith("#"):
#             continue
#         if not line.startswith(metric_name):
#             continue
#         rest = line[len(metric_name) :]
#         if not rest or rest[0] not in (" ", "\t", "{"):
#             continue
#         parts = line.split()
#         if len(parts) >= 2:
#             total += float(parts[-1])
#     return total
# endregion
