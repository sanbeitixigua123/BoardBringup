# BoardBringup

> 面向嘉立创 EDA 专业版的「投板前可测性（DFT）复用/受限补全 & 首次上电排障向导」AI Agent。

**#嘉立创EDA AI生态热身赛**

---

## 1. 项目实时状态

| 项目 | 当前状态 |
| --- | --- |
| 所处阶段 | **Phase 0、Phase 1、Phase 2 与 Phase 3 核心软件闭环均已实现并验证**：Phase 2 覆盖 DFT 规划、受控 `L0/L1/L3/L4` 写入引擎、原生桥接与 5 道 Fail-Closed 门禁，三块原创板 `BoardA_L3` / `BoardB_L4` / `BoardC_Refusal` 的严格写入正例、安全拒写反例与确定性重跑全部实证；Phase 3 覆盖表驱动诊断模板、焊接顺序指引、故障域诊断引擎、Grounded LLM 选择器、离线 HTML5/SVG 工作台与 `diagnose` / `workbench export` CLI，并完成 Codex 交叉审查 P1/P2 加固 |
| 代码状态 | `src/boardbringup/` 与 `tests/` 已落地；`python -m unittest discover -s tests -v` 实测 **`Ran 213 tests`，`OK`**；`node -c src/boardbringup/eda/bridge/read_board.js` 通过（退出码 `0`）；本机已完成可编辑安装且指向本仓库；仓库已附带 MIT [LICENSE](LICENSE) 与一键演示脚本 [`scripts/run_demo.py`](scripts/run_demo.py) |
| 只读底座 | `.eprj3`（目录与 manifest 两种输入）与 `.eprj2` 离线读取器、官方 CLI 在线适配器共用同一条规范化链路，产出同一 `CircuitIR`；`.eprj3` / `.epcb2` 已完成真实工程的原生字段映射（`eda/offline/eprj3.py`），工程根目录受路径逃逸与符号链接防护 |
| 原创验收工程 | `examples/boards/{BoardA_L3,BoardB_L4,BoardC_Refusal}` 三块脱敏原创 `.eprj3` 工程，配套规格 `examples/specs/{board_a_spec.yaml,board_b_spec.yaml}` 与验收记录 `docs/acceptance/*` |
| DFT 规划 | `plan_dft` 支持 `L0_existing_testpoint`、`L1_exposed_pad`（要求已验证 `exposed=True`）、`L3_direct_testpoint`、`L4_short_stub_testpoint`；`L2`、背面布放、覆铜重铺为显式禁用的扩展插槽 |
| 写入引擎 | `run_dft_apply` 在独立暂存副本上写入，强制 5 道门禁全部通过后才以同卷重命名交付；`pcb_uuid` 重开绑定、全量原生 DRC、交付前 SHA256 绑定均已实现 |
| 端到端实测 | 原创 `BoardA_L3`（strict `L3`）与 `BoardB_L4`（strict `L4`）上真实 `lceda-pro` 端到端 `dft apply` 均通过全部 5 道门禁（`RC=0`、`delivered=True`），源工程 SHA256 零改动、重开 `inspect` 一致；直接以 `.eprj3` manifest 文件为输入同样通过 |
| 拒写实测 | 原创 `BoardC_Refusal` 上 4 个高风险网络全部几何安全拒写（`RC=2`、`delivered=False`、0 个输出文件泄漏、源 SHA256 不变）；另有 2 次真实后端故障注入（`ratline_zero` 分页未读全、`detailed_drc` `INCOMPLETE_RESULT`）均 `rejected` 且 0 输出 |
| 确定性 | 三块原创 `.eprj3` 工程各自连续 2 次在线/离线检查与 DFT 规划均得到相同 `snapshot_id` 与一致结论 |
| 源工程保护 | 全部只读与写入实测中源工程文件 SHA256 前后一致（零改动） |
| 诊断 / 工作台 | **已实现并完成软件回归**：五类表驱动诊断模板、焊接顺序指引、断电电阻前置门禁、信息增益测量排序、Grounded LLM 选择器与 100% 离线 HTML5/SVG 工作台；`diagnose` / `workbench export` 支持 opt-in LLM 参数（`--llm-base-url`、`--llm-model`、`--llm-api-key-env`、`--llm-timeout`，端点切换默认隔离继承的凭证，失败一律 fail-closed 回退 abstain）；工作台 SVG 采用笛卡尔 Y 轴朝上坐标，叠加网络标签与点击联动测量选择（切换时保留未提交读数）；**尚缺真实带电硬件与实体仪器实测** |

> 说明：`examples/boards/` 下的三块工程均为本项目自建的脱敏原创样板，不含任何私有工程、用户名或本地绝对路径；所有结论以真实执行记录与 `docs/acceptance/*` 为准。五项量化验收目标按证据逐项标注：①②③ 已实证，④⑤ 仍为进行中，**不存在无证据的"已通过"标注**。

---

## 2. 一句话定位与目标用户

BoardBringup 面向低压直流板卡（LDO / DCDC / 分压 / 负载开关 / 使能复位等典型电路）的硬件开发者，在**投板前**自动复用或受限补全测试点，在**回板后**提供交互式焊接顺序指引与首次上电的故障域收缩、下一步最优测量建议。

它不替代工程师做判断，而是把"哪里该测、先测什么、测到什么意味着什么"变成可复现、可审计、可交付的流程。

---

## 3. 核心设计理念

### 3.1 V1 聚焦能力

**（A）测试点复用与受限补全**

| 等级 | 策略 | 所属阶段 | 状态 |
| --- | --- | --- | --- |
| `L0` | 复用工程中已有的原生 `TEST` 测试点（零新增图元） | Phase 2 | 已实现并有契约/端到端证据 |
| `L1` | 复用裸露、可达的普通焊盘（不新增图元，要求已验证 `exposed=True`） | Phase 2 | 已实现并有契约证据 |
| `L3` | 在同层连通端点补充原生 SMD `TEST`（必须绑定已布线线段锚点） | Phase 2 | 已实现；strict `L3` 端到端 5 门禁通过 |
| `L4` | 在单条短直线支路上补充原生 `TEST` + `TopSilkscreen` 丝印 | Phase 2 | 已实现；strict `L4` 端到端 5 门禁通过 |
| `L2` | 过孔阻焊开窗改标、背面布放等 | V1 不做 | 显式禁用的扩展插槽，不进入生产路径 |

**（B）离线交互式工作台（Phase 3）**

