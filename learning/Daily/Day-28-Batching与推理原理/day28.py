"""
Day 28: Batching 与推理原理（Embedding/Rerank 批处理 + KV Cache / PagedAttention / TTFT·TPOT）
============================================================================================
本脚本为 Day 28 的闯关代码骨架（零剧透纯契约版）。
请根据各关卡的函数签名、I/O 契约与验收标准，独立完成代码实现：
1. 关卡 1：实现 split_into_batches_by_token_budget 与 batch_encode_with_bucketing（双约束切批 + 长度分桶）
2. 关卡 2：实现 batch_rerank_pairs 与 AsyncMicroBatchQueue（Cross-Encoder 批重排 + 异步动态微批队列）
3. 关卡 3：实现 estimate_kv_cache_bytes、simulate_paged_kv_allocation 与 compute_llm_latency_metrics

【闯关打靶规则】：
- 骨架仅提供业务目标与 I/O 契约，不剧透具体实现步骤；
- 实现完成后删除对应的 raise NotImplementedError 行，运行脚本逐关验收；
- 如遇卡壳超过 20 分钟，可展开文末折叠区 `# region 🙈 官方参考实现` 对照思路。
"""

import asyncio
import math
import sys
import time
from typing import Any, Callable, List, Optional, Tuple

import numpy as np
from pydantic import BaseModel
from sentence_transformers import CrossEncoder, SentenceTransformer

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
# 0. Pydantic 契约、本地模型加载与 ISP 测试语料（开箱即用）
# ==========================================


class MicroBatch(BaseModel):
    """单个微批次的切分结果与 Padding 统计"""

    indices: List[int]
    texts: List[str]
    est_tokens: int
    padded_tokens: int


class BucketingEncodeStats(BaseModel):
    """长度分桶批编码输出与 Padding 节省统计"""

    embeddings: List[List[float]]
    batch_count: int
    naive_padded_tokens: int
    bucketed_padded_tokens: int
    padding_reduction_pct: float


class RerankResult(BaseModel):
    """Cross-Encoder 批处理重排单条结果"""

    doc_idx: int
    doc_text: str
    score: float


class KVCacheEstimate(BaseModel):
    """KV Cache 显存占用估算结果"""

    total_bytes: int
    total_mb: float
    per_token_bytes: int


class PagedKVReport(BaseModel):
    """PagedAttention + Prefix Caching 块分配模拟报告"""

    naive_allocated_tokens: int
    paged_physical_blocks: int
    paged_allocated_tokens: int
    shared_prefix_blocks: int
    memory_saving_pct: float


class LatencyMetrics(BaseModel):
    """LLM 流式推理核心时延指标（TTFT / TPOT / ITL / 吞吐）"""

    ttft_ms: float
    tpot_ms: float
    itl_mean_ms: float
    itl_p95_ms: float
    total_ms: float
    output_tokens: int
    throughput_tps: float


def default_token_estimator(text: str) -> int:
    """轻量 Token 数估算器（按字符数近似估算，至少返回 1）"""
    return max(1, len(text))


def load_local_bge_models() -> Tuple[SentenceTransformer, CrossEncoder]:
    """加载本地已缓存的 BGE Embedding 与 Cross-Encoder 模型（离线免下载）"""
    embedder = SentenceTransformer("BAAI/bge-small-zh-v1.5", local_files_only=True)
    reranker = CrossEncoder("BAAI/bge-reranker-base", local_files_only=True)
    return embedder, reranker


def cosine_sim(v1: List[float], v2: List[float]) -> float:
    """计算两个向量的余弦相似度（用于校验分桶前后数值等价性）"""
    a = np.asarray(v1, dtype=np.float64)
    b = np.asarray(v2, dtype=np.float64)
    denom = float(np.linalg.norm(a) * np.linalg.norm(b))
    return float(np.dot(a, b) / denom) if denom > 0 else 0.0


MIXED_ISP_TEXTS: List[str] = [
    "SA8155 FGF Halo",
    (
        "【SA8155 ISP 引导滤波架构规范 4.2.1】Fast Guided Filter（FGF）在高对比度人像逆光边缘场景中，"
        "若 guide_radius 设置过大且 edge_weight 阈值未随曝光增益动态衰减，会导致前景发丝外侧出现明显亮边光晕（Halo），"
        "同时伴随局部对比度局部反转现象。排查时应先采样法向环带 SDF 指标，再核查 XML 标定表中的 sigma_r 曲线。"
    ),
    "暗部噪点",
    (
        "【TMC 局部色调映射与高光抑制规程】当输入 HDR 融合帧存在高动态比逆光窗口时，若全局曲线在 Knee Point 处斜率突变，"
        "容易使高光像素发生 RGB 单通道截断从而引入洋红或青色偏色。建议结合直方图统计结果调整 highlight_rolloff 增益系数，"
        "并在多帧去鬼影阶段对运动连通域施加置信度平滑过渡，防止双轮廓重影扩散到静态边缘区域。"
    ),
    "去鬼影阈值",
    (
        "【时空域联合去噪 3DNR 调试指南】低照度 16x 模拟增益下，若时域递归混合权重 alpha_t 锁定过死而未参考帧间运动置信度，"
        "移动人物衣领会出现明显拖尾残影；反之若空间域滤波核强度过高，暗部纹理细节则会发生塌陷糊化（Noise Collapse）。"
        "工程实践中推荐结合暗部局部方差与信噪比包络曲线分段配置增益 LUT。"
    ),
    "XML 参数核查",
    "TMC偏色",
    (
        "【多帧 HDR 对齐与鬼影检测模块说明】在车载前视或手持夜景长短帧融合链路中，全局单应性矩阵只能补偿相机整体微抖动，"
        "无法消除画面内部行人、车灯等非刚体局部运动。Ghost Mask 计算模块需基于归一化亮度差分生成连通域掩码，"
        "再通过形态学闭运算填充空洞并柔化边界权重，否则长帧强行叠加短帧将产生半透明重影。"
    ),
    "Halo 阈值是多少",
    "亮度直方图",
    (
        "【AE 自动曝光与闪烁抑制策略】室内 50Hz/60Hz 交流电照明环境下，若曝光时间未对齐工频半周期整数倍（10ms / 8.33ms），"
        "图像传感器行曝光会捕获周期性水平条纹闪烁（Banding）。在计算摄影多帧连拍前，必须通过 Flicker Sensor 状态位锁定抗频闪步长，"
        "避免后续融合算法将不同相位的亮暗条纹叠加成彩色伪影。"
    ),
    "SNR 计算",
    "guide_radius",
    "alpha_t 参数",
    "edge_weight",
]


