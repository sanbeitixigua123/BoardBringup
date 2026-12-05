# BoardBringup

> 面向嘉立创 EDA 专业版的「投板前可测性（DFT）复用/受限补全 & 首次上电排障向导」AI Agent。

**#嘉立创EDA AI生态热身赛**

---

## 1. 项目实时状态

| 项目 | 当前状态 |
| --- | --- |
| 所处阶段 | **Phase 0（官方 CLI 可行性验证）与 Phase 1（只读底座、`CircuitIR`、双模式检查与可扩展端口骨架）已完成验收**；下一阶段为 **Phase 2**（DFT 规划、受控写入与 5 重 Fail-Closed 门禁） |
| 代码状态 | `src/boardbringup/` 与 `tests/` 已落地，55 项单元/契约测试全部通过；本机已完成可编辑安装且指向本仓库 |
| 只读底座 | `.eprj2` / `.eprj3` 离线读取器与官方 CLI 在线适配器共用同一条规范化链路，产出同一 `CircuitIR` |
| 确定性 | 同一工程的**重复检查得到相同 `snapshot_id`**：离线模式连续 2 次一致、在线模式连续 2 次一致 |
| 源工程保护 | 全部实测中源工程文件 SHA256 前后一致（零改动），写入路径尚未启用 |
| 写入 / 诊断 | **尚未开始**：DFT 写入属 Phase 2，故障域诊断与工作台属 Phase 3；5 项量化验收目标当前无一项标记为已通过 |

> 说明：样本为一个既有的离线单板工程（不在本仓库内，不复制、不提交、不引用其名称），所有结论以本机真实执行记录为准。Phase 0/1 的完成只代表"CLI 可行性"与"只读分析底座"已实证，**不代表 V1 生产写入链或任何量化验收目标已通过**。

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
| `L0` | 复用工程中已有的原生 `TEST` 测试点 | Phase 2 | 契约已冻结，策略实现待落地 |
| `L1` | 复用裸露、可达的普通焊盘（不新增图元） | Phase 2 | 契约已冻结，策略实现待落地 |
| `L3` | 在同层连通端点补充原生 SMD `TEST` | Phase 2 | 契约已冻结，策略实现待落地 |
| `L4` | 在单条短直线支路上补充原生 `TEST` + 丝印 | Phase 2 | 契约已冻结，策略实现待落地 |
| `L2` | 过孔阻焊开窗改标、背面布放等 | V1 不做 | 预留策略插槽，不进入生产路径 |

**（B）离线交互式工作台**

- 焊接顺序与关键节点检查指引；
- 首次上电的**表驱动故障域收缩**：依据电路约束模板（LDO / DCDC / 分压 / 负载开关 / 使能复位等）逐步排除可疑域；
- **下一步最优测量**推荐：结合当前实测观测，给出信息增益最高的测量点与预期判据；
- 条件变化（实测值、焊接完成度、器件替换等）驱动故障域与建议动态切换。

### 3.2 V1 明确边界（刻意不做，避免过度承诺）

1. **保守覆铜避让**：生产写入链默认避开同层既有覆铜、已填铜区与禁布区外接框，**不依赖覆铜重铺接口**作为交付前提（同网覆铜放行仅保留为实验策略，生产配置不可启用）。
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

## 4. Phase 1 已验收内容：只读底座、`CircuitIR` 与双模式检查

### 4.1 实际实现的包结构

```text
pyproject.toml                   # setuptools；包名 boardbringup、版本 0.1.0、Python >= 3.11
src/boardbringup/
  __init__.py                    # 包版本入口
  __main__.py                    # python -m boardbringup 入口
  cli.py                         # doctor / inspect（auto / offline / online），--json 与 --out
  ir/
    models.py                    # RawBoard/Raw* 与 CircuitIR/* 的冻结模型（frozen + extra=forbid）
    normalize.py                 # 单位归一（mil）、排序去重、快照哈希、evidence_ids 生成
  eda/
    ports.py                     # ProjectReader、EDABackend 与边界 DTO（StagedProject/WritePlan 等）
    lceda_cli.py                 # 可执行发现、版本横幅、只读暂存副本、会话生命周期、响应解析
    bridge/read_board.js         # 随包分发的固定桥脚本（只通过官方 pro-api 读/写）
    offline/
      __init__.py                # read_project 分发（.eprj2 / .eprj3）与格式识别
      eprj2.py                   # SQLite 只读元数据提取（?mode=ro + PRAGMA query_only）
      eprj3.py                   # 目录型工程的可识别图元映射 + 不透明记录保留
  dft/ports.py                   # StrategyMetadata / DftCandidate / PlacementPlan / StrategyRegistry
  verification/ports.py          # GateResult / VerificationReport / GatePipeline（Fail-Closed 聚合）
  diagnosis/ports.py             # ConstraintRule / Observation / MeasurementOption / RuleProviderRegistry
  llm/ports.py                   # Decision 严格结构、validate_decision、DeterministicAbstainClient
  workbench/__init__.py          # 离线工作台占位（Phase 3）
tests/
  unit/test_ir_normalize.py      # 快照确定性、单位等价、去重、冻结模型、非法数值
  contract/test_offline_readers.py
  contract/test_lceda_cli_adapter.py
  contract/test_llm_grounding_contract.py
docs/
  architecture/v1_architecture.md
  phase0/phase0_summary.md
```