- 焊接顺序与关键节点检查指引；
- 首次上电的**表驱动故障域收缩**：依据电路约束模板（LDO / DCDC / 分压 / 负载开关 / 使能复位等）逐步排除可疑域；
- **下一步最优测量**推荐：结合当前实测观测，给出信息增益最高的测量点与预期判据；
- 条件变化（实测值、焊接完成度、器件替换等）驱动故障域与建议动态切换。

### 3.2 V1 明确边界（刻意不做，避免过度承诺）

1. **保守覆铜避让**：生产写入链默认避开同层既有覆铜、已填铜区、禁布区与板框外沿，**不依赖覆铜重铺接口**作为交付前提（同网覆铜放行仅保留为实验策略，生产配置不可启用）。
2. **严禁手拼 `.epcb` 写盘**：`.eprj3` / `.eprj2` 仅做只读解析；所有工程写入、保存、DRC、飞线查询、测试点导出必须经官方 `lceda-pro` CLI 接口。
3. **Fail-Closed 门禁**：任一校验项失败即拒绝交付，绝不放行"看起来差不多"的结果：
   - `eda.pcb_Document.save()` 明确返回布尔 `true`；
   - 关闭并销毁会话后重新从磁盘打开，回读新增图元（`padType=TEST`、网络、层、坐标）一致；
   - 目标网络无新增/残留飞线（分页读全）；
   - `eda.pcb_Drc.checkDetailed()` 完整执行且无新增违例（`INCOMPLETE_RESULT` 或规则异常一律按失败拦截）；
   - `eda.pcb_ManufactureData.getTestPointFile()` 导出结果包含预期新增测试点记录。
4. **暂不做多模型厂商横向兼容矩阵**：当前集中资源打磨核心闭环、稳定性、扩展性与验收证据。
5. **不做通用自动布线、不做重型多边形孔洞铜连通引擎**。

---

## 4. 包结构、分层与 Phase 2/3 增量

### 4.1 实际实现的包结构

```text
LICENSE                         # MIT 开源协议
pyproject.toml                   # setuptools；包名 boardbringup、版本 0.1.0、Python >= 3.11
src/boardbringup/
  __init__.py                    # 包版本入口
  __main__.py                    # python -m boardbringup 入口
  cli.py                         # doctor / inspect / dft plan / dft apply / diagnose / workbench export
  ir/
    models.py                    # RawBoard/Raw* 与 CircuitIR/* 的冻结模型（frozen + extra=forbid）
    normalize.py                 # 单位归一（mil）、排序去重、快照哈希、evidence_ids 生成
  eda/
    ports.py                     # ProjectReader、EDABackend 与边界 DTO（StagedProject/WritePlan/Readback 等）
    lceda_cli.py                 # 可执行发现、版本横幅、只读/可写暂存副本、会话生命周期、写入与回读适配
    bridge/read_board.js         # 随包分发的固定桥脚本（只通过官方 pro-api 读/写）
    offline/
      __init__.py                # read_project 分发（.eprj2 / .eprj3）与格式识别
      eprj2.py                   # SQLite 只读元数据提取（?mode=ro + PRAGMA query_only）
      eprj3.py                   # 目录/manifest 输入、原生字段映射、工程根路径防护 + 不透明记录保留
  dft/
    __init__.py                  # 领域导出
    ports.py                     # StrategyMetadata / DftCandidate / PlacementPlan / StrategyRegistry
    geometry.py                  # 板框、障碍索引、碰撞分类与保守几何
    strategies.py                # L0/L1/L3/L4 策略、写入计划哈希与预留、禁用插槽
    planner.py                   # plan_dft、多网络预留、结构化 NetRefusal
    workflow.py                  # run_dft_apply、原子交付与 5 道门禁串联
  verification/
    __init__.py                  # 门禁导出
    ports.py                     # GateResult / VerificationReport / GatePipeline（Fail-Closed 聚合）
    gates.py                     # 5 道门禁实现与默认管线
  diagnosis/
    ports.py                     # ConstraintRule / Observation / MeasurementOption / RuleProviderRegistry
    spec.py                      # BringupSpec / StageSpec / ComponentSpec / RailSpec 与 YAML/观测加载
    templates.py                 # LDO / DCDC / 分压 / 负载开关 / 使能复位五类表驱动模板与故障域构建
    soldering.py                 # 焊接阶段计划生成与阶段前置校验
    engine.py                    # diagnose_board、断电电阻前置门禁、信息增益排序与阶段锁
  llm/
    ports.py                     # Decision 严格结构、validate_decision、DeterministicAbstainClient
    client.py                    # GroundedDecisionSelector 与 stdlib OpenAI 兼容客户端（失败即 abstain）
  workbench/
    __init__.py                  # 工作台导出入口
    payload.py                   # 工作台 JSON 载荷与 XSS 安全 JSON 转义
    _script.py                   # 内联客户端脚本（规则/安全实时评估、观测导入导出）
    generator.py                 # 自包含离线 HTML5 + 交互式 SVG 生成
tests/
  unit/test_ir_normalize.py              # 9 项：快照确定性、单位等价、去重、冻结模型、非法数值
  unit/test_dft_geometry_and_strategies.py  # 41 项：板框提取、碰撞分类、L0/L1/L3/L4 策略与写入计划
  unit/test_diagnosis_engine.py          # 15 项：五类模板、阶段锁、断电门禁、信息增益与 LLM Grounding
  contract/test_offline_readers.py       # 16 项：离线读取、确定性、选择器与路径拒绝
  contract/test_lceda_cli_adapter.py     # 38 项：CLI 适配、暂存副本、保存/回读/飞线/DRC/CSV 解析
  contract/test_llm_grounding_contract.py    # 13 项：决策封闭、Grounding 与拒绝降级
  contract/test_verification_gates.py    # 48 项：5 道门禁与事务/注入式 fail-closed 反例
  contract/test_dft_cli_and_write_adapter.py # 20 项：DFT CLI、参数、写入适配与交付边界
  contract/test_workbench_and_phase3_cli.py  # 13 项：诊断/工作台 CLI、LLM opt-in 参数、离线 HTML、XSS 与观测导入导出
scripts/
  run_demo.py                    # 一键可复现演示：--skip-eda 离线与完整 lceda-pro 两种模式均实测通过
examples/
  boards/{BoardA_L3,BoardB_L4,BoardC_Refusal}/   # 脱敏原创 .eprj3 + .epcb2 + 原理图
  specs/{board_a_spec.yaml,board_b_spec.yaml}    # 上电阶段、器件、电源轨与容差规格
docs/
  architecture/v1_architecture.md
  phase0/phase0_summary.md
  acceptance/{board_a_l3.md,board_b_l4.md,board_c_refusal.md}
  acceptance/live_bench_template.md      # 带电样板实测采集与回归模板（目标 ④ 标准化记录）
  demo/demo_script.md                    # 端到端演示录屏分镜脚本
```