# ==========================================
# 1. 关卡 1：Token 预算切批与长度分桶批处理
# ==========================================


def split_into_batches_by_token_budget(
    texts: List[str],
    max_batch_size: int,
    max_total_tokens: int,
    token_estimator: Callable[[str], int] = default_token_estimator,
) -> List[MicroBatch]:
    """
    【关卡 1A 契约】：按“最大条数”与“Token 总预算”双约束将文本序列切分为多个微批次。

    输入契约：
    - texts: 原始文本列表（保留输入顺序，允许为空）。
    - max_batch_size: 单批最大允许文本条数（必须 > 0，否则抛出 ValueError）。
    - max_total_tokens: 单批允许的最大 Token 估算总量（必须 > 0，否则抛出 ValueError）。
    - token_estimator: 单条文本 Token 长度估算函数。

    行为与输出契约：
    1. 若 `texts` 为空，返回空列表 `[]`；
    2. 按输入顺序贪心装箱：只有当追加下一条文本后同时满足
       `len(batch) <= max_batch_size` 且 `sum(tokens) <= max_total_tokens` 时才纳入当前批，否则封箱开启新批；
    3. 极端边界保护：若某单条文本自身的估算 Token 数就超过 `max_total_tokens`，
       不得丢弃或死循环，必须将其单独放入一个 1 条的 `MicroBatch` 中；
    4. 每个 `MicroBatch` 需准确填写：
       - `indices`: 该批每条文本在输入 `texts` 中的下标列表；
       - `texts`: 对应的文本列表；
       - `est_tokens`: 本批所有文本估算 Token 之和；
       - `padded_tokens`: 若本批对齐填充至批内最长长度所需的等效总槽位数，即 `max(批内各条 Token 数) * len(批内条数)`。
    """
    # TODO 1A: 实现双约束动态微批切分
    if max_batch_size <= 0 or max_total_tokens <= 0:
        raise ValueError()

    if not texts:
        return []

    res = []
    micro_batch = MicroBatch(indices=[], texts=[], est_tokens=0, padded_tokens=0)
    max_token = 0

    idx = 0
    while idx < len(texts):
        text = texts[idx]
        t = token_estimator(text)

        if micro_batch.est_tokens == 0 and t > max_total_tokens:  # 极端边界保护
            max_token = t if t > max_token else max_token
            micro_batch.indices.append(idx)
            micro_batch.texts.append(text)
            micro_batch.est_tokens += t
            micro_batch.padded_tokens = max_token * len(micro_batch.texts)
            idx += 1
        elif (
            len(micro_batch.texts) + 1 <= max_batch_size
            and micro_batch.est_tokens + t <= max_total_tokens
        ):
            max_token = t if t > max_token else max_token
            micro_batch.indices.append(idx)
            micro_batch.texts.append(text)
            micro_batch.est_tokens += t
            micro_batch.padded_tokens = max_token * len(micro_batch.texts)
            idx += 1

        else:
            res.append(micro_batch.model_copy())
            micro_batch = MicroBatch(
                indices=[], texts=[], est_tokens=0, padded_tokens=0
            )
            max_token = 0

    if micro_batch.texts:
        res.append(micro_batch.model_copy())

    return res


def batch_encode_with_bucketing(
    texts: List[str],
    encode_fn: Callable[[List[str]], List[List[float]]],
    max_batch_size: int,
    max_total_tokens: int,
    token_estimator: Callable[[str], int] = default_token_estimator,
) -> BucketingEncodeStats:
    """
    【关卡 1B 契约】：先按长度分桶组批编码，再严格还原原始顺序输出向量与 Padding 降幅统计。

    输入契约：
    - texts: 待编码的变长文本列表。
    - encode_fn: 接收一批文本 `List[str]`、返回等长向量列表 `List[List[float]]` 的批量编码函数。
    - max_batch_size / max_total_tokens / token_estimator: 同关卡 1A。

    输出与行为契约：
    1. 若 `texts` 为空，返回全零空统计结果（`embeddings=[]`, `batch_count=0` 等）；
    2. 计算 `naive_padded_tokens`：直接按原始无序 `texts` 调用 `split_into_batches_by_token_budget` 所得各批 `padded_tokens` 之和；
    3. 长度分桶编码：将文本按估算 Token 长度排序后调用 `split_into_batches_by_token_budget` 切批，
       逐批调用 `encode_fn` 获取向量，累计 `bucketed_padded_tokens` 与 `batch_count`；
    4. **顺序严格还原**：返回 `BucketingEncodeStats.embeddings[i]` 必须严格对应输入 `texts[i]` 的向量；
    5. `padding_reduction_pct = (naive_padded_tokens - bucketed_padded_tokens) / naive_padded_tokens * 100.0`
       （若分母为 0 则为 `0.0`）。
    """
    # TODO 1B: 实现长度分桶批编码与顺序还原
    if max_batch_size <= 0 or max_total_tokens <= 0:
        raise ValueError()

    if not texts:
        return BucketingEncodeStats(
            embeddings=[],
            batch_count=0,
            naive_padded_tokens=0,
            bucketed_padded_tokens=0,
            padding_reduction_pct=0,
        )

    naive_batches = split_into_batches_by_token_budget(
        texts, max_batch_size, max_total_tokens, token_estimator
    )
    naive_padded_tokens = sum(x.padded_tokens for x in naive_batches)

    text_idx_tuple_list = []
    for idx, text in enumerate(texts):
        text_idx_tuple_list.append((idx, text))

    sorted_text_idx_tuple_list = sorted(
        text_idx_tuple_list, key=lambda x: token_estimator(x[1])
    )

    texts_sorted = [text for _, text in sorted_text_idx_tuple_list]

    bucketed_batches = split_into_batches_by_token_budget(
        texts_sorted, max_batch_size, max_total_tokens, token_estimator
    )
    bucketed_padded_tokens = sum(x.padded_tokens for x in bucketed_batches)

    embeddings: List[List[float]] = [[] for _ in range(len(texts))]

    for bucketed_batch in bucketed_batches:
        embds = encode_fn(bucketed_batch.texts)
        for _idx, _embd in zip(bucketed_batch.indices, embds):
            _idx_ori = sorted_text_idx_tuple_list[_idx][0]
            embeddings[_idx_ori] = _embd

    padding_reduction_pct = (
        (naive_padded_tokens - bucketed_padded_tokens) / naive_padded_tokens * 100.0
        if naive_padded_tokens > 0
        else 0.0
    )
    return BucketingEncodeStats(
        embeddings=embeddings,
        batch_count=len(bucketed_batches),
        naive_padded_tokens=naive_padded_tokens,
        bucketed_padded_tokens=bucketed_padded_tokens,
        padding_reduction_pct=padding_reduction_pct,
    )