**分层约束**：只有 `eda/` 持有可执行文件调用、固定桥脚本与离线格式/SQLite 细节；领域层只消费 `CircuitIR` 及其绑定 DTO；入口层不做业务判断。当前只实现只读链路，`dft/`、`verification/`、`diagnosis/`、`llm/` 为契约骨架（端口、注册表与 Fail-Closed 聚合逻辑），尚未接入生产写入。

### 4.2 已实证的运行时事实

| 能力 | 实现位置 | 已验证证据 | 边界 |
| --- | --- | --- | --- |
| **确定性 `snapshot_id`** | `ir/normalize.py` | 同一工程离线检查连续 2 次、在线检查连续 2 次，`snapshot_id` 均逐字相同；两次运行源文件 SHA256 均未变化 | 等价性覆盖输入顺序、瞬态字段与 `mil`/`mm`/`inch` 表示；不覆盖不同板型 |
| **跨副本稳定身份（Codex 交叉审查加固项）** | `eda/bridge/read_board.js` | 元件封装记录只保留 `uuid` 与 `name`；每次暂存副本由客户端动态生成的 `libraryUuid` 被显式剔除，避免同一工程因副本不同而漂移快照 | 仅剔除该动态字段；其他原生属性仍按原值进入不透明记录 |
| **在线只读采集** | `eda/lceda_cli.py` + `bridge/read_board.js` | 输出 `source_kind=online_cli`、`completeness=full`；实测采集 13 个网络、62 个焊盘、3 个原生 `TEST`，源文件 SHA256 前后一致 | 仅单一客户端版本与单一样本 |
| **离线 `.eprj2` 只读** | `eda/offline/eprj2.py` | SQLite 以只读 URI（`?mode=ro`）打开并启用 `PRAGMA query_only`；输出 `source_kind=offline_eprj2`、`completeness="partial"`；无法映射的记录原样进入 `opaque_records`，**不臆造图元** | 当前实现只解析数据库元数据（版本表、工程表、结构表、历史计数），**对既有样本产出 0 个板级图元、8 条不透明记录**；板级表映射需在 Phase 2 前补齐 |
| **离线 `.eprj3` 只读** | `eda/offline/eprj3.py` | 可识别图元映射为 `CircuitIR`，无法识别/部分解析的记录逐字保留；快照恒为 `partial`；契约测试覆盖确定性、选择器匹配与拒绝非法路径 | 仅由合成夹具覆盖，**尚未在真实 `.eprj3` 工程上实测** |
| **原生 DRC Fail-Closed 翻译** | `eda/lceda_cli.py`（`detailed_drc`） | 仅 `status == "COMPLETE"` 且无错误才视为完整；`INCOMPLETE_RESULT`、`RULE_ERROR`、缺状态、`complete=false`、请求规则未检查一律返回拦截态；`pro-api 0.3.74` 的 `checkDetailed()` 通过固定桥调用 | 映射矩阵基于单一 `pro-api` 版本；跨版本需重新取证 |
| **测试点 CSV 解析** | `eda/lceda_cli.py`（`export_testpoints`） | 识别原生表头 `Number,Net,Center X,Center Y,Layer,Hole Size`（`centerx`/`centery` 别名），并支持带单位后缀（`mm`/`inch`）的坐标换算为 mil；重复/未知列名、无法唯一绑定 `TEST` 焊盘、集合不完整均 Fail-Closed | 依赖导出列集合与快照完全一致；多页导出未覆盖 |
| **内层铜与曲线证据** | `eda/bridge/read_board.js` | 层名映射接受 `1`/`2` 与内层 `15`–`44`；铜弧与折线不参与离散化，而是以 `kind=arc` / `kind=polyline` 进入 `opaque_records` 并附带告警 | 曲线几何仅作证据留存，**不用于连通性判定**；连通判定仍按保守规则拒写 |
| **坐标与单位契约** | `ir/normalize.py` | 几何入场统一换算为 mil（`mil`=1.0、`mm`=1000/25.4、`inch`=1000），坐标按笛卡尔 Y 轴朝上语义处理，旋转角不做换算；几何保留 4 位小数并将 `-0.0` 归一为 `0.0` | 在线/离线坐标一致性已验证到"同一 `CircuitIR` 语义"，但离线样本暂无板级图元，**跨来源逐点坐标比对尚未完成** |
| **单元与契约测试** | `tests/` | `python -m unittest discover -s tests -v` 实测 **55 项全部通过**（0.26s，`OK`） | 仅 Python 标准库 `unittest`；不含真实 GUI 集成测试 |

