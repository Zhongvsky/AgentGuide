"""
Day 23 - 关卡 1：多工具生产级 ISP MCP Server（mcp v2 SDK）
===================================================================
包含 3 个工具：
1. search_isp_knowledge（已开箱内置）：检索 ISP 故障排查规范文档
2. slow_diag_probe（已开箱内置）：模拟耗时探针，用于测试客户端超时降级
3. query_isp_bug_db（【关卡 1 待手撕】）：只读 SQLite 历史缺陷库查询工具

注意：本进程通过 stdio（标准输入/输出）与 MCP Client 通信，
严禁在工具内部使用 print() 向 stdout 输出任何调试信息，以免污染 JSON-RPC 协议帧！
"""

import asyncio
import json
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import quote
from mcp.server.mcpserver import MCPServer

DB_PATH = Path(__file__).with_name("isp_bugs.db")


def init_isp_bug_db(db_path: Path = DB_PATH) -> None:
    """初始化本地测试用 ISP 历史缺陷数据库（开箱即用，幂等）"""
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS isp_bug_records (
                id INTEGER PRIMARY KEY,
                chip TEXT NOT NULL,
                module TEXT NOT NULL,
                defect TEXT NOT NULL,
                params_json TEXT NOT NULL,
                severity TEXT NOT NULL,
                root_cause TEXT NOT NULL
            )
            """)
        existing = conn.execute("SELECT COUNT(*) FROM isp_bug_records").fetchone()[0]
        if existing == 0:
            rows = [
                (
                    1,
                    "SA8155",
                    "FGF",
                    "Halo",
                    '{"guide_radius": 9, "edge_weight": 0.12}',
                    "P1",
                    "guide_radius 越界偏大且 edge_weight 过低，导致强边缘外侧亮环溢出",
                ),
                (
                    2,
                    "ORIN",
                    "TMC",
                    "ColorCast",
                    '{"highlight_rolloff": 0.95, "chroma_preserve_ratio": 0.25}',
                    "P2",
                    "高光压缩斜率过陡且色度补偿不足，导致高光区偏品红",
                ),
                (
                    3,
                    "SA8155",
                    "MFNR",
                    "Ghosting",
                    '{"motion_mask_thresh": 0.85, "dilate_radius": 1}',
                    "P1",
                    "运动掩码置信度阈值过高，漏检快速移动目标导致双轮廓鬼影",
                ),
            ]
            conn.executemany(
                """
                INSERT INTO isp_bug_records
                (id, chip, module, defect, params_json, severity, root_cause)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                rows,
            )
        conn.commit()
    finally:
        conn.close()


init_isp_bug_db()

ISP_KNOWLEDGE_BASE = [
    {
        "doc_id": "ISP-FGF-001",
        "module": "FGF",
        "defect": "Halo",
        "title": "FGF 边缘光晕（Halo）成因与参数排查",
        "content": (
            "当引导滤波（FGF）的 guide_radius 过大（> 6）且 edge_weight 过低（< 0.2）时，"
            "强边缘亮暗像素过度混合，产生亮环 Halo。推荐区间：guide_radius=[2, 6]（SA8155 基线为 4），"
            "edge_weight=[0.35, 0.6]（SA8155 基线为 0.45）。"
        ),
    },
    {
        "doc_id": "ISP-TMC-002",
        "module": "TMC",
        "defect": "ColorCast",
        "title": "TMC 色调映射高光偏色排查规范",
        "content": (
            "全局色调映射曲线高光压制过猛且未补偿色度时，会出现高光偏紫/偏品红。"
            "推荐 highlight_rolloff=[0.70, 0.85]，chroma_preserve_ratio=[0.60, 0.90]。"
        ),
    },
    {
        "doc_id": "ISP-MFNR-003",
        "module": "MFNR",
        "defect": "Ghosting",
        "title": "多帧降噪（MFNR）运动鬼影定位指南",
        "content": (
            "运动检测置信度阈值过高（> 0.7）会导致运动目标边缘残影。"
            "推荐 motion_mask_thresh=[0.35, 0.60]，并适当放大连通域膨胀半径。"
        ),
    },
]

mcp = MCPServer("isp-prod-server")


@mcp.tool()
def search_isp_knowledge(
    query: str,
    module: Optional[str] = None,
    top_k: int = 2,
) -> str:
    """在内置 ISP 故障排查规范库中检索与关键词和模块匹配的工程文档。"""
    q_lower = query.strip().lower()
    mod_filter = module.strip().upper() if module else None
    tokens = [tok for tok in q_lower.split() if tok]

    scored = []
    for item in ISP_KNOWLEDGE_BASE:
        if mod_filter and item["module"].upper() != mod_filter:
            continue
        haystack = (
            f"{item['module']} {item['defect']} {item['title']} {item['content']}"
        ).lower()
        hits = sum(1 for tok in tokens if tok in haystack)
        if hits > 0 or not tokens:
            scored.append((hits, item))

    scored.sort(key=lambda pair: pair[0], reverse=True)
    results = [pair[1] for pair in scored[: max(1, top_k)]]
    return json.dumps(
        {"ok": True, "count": len(results), "results": results},
        ensure_ascii=False,
    )