# ==========================================
# 2. 关卡 2：Cross-Encoder 批重排与异步微批队列
# ==========================================


def batch_rerank_pairs(
    query: str,
    docs: List[str],
    score_fn: Callable[[List[Tuple[str, str]]], List[float]],
    batch_size: int = 4,
) -> List[RerankResult]:
    """
    【关卡 2A 契约】：将 `(query, doc)` 对按 `batch_size` 分批送入 Cross-Encoder 打分并降序重排。

    输入与边界契约：
    - batch_size 必须 > 0，否则抛出 ValueError；
    - docs 为空时返回 `[]`；
    - 逐批构造 `(query, doc)` 二元组列表调用 `score_fn(chunk_pairs)`；
    - 校验每次 `score_fn` 返回的分数数量必须等于当前批长度，否则抛出 ValueError；
    - 汇总所有文档的 `RerankResult(doc_idx=原始下标, doc_text=文档内容, score=float(分值))`，
      按 `score` **从高到低**排序返回。
    """
    # TODO 2A: 实现 Cross-Encoder 分批重排
    if batch_size <= 0:
        raise ValueError()

    if not docs:
        return []

    res = []
    scores = []

    pairs = []
    for doc in docs:
        pairs.append((query, doc))
        if len(pairs) == batch_size:
            scores_p = score_fn(pairs)
            if len(scores_p) != len(pairs):
                raise ValueError()
            scores += scores_p
            pairs = []

    if pairs:
        scores_p = score_fn(pairs)
        if len(scores_p) != len(pairs):
            raise ValueError()
        scores += scores_p
        pairs = []

    for doc_idx, (doc_text, score) in enumerate(zip(docs, scores)):
        res.append(RerankResult(doc_idx=doc_idx, doc_text=doc_text, score=score))

    res = sorted(res, key=lambda x: x.score, reverse=True)
    return res


class AsyncMicroBatchQueue:
    """
    【关卡 2B 契约】：高并发单条请求的异步动态微批聚合器（Continuous/Dynamic Batching 核心思想）。

    核心契约：
    1. `__init__(self, batch_encode_fn, max_batch_size=8, max_wait_ms=20.0)`：
       - `batch_encode_fn` 为异步批量函数：`async def fn(texts: List[str]) -> List[List[float]]`；
       - 需维护统计计数属性 `self.batch_calls: int = 0` 与 `self.total_items: int = 0`；
       - `max_batch_size <= 0` 或 `max_wait_ms <= 0` 时应抛出 `ValueError`。
    2. `async def start(self) -> None` 与 `async def stop(self) -> None`：
       - 启动 / 优雅关闭后台消费 Worker 任务（幂等可重入）。
    3. `async def submit(self, text: str) -> List[float]`：
       - 若队列尚未 `start()` 或已停止，应抛出 `RuntimeError`；
       - 接收单条文本请求，挂起等待后台 Worker 凑批执行完毕后返回对应向量；
       - 攒批策略：Worker 取到当前批的第 1 条请求后，在不超过 `max_wait_ms` 的等待窗口内继续吸收队列中后续到达的请求，
         一旦**凑满 `max_batch_size` 条**或**等待超时**，立即将已收集的文本列表一次性送入 `await batch_encode_fn(batch_texts)`；
       - 异常隔离：若 `batch_encode_fn` 抛出异常（或返回长度不匹配），必须把异常传递给本批所有等待中的调用方（禁止静默挂死）。
    """

    def __init__(
        self,
        batch_encode_fn: Callable[[List[str]], Any],
        max_batch_size: int = 8,
        max_wait_ms: float = 20.0,
    ) -> None:
        # TODO 2B: 初始化异步微批队列状态
        if max_batch_size <= 0 or max_wait_ms <= 0:
            raise ValueError()

        self.batch_encode_fn = batch_encode_fn
        self.max_batch_size = max_batch_size
        self.max_wait_ms = max_wait_ms

        self.batch_calls: int = 0
        self.total_items: int = 0

        self._queue: asyncio.Queue = asyncio.Queue()
        self._task: Optional[asyncio.Task] = None

        self.started = False

    async def start(self) -> None:
        if not self.started:
            self._task = asyncio.create_task(self._worker())
            self.started = True

    async def stop(self) -> None:
        if self.started:
            self.started = False
            await self._queue.put(None)  # 3. 往队列里塞一个“下班哨兵”
            if self._task:
                await self._task  # 等后台任务彻底退出
                self._task = None

    async def submit(self, text: str) -> List[float]:
        if not self.started:
            raise RuntimeError()
        fut = asyncio.get_running_loop().create_future()  # 2. 领一张空“回执单”
        await self._queue.put((text, fut))
        return await fut  # 挂起等待 Worker 给这张回执单填结果

    async def _worker(self) -> None:
        while True:
            first = await self._queue.get()  # 没请求时在这挂起，不占 CPU
            if first is None:
                break
            batch = [first]
            deadline = time.perf_counter() + self.max_wait_ms / 1000.0
            while len(batch) < self.max_batch_size:
                rem = deadline - time.perf_counter()
                if rem <= 0:
                    break
                try:
                    # 4. 在剩余时间预算内继续等下一条，超时则立刻发车
                    nxt = await asyncio.wait_for(self._queue.get(), timeout=rem)
                    if nxt is None:
                        await self._queue.put(None)  # 先把本批算完，下轮再退出
                        break
                    batch.append(nxt)
                except asyncio.TimeoutError:
                    break

            batch_texts = [text for text, _ in batch]
            batch_futs = [fut for _, fut in batch]

            try:
                batch_vecs = await self.batch_encode_fn(batch_texts)
                self.batch_calls += 1
                self.total_items += len(batch)
                if len(batch_vecs) != len(batch_futs):
                    raise ValueError()
                for vec, fut in zip(batch_vecs, batch_futs):
                    fut.set_result(vec)
            except Exception as e:
                for _, fut in batch:
                    if not fut.done():
                        fut.set_exception(e)