**分层约束**：只有 `eda/` 持有可执行文件调用、固定桥脚本与离线格式/SQLite 细节；`dft/` 只消费 `CircuitIR` 与 `EDA` 边界 DTO，不直接触达原生 API；`verification/` 只依据后端回读证据判定；入口层不做业务判断。

### 4.2 Phase 2 / Phase 3 模块职责

**`src/boardbringup/dft/`**

- `ports.py`：策略元数据、候选、放置请求/计划与注册表的冻结契约；策略只能返回快照绑定的候选与结构化写入计划。
- `geometry.py`：确定性板框提取（不接受不完整或自交环）、`POLYGON` 焊盘边界、丝印字符串文本避让盒、保守的覆铜/填充/禁布阻挡；碰撞原因收敛为 `POUR_COLLISION`、`KEEPOUT_OR_FILL_COLLISION`、`FOREIGN_COPPER_COLLISION`、`OUTLINE_OR_CLEARANCE_COLLISION` 等枚举。
- `strategies.py`：`L0_existing_testpoint`、`L1_exposed_pad`（仅接受已验证 `exposed=True` 的焊盘）、`L3_direct_testpoint`、`L4_short_stub_testpoint`；`L2`、背面布放、覆铜重铺以显式禁用的扩展类占位，任何请求只会得到 `STRATEGY_DISABLED_OR_NOT_ALLOWED`。写入计划先做规范化哈希，再对后续候选做多网络预留，避免同轮自碰撞。
- `planner.py`：`plan_dft` 按网络优先级逐个选择策略，拒绝时给出结构化 `NetRefusal`（`PARTIAL_SNAPSHOT`、`UNROUTED_NET_HAS_RATLINES`、`BOARD_OUTLINE_UNAVAILABLE`、`POUR_COLLISION`、`NO_ANCHOR_AVAILABLE`、`NO_SAFE_SITE` 等稳定原因码），并复用同一套共享几何复核，防止自定义策略绕过碰撞检查。
- `workflow.py`：`run_dft_apply` 先校验源指纹与交付路径，再在同卷暂存副本上写入；强制内置 5 道门禁全部执行（自定义管线只能追加非必需门禁，不能替换必需门禁）；用首次读取的 `pcb_uuid` 固定重开会话；全量原生 DRC；验证通过后把暂存副本 SHA256 绑定到交付载荷，最后以同卷重命名提交。

**`src/boardbringup/eda/`**

- `bridge/read_board.js`：新增 `apply_write_plan`（创建原生 `TEST` 焊盘、短支路与丝印）与 `readback_receipt`（重开回读）；`pad_canvas_positions` 做画布坐标原点换算；`getState_SolderMaskAndPasteMaskExpansion` 结合内引脚凸包给出 `exposed` 证据；`pcb_PrimitiveString.getAll()` 采集丝印文本；`POLYGON` 焊盘几何进入不透明几何记录；`getState_Text()` 用于丝印回读。
- `lceda_cli.py`：新增 `apply`、`readback`、`stage_writable_copy`；可写暂存清理最多重试 **4 次**，仍被占用时把 `WinError 32` 一类句柄告警作为可见的 `cleanup_warnings` 返回；脏会话守卫阻止在未重新 `read_board()` 的会话上连续写入；写入参数按 **UTF-16 代码单元** 分批，确保低于 Windows 32K 命令行上限。

**`src/boardbringup/verification/`**

- `gates.py`：`ExplicitSaveGate`（严格布尔 `true`）、`ReopenReadbackGate`（关闭销毁后重开，按 ID、网络、层、坐标与尺寸回读，容差 0.11 mil）、`RatlineZeroGate`（每网络分页读全、拒绝外来网络证据与分页停滞）、`DetailedDrcGate`（`COMPLETE` 且按规则/严重度/网络/对象/消息多重集与基线差分）、`TestPointExportGate`（导出完整且每个新增点唯一匹配 `pad_id`/网络/层），以及 `build_default_gate_pipeline`。

**`src/boardbringup/cli.py`**

- `doctor`：发现官方 CLI 并读取 `--help` 首行横幅；
- `inspect`：`auto` / `offline` / `online` 三种模式；
- `dft plan`：只读规划，`--allow-levels`、`--net`、`--side`、`--no-prefer-reuse`、`--json`、`--out`；
- `dft apply`：`--out-project` 必填，另有 `--report`、`--allow-levels`、`--net`、`--side`、`--no-prefer-reuse`、`--json`；`plan` 在全部网络被拒时返回退出码 `2`，`apply` 在未交付时返回 `2`；
- `diagnose` / `workbench export`：在只读诊断与工作台导出之外提供 **opt-in** LLM 参数 `--llm-base-url`、`--llm-model`、`--llm-api-key-env`、`--llm-timeout`；未显式提供时完全走确定性路径。切换 `--llm-base-url` 会隔离继承的 `BOARDBRINGUP_LLM_API_KEY`，除非同时用 `--llm-api-key-env` 指定，避免凭证被发往非预期端点；LLM 超时、结构非法或校验失败一律 fail-closed 回退为 `abstain`，不降级执行。

**`tests/`**：`unit/test_ir_normalize.py`、`unit/test_dft_geometry_and_strategies.py`、`contract/test_offline_readers.py`、`contract/test_lceda_cli_adapter.py`、`contract/test_llm_grounding_contract.py`、`contract/test_verification_gates.py`、`contract/test_dft_cli_and_write_adapter.py`、`unit/test_diagnosis_engine.py`、`contract/test_workbench_and_phase3_cli.py`，合计 213 项。

### 4.3 已实证的运行时事实

