# 62 天学习进度追踪

## 节奏设定

- **学习节奏**：按需推进（不限周几），触发且未锁定即推进当前学习日（2026-11-28 起取消“每周一至周三学习、周四至周日休息”的星期限制）
- **时间预算**：单次实操约 2 小时（有效纯编码 + 调试控制在 ~90 分钟内）
- **start_date**: 2026-10-20（周二，第 1 个学习日）
- **预计完成**: 按需推进动态排期（共 62 个学习日：60 天主体 + 第 3 周 2 天深化；截至 Day 28 已完成 28 / 62）
- 说明：「Day N」= 第 N 个学习日，**不是自然日**；进度只由 next_day 驱动，不按日期差推算
- 起始周说明：10-19（周一）不计入，第 1 周实际只有 10-20、10-21 两个学习日；Day 3 从 2026-10-26 周一开始

## 当前状态

- **next_day**: 35（下一个待下发的学习日）
- **next_day 锁定**: 否（Day 32–33 已通关，Day 34 已预下发待打卡）
- **已下发学习日数**: 32（跳过 Day 29–31，当前已预下发至 Day 34）
- **已完成学习日数**: 30（Day 1–28、Day 32–33 通关；Day 29–31 已跳过；Day 34 已预下发待打卡；全路线共 62 个学习日）
- **连续未完成**: 0
- **待下发草稿**: 无
- **路线图**: learning/learning-roadmap.md
- **任务卡目录**: learning/learning-cards/
- **当前阶段**: 第 6 周 · LangGraph + VLM 多模态 + Agent Eval（Day 32–39，已完成 Day 32–33）

## 打卡记录