# ==========================================
# 3. 关卡 3：KV Cache 显存账本、PagedAttention 与 TTFT/TPOT
# ==========================================


def estimate_kv_cache_bytes(
    num_layers: int,
    num_kv_heads: int,
    head_dim: int,
    seq_len: int,
    batch_size: int = 1,
    dtype_bytes: int = 2,
) -> KVCacheEstimate:
    """
    【关卡 3A 契约】：计算自回归 Transformer 推理时 KV Cache 的精确显存占用。

    输入契约：
    - 所有参数均必须 > 0，否则抛出 ValueError。

    计算契约：
    - `per_token_bytes = 2 * num_layers * num_kv_heads * head_dim * dtype_bytes`（2 表示 Key 和 Value 两份张量）；
    - `total_bytes = per_token_bytes * seq_len * batch_size`；
    - `total_mb = total_bytes / (1024 * 1024)`。
    """
    # TODO 3A: 实现 KV Cache 显存估算
    if (
        num_layers <= 0
        or num_kv_heads <= 0
        or head_dim <= 0
        or seq_len <= 0
        or batch_size <= 0
        or dtype_bytes <= 0
    ):
        raise ValueError()
    per_token_bytes = 2 * num_layers * num_kv_heads * head_dim * dtype_bytes
    total_bytes = per_token_bytes * seq_len * batch_size
    total_mb = total_bytes / (1024 * 1024)
    return KVCacheEstimate(
        total_bytes=total_bytes, total_mb=total_mb, per_token_bytes=per_token_bytes
    )


def simulate_paged_kv_allocation(
    prompt_lens: List[int],
    gen_lens: List[int],
    max_model_len: int,
    block_size: int = 16,
    shared_prefix_len: int = 0,
) -> PagedKVReport:
    """
    【关卡 3B 契约】：模拟并对比“传统连续最大长预分配”与“PagedAttention + Prefix Caching”的显存利用率。

    输入与边界契约：
    - `len(prompt_lens) != len(gen_lens)`、`block_size <= 0`、`max_model_len <= 0` 或 `shared_prefix_len < 0` 时抛出 ValueError；
    - 任何请求存在负长度，或单条总长度 `prompt_lens[i] + gen_lens[i] > max_model_len` 时抛出 ValueError；
    - 若 `shared_prefix_len > 0` 且请求列表非空，若 `shared_prefix_len > min(prompt_lens)` 也应抛出 ValueError（公共前缀不能超过任意一条请求自身的输入长度）；
    - 若输入请求列表为空，返回全零 `PagedKVReport`。

    计算契约：
    1. 传统连续预分配（按最大上下文长度静态预留）：
       `naive_allocated_tokens = len(prompt_lens) * max_model_len`；
    2. Prefix Caching + PagedAttention 按块按需分配：
       - 只有**完整填满** `block_size` 的公共前缀块才能安全只读共享：
         `shared_prefix_blocks = shared_prefix_len // block_size`；
       - 公共前缀覆盖的共享 Token 数为 `shared_tokens = shared_prefix_blocks * block_size`；
       - 对每条请求 `i`，其总序列长为 `seq_i = prompt_lens[i] + gen_lens[i]`，
         私有独占部分长度为 `seq_i - shared_tokens`，所需私有物理块数为 `ceil((seq_i - shared_tokens) / block_size)`；
       - 总物理块数 `paged_physical_blocks = shared_prefix_blocks + sum(各请求私有物理块数)`；
       - PagedAttention 总占用槽位 `paged_allocated_tokens = paged_physical_blocks * block_size`；
       - `memory_saving_pct = (naive_allocated_tokens - paged_allocated_tokens) / naive_allocated_tokens * 100.0`。
    """
    # TODO 3B: 实现 PagedAttention + Prefix Caching 块分配模拟
    if (
        len(prompt_lens) != len(gen_lens)
        or block_size <= 0
        or max_model_len <= 0
        or shared_prefix_len < 0
        or (prompt_lens and shared_prefix_len > np.min(prompt_lens))
    ):
        raise ValueError()

    if not prompt_lens:
        return PagedKVReport(
            naive_allocated_tokens=0,
            paged_physical_blocks=0,
            paged_allocated_tokens=0,
            shared_prefix_blocks=0,
            memory_saving_pct=0,
        )

    naive_allocated_tokens = len(prompt_lens) * max_model_len

    shared_prefix_blocks = shared_prefix_len // block_size
    shared_tokens = shared_prefix_blocks * block_size
    paged_physical_blocks = shared_prefix_blocks
    for i in range(len(prompt_lens)):
        if (
            prompt_lens[i] < 0
            or gen_lens[i] < 0
            or prompt_lens[i] + gen_lens[i] > max_model_len
        ):
            raise ValueError()
        seq_i = prompt_lens[i] + gen_lens[i]
        private_tokens_i = seq_i - shared_tokens
        private_blocks_i = math.ceil(private_tokens_i / block_size)
        paged_physical_blocks += private_blocks_i
    paged_allocated_tokens = paged_physical_blocks * block_size
    memory_saving_pct = (
        (naive_allocated_tokens - paged_allocated_tokens)
        / naive_allocated_tokens
        * 100.0
    )
    return PagedKVReport(
        naive_allocated_tokens=naive_allocated_tokens,
        paged_physical_blocks=paged_physical_blocks,
        paged_allocated_tokens=paged_allocated_tokens,
        shared_prefix_blocks=shared_prefix_blocks,
        memory_saving_pct=memory_saving_pct,
    )