| 能力 | 实现位置 | 已验证证据 | 边界 |
| --- | --- | --- | --- |
| **确定性 `snapshot_id`** | `ir/normalize.py` | 同一工程离线检查连续 2 次、在线检查连续 2 次，`snapshot_id` 均逐字相同；两次运行源文件 SHA256 均未变化 | 等价性覆盖输入顺序、瞬态字段与 `mil`/`mm`/`inch` 表示；不覆盖不同板型 |
| **跨副本稳定身份（Codex 交叉审查加固项）** | `eda/bridge/read_board.js` | 元件封装记录只保留 `uuid` 与 `name`；每次暂存副本由客户端动态生成的 `libraryUuid` 被显式剔除，避免同一工程因副本不同而漂移快照 | 仅剔除该动态字段；其他原生属性仍按原值进入不透明记录 |
| **在线只读采集** | `eda/lceda_cli.py` + `bridge/read_board.js` | 输出 `source_kind=online_cli`、`completeness=full`；实测采集 13 个网络、62 个焊盘、3 个原生 `TEST`，源文件 SHA256 前后一致 | 仅单一客户端版本与单一样本 |
| **离线 `.eprj2` 只读** | `eda/offline/eprj2.py` | SQLite 以只读 URI（`?mode=ro`）打开并启用 `PRAGMA query_only`；输出 `source_kind=offline_eprj2`、`completeness="partial"`；无法映射的记录原样进入 `opaque_records`，**不臆造图元** | 当前实现只解析数据库元数据（版本表、工程表、结构表、历史计数），**对既有样本产出 0 个板级图元、8 条不透明记录**；板级表映射仍待补齐 |
| **离线 `.eprj3` 只读** | `eda/offline/eprj3.py` | 可识别图元映射为 `CircuitIR`，无法识别/部分解析的记录逐字保留；快照恒为 `partial`；契约测试覆盖确定性、选择器匹配与拒绝非法路径；`.epcb2` 原生字段（网络 / 焊盘 / 走线）离线解析已在 `BoardA_L3` / `BoardB_L4` / `BoardC_Refusal` 三个真实工程上核对 | 仅覆盖已建模字段；未识别记录仍以不透明条目保留，不代表全量板级语义 |
| **原生 DRC Fail-Closed 翻译** | `eda/lceda_cli.py`（`detailed_drc`） | 仅 `status == "COMPLETE"` 且无错误才视为完整；`INCOMPLETE_RESULT`、`RULE_ERROR`、缺状态、`complete=false`、请求规则未检查一律返回拦截态；`pro-api 0.3.74` 的 `checkDetailed()` 通过固定桥调用 | 映射矩阵基于单一 `pro-api` 版本；跨版本需重新取证 |
| **测试点 CSV 解析** | `eda/lceda_cli.py`（`export_testpoints`） | 识别原生表头 `Number,Net,Center X,Center Y,Layer,Hole Size`（`centerx`/`centery` 别名），并支持带单位后缀（`mm`/`inch`）的坐标换算为 mil；重复/未知列名、无法唯一绑定 `TEST` 焊盘、集合不完整均 Fail-Closed | 依赖导出列集合与快照完全一致；多页导出未覆盖 |
| **原生桥写入与回读** | `eda/bridge/read_board.js` + `eda/lceda_cli.py` | `apply_write_plan` 创建原生 SMD `TEST`、短支路与 `TopSilkscreen` 丝印；`readback_receipt` 在重开会话中逐项回读；写入回执必须与计划逐项对齐 | 仅覆盖 `L3`/`L4` 的单焊盘、单支路、单丝印；批量多网络仍在同一事务内 |
| **坐标与单位契约** | `ir/normalize.py` | 几何入场统一换算为 mil（`mil`=1.0、`mm`=1000/25.4、`inch`=1000），坐标按笛卡尔 Y 轴朝上语义处理，旋转角不做换算；几何保留 4 位小数并将 `-0.0` 归一为 `0.0` | 在线/离线坐标一致性已验证到"同一 `CircuitIR` 语义"；离线样本暂无板级图元 |
| **严格写入正例（去覆铜隔离副本）** | `dft/workflow.py` + `verification/gates.py` | 真实 `lceda-pro` 端到端 `dft apply`：strict `L3` 与 strict `L4` 均通过 `explicit_save`、`reopen_readback`、`ratline_zero`、`detailed_drc`、`testpoint_export` 五道门禁，`delivered=True`；源 SHA256 不变（0 diff）；重开 `inspect` 一致；`L4` 为单条短支路 + 原生 SMD `TEST` + `TopSilkscreen` 标签 | 正例运行在由官方 `eda.pcb_PrimitivePour.delete()` 派生的去覆铜临时副本上，**不等于满铺原始工程可直接写入** |
| **满铺拒写反例** | `dft/planner.py` + `dft/geometry.py` | 真实满铺单板样本上，`dft plan --allow-levels L3,L4` 与 `dft apply --allow-levels L3,L4` 对全部 **13 个网络**拒写（`POUR_COLLISION`，退出码 `2`，`delivered=False`，0 个泄漏输出文件，源 SHA256 不变） | 拒写结论仅限该样本；不覆盖异网铜、禁布与板框越界的真实硬件样本 |
| **单元与契约测试** | `tests/` | `python -m unittest discover -s tests -v` 实测 **`Ran 213 tests`，`OK`**；`node -c src/boardbringup/eda/bridge/read_board.js` 通过；`.epcb2` 原生字段离线解析已由 `BoardA_L3` / `BoardB_L4` / `BoardC_Refusal` 三个真实工程的网络 / 焊盘 / 走线离线核对；Phase 3 回归由 `tests/unit/test_diagnosis_engine.py` 与 `tests/contract/test_workbench_and_phase3_cli.py`（13 项，含 opt-in LLM 参数与工作台交互）覆盖 | 仅 Python 标准库 `unittest`；不含真实 GUI 交互测试与物理样板实测 |

### 4.4 快照与证据契约

1. `snapshot_id` 是规范化 JSON 的 SHA-256：先剔除 `captured_at`、`session_id`、`timestamp`、`temp_path`、`temporary_path`、`source_path`、`project_path`、`snapshot_id`、`evidence_ids` 等瞬态字段，再以稳定键排序、紧凑分隔符序列化。
2. 因此输入顺序、采集时间、会话标识、临时路径与等价单位表示**不改变**快照；任一图元的标识/网络/层/坐标/尺寸、完整性、来源种类、板名、PCB UUID、不透明记录或告警集合变化**必须改变**快照。
3. 每条证据以快照为前缀：`<snapshot_id>:board`、`<snapshot_id>:<collection>:<identity>`、`<snapshot_id>:opaque:<canonical_hash>`，去重后排序。
4. 同一集合内重复身份立即拒绝，不做静默覆盖；负数尺寸、非有限数值、空标识由模型校验直接拒绝。
5. 离线结果的 `completeness` 恒为 `partial`，下游必须显式处理该限制；`partial` 快照只允许复用（`L0`/`L1`），新增铜与焊盘写入一律拒绝。