| Day | 学习日 | 主题 | 打卡项 | 状态 | 收获 |
|---|---|---|---|---|---|
| — | — | （自 2026-10-20 起记录） | — | — | — |
| 1 | 2026-10-20 周二 | FastAPI 快速入门 | ①Hello World 接口跑通 ②/chat 接口接 Pydantic 请求体 | 已完成 | 三路由（`/`、`/items/`、`/chat`）+ Pydantic 模型跑通，`/docs` 可直接调试 |
| 2 | 2026-10-21 周三 | LangChain 核心概念 | ①LCEL 跑通 prompt\|model\|parser 最小链 ②/chat 从 mock 换成真实 chain | 已完成 | `init_chat_model` 接本地 127.0.0.1:9527，`/chat_lcel_invoke` 返回模型真实输出；`astream` 流式仍注释，留到第 4 周异步一起补 |
| 3 | 2026-10-26 周一 | RAG Part 1：加载与分割 | ①SimpleDirectoryReader 加载 PDF+MD 并打印 metadata ②SentenceSplitter 1024/200 与 256/30 对比块数与均值 | 已完成 | `split(size, overlap)` 抽出后跑出两组对照；`load_data()[0]` 已去掉，改为遍历全部 docs |
| 4 | 2026-10-27 周二 | RAG Part 2：向量化与存储 | ①SentenceTransformer 编码 nodes 并对比相近/不相关句子余弦 ②FAISS IndexFlatIP 建索引→存盘→加载→3 个 query 检索 top-3 | 已完成 | 两组余弦对照 + IndexFlatIP 落盘重载 top-3 全跑通；自己踩出 `faiss.write_index` 中文路径报错，改用 `serialize_index` + Python 落盘 |
| 5 | 2026-10-28 周三 | 手撕 Naive RAG 系统（前半） | ①封装 build_index/load_index + faiss.index/chunks.json 落盘重载 ②answer(q) 端到端 3 问（可直答/换说法/文中没有） | 已完成 | 端到端跑通：153 块建索引、3 问答案带 `[Doc n]` 引用、文外问题正确回「资料中未提及」；build/load/retrieve/answer 已分层，便于 Day 6 包 API |
| 6 | 2026-11-03 周二 | 手撕 Naive RAG 系统（后半：API 封装） | ①lifespan 加载索引 + `POST /ingest`、`POST /ask`（返回 answer + citations），uvicorn 起服务 /docs 可试 ②补三处遗留（-1 越界、meta.json 新鲜度校验、建库参数统一）并让 score/snippet 进响应 | 已完成 | 2026-11-04 实测复核 5 条中 4 条通过：/ingest 默认 200（chunks 12）、force 走 512/128 建 12 块、meta.json 指纹比对生效、citations 空列表已判空；**第 5 条（hit=false 保留 citations）未做**，降为 Day 7 卡内可选优化项 |
| 7 | 2026-11-04 周三 | 周度总结与项目部署（Docker） | ①修完 Day 6 五条 → `/ingest` 返回 200 且 chunks 与 data.json 一致 ②day07.py + requirements + Dockerfile，build 后 `docker run` 容器内 `/ask` 返回 200 且 hit=true、citations 带分数 | 已完成 | Docker 镜像构建（3.42GB）+ 容器运行通过；掌握 WORKDIR/COPY/ENV/CMD 原理与层缓存优化；验证 host.docker.internal 宿主机网络穿透与模型烘焙技术；Swagger 网页端实测两问全链路闭环，首周里程碑收官 |
| 8 | 2026-11-09 周一 | Query Transformation（查询改写与假设文档） | ①实现 Multi-Query 与 HyDE 链 ②A/B 对照 Naive 与改写后检索效果 | 已完成 | 手撕 Multi-Query 改写链与 HyDE 假设性文档生成；排查并修复 sorted 升序逆向缺陷与去重覆盖漏洞；实测验证 HyDE 跨流形检索使相似度由 0.5786 暴涨至 0.7448（+28.7%），全流程通过 A/B 量化验收 |
| 9 | 2026-11-11 周三 | 混合检索与重排 (Rerank) | ①手撕 BM25 稀疏检索 + RRF 融合 ②集成 Cross-Encoder 精排并完成 A/B 对比 | 已完成 | 手撕 BM25 词频倒排与 RRF 无参数融合算法；排查并规避 Pydantic 引用就地篡改与 dict_items 视图切片缺陷；深入验证 Top-5 vs Top-10 候选池深度对精排召回的关键影响；Cross-Encoder 展现统治级全交叉注意力校正能力，以 0.9928 超高分连跨 7 个身位逆袭置顶真值，四路 A/B 对照实验圆满闭环 |
| 10 | 2026-11-16 周一 | RAG 评估体系与 Ragas | ①手撕 Faithfulness 原子命题核验 ②手撕 Answer Relevancy 逆向生成评测 | 已完成 | 手撕 RAG Triad（原子命题拆解 + NLI 忠实度判定 + 逆向提问相关度）；排查并修复负样本静默丢弃与判决硬编码缺陷；实测成功断罪严重幻觉（0.0000 分），且敏锐识别“仅限”排他修饰词过度推断（0.6667 分），全流程量化闭环 |
| 11 | 2026-11-17 周二 | RAG 综合评估与自动化管线 | ①手撕 Context Relevance 检索信噪比 ②端到端 A/B 对比与 CI/CD 质量卡点 | 已完成 | 手撕句子级信噪比算法；构建 Naive vs Advanced 端到端 RAG Triad A/B 自动化流水线；实测验证信噪比由 0.3750 提升至 0.5000（+33.3%）；CI/CD Quality Gate 防回归熔断机制成功拦截瑕疵候选模型，端到端量化评测体系圆满闭环 |
| 12 | 2026-11-18 周三 | 生产级向量数据库 (Milvus) | ①集合 Schema 契约设计 ②HNSW 索引构建与加载 ③标量元数据混合过滤检索 | 已完成 | 手撕强类型 Schema（自增主键、512维向量、VARCHAR 标量）与 HNSW 索引构建；掌握 Milvus-Lite 本地无依赖开发模式；实测验证布尔标量前置过滤（department=='财务部' and effective_year>=2024）实现 100% 物理隔离拦截，彻底攻克 FAISS 后过滤痛点 |
| 13 | 2026-11-23 周一 | 高级数据处理与复杂PDF解析 | ①表格单元格矩阵还原为标准Markdown ②双栏阅读顺序重构与公文噪音清洗 ③表格感知语义分块管线 | 已完成 | 手撕二维单元格网格还原为 GFM Markdown、双栏几何阅读序重构与页眉页脚 8% 几何裁剪、以及表格感知原子分块（章节上下文前缀注入）；攻克 0-indexed 下标越界、Python 闭包 nonlocal 作用域及 Pydantic v2 强类型契约校验三大实战暗坑；三大关卡全量通过验证 |
| 14 | 2026-11-23 周一 | 周度总结与Advanced RAG系统大升级 | ①全链路管线集成（混合检索+重排+Milvus+版面分块） ②端到端问答与溯源验证 ③A/B 对照 Naive vs Advanced 综合性能指标 | 已完成 | 手撕 Modular Advanced RAG 四层拓扑（Milvus 标量前置过滤 + BM25 词频倒排 + RRF 无量纲初筛 + Cross-Encoder 单塔全交叉精排 + 带引用端到端合成）；攻克 Milvus 检索向量二维契约、集合幂等重置、output_fields 标量映射及 Hash Map 倒数排名融合；实测验证 Cross-Encoder 以 0.9885 极高置信度置顶表格真值，A/B 对照全方位压制 Naive RAG，第 2 周里程碑圆满收官 |
| 15 | 2026-11-24 周二 | Agent 核心概念与 ReAct 框架 | ①ToolRegistry 强类型工具注册与校验 ②ReActParser 状态机解析 ③端到端 Agent 多步推理与工具调用闭环 | 已完成 | 手撕 ToolRegistry 强类型工具注册表（Pydantic Schema 自动化与异常拦截）、ReActParser 状态机文本解析器（优先捕获 Final Answer 与 JSON 容错清洗）、ReActAgentLoop 核心循环引擎；攻克 AIMessage 序列化拖尾导致 Extra data 缺陷与推理大模型 reasoning_tokens 配额击穿两大工业级暗坑；实测端到端两轮工具调用（计算 SNR=17.5dB + ISP 缺陷规程匹配）输出严谨诊断建议，三道关卡全绿灯通过！ |
| 16 | 2026-11-25 周三 | 自定义工具开发与 Tool Calling | ①@tool 装饰器轻量级封装 ②继承 BaseTool 深度定制与异常自愈 ③原生 Tool Calling 端到端闭环 | 已完成 | 手撕 `@tool`（`calc_halo_overshoot`）与继承 `BaseTool`（`ISPExposureGainTool`）双模式强类型工具，并实现 `run_native_tool_agent` 原生并发调度引擎；排查并修复 `ToolMessage(tool_call_id=...)` 参数名、`tool_call_history` 键名对齐及 `raise` 字符串异常；连接本地端点（`auto/hy4flash-free`）2 轮交互完成并发双工具调用（`total_gain=160.0` + `halo_risk_index=4.5`）并输出完整 ISP 调试优化诊断书，三大关卡全绿灯通关！ |
| 17 | 2026-11-30 周一 | SQL & 数据库工具 | ①SQLite Schema 自动探查 ②只读安全 SQL 执行器（防注入与自愈） ③端到端 Text-to-SQL Agent 闭环 | 已完成 | 手撕 `sqlite_master` DDL 探查、词法+`mode=ro` 双保险只读执行器、以及 `BaseTool` 私有字段（`self.db_path`）与 `args_schema` 解耦的原生 Tool Calling Agent；攻克末尾分号误杀、`not A or B` 优先级、异常 JSON 序列化及 `db_path` 暴露给 LLM 导致死循环四大暗坑；4 轮交互（12877.52 ms）自主完成值域探查与多表 `JOIN` 精准输出 `SA8155`/`FGF`/`v2.1` 诊断表，全绿灯通关！ |
| 18 | 2026-11-28 周六 | Function Calling 实战 | ①Strict Schema 抽取 `ISPBugTicket` ②原生 `tool_calls` 循环与分发表 ③两段式分诊（超时可顺延至次日 30min 收尾） | 已完成 | 手撕 Pydantic 结构化抽取、原生 `openai.OpenAI` Function Calling 循环及两段式 ISP 分诊流水线；排查并攻克兼容端点忽略 `response_format.json_schema` 导致字段幻觉（切换 `method="function_calling"`）、原生 `msg.tool_calls` 纯字典序列化、以及多行隐式拼接误加逗号变 `tuple` 三大实战暗坑；全量测试 13332.26 ms 绿灯通关！ |
| 19 | 2026-11-30 周一 | Context Engineering 与记忆 | ①大工具输出首尾截断 ②原子组保护+摘要窗口裁剪 ③SQLite 轻量持久化 `SessionStore` | 已完成 | 手撕首尾保留截断、原子组协议安全裁剪与摘要、以及 SQLite Upsert 持久化；攻克 `raw_output[-0:]` 负零切片、`messages.pop(0)` 原地篡改、`tool_calls` 原子组反转保序、`with sqlite3.connect` 不关连接导致 Windows `WinError 32` 及单元素元组 `(session_id,)` 陷阱，三关全绿灯通关！ |
| 20 | 2026-12-01 周二 | 容错与运行时熔断 | ①`tenacity` 暂态退避重试 ②工具安全沙箱与结构化降级 ③`max_steps` + Token 预算双熔断闭环 | 已完成 | 手撕 `call_llm_with_retry`（`TransientLLMError` 指数退避+抖动 vs `FatalLLMError` 0重试快速失败）、`execute_tool_with_fallback` 结构化 JSON 降级沙箱、以及 `run_guarded_agent_loop` 双熔断状态机；攻克 `_invoke()` 漏 `return`、`tool_id` vs `tool_call_id` 协议键名及累计 Token 账单口径三大要点，4 组场景（自愈 3 步/460 tok、`halted_max_steps`、`halted_token_budget`、`failed`）全绿灯通关！ |
| 21 | 2026-12-02 周三 | ISP 研究助手与 MCP 初探 | ①`MCPServer` 封装 ISP 知识检索 Server ②`stdio_client` 异步发现与调用 ③ISP 研究助手全链路闭环 | 已完成 | 手撕 `MCPServer`（`search_isp_knowledge`）、`stdio_client` + `ClientSession` 跨进程工具发现与调用、以及长会话复用的 ISP 研究助手闭环；攻克 `sorted(hits.items())`、大小写/空串分词对齐、`mcp` v2 蛇形属性 `tool.input_schema`、`CallToolResult.content` 文本提取与 `discovered_tools` 契约对齐，三关全绿灯通关，第 3 周里程碑圆满收官！ |
| 22 | 2026-12-04 周五 | 第 3 周深化①：真实 LLM + Context 持久化闭环 | ①SDK `tool_calls` 归一化与首尾截断 ②原子组保护上下文裁剪 ③真实 LLM + SQLite 两轮续聊 | 已完成 | 手撕 SDK `tool_calls` 纯字典归一化、首尾保留截断、原子组打包切片裁剪及真实 LLM + SQLite 两轮续聊；排查并修复 `tool_calls={}` 初始化类型错、`tool_id` vs `tool_call_id` 协议键名及 `history_length` 残留 `UnboundLocalError`（被大模型在 Turn 1/2 诚实捕获自报），最终并发调用双工具并基于持久化历史精准回答续聊追问，全绿灯通关！ |
| 23 | 2026-12-05 周六 | 第 3 周深化②：生产级 MCP 联合实战 | ①多工具 MCP Server 只读查库 ②`asyncio.wait_for` 超时降级与 `tenacity` 重试 ③真实 LLM + 双熔断全栈闭环 | 已完成 | 手撕多工具 MCP Server 只读 SQLite 查库（词法+`mode=ro`）、`asyncio.wait_for` 异步超时降级 JSON、`tenacity` 暂态退避重试 vs 致命 0 重试、以及 `max_steps`+`token_budget` 双熔断闭环；排查并修复 `typing.List` 误实例化、`call_openai_with_retry` 传值未传 lambda、`usage` 判空、`dict` 属性访问、`await` 遗漏及 `ProdAgentResult` 空值校验，真实 LLM 2 步（2706 tok）并发/联合调用 `query_isp_bug_db` 与 `search_isp_knowledge` 输出完整 SA8155 FGF Halo 调参建议，全绿灯通关，第 3 周全栈收官！ |
| 24 | 2026-12-07 周一 | 性能 Profiling（cProfile / py-spy） | ①`cProfile` 采集与排序 ②三阶段耗时归因拆解 ③本地解析等价优化与 A/B 对比 | 已完成 | 手撕 `profile_with_cprofile`（`runcall` 异常安全 + 毫秒级 `FunctionStat`）、三阶段耗时归因拆解（`llm_rtt` / `retrieval` / `local_parse`）及预编译正则+去冗余 JSON 往返等价优化；排查并修复 `ps.stats` 字典无序与截断、`total_ms` 口径、`str.split()` 遗漏及端到端对比目标偏差；实测本地解析 `39.87 ms -> 11.70 ms`（-70.6%），端到端 `215.44 ms -> 188.27 ms`（1.14x），全绿灯通关 |
| 25 | 2026-12-08 周二 | 分层缓存优化（API Prompt Caching + Redis） | ①Prompt 前缀稳定构造与 SHA-256 校验 ②`redis.asyncio` 确定性 Key 与异步缓存 ③冷/热流量 A/B 量化对比 | 已完成 | 手撕静态前缀消息+深拷贝排序工具 Schema、`namespace:sha256` 键序无关 Key 与 `AsyncRedisCache`（`FakeRedis` 兼容降级+损坏 JSON 自愈+假值隔离），以及冷/热流量 A/B 对比；排查并攻克 `tools` 浅拷贝、B 组变量串位、`strip("")` 空参数、损坏 JSON 重复计账、协程漏 `await` 及 `hits0` 增量口径六大工程细节；实测缓存命中率 `75.0%`（`18/24`）、平均耗时 `77.61 ms -> 19.55 ms`（`3.97x` 加速），并在真实本地兼容端点探针捕获到 `cached_tokens=2048` / `2368`（KV Cache 命中率最高 96.5%），全绿灯通关 |
| 26 | 2026-12-14 周一 | FastAPI 异步化（AsyncOpenAI / httpx + 并发工具） | ①异步并发工具调度与隔离降级 ②`httpx.AsyncClient` 与非阻塞算子卸载 ③FastAPI `/diagnose` 并发编排与事件循环心跳验收 | 已完成 | 手撕单任务超时/异常隔离并发工具调度、`httpx.AsyncClient` 并发批量检索与 `asyncio.to_thread` CPU 算子卸载、以及 FastAPI `POST /diagnose` 三路并发编排与心跳压测；排查并修复工具签名解包、`TimeoutError` 空串、`BaseException` 与 `resp.status_code` 短路顺序、`async with` 上下文、`response_class` vs `response_model` 及 `[coro] * n` 协程复用陷阱；实测 5 路工具并发 `191.6 ms`、3 路 RAG `62.8 ms`、CPU 算子卸载心跳 `7` 次，4 并发压测串行 `353.83 ms -> 30.75 ms`（`11.51x` 加速，心跳 `14` 次），`AsyncOpenAI` 并发双请求 `3131.6 ms`，全绿灯通关！ |
| 27 | 2026-12-15 周二 | SSE 流式输出（StreamingResponse + Agent 步骤推送） | ①SSE 帧编解码与粘包/心跳解析 ②Agent 步骤与 Token 异步事件生成器 ③FastAPI `StreamingResponse` 与流式 TTFE 验收 | 已完成 | 手撕 SSE 帧编解码与跨分片字节缓冲重组、分阶段异常隔离事件流生成器、以及 FastAPI `StreamingResponse`（`text/event-stream` + `no-cache`/`X-Accel-Buffering: no`）路由与真流式 TTFE 客户端；攻克 `continue` 跳过缓冲清空、`bytes([c])` 语义、异步生成器 `yield`/`return` 作用域、`response_model=StreamingResponse` 误用及 `SSEEvent` 拆包五类坑点；本地真实 `uvicorn` 实测 `TTFE: 4.0 ms` vs `总耗时: 336.7 ms`（84x 提前首响应），`AsyncOpenAI` 真实流探针 `TTFT: 8573.0 ms` / `总耗时: 8840.0 ms`，三关全绿灯通关！ |
| 28 | 2026-12-16 周三 | Batching 与推理原理（Embedding/Rerank 批处理 + KV Cache / PagedAttention） | ①Token 预算切批与长度分桶批编码 ②Cross-Encoder 批重排与异步微批队列 ③KV Cache 显存、PagedAttention 块分配与 TTFT/TPOT | 已完成 | 手撕双约束分桶切批（Padding `2565 -> 1373` 降幅 `46.5%`，还原余弦 `1.000000`）、Cross-Encoder 批重排（真值 `0.9997` 置顶）与 `AsyncMicroBatchQueue`（10 并发聚为 `3` 批，均批 `3.33` 条）、以及 KV Cache（GQA 省 `75.0%`）/ Paged+Prefix（省 `93.9%`）/ TTFT `280.0 ms`·TPOT `45.0 ms`·ITL P95 `97.5 ms` 量化计算；排查并修复 `len(texts)` 误乘、`max_token` 未归零、重复文本键覆盖、重排漏排序、`Future` 长度与生命期隔离及 `gen_lens[i] < 0` 笔误，全绿灯通关！ |
| 29 | 2026-12-28 跳过 | 可观测性（Langfuse + Prometheus） | ①Token 成本精算与 Langfuse 嵌套追踪 ②OTel Span 树结构与用量账本审计 ③FastAPI Prometheus `/metrics` 暴露与解析 | 已跳过 | 用户主动跳过 Day 29–31，直接进入第 6 周 LangGraph（骨架与任务卡保留，可随时回补） |
| 30 | 2026-12-28 跳过 | 结构化日志与单机镜像（`structlog` + Docker 多阶段构建） | — | 已跳过 | 用户主动跳过 Day 29–31，后续按需回补 |
| 31 | 2026-12-28 跳过 | Docker Compose 与 Locust 压测 | — | 已跳过 | 用户主动跳过 Day 29–31，后续按需回补 |
| 32 | 2026-12-28 周一 | LangGraph ①：状态与路由 | ①`merge_trace` 归约器与 `parse_ticket_node` 局部更新 ②`route_after_parse` 与 `route_after_specialist` 条件路由 ③`build_isp_routing_graph` 7 节点闭环与 Mermaid 导出 | 已完成 | 吃透受控黑板心智模型（超步+不可变Reducer+显式拓扑）、`add_edge([list])` AND 栅栏与 XOR 汇聚差异、`START`/`END` 常量及 `path_map` 字符串映射；攻克 `strip()`/`None` 边界、`TypedDict` 类误读、平票前两名比较及 `path_map` 误填函数名字符串，6 条 ISP 工单轨迹与 Mermaid 拓扑 100% 达标通关！ |
| 33 | 2026-12-29 周二 | LangGraph ②：循环纠错闭环 | ①`make_agent_node` 增量消息与步数推进 ②`route_after_agent` 熔断优先路由 ③`ToolNode` 异常回流自愈循环图与 3 场景验收 | 已完成 | 吃透超步（Super-step）结算与 `add_messages`（Append-or-Update）原理、`StateNode` 鸭子类型 `Protocol` 与 `ToolNode` 内部按 `name` 分发/并发能力；排查并修复增量未包列表与 `tool_calls=[] is not None` 误判两大细节；正常调用（2步）、报错自愈（3步/2工具消息）、死循环熔断（`steps=3`/`halted=True`）及 Mermaid 拓扑全绿灯通关！ |
| 34 | 待定 | LangGraph ③：断点恢复与 HITL | ①`human_approval_node` 低风险放行与 `interrupt` 挂起改值 ②`build_hitl_tuning_graph` 4节点装配与 `Checkpointer` ③`run_hitl_workflow` `get_state` 断点探测与 `Command` 多线程隔离恢复 | 待打卡 | — |