def compute_llm_latency_metrics(
    request_start_s: float,
    token_timestamps_s: List[float],
) -> LatencyMetrics:
    """
    【关卡 3C 契约】：根据流式推理时间戳序列计算 TTFT、TPOT、ITL（均值/P95）与端到端输出吞吐。

    输入与边界契约：
    - `token_timestamps_s` 不能为空，所有时间戳必须 `>= request_start_s` 且严格非递减（`t[i] >= t[i-1]`），否则抛出 ValueError。

    计算契约：
    1. `ttft_ms = (token_timestamps_s[0] - request_start_s) * 1000.0`；
    2. `total_ms = (token_timestamps_s[-1] - request_start_s) * 1000.0`；
    3. 相邻 Token 间隔序列 `itls_ms = [(t[i] - t[i-1]) * 1000.0 for i in 1..N-1]`：
       - 当输出超过 1 个 Token 时，`tpot_ms = itl_mean_ms = mean(itls_ms)`，`itl_p95_ms` 为 `itls_ms` 的第 95 百分位数（如 `np.percentile(itls_ms, 95)`）；
       - 若仅输出 1 个 Token，`tpot_ms = itl_mean_ms = itl_p95_ms = 0.0`；
    4. `output_tokens = len(token_timestamps_s)`；
    5. `throughput_tps = output_tokens / (total_ms / 1000.0)`（若 `total_ms <= 0` 则为 `0.0`）。
    """
    # TODO 3C: 实现 LLM 流式推理时延与吞吐指标统计
    if not token_timestamps_s or any(t < request_start_s for t in token_timestamps_s):
        raise ValueError()
    for i in range(1, len(token_timestamps_s)):
        if token_timestamps_s[i] < token_timestamps_s[i - 1]:
            raise ValueError()

    ttft_ms = (token_timestamps_s[0] - request_start_s) * 1000.0
    total_ms = (token_timestamps_s[-1] - request_start_s) * 1000.0
    itls_ms = [
        (token_timestamps_s[i] - token_timestamps_s[i - 1]) * 1000.0
        for i in range(1, len(token_timestamps_s))
    ]
    if len(token_timestamps_s) > 1:
        tpot_ms = itl_mean_ms = float(np.mean(itls_ms))
        itl_p95_ms = float(np.percentile(itls_ms, 95))
    else:
        tpot_ms = itl_mean_ms = itl_p95_ms = 0.0
    output_tokens = len(token_timestamps_s)
    throughput_tps = output_tokens / (total_ms / 1000.0) if total_ms > 0 else 0.0

    return LatencyMetrics(
        ttft_ms=ttft_ms,
        tpot_ms=tpot_ms,
        itl_mean_ms=itl_mean_ms,
        itl_p95_ms=itl_p95_ms,
        total_ms=total_ms,
        output_tokens=output_tokens,
        throughput_tps=throughput_tps,
    )


# ==========================================
# 4. 验收测试主循环（开箱即用）
# ==========================================


