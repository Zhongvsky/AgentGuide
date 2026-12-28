# Day 32 学习复盘 · LangGraph ①：状态与路由（`StateGraph` + Reducer + 条件边）

> 完成日期：2026-12-28（周一）  
> 阶段：第 6 周 · 第 1 / 8 天（跳过 Day 29–31 后直接启航 LangGraph）  
> 代码入口：[day32.py](day32.py) ｜ 任务卡：[../../learning-cards/Day-32-LangGraph1-状态与路由.md](../../learning-cards/Day-32-LangGraph1-状态与路由.md)

---

## 一、 核心心智模型沉淀

1. **受控黑板架构（Controlled Blackboard）**：
   - LangGraph = **黑板的数据解耦（共享 `State`） + 状态机的显式可控（图拓扑） + Pregel/BSP 的确定性合并（Superstep 超步 + Reducer）**。
   - 相比手写 `while` + `if/elif`，把「状态读写、业务逻辑、跳转控制」正交拆开，天然解决阶段难定位、部分写入脏状态、局部重试重入、以及 HITL 断点挂起恢复等痛点。
2. **覆盖（Overwrite）vs 归约（Reducer）**：
   - 标量字段默认后者覆盖前者；
   - 累积型字段（`trace`、`messages`、并发分支结果）通过 `Annotated[T, reducer]` 绑定二元归约函数 `(current, incoming) -> merged`；
   - **不可变性铁律**：Reducer 和 Node 都不得原地修改入参（禁 `append`/`extend`），应返回新列表/增量字典，保证快照与回放安全。
3. **显式拓扑：静态边 vs 条件边**：
   - `add_edge(src, dst)`：无条件实线 `-->`；注意列表源边 `add_edge([a, b], c)` 是 **AND 栅栏（等待全部上游完成）**，不能用于 XOR 互斥分支汇聚。
   - `add_conditional_edges(src, router, path_map)`：运行期动态选路、建图期锁死候选出口的虚线 `-.->`。
   - **XOR 多分支共享二次路由**：用 `for` 循环为 4 个专家节点统一注册相同的 `route_after_specialist` 与 `path_map`，零重复且不破坏节点契约。
4. **两条容易混淆的语法边界**：
   - `add_node("注册名", node_fn)` 是唯一绑定「名字 ↔ 函数」的地方；之后所有 `add_edge`、`path_map`（`{路由返回值: 注册名}`）都只用**注册名字符串**。
   - 起止锚点必须导入并使用 `START`（`'__start__'`）与 `END`（`'__end__'`）常量；传字符串 `"END"` 会在 `compile()` 时直接报错 `ValueError: Found edge ending at unknown node 'END'`。
   - 不传 `path_map` 时，若连 `-> Literal[...]` 返回标注也没写，可视化器会假设该边能跳往全图任意节点。

---

## 二、 实战踩坑与修复实录

| 关卡 | 踩坑现象 | 根因 | 修复思路 |
|---|---|---|---|
| 1A (`merge_trace`) | `'  step2  '` 未去空白；传 `None` 报 `TypeError` | 只在 `if` 中调用 `.strip()`，输出元素未清洗；未判空 | 对 `current`/`incoming` 判空兜底，输出 `item.strip()` |
| 1B (`parse_ticket_node`) | `ISPTicketState.raw_text` 报错 | 误从 `TypedDict` 类而非入参实例 `state` 读取 | 改用 `state.get("raw_text")`（更推荐 `(state.get("raw_text") or "").lower()` 防显式 `None`） |
| 1B | `DEFECT_KEYWORDS` 解包异常 / `reversed` 拼写错 / `hits[0]` KeyError | 漏 `.items()`；`sorted` 参数名错；下标误用未排序字典 | 补 `.items()`、`reverse=True`、从 `hits_sorted` 取值 |
| 1B | `"既有光晕又有偏色"` 未判为平票 | 比较了第 1 名与最后一名（`[0]` vs `[-1]`），漏判两类并列第一 | 改为比较前两名 `hits_sorted[0][1] == hits_sorted[1][1]` |
| 3 (`build_isp_routing_graph`) | `compile()` 报 `unknown target 'halo_expert_node'` | 把 `path_map` 的 value 误写为函数名字符串 | 全部改为 `add_node` 注册的节点 key 字符串 |

---

## 三、 实测验收结果（6 条 ISP 工单全通）

| 工单 | 芯片 | 缺陷 | 级别 | 置信度 | 路由模块 | 升级 | 执行轨迹 |
|---|---|---|---|---|---|---|---|
| `ISP-101` | `SA8155` | `halo` | P1 | 0.95 | `FGF` | False | `intake -> parse_ticket:halo:0.95 -> halo_expert -> compile_report` |
| `ISP-102` | `SA8295` | `noise` | P0 | 0.94 | `NR/TemporalDenoise` | True | `intake -> parse_ticket:noise:0.94 -> noise_expert -> escalate_alert -> compile_report` |
| `ISP-103` | `SM8650` | `color_cast` | P1 | 0.95 | `AWB/CCM` | False | `intake -> parse_ticket:color_cast:0.95 -> color_expert -> compile_report` |
| `ISP-104` | `MTK9300` | `unknown` | P1 | 0.40 | `HUMAN_TRIAGE` | False | `intake -> parse_ticket:unknown:0.40 -> manual_triage -> compile_report` |
| `ISP-105` | `UNKNOWN` | `unknown` | P1 | 0.00 | `HUMAN_TRIAGE` | False | `intake -> parse_ticket:unknown:0.00 -> manual_triage -> compile_report` |
| `ISP-106` | `UNKNOWN` | `halo` | P0 | 0.82 | `FGF` | True | `intake -> parse_ticket:halo:0.82 -> halo_expert -> escalate_alert -> compile_report` |

- `seed_trace` 外部列表未被原地篡改；
- `app.get_graph().draw_mermaid()` 正确输出全部 7 个业务节点及实线/虚线拓扑；
- 终端输出：`🎉 [PASSED]: Day 32 关卡全通！LangGraph StateGraph 状态归约与条件路由闭环完成！`

---

## 四、 可选回补细节（微瑕疵备忘）
- `parse_ticket_node` 中 `(state.get("raw_text") or "").lower()` 比 `state.get("raw_text", "").lower()` 更防显式 `None`；
- `chip` 匹配若遇多芯片同现，当前按文本下标取最靠前者，与 `CHIP_CANDIDATES` 顺序略有差异。

---

## 五、 面试高频追问自检
1. **为什么 `add_edge([a, b, c], gate)` 不能用来汇聚 XOR 互斥分支？**  
   → 因为列表源边在 LangGraph 中是 AND 栅栏（等待所有上游节点完成），只适合并行扇出后的汇聚；XOR 分支应各自挂出共享条件边或用独立汇流节点承接单路到达。
2. **LangGraph 里如果 `State` 的列表字段没配 Reducer、且两个节点并发写入同一字段，会发生什么？**  
   → 默认覆盖语义下会在超步合并阶段触发并发写入冲突（`InvalidUpdateError`）或丢失历史更新；必须通过 Reducer（如 `operator.add` / 自定义不可变归约器）声明合并协议。