## 周度里程碑（按学习日，3 天/周节奏）

| 里程碑 | 学习日 | 日历日期 | 产出 |
|---|---|---|---|
| 第 1 周收尾 | Day 7 | 2026-11-04 周三 | Naive RAG 项目 Docker 化跑通 |
| 第 2 周收尾 | Day 14 | 2026-11-23 周一 | 混合检索 + Reranker + Milvus 升级完成 |
| 第 3 周收尾（含加餐） | Day 23 | 2026-12-05 周六 | ISP 研究助手 + MCP + 真实 LLM + 持久化与熔断全栈巩固 |
| 第 4–5 周收尾 | Day 31 | 2026-12-28（已跳过） | 已按用户节奏跳过 Day 29–31，可随时回补 |
| 第 6 周收尾 | Day 39 | — | LangGraph 编排 + VLM/算子 MCP 协同 + Agent Eval 离线基线 |
| 项目一收尾 | Day 47 | — | ISP 故障排查专家 RAG 实战与压测达标（检索/缓存 P99 < 300ms，Faithfulness > 0.90） |
| 项目二收尾 | Day 58 | — | 画质故障自动诊断 Agent 全栈联调与 Agent Eval 达标 |
| 全周期收尾 | Day 62 | — | 简历量化 + 架构图 + 系统设计 + 1v1 模拟面试（60天主体+2天第3周深化） |