@mcp.tool()
async def slow_diag_probe(delay_sec: float = 1.5) -> str:
    """模拟耗时的底层 ISP 图像探测探针（专用于测试客户端超时与降级策略）。"""
    await asyncio.sleep(max(0.0, delay_sec))
    return json.dumps(
        {"ok": True, "status": "probe_finished", "delay_sec": delay_sec},
        ensure_ascii=False,
    )


@mcp.tool()
def query_isp_bug_db(sql: str) -> str:
    """
    【关卡 1 契约】：在只读隔离环境下执行 ISP 历史缺陷数据库（表 isp_bug_records）的 SELECT 查询。

    可用表结构参考：
    isp_bug_records(id, chip, module, defect, params_json, severity, root_cause)

    输入契约：
    - sql: 待执行的 SQL 语句字符串（允许末尾带单个分号，但不允许包含多条语句或任何写/DDL 操作）。

    输出契约（必须返回合法 JSON 字符串，ensure_ascii=False）：
    - 成功时返回：{"ok": true, "row_count": <int>, "rows": [{"col": val, ...}, ...]}（最多返回 20 行）。
    - 若语句非法（非 SELECT/WITH 查询、包含写操作关键字或存在多语句注入风险）或执行 SQL 报错：
      绝不能向 MCP 协议层抛出未捕获异常崩溃，必须返回：
      {"ok": false, "error": "<清晰的错误原因，可用于大模型自愈>"}
    - 必须同时在词法校验与 SQLite 连接模式（物理只读模式）两层保证数据库不可被篡改。
    """
    # TODO 1: 实现词法安全校验与 SQLite 物理只读查询，返回规范 JSON 字符串

    error = None
    res = {}

    # 0. 多语句和高危语句拦截
    upper_sql = sql.strip().rstrip(";").upper()

    if ";" in upper_sql:
        return json.dumps(
            {
                "ok": False,
                "rows": [],
                "row_count": 0,
                "error": f'There exist multiple orders in "{sql}".',
            }
        )

    if not (upper_sql.startswith("SELECT") or upper_sql.startswith("WITH")):
        return json.dumps(
            {
                "ok": False,
                "rows": [],
                "row_count": 0,
                "error": "Only SELECT or WITH statements are allowed.",
            }
        )

    # 1. 打开数据库
    conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    cur = conn.cursor()

    try:
        # 2. 执行 SELECT 语句
        cur.execute(sql)

        # 3. 拿到查询出来的所有列名
        columns = [col[0] for col in cur.description]

        # 4. 获取行数据
        rows = cur.fetchmany(20)

        # 5. 把列名和每行数据 zip 拼成字典列表（结构化数据）
        results = [dict(zip(columns, row)) for row in rows]

        return json.dumps(
            {
                "ok": True,
                "rows": results,
                "row_count": len(rows),
                "error": None,
            },
            ensure_ascii=False,
        )
    except Exception as e:
        return json.dumps(
            {
                "ok": False,
                "rows": [],
                "row_count": 0,
                "error": str(e),
            },
            ensure_ascii=False,
        )
    finally:
        if conn is not None:
            conn.close()


if __name__ == "__main__":
    mcp.run(transport="stdio")


# region 🙈 官方参考实现（建议卡壳20分钟或写完后再展开对照）
# @mcp.tool()
# def query_isp_bug_db(sql: str) -> str:
#     import re
#
#     cleaned = sql.strip()
#     if cleaned.endswith(";"):
#         cleaned = cleaned[:-1].strip()
#
#     if not cleaned:
#         return json.dumps({"ok": False, "error": "SQL 语句不能为空"}, ensure_ascii=False)
#     if ";" in cleaned:
#         return json.dumps(
#             {"ok": False, "error": "安全拦截：禁止在单次查询中执行多条 SQL 语句"},
#             ensure_ascii=False,
#         )
#     if not re.match(r"^(SELECT|WITH)\b", cleaned, flags=re.IGNORECASE):
#         return json.dumps(
#             {"ok": False, "error": "安全拦截：仅允许 SELECT 或 WITH 只读查询"},
#             ensure_ascii=False,
#         )
#     forbidden = r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|REPLACE|TRUNCATE|ATTACH|DETACH|PRAGMA)\b"
#     if re.search(forbidden, cleaned, flags=re.IGNORECASE):
#         return json.dumps(
#             {"ok": False, "error": "安全拦截：检测到禁止的写入或 DDL 关键字"},
#             ensure_ascii=False,
#         )
#
#     ro_uri = f"file:{quote(DB_PATH.resolve().as_posix(), safe='/:')}?mode=ro"
#     conn: Optional[sqlite3.Connection] = None
#     try:
#         conn = sqlite3.connect(ro_uri, uri=True)
#         conn.row_factory = sqlite3.Row
#         cursor = conn.execute(cleaned)
#         rows: List[Dict[str, Any]] = [dict(r) for r in cursor.fetchmany(20)]
#         return json.dumps(
#             {"ok": True, "row_count": len(rows), "rows": rows},
#             ensure_ascii=False,
#         )
#     except Exception as exc:
#         return json.dumps(
#             {"ok": False, "error": f"SQL 执行失败: {exc}"},
#             ensure_ascii=False,
#         )
#     finally:
#         if conn is not None:
#             conn.close()
# endregion