### 4.5 六个可扩展端口

| 端口 | 当前实现状态 | 扩展方向 |
| --- | --- | --- |
| **`EDABackend`** | 已实现官方 CLI 适配器（`lceda_cli.py`），覆盖 `capabilities` / `open` / `read_board` / `save` / `apply` / `readback` / `close_destroy` / `abort` / `ratline_page` / `detailed_drc` / `export_testpoints`；`via_mask_opening`、`bottom_placement`、`pour_rebuild` 能力显式为 `false` | 未来 MCP 适配器、新版客户端经同一契约测试接入 |
| **`CircuitIR`** | 已实现冻结模型、单位归一、排序去重、快照与证据生成 | 结构版本演进；新增图元类型必须带独立集合与证据规则 |
| **`PlacementStrategy`** | 已实现 `L0`/`L1`/`L3`/`L4` 四个 V1 策略与注册表；`L2`、背面布放、覆铜重铺以禁用插槽占位 | 启用 `L2` 过孔开窗、背面布放与受控覆铜策略 |
| **`VerificationGate`** | 已实现 5 道生产门禁与默认管线；空报告、异常门禁、类型错误、ID 不匹配、`pass` 但 `complete=False` 一律降级为 `error`；事务层强制必需门禁不可被替换 | 追加可选 DFM 门禁 |
| **`DiagnosisRuleProvider`** | 已实现：`diagnosis/spec.py` 约束模型、`diagnosis/templates.py` 五类表驱动模板（LDO / DCDC / 分压 / 负载开关 / 使能复位）、`diagnosis/soldering.py` 焊接指引、`diagnosis/engine.py` 故障域判别与阶段锁；规则必须绑定当前 `snapshot_id` 且证据必须属于当前快照 | 扩充更多器件模板与真实工况库 |
| **`LLMClient`** | 已实现：严格 `Decision`（`strict` + `extra=forbid` + `frozen`）、`validate_decision`、`GroundedDecisionSelector`，以及仅依赖标准库的 `OpenAICompatibleLLMClient`；决策空间仍封闭，无法绕过门禁 | 多厂商横向兼容矩阵留待后续阶段 |

**防幻觉 Grounding 契约（已由契约测试覆盖）**：决策空间封闭为 `select_measurement` / `request_observation` / `abstain`，schema 中不存在坐标、原生 JS、任意对象操作或门禁控制字段；校验失败直接拒绝，不降级执行；`EDABackend.apply()` 只接受几何校验器签发的计划，LLM 输出无法绕过门禁。

---

## 5. Phase 0 官方 CLI 实证摘要

**实测对象**：本机 `lceda-pro` 客户端（`doctor` 实测横幅 `JLCEDA Pro 4.1.100.53085c8e`），无头模式会话 **10/10 成功**、GUI 回退 **0** 次；单个既有 `.eprj2` 样本，源文件前后 SHA256 一致。完整记录见 [`docs/phase0/phase0_summary.md`](docs/phase0/phase0_summary.md)。

| # | 实验 | 结果 | 关键指标 | 边界 |
| --- | --- | --- | --- | --- |
| 1 | 只读盘点与选址 | `PASS` | 1 块 PCB、1 张原理图页、13 个网络、62 个焊盘、87 条走线、33 个过孔、3 个覆铜框（3 个已填铜）、3 个原生 `TEST`；严格探测无 L3/L4 位点，开启同网覆铜策略后两者均找到候选 | 结论仅限该样本；两种策略候选来源不同，差异不能完全归因于覆铜碰撞 |
| 2 | 飞线与 DRC 反例 | `PASS` | 干净副本基线 0 飞线、0 DRC；植入孤立同网焊盘后目标网 0 → 1 条；间距反例违例 45 → 50，识别新增 5 条 | 删除覆铜构造反例；间距反例 `explicitBlock: false`；多页异常与 `INCOMPLETE_RESULT` 已在 Phase 2 由门禁契约测试覆盖 |
| 3 | 原生 `TEST` 与 CSV | `PASS` | 顶层 GND 原生 `TEST`，焊盘编号 `900001`；CSV 行数 4 → 5，该点匹配数 0 → 1 | 直补位点与锚点相距 95 mil，采用允许同网覆铜连接的探测策略 |
| 4 | L4 持久化 | `PASS` | 新增 GND 原生 `TEST`、单条短线与 `P0` 丝印；`save()` 返回布尔 `true`；销毁写会话后重开回读一致；目标网 0 飞线、DRC 新增 0；CSV 唯一匹配 1 条 | **写入参数为 `allowSameNetPour: true`**，属同网覆铜实验策略；严格避让模式在当时未验 |
| 5 | 覆铜重铺 | `PASS`（有限） | 3 个覆铜框各调用一次 `rebuildCopperRegion()`，3 次返回对象、0 次抛错；GND 覆铜内放置 3V3 焊盘产生 3 条违例，重铺移除 1 条、未新增，最终仍 2 条且 DRC `failed` | 归档仅保留计数与差分；返回对象与填铜数量不足以证明连通关系；生产链**不依赖**重铺 |
| 6 | 原理图导入后保留性 | `PASS` | 以 Exp 4 副本为种子；原理图未编辑时 `importChanges()` 与 `save()` 均为 `true`；销毁重开后 PCB-only `TEST`、短线、丝印与 GND 归属完整保留，目标网 0 飞线、DRC 新增 0 | 原理图删网、改网与强制导入行为待验证 |

**汇总口径**：6 项全部 `PASS`（`NOT_APPLICABLE / SKIPPED / BLOCKED / FAIL / ERROR` 均为 0）。以上仅为可行性证据，**不代表 V1 生产写入已全面验收**。

### 5.1 实际暴露的运行时特征（适配器已保留）

1. **版本识别**：`--version` 返回 `UNKNOWN_FLAG`、`version` 返回 `UNKNOWN_COMMAND`，版本只能取 `--help` 首行横幅并留存原文；`pro-api` 版本（本次 `0.3.74`）单独作为证据留存，不从横幅推断。
2. **多边形读取**：`polygon.discretize()` 实测抛 `Not implemented`，运行路径改用 `getSource()` 解析已知的嵌套路径、矩形及线段/圆弧命令；几何不足以判定时拒写。
3. **区域分类**：`getPrimitivesInRegion()` 会把覆铜框与机械层 `Fill` 都报为 `type === 'Region'`，适配器必须先按图元 ID 关联独立的 `Pour`、`Poured`、`Fill` 与禁布图元再解释层与用途。
4. **结构化输出混排**：stdout/stderr 可能同时含日志与 JSON，适配器选取消费字节最多的外层对象，只有 `ok === true` 才算成功，业务结果取外层 `value`。