async def main() -> None:
    print("=" * 80)
    print("【Day 28 实战】：Batching 批处理与大模型推理底层原理量化验证")
    print("=" * 80)

    print("\n📦 正在加载本地缓存的 BGE 模型（Embedding + Cross-Encoder）...")
    t_load = time.perf_counter()
    embedder, reranker = load_local_bge_models()
    print(f"   - 模型加载完成（耗时 {(time.perf_counter() - t_load):.2f}s）")

    def real_encode(batch_texts: List[str]) -> List[List[float]]:
        arr = embedder.encode(
            batch_texts, normalize_embeddings=True, show_progress_bar=False
        )
        return arr.tolist()

    # ------------------------------------------
    # 测试 1：关卡 1 Token 预算切批、长度分桶与 BGE A/B 对照
    # ------------------------------------------
    print("\n🔍 【测试 1：关卡 1 Token 预算切批 & 长度分桶 A/B 对比】")
    batches = split_into_batches_by_token_budget(
        MIXED_ISP_TEXTS, max_batch_size=4, max_total_tokens=260
    )
    assert len(batches) > 1
    assert sum(len(b.indices) for b in batches) == len(MIXED_ISP_TEXTS)
    assert [idx for b in batches for idx in b.indices] == list(
        range(len(MIXED_ISP_TEXTS))
    )

    stats = batch_encode_with_bucketing(
        MIXED_ISP_TEXTS,
        encode_fn=real_encode,
        max_batch_size=4,
        max_total_tokens=260,
    )
    print(
        f"   - 批次数: {stats.batch_count} | 无序 Padding: {stats.naive_padded_tokens} | "
        f"分桶后 Padding: {stats.bucketed_padded_tokens} | 浪费降幅: {stats.padding_reduction_pct:.1f}%"
    )
    assert len(stats.embeddings) == len(MIXED_ISP_TEXTS)
    assert (
        stats.padding_reduction_pct > 15.0
    ), f"分桶后 Padding 降幅过小 ({stats.padding_reduction_pct:.1f}%)，请检查是否按长度排序后再切批！"

    # 验证数值与顺序严格等价
    t_single = time.perf_counter()
    single_vecs = [real_encode([t])[0] for t in MIXED_ISP_TEXTS]
    single_ms = (time.perf_counter() - t_single) * 1000.0

    t_bucket = time.perf_counter()
    _ = batch_encode_with_bucketing(
        MIXED_ISP_TEXTS, encode_fn=real_encode, max_batch_size=4, max_total_tokens=260
    )
    bucket_ms = (time.perf_counter() - t_bucket) * 1000.0

    min_cos = min(cosine_sim(a, b) for a, b in zip(stats.embeddings, single_vecs))
    print(
        f"   - 顺序等价最小余弦相似度: {min_cos:.6f} | "
        f"逐条单呼: {single_ms:.1f} ms vs 分桶批处理: {bucket_ms:.1f} ms"
    )
    assert min_cos > 0.9999, f"分桶后向量顺序或数值异常！min_cos={min_cos}"
    print("✅ 关卡 1 通过！")

    # ------------------------------------------
    # 测试 2：关卡 2 Cross-Encoder 批重排 & AsyncMicroBatchQueue
    # ------------------------------------------
    print("\n" + "=" * 80)
    print("🔍 【测试 2：关卡 2 Cross-Encoder 批重排 & AsyncMicroBatchQueue 并发聚批】")

    def real_score(pairs: List[Tuple[str, str]]) -> List[float]:
        scores = reranker.predict(pairs, show_progress_bar=False)
        return [float(s) for s in scores]

    cand_docs = [t for t in MIXED_ISP_TEXTS if len(t) > 20]
    reranked = batch_rerank_pairs(
        query="SA8155 FGF 人像逆光边缘亮边光晕 Halo 怎么排查",
        docs=cand_docs,
        score_fn=real_score,
        batch_size=3,
    )
    print(
        f"   - 批重排候选数: {len(reranked)} | Top-1 分数: {reranked[0].score:.4f} | "
        f"Top-1 片段: {reranked[0].doc_text[:34]}..."
    )
    assert len(reranked) == len(cand_docs)
    assert reranked[0].score >= reranked[-1].score
    assert "Fast Guided Filter" in reranked[0].doc_text

    async def async_mock_batch_encode(batch: List[str]) -> List[List[float]]:
        await asyncio.sleep(0.015)
        return real_encode(batch)

    queue = AsyncMicroBatchQueue(
        async_mock_batch_encode, max_batch_size=4, max_wait_ms=25.0
    )
    await queue.start()
    try:
        concurrent_inputs = MIXED_ISP_TEXTS[:10]
        concurrent_vecs = await asyncio.gather(
            *(queue.submit(txt) for txt in concurrent_inputs)
        )
    finally:
        await queue.stop()

    print(
        f"   - 并发请求数: {queue.total_items} | 实际底层批调用次数: {queue.batch_calls} "
        f"(平均每批 {queue.total_items / max(1, queue.batch_calls):.2f} 条)"
    )
    assert queue.total_items == 10
    assert (
        1 <= queue.batch_calls <= 4
    ), f"10 并发未成功聚合微批！batch_calls={queue.batch_calls}"
    q_min_cos = min(cosine_sim(a, b) for a, b in zip(concurrent_vecs, single_vecs[:10]))
    assert q_min_cos > 0.9999, f"异步微批结果分发错位！min_cos={q_min_cos}"
    print("✅ 关卡 2 通过！")

    # ------------------------------------------
    # 测试 3：关卡 3 KV Cache / PagedAttention / TTFT·TPOT 量化验证
    # ------------------------------------------
    print("\n" + "=" * 80)
    print("🔍 【测试 3：关卡 3 KV Cache 显存账本、PagedAttention 与 TTFT/TPOT】")
    # 对照 Llama-3-8B (GQA: 32层, 8个KV头, head_dim=128) vs MHA (32个KV头)
    gqa_kv = estimate_kv_cache_bytes(
        num_layers=32,
        num_kv_heads=8,
        head_dim=128,
        seq_len=8192,
        batch_size=16,
        dtype_bytes=2,
    )
    mha_kv = estimate_kv_cache_bytes(
        num_layers=32,
        num_kv_heads=32,
        head_dim=128,
        seq_len=8192,
        batch_size=16,
        dtype_bytes=2,
    )
    print(
        f"   - [seq=8192, B=16, FP16] MHA KV Cache: {mha_kv.total_mb / 1024:.2f} GB | "
        f"GQA(8-head) KV Cache: {gqa_kv.total_mb / 1024:.2f} GB (节省 {(1 - gqa_kv.total_bytes / mha_kv.total_bytes) * 100:.1f}%)"
    )
    assert gqa_kv.total_bytes * 4 == mha_kv.total_bytes
    assert math.isclose(gqa_kv.total_mb, 16384.0, rel_tol=1e-6)

    # 模拟 8 个共享长 System/Tools 前缀（2048 tokens）的 Agent 请求
    paged_report = simulate_paged_kv_allocation(
        prompt_lens=[2100, 2150, 2080, 2240, 2090, 2110, 2300, 2060],
        gen_lens=[120, 85, 200, 150, 90, 64, 310, 110],
        max_model_len=8192,
        block_size=16,
        shared_prefix_len=2048,
    )
    print(
        f"   - [8请求共享2048前缀, max=8192] 传统预分配: {paged_report.naive_allocated_tokens} tok | "
        f"Paged+Prefix: {paged_report.paged_allocated_tokens} tok ({paged_report.paged_physical_blocks}块, 共享{paged_report.shared_prefix_blocks}块) | "
        f"显存节省: {paged_report.memory_saving_pct:.1f}%"
    )
    assert paged_report.shared_prefix_blocks == 128
    assert paged_report.memory_saving_pct > 75.0

    # 模拟流式 Token 时间戳
    ts = [100.0, 100.28, 100.31, 100.34, 100.37, 100.40, 100.52, 100.55]
    lat = compute_llm_latency_metrics(request_start_s=ts[0], token_timestamps_s=ts[1:])
    print(
        f"   - TTFT: {lat.ttft_ms:.1f} ms | TPOT: {lat.tpot_ms:.1f} ms/tok | "
        f"ITL P95: {lat.itl_p95_ms:.1f} ms | 总耗时: {lat.total_ms:.1f} ms | 吞吐: {lat.throughput_tps:.1f} tok/s"
    )
    assert math.isclose(lat.ttft_ms, 280.0, abs_tol=1e-4)
    assert math.isclose(lat.tpot_ms, 45.0, abs_tol=1e-4)
    assert lat.itl_p95_ms > 90.0
    assert lat.output_tokens == 7
    print("✅ 关卡 3 通过！")

    print("\n" + "=" * 80)
    print(
        "🎉 [PASSED]: Day 28 关卡全通！Batching 批处理与大模型推理底层原理量化验证完成！"
    )
    print("=" * 80)


if __name__ == "__main__":
    asyncio.run(main())