## 重复触发保护

- 每次运行先检查打卡表里是否已有「学习日日期 == 今天」的记录
- 已有 → 不新建卡片、不追加记录、不推进 next_day，只回一句「今天已下发 Day N」
- 手动提前触发后，8:00 的定时仍会照常触发，靠上述检查挡住第二次
- 唯一例外：明确要求「重新生成今天的任务」时覆盖卡片，但仍不推进 next_day
- **未完成拦截铁律**：只要打卡表中已有下发记录仍处于 `进行中` 或 `待打卡`（尚未 `已完成`），下次触发时**绝不继续下发下一天的新卡片、绝不推进 `next_day`**（除非用户明确要求跳过），直接延续该未完成 Day 开展辅导与验收
- **暂停推进**：当 `next_day 锁定` 设为「是」时暂停推进新内容，只做答疑与复盘

## 欠账与调整记录

- 连续 3 个学习日未完成时，需考虑把 next_day 回退 1-2 天巩固，而不是继续往前推
- **当前欠账**：**0 天**（Day 1–28、Day 32–33 全部闭环通关；Day 29–31 已按用户指令跳过）。
- **2026-12-29（周二，预下发 Day 34）**：用户确认预下发下一单元，按「零剧透纯契约铁律」新建 `Day-34-LangGraph3-断点恢复与HITL.md` 与 `learning/Daily/Day-34-LangGraph3-断点恢复与HITL/day34.py`（3 关离线闭环：`human_approval_node` + `build_hitl_tuning_graph` + `run_hitl_workflow` 多 `thread_id` 隔离），`next_day` 34→35，`已下发` 31→32，同步挂载 `mkdocs.yml` 与 `index.md` 并推送部署 GitHub Pages。
- **2026-12-29（周二，Day 33 通关！）**：完成 Day 33「LangGraph ②：循环纠错闭环」三关全绿灯验收，`已完成` 29→30，复盘沉淀至 [Gemini-Study.md](Daily/Day-33-LangGraph2-循环纠错闭环/Gemini-Study.md)。
- **2026-12-28（周一，预下发 Day 33）**：用户确认预下发下一单元，按「零剧透纯契约铁律」新建 `Day-33-LangGraph2-循环纠错闭环.md` 与 `learning/Daily/Day-33-LangGraph2-循环纠错闭环/day33.py`（3 关离线闭环：`make_agent_node` + `route_after_agent` 熔断 + `ToolNode` 报错回流自愈），`next_day` 33→34，`已下发` 30→31，同步挂载 `mkdocs.yml` 与 `index.md` 并推送部署 GitHub Pages。
- **2026-12-28（周一，Day 32 通关！）**：完成 Day 32「LangGraph ①：状态与路由」三关全绿灯验收，`已完成` 28→29，复盘沉淀至 [Gemini-Study.md](Daily/Day-32-LangGraph1-状态与路由/Gemini-Study.md)。
- **2026-12-28（周一，跳过 Day 29–31，启航第 6 周 LangGraph）**：用户明确指令跳过 Day 29–31（可观测性、`structlog`/多阶段 Docker、Docker Compose/Locust），直接开始 LangGraph。已将 Day 29–31 标为 `已跳过`（Day 29 卡片与代码骨架原地保留便于回补），新建 `Day-32-LangGraph1-状态与路由.md` 与 `learning/Daily/Day-32-LangGraph1-状态与路由/day32.py` 纯契约 3 关骨架（已预装 `langgraph 1.2.16`），`next_day` 30→33，挂载至 `mkdocs.yml` 与 `index.md`。
- **2026-12-17（周四，文档一致性同步与 Roadmap 微调，今日不开启新课）**：① 统一将全路线总天数口径校准为 **62 天**（修正 `learning-roadmap.md` 项目二/简历三件套旧编号、`index.md` 与 `automation-prompt.md` 过期天号、以及 Day 24–29 卡片顶部的 `64 -> 62` 漂移），并勾选第 3 周与第 4–5 周已完成的手撕清单；② 将 Day 31 Docker Compose 调整为轻量化高 ROI 方案（`FastAPI + Redis + 卷挂载 Milvus-Lite`，Standalone Milvus 三件套作为可选扩展）；③ 将项目一 `P99 < 300ms` 明确拆分为「检索/缓存链路 P99 < 300ms + 端到端 `/ask` SSE TTFT」双口径；④ 补充第 6 周依赖预装、Day 36 VLM 多模态连通性探针预警、Day 35 `Send` 并行分支、Day 54 防注入隔离与合成物理退化测试图策略。本日未修改 `next_day`（维持 30）与 Day 29「待打卡」状态。
- **2026-12-04（周五，节奏锁定调整）**：用户确认今晚专注完成昨日尚未编码的 Day 22，已将 `next_day 锁定` 设为「是」，将 Day 23 暂标为「待定 / 待打卡（已预下发）」，待 Day 22 与 Day 23 依次通关后再恢复自动推进。
- **2026-12-04（周五）**：正常下发 Day 23「第 3 周深化②：生产级 MCP 联合实战（第 3 周全栈收官）」，`next_day` 23→24，已下发 22→23，已完成维持 21，连续未完成 0→1（Day 22 仍为「进行中」，三个关卡待编码验收）。新建 `Day-23-第3周深化2-生产级MCP联合实战.md` 与 `learning/Daily/Day-23-第3周深化2-生产级MCP联合实战/` 纯契约双文件骨架（`isp_prod_mcp_server.py` + `day23.py`），并挂载至 `mkdocs.yml`。
- **2026-11-27（周五，Day 18–60 路线图与生成规则重大重构）**：结合工作日夜间 2 小时（有效纯编码 ~90 分钟）时间预算与计算摄影/ISP 核心壁垒，保留 Day 1–17 原记录，重构 Day 18–60 全部 43 个夜间里程碑单元：①第 3 周收尾升级为 Context Engineering（Day 19）、运行时熔断护栏（Day 20）、ISP 研究助手 + MCP Server（Day 21）；②第 4–5 周压缩为 8 晚（Day 22–29），跳过重型本地推理/监控运维，转向 Prompt Caching + Redis、Async + SSE、Langfuse Cloud + Prometheus + `structlog`、Docker Compose + Locust；③第 6 周重构为 8 晚（Day 30–37），砍掉 AutoGen/CrewAI Demo，改为 4 晚 LangGraph + 2 晚 VLM 多模态（定性初筛+算子复核 MCP）+ 2 晚 Agent Eval；④第 7–8 周扩容至 23 晚（Day 38–60），项目一 8 晚、项目二 11 晚（2 个深度物理算子 + 3 个轻量确定性工具 + MCP + LangGraph + 参数白名单/HITL + SSE + Agent Eval）、简历与面试冲刺 4 晚。同步更新 `learning-roadmap.md`、`learning-progress.md`、`index.md`、`AGENTS.md`、`automation-prompt.md` 与 `Day-18-FunctionCalling实战.md`。
- **2026-11-26（周四，提前通关 Day 17）**：Day 17「SQL & 数据库工具（Text-to-SQL Agent 实战）」圆满收官！手撕 `inspect_sqlite_schema`（`sqlite_master` 原始 DDL 提取）、`execute_safe_readonly_sql`（词法拦截 + `file:...?mode=ro` 物理只读双保险 + 结构化报错自愈）、以及 `run_sql_agent` 原生 Tool Calling 闭环。实战排查并修复末尾分号误杀、`not A or B` 优先级缺陷、`OperationalError` 非 JSON 可序列化报错，以及将 `db_path` 暴露在 `args_schema` 导致模型盲猜空库死循环的经典工程坑；最终将 `db_path` 收口为 `BaseTool` 私有属性 `self.db_path`，模型在 4 轮交互（`12877.52 ms`）内自主完成值域探查与 `badcase_records JOIN isp_configs` 多表关联查询，精准输出 `SA8155` / `FGF` / `v2.1` 高风险记录，三道关卡全绿灯通关！已完成 16→17，连续未完成维持 0，`next_day` 维持 18。代码与复盘笔记 `Gemini-Study.md` 已归档。
- **2026-11-26 20:38 预下发 Day 18（周二 2026-12-01 学习日）**：用户确认预下发，按「零剧透纯契约铁律」（`learning/AGENTS.md`）新建 `Day-18-FunctionCalling实战.md` 与 `learning/Daily/Day-18-FunctionCalling实战/day18.py` 纯契约骨架。`next_day` 18→19，已下发 17→18，已完成维持 17，连续未完成 0。挂载 `mkdocs.yml`，全自动同步 GitHub Pages。
- **2026-11-25（周三）**：Day 16「自定义工具开发与 Tool Calling 原生协议实战」圆满收官！手撕 `@tool` 装饰器封装、`BaseTool` 强类型类定制与 `run_native_tool_agent` 原生 Tool Calling 分发闭环；实测修复 `ToolMessage.tool_call_id` 命名、历史字段契约及异常兜底边界，2 轮交互并发触发 `isp_exposure_gain_eval`（`total_gain=160.0`）与 `calc_halo_overshoot`（`halo_risk_index=4.5`），耗时 `12835.64 ms` 输出完整夜景高反差 ISP 诊断报告。已完成 15→16，连续未完成维持 0，next_day 维持 17。代码与复盘笔记 `Gemini-Study.md` 已归档。
- **2026-11-25 23:13 预下发 Day 17（周一 2026-11-30 学习日）**：用户确认预下发，按新确立的「零剧透纯契约铁律」（`learning/AGENTS.md`）新建 `Day-17-SQL与数据库工具.md` 与 `learning/Daily/Day-17-SQL与数据库工具/day17.py` 纯契约骨架。next_day 17→18，已下发 16→17，已完成维持 16，连续未完成 0。挂载 `mkdocs.yml`，全自动同步 GitHub Pages。
- **2026-11-24 20:30 预下发 Day 16（周三 2026-11-25 学习日）**：用户确认预下发，新建 `Day-16-自定义工具开发与ToolCalling.md`，初始化 `learning/Daily/Day-16-自定义工具开发与ToolCalling/day16.py` 闯关骨架。next_day 16→17，已下发 15→16，已完成维持 15，连续未完成 0。挂载 `mkdocs.yml`，全自动同步 GitHub Pages。
- **2026-11-24（周二，第 3 周启航大捷）**：Day 15「Agent 核心概念与 ReAct 框架手撕实战」圆满收官！手撕三大核心模块（ToolRegistry 强类型工具注册表与 Pydantic 防御执行、ReActParser 正则状态机解析器、ReActAgentLoop 多步动态 Scratchpad 上下文闭环引擎）。敏锐排查并攻克 LangChain invoke 返回 AIMessage 导致字符串反序列化拖尾 extra data、以及深度推理模型 reasoning_tokens 预算击穿导致输出空文本两大实战暗坑；连接真实大模型（auto/hy4flash-free）端到端完成两轮自主工具调用（数学计算 SNR=17.5dB + ISP 噪声缺陷规章检索），精准输出高质量诊断评级与修复建议，三道关卡全绿灯通过！已完成 14→15，连续未完成维持 0，next_day 维持 16。代码与深度复盘笔记 `Gemini-Study.md` 已全量归档。
- **2026-11-23 00:08 预下发 Day 15（周二 2026-11-24 学习日，第 3 周启航）**：用户确认预下发，新建 `Day-15-Agent核心概念与ReAct框架.md`，初始化 `learning/Daily/Day-15-Agent核心概念与ReAct框架/day15.py` 闯关骨架。next_day 15→16，已下发 14→15，已完成维持 14，连续未完成 0。挂载 `mkdocs.yml`，全自动同步 GitHub Pages。
- **2026-11-23（周一，第 2 周里程碑收官大捷）**：Day 14「周度总结与Advanced RAG系统大升级」圆满收官！手撕 Modular Advanced RAG 四层拓扑架构（Table-Aware 数据接入、Milvus 强类型标量过滤与向量检索、BM25 稀疏倒排、RRF 无量纲初筛融合、Cross-Encoder 单塔全交叉精排、带 [Doc n] 溯源引用的结构化合成）。敏锐攻克 Milvus search 向量二维契约、集合幂等重建与生命周期管理、output_fields 标量映射及 Hash Map 倒数排名融合等工业级核心技术；实测验证 Cross-Encoder 以 0.9885 极高置信度置顶表格真值，A/B 对照实验中 Advanced RAG 相比 Naive RAG 在标量隔离（100% vs 0%）、表格保真（100% vs 0%）、置顶质量（0.9885 vs 0.62）与溯源可解释性上实现全面碾压，第 2 周核心里程碑圆满收官达成！已完成 13→14，连续未完成维持 0，next_day 维持 15。代码与复盘已全量归档。
- **2026-11-21 21:05 预下发 Day 14（周一 2026-11-23 学习日，第 2 周收官里程碑）**：用户确认预下发，新建 `Day-14-周度总结与AdvancedRAG系统升级.md`，初始化 `learning/Daily/Day-14-周度总结与AdvancedRAG系统升级/day14.py` 闯关骨架。next_day 14→15，已下发 13→14，已完成维持 13，连续未完成 0。挂载 `mkdocs.yml`，全自动同步 GitHub Pages。
- **2026-11-21（周六，提前通关）**：Day 13「高级数据处理与复杂PDF解析」提前圆满收官！手撕三大核心模块（表格矩阵还原为标准 GFM Markdown、空间几何双栏自然阅读序重构与公文噪音过滤、表格感知语义分块与章节上下文注入）。敏锐排查并攻克 0-indexed 下标越界、Markdown 标准分隔线规范、Python 闭包 nonlocal 作用域及 Pydantic v2 强类型契约校验三大实战暗坑；实测验证表格作为独立原子块保留且 100% 注入章节上下文，全流程自动化通过验收。已完成 12→13，连续未完成维持 0，next_day 维持 14。代码与深度复盘笔记 `Gemini-Study.md` 已全量归档。
- **2026-11-21 战略重大升级：重构第 7-8 周项目实战（确立两大专属护城河代表作）**：结合个人深厚技术栈（北航光学工程/数学二学位 + 虹软量产级 C++ HDR/TMC/去噪算法研发），坚决摒弃同质化严重的“电商智能客服”与“财报投研 Agent”。将第 7-8 周项目正式重构为两大具有极高跨界壁垒的代表作：①《工业级计算摄影与 ISP 故障排查专家 RAG 系统》；②《基于 ReAct + 多模态视觉工具链的画质故障自动诊断 Agent》。底座工程能力（FastAPI、Milvus、Docker、LangSmith、Multi-Agent）完全保留，实战载体打通计算摄影核心专业领域。学习路线图 `learning-roadmap.md` 与主页 `index.md` 已同步完成重构更新。
- **2026-11-18 21:43 预下发 Day 13（周一 2026-11-23 学习日）**：用户确认预下发，新建 `Day-13-高级数据处理与复杂PDF解析.md`，初始化 `learning/Daily/Day-13-高级数据处理与复杂PDF解析/day13.py` 闯关骨架。next_day 13→14，已下发 12→13，已完成维持 12，连续未完成 0。挂载 `mkdocs.yml`，全自动同步 GitHub Pages。
- **2026-11-18（周三）**：Day 12「生产级向量数据库 (Milvus) 与元数据混合过滤实战」圆满收官！手撕三大核心模块（Collection Schema 强类型契约设计、HNSW 向量索引构建与内存加载、支持 Boolean 表达式的标量前置过滤检索）。掌握 Milvus-Lite 本地嵌入式无依赖秒级开发模式与分布式集群架构心智模型（Coordinator / Worker Nodes / etcd / MinIO）；实测验证布尔标量过滤表达式（`department == '财务部' and effective_year >= 2024`）在检索阶段对行政部、技术部及历史废弃文档实现 100% 绝对物理隔离排除，彻底攻克传统 FAISS 后过滤召回率塌陷痛点。已下发维持 12，已完成 11→12，连续未完成 0，next_day 维持 13。代码已全量通过验收。
- **2026-11-17 21:55 预下发 Day 12（周三 2026-11-18 学习日）**：用户确认预下发，新建 `Day-12-生产级向量数据库Milvus.md`，初始化 `learning/Daily/Day-12-生产级向量数据库Milvus/day12.py` 闯关骨架。next_day 12→13，已下发 11→12，已完成维持 11，连续未完成 0。挂载 `mkdocs.yml`，全自动同步 GitHub Pages。
- **2026-11-17（周二）**：Day 11「RAG 综合评估与自动化管线」圆满收官！手撕三大核心模块（Context Relevance 上下文检索信噪比度量、基于 RAG Triad 的端到端 A/B 自动化对比与 CI/CD Quality Gate 质量卡点熔断器）。敏锐排查并攻克 `.env` 环境变量加载遗漏、Prompt 与 JSON 解析字段名手抖、循环嵌套列表对象混淆及 `all()` 传入布尔值等语法与工程缺陷；连接腾讯混元真实大模型（`auto/hy4flash-free`）实测验证 Advanced RAG 信噪比由 0.3750 暴涨至 0.5000（+33.3%，突破 +20% 门禁），且质量门禁成功在真实度未达标（0.75 < 0.80）时果断触发 BLOCK 熔断阻断合并，展现工业级安全防护能力。已下发维持 11，已完成 10→11，连续未完成 0，next_day 维持 12。代码与深度复盘笔记 `Gemini-Study.md` 已全量归档。
- **2026-11-16 22:10 预下发 Day 11（周二 2026-11-17 学习日）**：用户确认预下发，新建 `Day-11-RAG综合评估与自动化管线.md`，初始化 `learning/Daily/Day-11-RAG综合评估与自动化管线/day11.py` 闯关骨架。next_day 11→12，已下发 10→11，已完成维持 10，连续未完成 0。挂载 `mkdocs.yml`，全自动同步 GitHub Pages。
- **2026-11-16（周一）**：Day 10「RAG 科学评估体系与 Ragas」圆满收官！手撕三大核心模块（原子命题拆解、基于 NLI 的 Faithfulness 忠实度核验、基于逆向提问与向量余弦相似度的 Answer Relevance 评估）。敏锐排查并修复负样本被 `if verdict` 过滤静默吞没、`verdict=1` 硬编码导致显示误判两大缺陷；实测验证大模型裁判敏锐捕捉“仅限”排他修饰词导致的过度推断（样本 1 得分 0.6667），并对伪造特等座及伙食费的严重幻觉实现 0.0000 绝对断罪。已下发 10，已完成 9→10，连续未完成 0，next_day 维持 11。深度复盘笔记 `Gemini-Study.md` 与代码已归档。
- **2026-11-11 22:10 预下发 Day 10（周一 2026-11-16 学习日）**：用户确认预下发，新建 `Day-10-RAG评估体系.md`，初始化 `learning/Daily/Day-10-RAG评估体系/day10.py` 闯关骨架。next_day 10→11，已下发 9→10，已完成维持 9，连续未完成 0。挂载 `mkdocs.yml`，全自动同步 GitHub Pages。
- **2026-11-11（周三）**：Day 9「混合检索与重排 (Hybrid Search & Reranking)」圆满收官！手撕四大核心模块（BM25 倒排索引构建、BM25 稀疏检索、RRF 倒数排名融合、Cross-Encoder 单塔全交叉重排）。敏锐排查并规避 Pydantic 引用就地篡改、dict_items 切片异常及排名起点偏移；深入验证 Top-5 vs Top-10 候选池深度对精排召回的影响；实测验证 Cross-Encoder 在粗排被词频污染严重带偏的情况下，以 0.9928 超高分连跨 7 个身位逆袭置顶真值（Chunk 2）。next_day 维持 10，已下发 9，已完成 8→9，连续未完成 0。代码与深度复盘笔记 `Gemini-Study.md` 已全量归档。
- **2026-11-10 22:27 用户反馈疲惫，Day 9 实操顺延至明天（2026-11-11 周三）**：今晚不推进代码。打卡表日期由 11-10 改为 11-11 周三，状态标记为「进行中 (顺延至11-11)」。卡片与代码骨架已就绪，明天 11-11 自动化触发时将识别为已有今日任务，不重复生成卡片、不推进 Day 10，专注辅导 Day 9 混合检索与重排。
- **2026-11-10（周二）**：正常下发 Day 9「混合检索与重排 (Hybrid Search & Reranking)」，next_day 9→10，已下发 8→9，已完成维持 8，连续未完成 0。卡片新建 `Day-09-HybridSearch-Rerank.md`，代码骨架已在 `learning/Daily/Day-09-HybridSearch-Rerank/day09.py` 初始化。设计 4 大手撕关卡（BM25 倒排索引构建、BM25 稀疏检索、RRF 倒数排名融合算法、Cross-Encoder 精排重排），严格遵循闯关打靶机制，参考实现折叠置底。
- **2026-11-09（周一）**：正常下发并圆满验收 Day 8「Query Transformation（查询变换与假设性文档生成）」，手撕 Multi-Query 改写链与 HyDE 假设性文档生成，成功排查修复排序与去重逻辑，实测 A/B 对比闭环，Day 8 标记「已完成」。next_day 维持 9，已下发 8，已完成 8，连续未完成 0。代码与复盘笔记 `Gemini-Study.md` 已归档。
- **2026-11-04（周三）**：正常下发 Day 7「周度总结与项目部署（Docker）」，next_day 7→8，已下发 6→7，已完成维持 5，连续未完成 1→2。无草稿（`_drafts/` 为空），卡片新建 `Day-07-周度总结与Docker部署.md`。环境核查：`docker --version` = 29.3.1，但 `docker info` 报守护进程未连接（Docker Desktop 未启动），卡片已把「先起 Docker Desktop」列为开工第一步；语料仍为 `data/` 下单个《差旅费管理办法》9.7KB。**升级条件**：若 Day 6 五条明天仍未修完，next_day 8→7 回退，用下周一（11-09）只做「修 5条 + 复验 /ingest」。
- **2026-11-03 22:30 验收 Day 6（未通过，判「基本达成」）**：核查 `day06.py` + 用 `.venv` 实起 `uvicorn day06:app --port 8011` 逐项实测。**通过**：lifespan + `app.state` 传参、`/docs` 200、`/ask` 三问全 200 且 citations 带真实分数与 snippet、文外问题 `hit=false`+空 citations+「资料中未提及」、`def`（非 async）避开事件循环阻塞、`local_files_only=True`、FAISS `-1` 越界已过滤。实测分数分离度：域内 0.678-0.734，域外 0.202-0.282，`hit_thresh=0.5` 落在间隙中，判为合理。**未通过 3 项**：①`/ingest` 默认路径（force=false）实测 **HTTP 500**——`chunks` 只在 force 分支赋值，`return` 里 `len(chunks)` 触发 UnboundLocalError ②`/ingest?force=true` 用 64/32，实测产出 **2323 块、平均 14 字**（参数第四套，比 Day 5 的 256/16 更差，且会覆盖原索引）③`meta.json` 新鲜度校验**完全未做**。次要项：`top_k=0` 时 `citations[0]` 500、`hit=false` 时清空 citations 丢掉实际最高分（无法校准阈值）、hit=false 分支的 `prompt` 构造后未使用、`Citation.doc_id` 描述「从1开始」但实际传 0 基 idx、语料换成《差旅费管理办法》与 Day 5 的 153 块不同源导致基线不可比。→ 状态「待完成」，已完成维持 5，连续未完成维持 1。
- **2026-11-03 22:32 用户决定：Day 6 的 5 条修复延到明天做**，今晚不再改代码。处理方式：明天不新开 Day，把 5 条修复折进 Day 7 卡片的前置 15 分钟（Day 7 只有一天且是 Docker 日，带 500 端点进镜像无法验收），修完即把 Day 6 标「已完成」。
- **2026-11-03（周二）**：正常下发 Day 6「手撕 Naive RAG（后半：FastAPI 接口封装）」，next_day 6→7，已下发 5→6，连续未完成 0→1。无草稿，卡片新建 `Day-06-NaiveRAG接口封装.md`。**注意：本周一 11-02 的定时下发未触发（执行记录里无该日条目），本周只有 11-03 与 11-04 两个学习日**，故 Day 6 落在今天、Day 7（Docker）落在明天 11-04。里程碑表已按实际下发重算：Day 7=11-04、14=11-23、21=12-08、28=12-23、35=2027-01-11、42=2027-01-26、60=2027-03-09（原表日期偏早约一周，已一并校正）。
- **2026-11-01（周日，休息日）用户主动反馈验收**：Day 3/4/5 三行改「已完成」，已完成 2→5，连续未完成 2→0，next_day 维持 6、已下发维持 5。核查方式：读 `day03.py`/`day04.py`/`day05.py`，并用 `.venv` 实跑 `day05.py`（本地 9527 在线），三问全部产出、文外问题正确兜底。
- Day 5 遗留改进项（不阻塞验收，已并入 Day 6 卡片）：①不打印命中块与分数，引用无法自证 ②query 丢了 bge 指令前缀 ③建库参数 256/16 与 Day 3 对照的 256/30、Day 4 的 512/128 三套不一致 ④索引无新鲜度校验（改 data 或换参数仍复用旧索引）⑤`chunks[i]` 未处理 FAISS 返回 -1 的越界情况。
- **2026-10-28（周三）**：正常下发 Day 5「手撕 Naive RAG 系统（前半）」，next_day 5→6，已下发 4→5，连续未完成 1→2。无草稿，卡片新建 `Day-05-手撕NaiveRAG系统.md`。因 Day 5 端到端问答必须依赖索引，卡片顶部标欠账提醒，并把 Day 3/4 的补做折进今日 0:00-0:30 前置时段（不额外回退 next_day）。**升级条件**：若下次运行 Day 3/4/5 仍全待完成（连续 3 天），先把 next_day 从 6 回退到 5，用 Day 5 只做索引与检索验收，再推 Day 6。
- **2026-10-27（周二）**：正常下发 Day 4「RAG Part 2：向量化与存储」，next_day 4→5，已下发 3→4，连续未完成 0→1。无草稿可复用，卡片新建。Day 4 卡内已写 15 分钟补做 Day 3 的对照实验；已确认 Day 3 代码存在但只完成一半打卡项，故未标已完成。
- **2026-10-26 19:10 用户反馈「Day 1、Day 2 已完成」**：两行状态改「已完成」并补收获，已完成 0→2，连续未完成 3→0，next_day 维持 4。遗留：Day 2 的 `astream` 流式分支仍是注释状态，不阻塞本周，并入第 4 周异步专题一起补。
- **2026-10-26（周一）**：正常下发 Day 3（草稿复用，未重写），next_day 3→4，已下发 2→3。连续未完成达 3（Day 1/2 代码已在 `learning/Daily/` 且有 `__pycache__`，判定为「未验收」），按原计划在 Day 3 卡内置 15 分钟补验收；若 Day 4 下发前 Day 1/2 仍无验收反馈，则把 next_day 从 4 回退到 3，用 Day 4 补验收。
- 2026-10-22：连续未完成达 3，但核查到 `learning/Daily/Day-01.../day01.py`、`Day-02.../day02.py` 已存在且有 `__pycache__`，判定为「未验收」而非「未学」，故未回退 next_day，改为在 Day 3 卡内置 15 分钟补验收
- **2026-10-22 节奏调整（用户要求）**：周四也改为休息日，推送日 = 周一/周二/周三。已撤销当天下发：删除 Day 3 打卡行、next_day 4→3、已下发 3→2；Day 3 卡片（RAG Part 1 加载与分割）已写好并移入 `_drafts/`，10-26 周一直接下发，不重新生成。里程碑日期与预计完成日已按 3 天/周重算（Day 60 = 2027-03-08）