### 5.2 V1 生产覆铜策略定案

| 区域 | 生产行为 |
| --- | --- |
| **无覆铜空白区** | 唯一允许新增 L3/L4 的区域。焊盘、支路与丝印各自通过板框、禁布与间距检查；L3 必须与已确认的同层同网铜端点接触，L4 只允许从已确认锚点引出一条短直线。 |
| **同网覆铜区** | 优先复用可达的 L0/L1。新增 L3/L4 的同网覆铜放行**仅保留为实验策略，生产不启用**。 |
| **异网或归属不明的覆铜区** | **保守拒写**。同层覆铜框、已填铜区、禁布区及无法分类但可能影响目标层的对象全部进入避让；生产写入禁止删铜或借重铺解除冲突。 |

找不到合规位点时，输出已有可用探点或**明确的结构化拒写原因**。最终验收仍需原创 A/B 板在严格模式下的 L3/L4 正例，以及 C 板满铺铜与禁布边界的拒写反例。

---

## 6. Phase 2 Fail-Closed 门禁（已实现并端到端实测）

门禁顺序固定、可插拔但不可跳过：`ExplicitSaveGate` → `ReopenReadbackGate` → `RatlineZeroGate` → `DetailedDrcGate` → `TestPointExportGate`。`GateResult` 状态仅为 `pass` / `fail` / `error`，并携带 `complete` 与 `evidence_ids`；`VerificationReport.passed` 只有在全部门禁为 `pass`、全部 `complete` 且报告非空时才为真。

| 门禁 | 判定要点 |
| --- | --- |
| `explicit_save` | `saved` 必须是 `bool` 且严格为 `True`；写回执缺失直接 `error` |
| `reopen_readback` | 关闭销毁后重开会话，按 ID 逐项比对 `TEST` 焊盘、支路与丝印的网络、层、坐标、尺寸（容差 0.11 mil）；缺失 ID 或回读不完整即失败 |
| `ratline_zero` | 每个受影响网络分页读全（单网络上限 100 页），拒绝外来网络证据、完成页残留游标、分页不前进与残留飞线；最多轮询 3 次、间隔 0.5 s |
| `detailed_drc` | 必须 `status == "COMPLETE"` 且 `complete`；以规则、严重度、网络、对象、消息的多重集键与写入前基线差分，任何新增违例即失败 |
| `testpoint_export` | 导出必须完整；每个新增点必须在导出中按 `pad_id` + 网络 + 层**唯一**匹配 |

事务层（`dft/workflow.py`）在此之上再加四道硬约束：

1. **必需门禁不可替换**：`run_dft_apply` 每次都重建 5 道内置门禁，自定义管线只能追加非必需门禁；必需门禁缺失即记为错误。
2. **重开身份固定**：首次读取到的 `pcb_uuid` 被写入重开会话选择器，重开后 UUID 不一致直接拒绝。
3. **全量原生 DRC**：写入前执行默认全规则 `native_full` 基线，写入后同一 profile 复核；可选附加 profile 只能追加门禁。
4. **交付前后 SHA256 绑定**：门禁通过后记录暂存副本 SHA256，复制到交付载荷后必须一致，重命名提交后再复核；源工程在预检、提交前与收尾各校验一次。

**反例覆盖**：`tests/contract/test_verification_gates.py` 共 **48 项**契约测试，覆盖 DRC 不完整/`INCOMPLETE_RESULT`、`save=False`、重开回读不一致与漂移、飞线分页停滞与残留飞线、CSV 导出不完整、源 SHA256 篡改、`pcb_uuid` 漂移、DRC 严重度升级/网络漂移，以及自定义假门禁绕过防护。

---

## 7. 五项量化目标验收表（诚实状态）

> 状态口径：`已实证` = 已有可复现的本地执行记录；`进行中` = 部分基础已实证，端到端验收未完成；`待验证` = 尚未开始或尚无证据。

| # | 量化验收目标 | 核验证据 | 已实证基础 | 当前状态 |
| --- | --- | --- | --- | --- |
| ① | **2/2 严格写入正例**：A 板验 L3、B 板验 L4，均完成显式保存、销毁重开回读、目标网 0 飞线、0 新增 DRC，且新增测试点 CSV 唯一匹配 1 条 | 门禁记录、图元前后对照、CSV 差分、源 SHA256 指纹 | 原始 `BoardA_L3` 工程（`L3`，新增 `tp:43e45245aa568bcf` @ (400.0, 400.0)）与原始 `BoardB_L4` 工程（`L4`，新增 `tp:8f90aa2ac19b726a` @ (350.0, 335.0)，含单条短支路与 `TopSilkscreen` 丝印）均直接对 `.eprj3` 执行 `dft apply`，5/5 Fail-Closed 门禁全 `pass`（`RC=0`、`delivered=True`），重开 `inspect` 一致，源工程 SHA256 0 diff；直接以 `.eprj3` 清单调用的路径同样 5/5 通过。验收记录：[`docs/acceptance/board_a_l3.md`](docs/acceptance/board_a_l3.md)、[`docs/acceptance/board_b_l4.md`](docs/acceptance/board_b_l4.md) | `已实证` |
| ② | **6/6 反例拒绝交付**，产出 0 个被误放行的副本：C 板验同网满铺、禁布相交、板框越界、异网冲突；A/B 验分页不完整与 `INCOMPLETE_RESULT` 注入 | 拒写原因、阶段记录、隔离副本清单 | 6/6 拒绝且 0 个泄漏副本：`BoardC_Refusal` 4 项几何拒写（`NET_POUR` → `POUR_COLLISION`；`NET_KEEPOUT` → `KEEPOUT_OR_FILL_COLLISION`；`NET_EDGE` 主因 `KEEPOUT_OR_FILL_COLLISION`、`detail_codes` 含 `OUTLINE_OR_CLEARANCE_COLLISION`；`NET_DENSE` → `FOREIGN_COPPER_COLLISION`，均 `RC=2`）+ 2 项真实后端注入失败（`BoardA_L3` 的 `ratline_zero` 分页不完整、`BoardB_L4` 的 `detailed_drc` `INCOMPLETE_RESULT`，均 `rejected`、0 输出）。验收记录：[`docs/acceptance/board_c_refusal.md`](docs/acceptance/board_c_refusal.md) | `已实证` |
| ③ | **3/3 原创工程**（A/B/C）在干净环境各复跑 2 次，得到一致的规范化结论，源 SHA256 改动为 0 | 输入指纹、运行记录、输出摘要（含复用/补点/拒写三类结果） | 3 个原始 `.eprj3` 工程（`BoardA_L3`、`BoardB_L4`、`BoardC_Refusal`）均连续 2 次执行 `inspect --mode online`、`inspect --mode offline` 与 `dft plan --mode online`，`snapshot_id` 与各项决策完全一致，源工程 SHA256 0 改动 | `已实证` |
| ④ | **2/2 带电样板**各记录至少 2 组真实工况，并各验证至少 1 次故障域与下一测量建议切换 | 测量值、时间、规则命中、推荐变更记录 | 核心软件诊断引擎、断电电阻前置门禁、前置阶段锁与离线 HTML5/SVG 工作台均已实现，并在真实 `BoardA_L3` / `BoardB_L4` 快照 + `examples/specs/*.yaml` 上验证（多工况切换：断电阶段锁定 → 电阻阶段解锁 → 压降故障域 `rail:3V3_LDO = suspect`、`rail:VIN_5V = ruled_out`）；已备齐标准化实物采集与回归模板 [`docs/acceptance/live_bench_template.md`](docs/acceptance/live_bench_template.md)，待补 2 块带电物理样板实测数据 | `进行中` |
| ⑤ | **1 段端到端演示、3 份样板验收记录、1 份可复跑 README**，能逐项追溯目标 ①–④ | 演示视频、验收记录、版本与证据位置索引 | 3 份实证样板验收记录（`docs/acceptance/`）与可复跑 `README.md` 已完成；已备齐录屏分镜脚本 [`docs/demo/demo_script.md`](docs/demo/demo_script.md) 与已真机跑通的一键演示脚本 [`scripts/run_demo.py`](scripts/run_demo.py)，待完成演示视频录制 | `进行中` |