### 4.3 快照与证据契约

1. `snapshot_id` 是规范化 JSON 的 SHA-256：先剔除 `captured_at`、`session_id`、`timestamp`、`temp_path`、`temporary_path`、`source_path`、`project_path`、`snapshot_id`、`evidence_ids` 等瞬态字段，再以稳定键排序、紧凑分隔符序列化。
2. 因此输入顺序、采集时间、会话标识、临时路径与等价单位表示**不改变**快照；任一图元的标识/网络/层/坐标/尺寸、完整性、来源种类、板名、PCB UUID、不透明记录或告警集合变化**必须改变**快照。
3. 每条证据以快照为前缀：`<snapshot_id>:board`、`<snapshot_id>:<collection>:<identity>`、`<snapshot_id>:opaque:<canonical_hash>`，去重后排序。
4. 同一集合内重复身份立即拒绝，不做静默覆盖；负数尺寸、非有限数值、空标识由模型校验直接拒绝。
5. 离线结果的 `completeness` 恒为 `partial`，下游必须显式处理该限制。

### 4.4 六个可扩展端口

| 端口 | 当前实现状态 | 扩展方向 |
| --- | --- | --- |
| **`EDABackend`** | 已实现官方 CLI 适配器（`lceda_cli.py`），覆盖 `capabilities` / `open` / `read_board` / `save` / `close_destroy` / `abort` / `readback` / `ratline_page` / `detailed_drc` / `export_testpoints`；写入相关方法显式抛 `NotImplementedError` 并说明延后至 Phase 2 | 未来 MCP 适配器、新版客户端经同一契约测试接入 |
| **`CircuitIR`** | 已实现冻结模型、单位归一、排序去重、快照与证据生成 | 结构版本演进；新增图元类型必须带独立集合与证据规则 |
| **`PlacementStrategy`** | `dft/ports.py` 已提供 `StrategyMetadata` / `PlacementRequest` / `PlacementPlan` / `StrategyRegistry`；L0/L1/L3/L4 策略实现待 Phase 2 | 预留 `L2`、背面布放与受控覆铜策略 |
| **`VerificationGate`** | `verification/ports.py` 已提供 `GateResult` / `VerificationReport` / `GatePipeline`：空报告、异常门禁、类型错误、ID 不匹配、`pass` 但 `complete=False` 一律降级为 `error` | 追加可选 DFM 门禁 |
| **`DiagnosisRuleProvider`** | `diagnosis/ports.py` 已提供约束模型、观测、测量选项与注册表，规则必须绑定当前 `snapshot_id` 且证据必须属于当前快照 | 表驱动 LDO / DCDC / 分压 / 负载开关 / 使能复位模板 |
| **`LLMClient`** | `llm/ports.py` 已提供严格 `Decision`（`strict` + `extra=forbid` + `frozen`）、`validate_decision` 与离线 `DeterministicAbstainClient` | 未来接入多模型厂商时保持同一校验入口 |

**防幻觉 Grounding 契约（已由契约测试覆盖）**：决策空间封闭为 `select_measurement` / `request_observation` / `abstain`，schema 中不存在坐标、原生 JS、任意对象操作或门禁控制字段；校验失败直接拒绝，不降级执行；`EDABackend.apply()` 只接受几何校验器签发的计划，LLM 输出无法绕过门禁。

