"""
Day 21 - 关卡 1：最小可运行 ISP 知识检索 MCP Server（mcp v2 SDK）
===================================================================
注意：本进程通过 stdio（标准输入/输出）与 MCP Client 通信，
请勿在工具内部使用 print() 向 stdout 输出调试信息，以免污染 JSON-RPC 协议帧！
"""

import json
from typing import Optional
from mcp.server.mcpserver import MCPServer
import string

# 内置 ISP 领域知识库（开箱即用）
ISP_KNOWLEDGE_BASE = [
    {
        "doc_id": "ISP-FGF-001",
        "module": "FGF",
        "defect": "Halo",
        "title": "FGF 边缘光晕（Halo）成因与参数排查",
        "content": (
            "当引导滤波（FGF）的 guide_radius 过大（> 6）且 edge_weight 过低（< 0.2）时，"
            "强边缘两侧亮暗像素过度混合，会在高反差边缘外侧产生明显亮环（Halo）。"
            "推荐将 guide_radius 收敛至 [2, 6]（基线 4），edge_weight 调至 [0.35, 0.6]。"
        ),
    },
    {
        "doc_id": "ISP-TMC-002",
        "module": "TMC",
        "defect": "ColorCast",
        "title": "TMC 色调映射高光偏色排查规范",
        "content": (
            "全局色调映射曲线在高光区压缩过猛且未做色度补偿时，易出现高光截断偏紫/偏品红。"
            "需核查 highlight_rolloff 与 chroma_preserve_ratio 参数。"
        ),
    },
    {
        "doc_id": "ISP-MFNR-003",
        "module": "MFNR",
        "defect": "Ghosting",
        "title": "多帧降噪（MFNR）运动鬼影定位指南",
        "content": (
            "暗光长曝光多帧融合若运动检测置信度阈值过高，会导致运动目标边缘出现双轮廓鬼影。"
            "建议先核查 motion_mask_thresh 与连通域膨胀半径。"
        ),
    },
]

mcp = MCPServer("isp-knowledge-server")


@mcp.tool()
def search_isp_knowledge(
    query: str,
    module: Optional[str] = None,
    top_k: int = 2,
) -> str:
    """
    【关卡 1 契约】：在内置 ISP_KNOWLEDGE_BASE 中检索匹配的 ISP 故障排查知识。

    输入契约：
    - query: 检索关键词（如 "Halo"、"guide_radius"、"鬼影" 等，大小写不敏感）。
    - module: 可选的 ISP 模块过滤标签（如 "FGF"、"TMC"、"MFNR"）；为 None 或空字符串时不过滤模块。
    - top_k: 最多返回的匹配条目数（必须 >= 1）。

    输出契约：
    - 返回 JSON 字符串（ensure_ascii=False），包含字段：
      {"ok": True, "count": <命中条数>, "results": [{"doc_id": ..., "module": ..., "defect": ..., "title": ..., "content": ...}]}
    - 若无匹配条目，返回 count=0 且 results=[] 的合法 JSON 字符串。
    """
    # TODO 1: 实现基于模块过滤与关键词匹配的 ISP 知识检索，返回规范 JSON 字符串

    if not query:
        return json.dumps({"ok": False, "count": 0, "results": []}, ensure_ascii=False)

    res = []

    CN_PUNCT = "，。！？、；：“”‘’（）【】《》—…"
    ALL_STRIP_CHARS = string.punctuation + CN_PUNCT + " \t\n"
    q_words = query.lower().strip(ALL_STRIP_CHARS).split()

    hits = {}
    for idx, knowledge_dict in enumerate(ISP_KNOWLEDGE_BASE):
        if module and knowledge_dict["module"] != module.strip().upper():
            continue

        knowledge = ", ".join([v.lower() for v in knowledge_dict.values()])
        for word in list(set(q_words)):
            if word in knowledge:
                hits[idx] = hits.get(idx, 0) + 1

    if not hits:
        return json.dumps({"ok": True, "count": 0, "results": []}, ensure_ascii=False)

    hits = dict(sorted(hits.items(), key=lambda x: x[1], reverse=True))

    for idx in hits.keys():
        res.append(ISP_KNOWLEDGE_BASE[idx])

    res = res[: max(1, top_k)]

    return json.dumps(
        {"ok": True, "count": len(res), "results": res}, ensure_ascii=False
    )


if __name__ == "__main__":
    mcp.run(transport="stdio")


# region 🙈 官方参考实现（建议卡壳20分钟或写完后再展开对照）
# @mcp.tool()
# def search_isp_knowledge(
#     query: str,
#     module: Optional[str] = None,
#     top_k: int = 2,
# ) -> str:
#     q_lower = query.strip().lower()
#     mod_filter = module.strip().upper() if module else None
#
#     scored = []
#     for item in ISP_KNOWLEDGE_BASE:
#         if mod_filter and item["module"].upper() != mod_filter:
#             continue
#         haystack = f"{item['module']} {item['defect']} {item['title']} {item['content']}".lower()
#         tokens = [tok for tok in q_lower.split() if tok]
#         hits = sum(1 for tok in tokens if tok in haystack)
#         if hits > 0 or (not tokens):
#             scored.append((hits, item))
#
#     scored.sort(key=lambda pair: pair[0], reverse=True)
#     results = [pair[1] for pair in scored[: max(1, top_k)]]
#     return json.dumps(
#         {"ok": True, "count": len(results), "results": results},
#         ensure_ascii=False,
#     )
# endregion