---

## 8. 开发路线图

| 阶段 | 目标 | 关键产出 | 退出条件 |
| --- | --- | --- | --- |
| **Phase 0** | 官方 CLI 能力摸底与立项冻结 | 6 项冒烟实测记录、运行时特征与覆铜策略定案、架构定稿 | ✅ **已过关**：6/6 `PASS`、无头 10/10、源文件零改动 |
| **Phase 1** | 只读底座与 `CircuitIR` 骨架 | `ir/`、`eda/ports.py`、`lceda_cli.py` 与固定桥接、`eda/offline/` 两种格式读取、六个端口契约骨架 | ✅ **已验收**：双模式确定性快照、源 SHA256 零改动、Fail-Closed 翻译契约成立 |
| **Phase 2** | DFT 规划、受控 `L0/L1/L3/L4` 写入引擎、原生桥接与 5 道 Fail-Closed 门禁 + Codex 交叉审查加固 | `dft/` 几何/策略/规划/事务、`eda/` 写入与回读、`verification/gates.py`、`dft plan` / `dft apply` | ✅ **已验收**：指标 ① ② ③ 已在原始 A/B/C `.eprj3` 工程上实证，213 项测试通过、`node -c` 通过，并完成 Codex 交叉审查加固 |
| **Phase 3** | 表驱动诊断、LLM 下一步测量 Grounding 与离线交互式上电工作台 | `diagnosis/` 规则引擎与五类模板、`llm/` Grounding 接入、离线工作台、演示材料 | 核心软件闭环与多工况仿真回归已验证；真实硬件样板实测与演示视频仍待完成 |

> 路线图随实测结果调整；任何阶段的完成状态以证据为准，不以计划为准。

---

## 9. 可复现命令（Phase 1–3 已验证）

```powershell
# 1) 可编辑安装（项目初始化时已按此方式完成；本机 pip show 显示 Editable project location 指向本仓库）
pip install --no-build-isolation --no-deps -e .

# 2) 固定桥脚本语法检查（实测退出码 0）
node -c src/boardbringup/eda/bridge/read_board.js

# 3) 单元与契约测试（实测：Ran 213 tests ... OK）
python -m unittest discover -s tests -v

# 4) 环境与 EDA 自检（实测返回 available=true，版本横幅 JLCEDA Pro 4.1.100.53085c8e）
python -m boardbringup doctor --json

# 5) 只读检查（离线解析与在线会话，均不改动源工程）
python -m boardbringup inspect <project_path> --mode offline --json
python -m boardbringup inspect <project_path> --mode online  --json

# 6) DFT 规划（只读；满铺样本实测 13 个网络全部拒写，退出码 2）
python -m boardbringup dft plan <project_path> --mode online --json
python -m boardbringup dft plan <project_path> --mode online --allow-levels L3,L4 --json

# 7) DFT 写入与交付（只在独立副本上写入；5 道门禁全通过才交付）
python -m boardbringup dft apply <project_path> --out-project <copy_path> --allow-levels L3,L4 --json
python -m boardbringup dft apply <project_path> --out-project <copy_path> --net <net_name> --allow-levels L3 --no-prefer-reuse --json
python -m boardbringup dft apply <project_path> --out-project <copy_path> --net <net_name> --allow-levels L4 --no-prefer-reuse --json

# 8) Phase 3 故障域诊断与离线交互式工作台（已在原始 BoardA_L3 / BoardB_L4 快照上实测）
python -m boardbringup diagnose <project_or_ir> --mode online --spec examples/specs/board_a_spec.yaml --json
python -m boardbringup diagnose <project_or_ir> --spec examples/specs/board_a_spec.yaml --observations <obs.json> --completed-stage power_input --json
python -m boardbringup workbench export <project_or_ir> --mode online --spec examples/specs/board_a_spec.yaml --dft-plan <plan.json> --out <workbench.html> --json

# 9) 一键复现演示脚本（已真机通过完整模式与离线模式，源工程 SHA256 零变动）
python scripts/run_demo.py --out-dir <demo_out> --stop-eda --json
python scripts/run_demo.py --skip-eda --out-dir <demo_out_offline> --json
```

补充说明：