---

## 5. Phase 0 官方 CLI 实证摘要

**实测对象**：本机 `lceda-pro` 客户端（`doctor` 实测横幅 `JLCEDA Pro 4.1.100.53085c8e`），无头模式会话 **10/10 成功**、GUI 回退 **0** 次；单个既有 `.eprj2` 样本，源文件前后 SHA256 一致。完整记录见 [`docs/phase0/phase0_summary.md`](docs/phase0/phase0_summary.md)。

| # | 实验 | 结果 | 关键指标 | 边界 |
| --- | --- | --- | --- | --- |
| 1 | 只读盘点与选址 | `PASS` | 1 块 PCB、1 张原理图页、13 个网络、62 个焊盘、87 条走线、33 个过孔、3 个覆铜框（3 个已填铜）、3 个原生 `TEST`；严格探测无 L3/L4 位点，开启同网覆铜策略后两者均找到候选 | 结论仅限该样本；两种策略候选来源不同，差异不能完全归因于覆铜碰撞 |
| 2 | 飞线与 DRC 反例 | `PASS` | 干净副本基线 0 飞线、0 DRC；植入孤立同网焊盘后目标网 0 → 1 条；间距反例违例 45 → 50，识别新增 5 条 | 删除覆铜构造反例；间距反例 `explicitBlock: false`；多页异常与 `INCOMPLETE_RESULT` 留待 Phase 2 |
| 3 | 原生 `TEST` 与 CSV | `PASS` | 顶层 GND 原生 `TEST`，焊盘编号 `900001`；CSV 行数 4 → 5，该点匹配数 0 → 1 | 直补位点与锚点相距 95 mil，采用允许同网覆铜连接的探测策略 |
| 4 | L4 持久化 | `PASS` | 新增 GND 原生 `TEST`、单条短线与 `P0` 丝印；`save()` 返回布尔 `true`；销毁写会话后重开回读一致；目标网 0 飞线、DRC 新增 0；CSV 唯一匹配 1 条 | **写入参数为 `allowSameNetPour: true`**，属同网覆铜实验策略；严格避让模式未验 |
| 5 | 覆铜重铺 | `PASS`（有限） | 3 个覆铜框各调用一次 `rebuildCopperRegion()`，3 次返回对象、0 次抛错；GND 覆铜内放置 3V3 焊盘产生 3 条违例，重铺移除 1 条、未新增，最终仍 2 条且 DRC `failed` | 归档仅保留计数与差分；返回对象与填铜数量不足以证明连通关系；生产链**不依赖**重铺 |
| 6 | 原理图导入后保留性 | `PASS` | 以 Exp 4 副本为种子；原理图未编辑时 `importChanges()` 与 `save()` 均为 `true`；销毁重开后 PCB-only `TEST`、短线、丝印与 GND 归属完整保留，目标网 0 飞线、DRC 新增 0 | 原理图删网、改网与强制导入行为待验证 |

**汇总口径**：6 项全部 `PASS`（`NOT_APPLICABLE / SKIPPED / BLOCKED / FAIL / ERROR` 均为 0）。以上仅为可行性证据，**不代表 V1 生产写入已验收**。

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

找不到合规位点时，输出已有可用探点或**明确的拒写原因**。Phase 2 在原创 A/B 板验收严格模式下的 L3/L4 正例，在 C 板验收满铺铜与禁布边界拒写。

---

## 6. Fail-Closed 门禁（Phase 2 交付目标，契约已冻结）

门禁顺序固定、可插拔但不可跳过：`ExplicitSaveGate` → `ReopenReadbackGate` → `RatlineZeroGate` → `DetailedDrcGate` → `TestPointExportGate`。`GateResult` 状态仅为 `pass` / `fail` / `error`，并携带 `complete` 与 `evidence_ids`；`VerificationReport.passed` 只有在全部门禁为 `pass`、全部 `complete` 且报告非空时才为真。

当前仅 `verification/ports.py` 的聚合与 Fail-Closed 语义已实现并由契约测试覆盖，**五项门禁的具体实现与端到端串联属 Phase 2 范围，尚未验收**。

---

## 7. 五项量化目标验收表（诚实状态）

> 状态口径：`已实证` = 已有可复现的本地执行记录；`进行中` = 部分基础已实证，端到端未完成；`待验证` = 尚未开始或尚无证据。**当前无任何一项标记为已通过。**