# region 🙈 官方参考实现（建议卡壳20分钟或写完后再展开对照）
# def split_into_batches_by_token_budget(
#     texts: List[str],
#     max_batch_size: int,
#     max_total_tokens: int,
#     token_estimator: Callable[[str], int] = default_token_estimator,
# ) -> List[MicroBatch]:
#     if max_batch_size <= 0 or max_total_tokens <= 0:
#         raise ValueError("max_batch_size and max_total_tokens must be positive.")
#     if not texts:
#         return []
#
#     batches: List[MicroBatch] = []
#     cur_indices: List[int] = []
#     cur_texts: List[str] = []
#     cur_lens: List[int] = []
#     cur_sum = 0
#
#     for idx, text in enumerate(texts):
#         tok_len = max(1, int(token_estimator(text)))
#         would_exceed = cur_texts and (
#             len(cur_texts) + 1 > max_batch_size or cur_sum + tok_len > max_total_tokens
#         )
#         if would_exceed:
#             batches.append(
#                 MicroBatch(
#                     indices=cur_indices,
#                     texts=cur_texts,
#                     est_tokens=cur_sum,
#                     padded_tokens=max(cur_lens) * len(cur_texts),
#                 )
#             )
#             cur_indices, cur_texts, cur_lens, cur_sum = [], [], [], 0
#
#         cur_indices.append(idx)
#         cur_texts.append(text)
#         cur_lens.append(tok_len)
#         cur_sum += tok_len
#
#     if cur_texts:
#         batches.append(
#             MicroBatch(
#                 indices=cur_indices,
#                 texts=cur_texts,
#                 est_tokens=cur_sum,
#                 padded_tokens=max(cur_lens) * len(cur_texts),
#             )
#         )
#     return batches
#
#
# def batch_encode_with_bucketing(
#     texts: List[str],
#     encode_fn: Callable[[List[str]], List[List[float]]],
#     max_batch_size: int,
#     max_total_tokens: int,
#     token_estimator: Callable[[str], int] = default_token_estimator,
# ) -> BucketingEncodeStats:
#     if not texts:
#         return BucketingEncodeStats(
#             embeddings=[],
#             batch_count=0,
#             naive_padded_tokens=0,
#             bucketed_padded_tokens=0,
#             padding_reduction_pct=0.0,
#         )
#
#     naive_batches = split_into_batches_by_token_budget(
#         texts, max_batch_size, max_total_tokens, token_estimator
#     )
#     naive_padded = sum(b.padded_tokens for b in naive_batches)
#
#     indexed = sorted(
#         enumerate(texts),
#         key=lambda pair: max(1, int(token_estimator(pair[1]))),
#     )
#     sorted_orig_indices = [orig_idx for orig_idx, _ in indexed]
#     sorted_texts = [txt for _, txt in indexed]
#
#     bucketed_batches = split_into_batches_by_token_budget(
#         sorted_texts, max_batch_size, max_total_tokens, token_estimator
#     )
#     bucketed_padded = sum(b.padded_tokens for b in bucketed_batches)
#
#     restored: List[Optional[List[float]]] = [None] * len(texts)
#     for b in bucketed_batches:
#         vecs = encode_fn(b.texts)
#         if len(vecs) != len(b.texts):
#             raise ValueError("encode_fn output count mismatch.")
#         for sorted_pos, vec in zip(b.indices, vecs):
#             orig_idx = sorted_orig_indices[sorted_pos]
#             restored[orig_idx] = vec
#
#     reduction = (
#         (naive_padded - bucketed_padded) / naive_padded * 100.0
#         if naive_padded > 0
#         else 0.0
#     )
#     return BucketingEncodeStats(
#         embeddings=[v for v in restored if v is not None],
#         batch_count=len(bucketed_batches),
#         naive_padded_tokens=naive_padded,
#         bucketed_padded_tokens=bucketed_padded,
#         padding_reduction_pct=reduction,
#     )
#
#
# def batch_rerank_pairs(
#     query: str,
#     docs: List[str],
#     score_fn: Callable[[List[Tuple[str, str]]], List[float]],
#     batch_size: int = 4,
# ) -> List[RerankResult]:
#     if batch_size <= 0:
#         raise ValueError("batch_size must be positive.")
#     if not docs:
#         return []
#
#     results: List[RerankResult] = []
#     for start in range(0, len(docs), batch_size):
#         chunk_docs = docs[start : start + batch_size]
#         pairs = [(query, d) for d in chunk_docs]
#         scores = score_fn(pairs)
#         if len(scores) != len(chunk_docs):
#             raise ValueError("score_fn output length mismatch.")
#         for offset, (doc_text, sc) in enumerate(zip(chunk_docs, scores)):
#             results.append(
#                 RerankResult(
#                     doc_idx=start + offset,
#                     doc_text=doc_text,
#                     score=float(sc),
#                 )
#             )
#     results.sort(key=lambda r: r.score, reverse=True)
#     return results
#
#
# class AsyncMicroBatchQueue:
#     def __init__(
#         self,
#         batch_encode_fn: Callable[[List[str]], Any],
#         max_batch_size: int = 8,
#         max_wait_ms: float = 20.0,
#     ) -> None:
#         if max_batch_size <= 0 or max_wait_ms <= 0:
#             raise ValueError("max_batch_size and max_wait_ms must be positive.")
#         self._batch_encode_fn = batch_encode_fn
#         self._max_batch_size = max_batch_size
#         self._max_wait_s = max_wait_ms / 1000.0
#         self._queue: Optional[asyncio.Queue[Optional[Tuple[str, asyncio.Future]]]] = None
#         self._worker_task: Optional[asyncio.Task[None]] = None
#         self._running = False
#         self.batch_calls: int = 0
#         self.total_items: int = 0
#
#     async def start(self) -> None:
#         if self._running:
#             return
#         self._queue = asyncio.Queue()
#         self._running = True
#         self._worker_task = asyncio.create_task(self._worker_loop())
#
#     async def stop(self) -> None:
#         if not self._running:
#             return
#         self._running = False
#         if self._queue is not None:
#             await self._queue.put(None)
#         if self._worker_task is not None:
#             await self._worker_task
#             self._worker_task = None
#
#     async def submit(self, text: str) -> List[float]:
#         if not self._running or self._queue is None:
#             raise RuntimeError("AsyncMicroBatchQueue is not running.")
#         loop = asyncio.get_running_loop()
#         fut: asyncio.Future[List[float]] = loop.create_future()
#         await self._queue.put((text, fut))
#         return await fut
#
#     async def _worker_loop(self) -> None:
#         assert self._queue is not None
#         while True:
#             first = await self._queue.get()
#             if first is None:
#                 break
#             batch: List[Tuple[str, asyncio.Future]] = [first]
#             deadline = time.monotonic() + self._max_wait_s
#             while len(batch) < self._max_batch_size:
#                 remaining = deadline - time.monotonic()
#                 if remaining <= 0:
#                     break
#                 try:
#                     nxt = await asyncio.wait_for(self._queue.get(), timeout=remaining)
#                 except asyncio.TimeoutError:
#                     break
#                 if nxt is None:
#                     await self._queue.put(None)
#                     break
#                 batch.append(nxt)
#
#             texts = [t for t, _ in batch]
#             futs = [f for _, f in batch]
#             try:
#                 res = self._batch_encode_fn(texts)
#                 if asyncio.iscoroutine(res):
#                     res = await res
#                 if len(res) != len(futs):
#                     raise ValueError("batch_encode_fn output length mismatch.")
#                 self.batch_calls += 1
#                 self.total_items += len(texts)
#                 for fut, vec in zip(futs, res):
#                     if not fut.done():
#                         fut.set_result(vec)
#             except Exception as exc:
#                 for fut in futs:
#                     if not fut.done():
#                         fut.set_exception(exc)
#
#
# def estimate_kv_cache_bytes(
#     num_layers: int,
#     num_kv_heads: int,
#     head_dim: int,
#     seq_len: int,
#     batch_size: int = 1,
#     dtype_bytes: int = 2,
# ) -> KVCacheEstimate:
#     if min(num_layers, num_kv_heads, head_dim, seq_len, batch_size, dtype_bytes) <= 0:
#         raise ValueError("All KV Cache parameters must be positive.")
#     per_token_bytes = 2 * num_layers * num_kv_heads * head_dim * dtype_bytes
#     total_bytes = per_token_bytes * seq_len * batch_size
#     return KVCacheEstimate(
#         total_bytes=total_bytes,
#         total_mb=total_bytes / (1024.0 * 1024.0),
#         per_token_bytes=per_token_bytes,
#     )
#
#
# def simulate_paged_kv_allocation(
#     prompt_lens: List[int],
#     gen_lens: List[int],
#     max_model_len: int,
#     block_size: int = 16,
#     shared_prefix_len: int = 0,
# ) -> PagedKVReport:
#     if (
#         len(prompt_lens) != len(gen_lens)
#         or block_size <= 0
#         or max_model_len <= 0
#         or shared_prefix_len < 0
#     ):
#         raise ValueError("Invalid arguments for PagedAttention simulation.")
#     if not prompt_lens:
#         return PagedKVReport(
#             naive_allocated_tokens=0,
#             paged_physical_blocks=0,
#             paged_allocated_tokens=0,
#             shared_prefix_blocks=0,
#             memory_saving_pct=0.0,
#         )
#     if any(p < 0 or g < 0 for p, g in zip(prompt_lens, gen_lens)):
#         raise ValueError("Sequence lengths cannot be negative.")
#     if any(p + g > max_model_len for p, g in zip(prompt_lens, gen_lens)):
#         raise ValueError("Total sequence length exceeds max_model_len.")
#     if shared_prefix_len > min(prompt_lens):
#         raise ValueError("shared_prefix_len cannot exceed min(prompt_lens).")
#
#     naive_tokens = len(prompt_lens) * max_model_len
#     shared_blocks = shared_prefix_len // block_size
#     shared_tokens = shared_blocks * block_size
#     private_blocks = 0
#     for p, g in zip(prompt_lens, gen_lens):
#         rem = (p + g) - shared_tokens
#         private_blocks += math.ceil(rem / block_size)
#
#     total_blocks = shared_blocks + private_blocks
#     paged_tokens = total_blocks * block_size
#     saving_pct = (naive_tokens - paged_tokens) / naive_tokens * 100.0
#     return PagedKVReport(
#         naive_allocated_tokens=naive_tokens,
#         paged_physical_blocks=total_blocks,
#         paged_allocated_tokens=paged_tokens,
#         shared_prefix_blocks=shared_blocks,
#         memory_saving_pct=saving_pct,
#     )
#
#
# def compute_llm_latency_metrics(
#     request_start_s: float,
#     token_timestamps_s: List[float],
# ) -> LatencyMetrics:
#     if not token_timestamps_s:
#         raise ValueError("token_timestamps_s cannot be empty.")
#     if token_timestamps_s[0] < request_start_s:
#         raise ValueError("First token timestamp cannot precede request_start_s.")
#     for i in range(1, len(token_timestamps_s)):
#         if token_timestamps_s[i] < token_timestamps_s[i - 1]:
#             raise ValueError("token_timestamps_s must be non-decreasing.")
#
#     ttft_ms = (token_timestamps_s[0] - request_start_s) * 1000.0
#     total_ms = (token_timestamps_s[-1] - request_start_s) * 1000.0
#     if len(token_timestamps_s) > 1:
#         itls_ms = [
#             (token_timestamps_s[i] - token_timestamps_s[i - 1]) * 1000.0
#             for i in range(1, len(token_timestamps_s))
#         ]
#         tpot_ms = sum(itls_ms) / len(itls_ms)
#         itl_mean_ms = tpot_ms
#         itl_p95_ms = float(np.percentile(itls_ms, 95))
#     else:
#         tpot_ms = itl_mean_ms = itl_p95_ms = 0.0
#
#     output_tokens = len(token_timestamps_s)
#     throughput_tps = output_tokens / (total_ms / 1000.0) if total_ms > 0 else 0.0
#     return LatencyMetrics(
#         ttft_ms=ttft_ms,
#         tpot_ms=tpot_ms,
#         itl_mean_ms=itl_mean_ms,
#         itl_p95_ms=itl_p95_ms,
#         total_ms=total_ms,
#         output_tokens=output_tokens,
#         throughput_tps=throughput_tps,
#     )
# endregion