- 第 1 条为项目标准安装方式；本机已处于该可编辑安装状态（`pip show boardbringup` 可核对），本轮未重复执行安装。
- `--mode auto`（默认）优先使用在线检查，失败后回退离线并在 `warnings` 中记录原因；清理失败不会被模式回退掩盖。
- `boardbringup` 控制台脚本需要 Python 的 `Scripts` 目录在 `PATH` 中才可用，因此文档统一使用 `python -m boardbringup`。
- `inspect --out <path>` 可写出规范化 `CircuitIR` JSON，但输出路径不允许落在源工程内或与源文件相同；`.eprj3` 目录型工程使用同一组命令。
- `dft plan` 支持 `--mode`、`--out`、`--board`、`--pcb-uuid`、`--net`（可重复）、`--allow-levels`、`--side`、`--no-prefer-reuse`、`--json`；`dft apply` 以 `--out-project` 为必填，另有 `--report`，**不接受** `--mode`。
- `diagnose` 支持 `--mode`、`--spec`、`--observations`、`--completed-stage`、`--json`；`workbench export` 支持 `--mode`、`--spec`、`--dft-plan`、`--out`、`--json`。两者均支持 **opt-in** 的 `--llm-base-url` / `--llm-model` / `--llm-api-key-env` / `--llm-timeout`：未提供时走确定性路径；切换 `--llm-base-url` 会隔离继承的 `BOARDBRINGUP_LLM_API_KEY`（除非用 `--llm-api-key-env` 显式指定），LLM 调用失败即 fail-closed 回退 `abstain`。
- 指标 ①② 的正例与反例均在原始 `BoardA_L3` / `BoardB_L4` / `BoardC_Refusal` `.eprj3` 工程上执行；写入仍只在独立交付副本中完成，源工程 SHA256 保持 0 改动。

---

## 10. 文档索引

| 文档 | 内容 |
| --- | --- |
| [`README.md`](README.md) | 实时阶段状态、已实证能力、量化验收表与可复现命令 |
| [`LICENSE`](LICENSE) | MIT 开源协议 |
| [`scripts/run_demo.py`](scripts/run_demo.py) | 一键可复现演示脚本：`--skip-eda` 离线模式与完整 `lceda-pro` 模式均已实测通过 |
| [`AGENTS.md`](AGENTS.md) | 多代理分工、`README` 同步纪律、写入安全与开源合规约束 |
| [`docs/architecture/v1_architecture.md`](docs/architecture/v1_architecture.md) | V1 分层架构、`CircuitIR` 规范、六个端口契约与 Fail-Closed 安全保证 |
| [`docs/phase0/phase0_summary.md`](docs/phase0/phase0_summary.md) | Phase 0 脱敏实测结论、运行时特征与对后续阶段的约束 |
| [`examples/specs/board_a_spec.yaml`](examples/specs/board_a_spec.yaml) / [`examples/specs/board_b_spec.yaml`](examples/specs/board_b_spec.yaml) | A/B 样板板级规格：供电轨、约束模板与诊断阈值样例 |
| [`docs/acceptance/board_a_l3.md`](docs/acceptance/board_a_l3.md) | A 板 strict `L3` 正例验收记录：5 道门禁、回读与 CSV 证据 |
| [`docs/acceptance/board_b_l4.md`](docs/acceptance/board_b_l4.md) | B 板 strict `L4` 正例验收记录：短支路 + 丝印与门禁证据 |
| [`docs/acceptance/board_c_refusal.md`](docs/acceptance/board_c_refusal.md) | C 板几何拒写与 A/B 后端注入失败共 6 项反例验收记录 |
| [`docs/acceptance/live_bench_template.md`](docs/acceptance/live_bench_template.md) | 带电样板实测采集与回归模板：工况记录、规则命中与测量建议变更的标准格式 |
| [`docs/demo/demo_script.md`](docs/demo/demo_script.md) | 端到端演示录屏分镜脚本（对应量化目标 ⑤） |

---

## 11. 开源与合规说明

- 所有代码、测试与文档均为原创或具有清晰开源许可，可安全提交至公开仓库。
- **源工程只读运行**：自动分析与写入绝不直接修改用户原始工程，所有写操作仅在独立副本目录执行；实测前后核验源工程文件 SHA256 保持 0 改动。
- **不包含未授权外部工程**：实测样本不在本仓库内，不会被复制、提交或混入参赛仓库；本文档不记录任何私有工程名、用户名或本地绝对路径。
- 真实保留自立项起的连续 Commit 记录与实测失败/修复日志，所有结果诚实标注为「实测通过 / 安全拒绝 / 未覆盖」。

### 11.1 已发现的残留风险与未覆盖项

1. **可写暂存副本清理已可观测，只读暂存仍不可观测**：`stage_writable_copy` 清理最多重试 **4 次**（间隔 0.25 s），仍失败时把 `WinError 32` 一类句柄占用信息作为可见的 `cleanup_warnings` 返回并进入交付报告，不再静默忽略；但 `stage_readonly_copy` 的清理仍依赖 `shutil.rmtree(..., ignore_errors=True)`，只读检查后仍可能在系统临时目录残留副本。后者不影响源工程只读性与快照确定性，但仍属数据卫生风险。
2. **离线 `.eprj2` 板级映射不足**：当前只解析数据库元数据，既有样本实测产出 0 个图元与 8 条不透明记录（`completeness=partial`）。离线模式目前适合元数据核对与确定性验证，**不足以支撑离线 DFT 分析**；`.eprj3` 侧仅覆盖已建模的 `.epcb2` 字段，未识别记录仍以不透明条目保留。
3. **物理样板实测与演示视频未完成**：核心软件闭环（诊断引擎、阶段锁、离线工作台）已在真实 `BoardA_L3` / `BoardB_L4` 快照与 `examples/specs/*.yaml` 上验证，但 2 块带电样板上的真实万用表/示波器读数、故障域切换与下一测量建议尚未实测；端到端演示视频也未录制，量化目标 ④ ⑤ 因此仍为 `进行中`。
4. **仅单一客户端与单一 `pro-api` 版本**：`JLCEDA Pro 4.1.100.53085c8e` / `pro-api 0.3.74`；旧版本、损坏工程、超大型工程与并发写入未覆盖。

---

## 12. 文档维护纪律

- 每次冒烟实验、架构定稿、核心模块实现、Bug 修复、测试新增或阶段推进，**同一轮任务内同步更新本 README**。
- 必须始终保留官方必填话题 `#嘉立创EDA AI生态热身赛`。
- 5 项验收表状态只允许依据真实证据变更，**严禁虚标完成**；Phase 0/1/2 的实证只用于支撑对应阶段结论，不得外推为原创工程验收、真实硬件验收或诊断验收通过。
- 任何新增命令只有在实际执行通过后才可写入第 9 节；任何指标只有在对应证据可复现后才可变更状态。