| # | 量化验收目标 | 核验证据 | Phase 0/1 已实证基础 | 当前状态 |
| --- | --- | --- | --- | --- |
| ① | **2/2 严格写入正例**：A 板验 L3、B 板验 L4，均完成显式保存、销毁重开回读、目标网 0 飞线、0 新增 DRC，且新增测试点 CSV 唯一匹配 1 条 | 门禁记录、图元前后对照、CSV 差分 | 只读侧与门禁契约已实证：源 SHA256 零改动、确定性快照、`save()` 严格布尔判定、CSV 唯一绑定与集合完整性校验均已由测试覆盖；Phase 0 另有同网覆铜实验策略下的 L4 单例保存/重开证据 | `待验证`（待 Phase 2 端到端验收） |
| ② | **6/6 反例拒绝交付**，产出 0 个被误放行的副本：C 板验同网满铺、禁布相交、板框越界、异网冲突；A/B 验分页不完整与 `INCOMPLETE_RESULT` 注入 | 拒写原因、阶段记录、隔离副本清单 | 飞线可观测（0 → 1）、新增 DRC 可观测（45 → 50）；`INCOMPLETE_RESULT` / `RULE_ERROR` 的 Fail-Closed 翻译已由契约测试覆盖 | `待验证`（待 Phase 2 端到端验收） |
| ③ | **3/3 原创工程**（A/B/C）在干净环境各复跑 2 次，得到一致的规范化结论，源 SHA256 改动为 0 | 输入指纹、运行记录、输出摘要（含复用/补点/拒写三类结果） | 单样本离线与在线各重复 2 次 `snapshot_id` 一致、源 SHA256 零改动已实证 | `进行中`（原创 A/B/C 尚未建立；离线 `.eprj2` 板级映射覆盖不足） |
| ④ | **2/2 带电样板**各记录至少 2 组真实工况，并各验证至少 1 次故障域与下一测量建议切换 | 测量值、时间、规则命中、推荐变更记录 | 仅有观测/规则/测量选项的数据契约与注册表聚合，无引擎实现 | `待验证`（Phase 3） |
| ⑤ | **1 段端到端演示、3 份样板验收记录、1 份可复跑 README**，能逐项追溯目标 ①–④ | 演示视频、验收记录、版本与证据位置索引 | 本 README 已给出可复跑命令、文档索引与 Phase 0/1 证据位置 | `进行中`（演示与样板记录未产出） |

---

## 8. 开发路线图

| 阶段 | 目标 | 关键产出 | 退出条件 |
| --- | --- | --- | --- |
| **Phase 0** | 官方 CLI 能力摸底与立项冻结 | 6 项冒烟实测记录、运行时特征与覆铜策略定案、架构定稿 | ✅ **已过关**：6/6 `PASS`、无头 10/10、源文件零改动 |
| **Phase 1** | 只读底座与 `CircuitIR` 骨架 | `ir/`、`eda/ports.py`、`lceda_cli.py` 与固定桥接、`eda/offline/` 两种格式读取、六个端口契约骨架 | ✅ **已验收**：双模式确定性快照、源 SHA256 零改动、55 项测试通过、Fail-Closed 翻译契约成立 |
| **Phase 2** | 受限写入 + Fail-Closed 门禁 | `dft/` 策略与几何、事务层、`verification/` 五道门禁；A/B 严格模式正例、C 板拒写反例 | 指标 ① ② 在原创工程上实证通过 |
| **Phase 3** | 排障工作台与交付 | `diagnosis/` 引擎、五类模板、`llm/` Grounding、离线工作台、演示材料 | 指标 ③ ④ ⑤ 实证通过 |

> 路线图随实测结果调整；任何阶段的完成状态以证据为准，不以计划为准。

---

## 9. 可复现命令（本机已验证）

```powershell
# 1) 可编辑安装（本机已按此方式安装，pip show 显示 Editable project location 指向本仓库）
pip install --no-build-isolation --no-deps -e .

# 2) 单元与契约测试（源码树，无需安装）
$env:PYTHONPATH = "src"
python -m unittest discover -s tests -v
# 安装后亦可直接运行：
python -m unittest discover -s tests -v
# 实测结果：Ran 55 tests，OK

# 3) 环境与 EDA 自检（实测返回 available=true，版本横幅 JLCEDA Pro 4.1.100.53085c8e）
python -m boardbringup doctor --json

# 4) 只读检查（离线解析与在线会话，均不改动源工程）
python -m boardbringup inspect <project.eprj2> --mode offline --json
python -m boardbringup inspect <project.eprj2> --mode online  --json
# 实测：离线 source_kind=offline_eprj2 / completeness=partial，在线 source_kind=online_cli / completeness=full；
#       各自连续 2 次运行 snapshot_id 一致，源文件 SHA256 前后一致
```

补充说明：

- 第 1 条为项目标准安装方式；本机已处于该可编辑安装状态（`pip show boardbringup` 可核对），本轮未重复执行安装。
- `--mode auto`（默认）优先使用在线检查，失败后回退离线并在 `warnings` 中记录原因；清理失败不会被模式回退掩盖。
- `boardbringup` 控制台脚本需要 Python 的 `Scripts` 目录在 `PATH` 中才可用，因此文档统一使用 `python -m boardbringup`。
- `inspect --out <path>` 可写出规范化 `CircuitIR` JSON，但输出路径不允许落在源工程内或与源文件相同；`.eprj3` 目录型工程使用同一组命令。

---

## 10. 文档索引

| 文档 | 内容 |
| --- | --- |
| [`README.md`](README.md) | 实时阶段状态、已实证能力、量化验收表与可复现命令 |
| [`AGENTS.md`](AGENTS.md) | 多代理分工、`README` 同步纪律、写入安全与开源合规约束 |
| [`docs/architecture/v1_architecture.md`](docs/architecture/v1_architecture.md) | V1 分层架构、`CircuitIR` 规范、六个端口契约与 Fail-Closed 安全保证 |
| [`docs/phase0/phase0_summary.md`](docs/phase0/phase0_summary.md) | Phase 0 脱敏实测结论、运行时特征与对 Phase 1 的约束 |

---

## 11. 开源与合规说明

- 所有代码、测试与文档均为原创或具有清晰开源许可，可安全提交至公开仓库。
- **源工程只读运行**：自动分析与写入绝不直接修改用户原始工程，所有写操作仅在独立副本目录执行；实测前后核验源工程文件 SHA256 保持 0 改动。
- **不包含未授权外部工程**：实测样本不在本仓库内，不会被复制、提交或混入参赛仓库；本文档不记录任何私有工程名、用户名或本地绝对路径。
- 真实保留自立项起的连续 Commit 记录与实测失败/修复日志，所有结果诚实标注为「实测通过 / 安全拒绝 / 未覆盖」。

### 11.1 已发现的残留风险与未覆盖项

1. **在线检查后的暂存副本清理不可观测**：`stage_readonly_copy` 的清理使用 `shutil.rmtree(..., ignore_errors=True)`，实测在 Windows 上运行 `inspect` 后仍有暂存副本残留在 `%TEMP%`（客户端进程可能仍持有文件句柄）。这不影响源工程只读性与快照确定性，但暂存副本残留属数据卫生风险，需在 Phase 2 事务层改为**可观测的清理失败上报**并纳入门禁。
2. **离线 `.eprj2` 板级映射不足**：当前只解析数据库元数据，既有样本实测产出 0 个图元与 8 条不透明记录（`completeness=partial`）。离线模式目前适合元数据核对与确定性验证，**不足以支撑离线 DFT 分析**。
3. **离线 `.eprj3` 未在真实工程上实测**：仅由合成夹具覆盖，目录结构与真实导出（含嵌套 JSON 变体）仍需真实样本验证。
4. **仅单一客户端与单一 `pro-api` 版本**：`JLCEDA Pro 4.1.100.53085c8e` / `pro-api 0.3.74`；旧版本、损坏工程、超大型工程与并发写入未覆盖。
5. **写入与诊断链路未实现**：`save()` 以外的写入方法当前显式抛 `NotImplementedError`，五项量化目标中无一项通过。

---

## 12. 文档维护纪律

- 每次冒烟实验、架构定稿、核心模块实现、Bug 修复、测试新增或阶段推进，**同一轮任务内同步更新本 README**。
- 必须始终保留官方必填话题 `#嘉立创EDA AI生态热身赛`。
- 5 项验收表状态只允许依据真实证据变更，**严禁虚标完成**；Phase 0/1 的实证只用于支撑可行性结论，不得外推为 V1 生产写入或诊断验收通过。
