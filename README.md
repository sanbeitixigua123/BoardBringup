# BoardBringup

> 面向嘉立创 EDA 专业版的「投板前可测性（DFT）复用/受限补全 & 首次上电排障向导」AI Agent。

**#嘉立创EDA AI生态热身赛**

> **普通嘉立创 EDA 用户推荐的开箱入口（V2.0 · 全程在嘉立创 EDA 内操作，零 Python 依赖）**：在嘉立创 EDA 专业版依次进入 **设置 → 扩展 → 扩展管理器 → 加载扩展**，选择 [`dist/boardbringup-entry_v2.0.0.eext`](dist/boardbringup-entry_v2.0.0.eext)；打开任意 PCB 后点击顶部菜单 **BoardBringup → 打开新手助手（打板前 / 焊接通电）**，即可在软件内部按 4 步进度向导一键扫描当前 PCB、用红/黑表笔（含地线）一键高亮画布、查看易焊反元件「焊接防呆清单」（`soldering_watchlist`）与内联 SVG 万用表档位示意、执行原生独立 `CommandGroup` 事务 + 4 道 Fail-Closed 门禁自动补点（全几何字段快照指纹防过期、任一门禁不通过自动回滚并重读核验零残留、通过后按精确 ID 独立撤销不伤用户编辑），以及使用断电防冒烟安全锁、上下游电源拓扑芯片级排障与严格 CSP 单文件离线 HTML 导出。
>
> **高级模式（可选 · 独立副本 5 门禁 + 自动化批量验收）**：需要严格独立副本与销毁重开 5 门禁交付时，仍可双击根目录 [`启动BoardBringup.bat`](启动BoardBringup.bat) 或运行 `python -m boardbringup ui` / CLI 命令。

---

## 1. 项目实时状态

| 项目 | 当前状态 |
| --- | --- |
| 所处阶段 | **Phase 0–3、V1.5 独立副本 Studio 与 V2.0 嘉立创 EDA 原生内置 `.eext` 新手助手均已实现并通过 8 轮 Codex 互审放行**：**V2.0 原生内置插件**把只读采集、保守几何 `L0/L1/L3/L4` 选址、4 步进度向导与「万用表速查」、红/黑表笔（含地线）画布一键高亮、易焊反元件「焊接防呆清单」（`soldering_watchlist`）、内联 SVG 万用表档位示意、精确 ID 独立 `CommandGroup` 事务 + 4 道 Fail-Closed 门禁（全几何字段快照指纹防过期、严格回滚重读核验、零全局误撤）、零 YAML 电源轨推断、上下游拓扑芯片位号级修板建议、多地线引导与负压接反提醒、纯本地演示预览，以及宿主/演示双路径严格 CSP 离线 HTML 导出完整搬进 `dist/boardbringup-entry_v2.0.0.eext`（7 个成员、SHA256 `0fe2375eb526645493ab6d7e51275380f9055209ff46f48339bc88e63f33a38e`、与 `launcher.py` `_BUNDLED_EXTENSION` 字节一致、零 Python 依赖），已完成 8 轮 Codex 独立只读交叉审查（终审 0 严重 / 0 一般 / 0 建议，前端/引擎/综合易用性 9/10）与 `BoardA_L3`/`BoardB_L4`/`BoardC_Refusal` 三块原创板真机复验；Phase 2/3 与 V1.5 独立副本 5 门禁 Studio / CLI 全部完整保留、零退化 |
| 代码状态 | `src/boardbringup/`、`tests/` 与 `extensions/lceda-pro-entry/` 已落地；`python -m unittest discover -s tests` 实测 **`Ran 334 tests`，`OK`**（退出码 `0`），其中 `tests/contract/test_eext_package.py` **16 项**覆盖 V2.0 打包安全、`iframe/panel.html` 与 `guide.html` 严格 CSP/无 `innerHTML`、独立隔离的写入/撤销事务状态机场景 A/B1/B2、逐字段快照指纹防过期拦截、CSV 全局唯一编号、开源板信号网过滤、焊接防呆分类优先级与双路径离线导出严格 CSP，`tests/contract/test_studio_server.py` 29 项、`tests/contract/test_lceda_cli_adapter.py` 44 项；`node -c src/boardbringup/eda/bridge/read_board.js`、`node -c src/boardbringup/studio/static/app.js`、`node -c extensions/lceda-pro-entry/dist/index.js` 与面板/教程内联 `<script>` 语法检查均通过（退出码 `0`）；本机已完成可编辑安装且指向本仓库；仓库已附带 MIT [LICENSE](LICENSE)、一键演示脚本 [`scripts/run_demo.py`](scripts/run_demo.py)、双击启动器 [`启动BoardBringup.bat`](启动BoardBringup.bat)、一键插件安装器 [`安装EDA插件.bat`](安装EDA插件.bat) 与确定性构建产物 `dist/boardbringup-entry_v2.0.0.eext` |
| 只读底座 | `.eprj3`（目录与 manifest 两种输入）与 `.eprj2` 离线读取器、官方 CLI 在线适配器共用同一条规范化链路，产出同一 `CircuitIR`；`.eprj3` / `.epcb2` 已完成真实工程的原生字段映射（`eda/offline/eprj3.py`），工程根目录受路径逃逸与符号链接防护 |
| 原创验收工程 | `examples/boards/{BoardA_L3,BoardB_L4,BoardC_Refusal}` 三块脱敏原创 `.eprj3` 工程，配套规格 `examples/specs/{board_a_spec.yaml,board_b_spec.yaml}` 与验收记录 `docs/acceptance/*` |
| DFT 规划 | `plan_dft` 支持 `L0_existing_testpoint`、`L1_exposed_pad`（要求已验证 `exposed=True`）、`L3_direct_testpoint`、`L4_short_stub_testpoint`；`L2`、背面布放、覆铜重铺为显式禁用的扩展插槽 |
| 写入引擎 | `run_dft_apply` 在独立暂存副本上写入，强制 5 道门禁全部通过后才以同卷重命名交付；`pcb_uuid` 重开绑定、全量原生 DRC、交付前 SHA256 绑定均已实现 |
| 端到端实测 | 原创 `BoardA_L3`（strict `L3`）与 `BoardB_L4`（strict `L4`）上真实 `lceda-pro` 端到端 `dft apply` 均通过全部 5 道门禁（`RC=0`、`delivered=True`），源工程 SHA256 零改动、重开 `inspect` 一致；直接以 `.eprj3` manifest 文件为输入同样通过 |
| 拒写实测 | 原创 `BoardC_Refusal` 上 4 个高风险网络全部几何安全拒写（`RC=2`、`delivered=False`、0 个输出文件泄漏、源 SHA256 不变）；另有 2 次真实后端故障注入（`ratline_zero` 分页未读全、`detailed_drc` `INCOMPLETE_RESULT`）均 `rejected` 且 0 输出 |
| 确定性 | 三块原创 `.eprj3` 工程各自连续 2 次在线/离线检查与 DFT 规划均得到相同 `snapshot_id` 与一致结论 |
| 源工程保护 | 全部只读与写入实测中源工程文件 SHA256 前后一致（零改动） |
| 诊断 / 工作台 | **已实现并完成软件回归**：五类表驱动诊断模板、焊接顺序指引、断电电阻前置门禁、信息增益测量排序、Grounded LLM 选择器与 100% 离线 HTML5/SVG 工作台；`diagnose` / `workbench export` 支持 opt-in LLM 参数（`--llm-base-url`、`--llm-model`、`--llm-api-key-env`、`--llm-timeout`，端点切换默认隔离继承的凭证，失败一律 fail-closed 回退 abstain）；工作台 SVG 采用笛卡尔 Y 轴朝上坐标，叠加网络标签与点击联动测量选择（切换时保留未提交读数）；**尚缺真实带电硬件与实体仪器实测** |
| 图形化入口（V1.5 / UI V3） | **已实现并真机冒烟**：`python -m boardbringup ui` / 双击 `启动BoardBringup.bat` 启动仅绑定 `127.0.0.1` 的标准库 loopback Web Studio；严格 `Host` / `Origin` 校验、一次性 `bootstrap_token` 交换后使用 `X-Studio-Token`、固定白名单静态资源、2 MiB 请求上限、无外链且无动态 `innerHTML`；原生目录文件选择、中文三步向导（工程选择 → SVG DFT 地图 + 5 门禁进度卡片 → 零 YAML Spec 表格编辑器与隔离工作台预览）。**Studio UI V3 工作台升级**：紧凑吸顶壳 `.chrome-top` 常驻；**WAI-ARIA 三标签页**为 `1. 工程与体检`、`2. 投板前 · DFT 画布与交付`、`3. 回板后 · 规格与排障工作台`，支持键盘左右键 / Home / End 导航、`hidden="until-found"` 与 `beforematch` 延迟渲染；**交互式 CAD 板图画布**支持滚轮围绕指针缩放、拖拽平移、自适应窗口、`TopLayer` / `BottomLayer` / `Vias` / `Refs` / `Pours` 图层开关、图元与决策表双向网络高亮聚焦，并渲染载荷中补充的过孔 / 覆铜数据。真机可用性修复：Windows 弹窗改为独立 PowerShell `-STA` 进程 + 置顶隐藏 owner 窗口，非阻塞执行且不在工作线程创建 Tk（告别死锁）；样板按钮首次点击即登记并自动只读体检；默认 `auto` 模式可产出可交付的完整快照；Spec 编辑 350 ms 防抖 + 编辑序号校验，确认刷新不再被过期响应覆盖；页面刷新经 `sessionStorage` 恢复会话与向导状态；体检/规划/交付互斥防抖并按操作代数丢弃过期响应，策略等级 / 网络筛选 / 复用偏好变更会立即禁用旧规划的交付按钮。**复杂度与可读性优化**：多告警折叠汇总与英文几何提示中文翻译、逐网络决策分类筛选（全部 / 电源轨 / 需补点 / 仅复用）与搜索、一键「电源轨推荐（仅 L0/L3/L4）」与「全部默认」预设、快照与审计指纹默认折叠 |
| 隔离预览（V1.5） | **已实现并契约覆盖**：工作台预览先经 `POST /api/v1/artifacts/<id>/preview-ticket` 取得一次性 `preview-ticket`（60 s TTL、单次消费），再由 `/preview/<ticket>` 返回产物；响应使用独立 CSP `sandbox allow-scripts`，**不继承宿主严格 CSP**，内联样式与脚本可正常运行，同时保持零 `X-Studio-Token` 隔离 |
| Spec 推断（V1.5） | **已实现并契约覆盖**：`diagnosis/inference.py` 以零 LLM 方式从 `CircuitIR` 确定性推断 Spec 草稿（`BoardA_L3` / `BoardB_L4` 实测），多地网络显式要求指定参考地，`draft` / `stale` / `confirmed` 状态机与检查覆盖清单防删改绕过，默认 50Ω 参考值必须显式确认，`PlanApproval` 以 `options_hash` 绑定所见即所批 |
| 当前 EDA 工程导入（V1.5） | **已实现并契约覆盖**：Studio 通过 `lceda-pro session list` 仅读取 `status=alive` 且 `origin=user` 的活跃 GUI 会话路径，面板「当前嘉立创 EDA 中已打开的工程」一键登记为只读授权，随后在独立副本上分析；界面只显示父目录名/工程名摘要，不展示本机完整路径，不接管、不关闭也不写入 GUI 会话。**本地单文件会话识别修复**：当会话无本地路径时，经只读桥读取 `getCurrentProjectInfo().name`，对无扩展名的工程名追加 `.eprj3` / `.eprj2` 后缀探针定位本机工作区内的单文件工程，不再误判为云端工程；路径经严格符号链接校验与 `is_relative_to(team_root)` 防越界，越界即拒绝该会话；全程源工程 SHA256 零变动。无法定位时才标记为「纯云端工程」并提示导出/另存后导入 |
| EDA 原生内置插件（V2.0） | **已通过 8 轮 Codex 互审放行并完成原创三板 + 开源复杂板真机复验**：`extensions/lceda-pro-entry/` 升级为面向复刻新手的纯原生内嵌工作台，确定性打包为 `dist/boardbringup-entry_v2.0.0.eext`（7 个成员、固定时间戳、零 Python 依赖、SHA256 `0fe2375eb526645493ab6d7e51275380f9055209ff46f48339bc88e63f33a38e`，与 `launcher.py` `_BUNDLED_EXTENSION` 字节一致）；在 `home` / `schematic` / `pcb` 顶部注册 6 项中文菜单（`打开新手助手（打板前 / 焊接通电）`、`① 还没打板 · 自动加万用表测点`、`② 板子回来了 · 防冒烟通电排障`、`30 秒新手教程`、`高级：外部独立副本工具（可选）`、`关于 BoardBringup`），内嵌 `iframe/panel.html` 与 `iframe/guide.html` 提供 4 步进度向导与「万用表速查」、**分阶段模块化焊接与测试向导（空板体检 → DC-DC/LDO 电源硬门禁 → MCU 最小系统与烧录 → 电池充放电/I2C 传感器/以太网/RS485/交互分模块增量验收 → 整机烤机，含配套阻容自动吸附与画布一键整批高亮）**、满铺铜成品板一键复用现成大焊盘引导、红/黑表笔（含地线优先带位号大焊盘）画布一键高亮、「显示 OL / 没响」快捷录入、内联 SVG 万用表档位示意、易焊反元件「焊接防呆清单」（`soldering_watchlist`，自动解析真实芯片型号替换 `={Manufacturer Part}`）、电源上下游拓扑点名具体芯片位号修板建议、多地线内联引导卡、负电压表笔接反提醒、纯本地演示预览模式，以及精确 ID 独立命令组撤销（零全局误撤）、全几何字段快照指纹防过期、RFC4180 CSV 全局唯一匹配、严格回滚重读核验与宿主/演示双路径严格 CSP 离线导出（含分阶段模块化清单）；已在真实 `lceda-pro` + `BoardA_L3`/`BoardB_L4`/`BoardC_Refusal` 及 MIT 开源复杂板卡复验通过，源工程 SHA256 零变动、残留 headless 会话为 0；保留高级外部独立副本入口与 `boardbringup://` HKCU 协议 |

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
pyproject.toml                   # setuptools；包名 boardbringup、版本 0.1.0、Python >= 3.11；package-data 含 eda/bridge/*.js 与 studio/static/*
启动BoardBringup.bat             # Windows 双击启动器：调用 python -m boardbringup ui（普通用户图形化入口）
安装EDA插件.bat                  # Windows 一键插件安装器：构建并校验 .eext、注册当前用户 boardbringup:// 协议（零管理员权限）
src/boardbringup/
  __init__.py                    # 包版本入口
  __main__.py                    # python -m boardbringup 入口
  cli.py                         # doctor / inspect / dft plan / dft apply / diagnose / workbench export / ui / install-eext / launch
  application/
    contracts.py                 # 应用层冻结契约：任务/审批/结果 DTO 与错误码
    paths.py                     # PathGrantStore：路径权限句柄、不覆盖输出分配与根目录约束
    inspection.py                # 共享只读采集（离线/在线 → CircuitIR 快照）
    coordinator.py               # ExecutionCoordinator：单线程队列 + 跨进程 EDA 文件锁、取消保留已交付结果、幂等键绑定请求指纹
    services.py                  # Studio/CLI 共用的检查、规划、写入与导出服务编排
  ir/
    models.py                    # RawBoard/Raw* 与 CircuitIR/* 的冻结模型（frozen + extra=forbid）
    normalize.py                 # 单位归一（mil）、排序去重、快照哈希、evidence_ids 生成
  eda/
    ports.py                     # ProjectReader、EDABackend 与边界 DTO（StagedProject/WritePlan/Readback 等）
    lceda_cli.py                 # 可执行发现、版本横幅、只读/可写暂存副本、会话生命周期、写入与回读适配
    bridge/read_board.js         # 随包分发的固定桥脚本（只通过官方 pro-api 读/写）
    bridge/probe_user_project.js # 只读探测当前 GUI 工程标识（uuid / 名称 / 团队），供活跃会话定位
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
    spec_document.py             # SpecDocument：draft / stale / confirmed 状态机、覆盖清单、内容哈希与 options_hash
    inference.py                 # 零 LLM 确定性 Spec 草稿推断：角色/轨识别、多地网络显式参考地、默认 50Ω 待确认项
    templates.py                 # LDO / DCDC / 分压 / 负载开关 / 使能复位五类表驱动模板与故障域构建
    soldering.py                 # 焊接阶段计划生成与阶段前置校验
    engine.py                    # diagnose_board、断电电阻前置门禁、信息增益排序与阶段锁
  llm/
    ports.py                     # Decision 严格结构、validate_decision、DeterministicAbstainClient
    client.py                    # GroundedDecisionSelector 与 stdlib OpenAI 兼容客户端（失败即 abstain）
  studio/
    security.py                  # 一次性 bootstrap_token 交换、Host/Origin 校验、静态资源白名单、2 MiB 上限
    desktop.py                   # 原生目录/文件选择与输出副本定位
    state.py                     # 本机会话状态、路径句柄与已生成产物登记
    routes.py                    # 固定路由与 JSON 响应、X-Studio-Token 鉴权、活跃 EDA 会话导入、一次性 preview-ticket 预览
    server.py                    # 仅绑定 127.0.0.1 的标准库 loopback HTTP 服务与优雅停机
    launcher.py                  # .eext 确定性打包/校验、boardbringup:// 解析、单实例探测复用与 Windows HKCU 协议注册
    static/index.html            # WAI-ARIA 三标签工作台（工程与体检 / DFT 画布与交付 / 规格与排障）
    static/app.css               # 紧凑吸顶壳与工作台样式
    static/app.js                # 无外链前端逻辑：键盘标签导航、CAD 画布缩放/平移/图层、决策筛选、sandbox 预览
  workbench/
    __init__.py                  # 工作台导出入口
    payload.py                   # 工作台 JSON 载荷与 XSS 安全 JSON 转义
    _script.py                   # 内联客户端脚本（规则/安全实时评估、观测导入导出）
    generator.py                 # 自包含离线 HTML5 + 交互式 SVG 生成
extensions/lceda-pro-entry/      # 嘉立创 EDA 专业版原生内置全功能插件源码（打包为 .eext，零 Python 依赖）
  extension.json                 # 插件清单：v2.0.0、uuid、engines.eda、home/schematic/pcb 顶部 6 项菜单
  dist/index.js                  # 原生纯 JS 引擎与 RPC 宿主：L0/L1/L3/L4 规划、全几何字段指纹防过期、红/黑表笔画布高亮、精确 ID 独立命令组事务+4门禁严格回滚重读、RFC4180 CSV 唯一匹配、焊接防呆清单与上下游芯片级排障
  iframe/panel.html              # 嘉立创 EDA 内嵌新手助手工作台（4 步向导、SVG 万用表档位示意、OL/没响快捷录入、纯本地演示模式与严格 CSP 双路径离线导出，无外链、无 innerHTML）
  iframe/guide.html              # 30 秒新手图解教程与高级外部独立副本回退入口（严格 CSP connect-src 'none'）
  images/logo.png                # 插件 Logo（PNG）
  locales/{zh-Hans,en}.json      # 中文/英文文案
tests/
  unit/test_ir_normalize.py              # 9 项：快照确定性、单位等价、去重、冻结模型、非法数值
  unit/test_dft_geometry_and_strategies.py  # 43 项：板框提取、碰撞分类、铜层 opaque 线障、L0/L1/L3/L4 策略与写入计划
  unit/test_diagnosis_engine.py          # 15 项：五类模板、阶段锁、断电门禁、信息增益与 LLM Grounding
  unit/test_spec_inference_and_confirmation.py  # 25 项：确定性 Spec 推断、负压前缀防误判、required_nets 哈希、board_name 脏检查、多地/默认 50Ω 确认、draft/stale/confirmed 与覆盖清单
  contract/test_offline_readers.py       # 18 项：离线读取、确定性、选择器与路径拒绝
  contract/test_lceda_cli_adapter.py     # 44 项：CLI 适配、暂存副本、保存/回读/飞线/DRC 矛盾态拦截/CSV 解析与单文件 .eprj2 活跃会话探测
  contract/test_llm_grounding_contract.py    # 13 项：决策封闭、Grounding 与拒绝降级
  contract/test_verification_gates.py    # 49 项：5 道门禁、交付后 SHA 失配回滚与事务/注入式 fail-closed 反例
  contract/test_dft_cli_and_write_adapter.py # 20 项：DFT CLI、参数、写入适配与交付边界
  contract/test_workbench_and_phase3_cli.py  # 17 项：诊断/工作台 CLI、LLM opt-in 参数、离线 HTML、XSS、观测导入导出，以及 run_demo 合并拒写与快照复用契约
  contract/test_application_services.py  # 36 项：PathGrant 不覆盖分配、协调器单线程/文件锁/取消/幂等、PlanApproval 与 options_hash
  contract/test_studio_server.py         # 29 项：loopback 绑定、Host/Origin/token 拒绝、静态白名单、preview-ticket 隔离、请求上限、停机守卫、CLI 单实例复用与活跃会话只读识别
  contract/test_eext_package.py          # 16 项：URI 白名单、v2.0.0 字节确定性打包、panel/guide 严格 CSP、独立命令组事务状态机 A/B1/B2、逐字段指纹防过期、CSV 全局唯一编号、信号网过滤、焊接防呆优先级与双路径离线导出严格 CSP
scripts/
  run_demo.py                    # 一键可复现演示：单次合并 BoardC_Refusal 4 网拒写 + 复用已落盘 CircuitIR 快照（在线 CLI 14→7 次、lceda-pro 会话 15→8 次）；--skip-eda 离线与完整 lceda-pro 两种模式均一次性实测通过
  build_eext.py                  # 确定性构建 .eext：读取扩展源码、校验清单/资源/入口，输出归档与 SHA256（--source/--out/--force/--json）
  install_eext.py                # 一键安装入口：构建校验 + 注册当前 Windows 用户协议 + 文件定位（--no-reveal/--skip-protocol/--json）
dist/
  boardbringup-entry_v2.0.0.eext # 已生成并校验的纯原生内置插件包（7 个成员、固定时间戳、零 Python 依赖）
examples/
  boards/{BoardA_L3,BoardB_L4,BoardC_Refusal}/   # 脱敏原创 .eprj3 + .epcb2 + 原理图
  demo_oshw/esp32-weather-station/               # MIT 开源真实复杂演示板（完整满铺铜原版 + 覆铜前一键加 4 测点版，含上游 MIT LICENSE 与来源声明）
  specs/{board_a_spec.yaml,board_b_spec.yaml}    # 上电阶段、器件、电源轨与容差规格
docs/
  architecture/v1_architecture.md
  phase0/phase0_summary.md
  acceptance/{board_a_l3.md,board_b_l4.md,board_c_refusal.md}
  acceptance/live_bench_template.md      # 带电样板实测采集与回归模板（目标 ④ 标准化记录）
  demo/demo_script.md                    # V2.0 双轨演示录屏分镜脚本（原生内置新手插件主线 + V1.5 独立副本 5 门禁与一键复跑）
  demo/skydive_demo_prompt.md            # Windows Skydive / 桌面自动操控分段与串联录屏 Prompt 套件（配 OBS / Win+Shift+R）
  demo/submission_post.md                # 参赛提交帖与评审速览稿（含 `#嘉立创EDA AI生态热身赛`）
  demo/media_checklist.md                # 6 图 + 1 视频演示素材采集、脱敏与回填清单
```

**分层约束**：只有 `eda/` 持有可执行文件调用、固定桥脚本与离线格式/SQLite 细节；`dft/` 只消费 `CircuitIR` 与 `EDA` 边界 DTO，不直接触达原生 API；`verification/` 只依据后端回读证据判定；入口层不做业务判断。

**一键演示实测事实**：`scripts/run_demo.py` 已优化为**单次合并** `BoardC_Refusal` 4 网拒写（一次 `dft apply` 传入 4 个 `--net`，逐网校验 `reason_code` / `detail_codes`），并**复用已落盘的 `CircuitIR` 快照**驱动 `diagnose` / `workbench export`，不再重复拉起在线检查；在线 CLI 调用由 14 次压减至 7 次、`lceda-pro` 会话由 15 次压减至 8 次。该脚本在本机 `--skip-eda` 离线模式与完整 `lceda-pro` 模式下均一次性实测通过：退出码 `0`、`ok: true`、源工程 SHA256 零变动。

### 4.2 Phase 2 / Phase 3 / V1.5 模块职责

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
- `ui`（V1.5）：`python -m boardbringup ui [--port N] [--no-browser] [--project <path>] [--workspace <path>]`，启动本地 Web Studio；默认自动打开浏览器，仅绑定 `127.0.0.1`。

**`src/boardbringup/application/`（V1.5）**

- `contracts.py`：应用层冻结契约（任务请求、计划审批、作业结果与稳定错误码），Studio 与 CLI 共用，不引入业务旁路。
- `paths.py`：`PathGrantStore` 以句柄方式授予已选路径权限（源工程只读、输出目录不覆盖分配），拒绝越权与重名覆盖。
- `inspection.py`：CLI 与 Studio 共享的只读采集链路，离线/在线统一产出快照绑定的 `CircuitIR`。
- `coordinator.py`：`ExecutionCoordinator` 单线程执行 + 跨进程 EDA 文件锁；取消时保留已交付结果，幂等键绑定请求指纹，重复提交不会二次写入。
- `services.py`：把检查、规划、写入、Spec 推断/确认与工作台导出编排为可复用服务，门禁仍由 `dft/workflow.py` 与 `verification/` 强制。

**`src/boardbringup/diagnosis/`（V1.5 新增）**

- `spec_document.py`：`SpecDocument` 承载 `draft` / `stale` / `confirmed` 状态、检查覆盖清单、内容哈希与 `options_hash`；任一 Spec 内容或覆盖变化即转 `stale`，`PlanApproval` 只能批准当前哈希对应的计划（所见即所批）。
- `inference.py`：零 LLM 的确定性草稿推断（已在 `BoardA_L3` / `BoardB_L4` 实测）：识别电源轨与器件角色、多地网络要求显式指定参考地、默认 50Ω 参考值列为待确认项；不臆造未观测约束，也不调用任何模型。

**`src/boardbringup/studio/`（V1.5 新增）**

- `security.py`：一次性 `bootstrap_token` 交换 `X-Studio-Token`、严格 `Host` / `Origin` 校验、固定静态资源白名单、2 MiB 请求上限、一次性 `preview-ticket` 的签发与单次消费（TTL 60 s）。
- `desktop.py` / `state.py`：原生选择器在 Windows 上以独立 PowerShell `-STA` 进程运行并挂置顶隐藏 owner 窗口，不阻塞服务线程、不在工作线程创建 Tk；`state.py` 维护本机会话状态、只读授权与活跃 EDA GUI 会话导入（仅 `alive`/`origin=user`）。
- `routes.py`：固定路由、JSON 响应与鉴权；工作台预览先签发一次性 `preview-ticket`，`/preview/<ticket>` 再以独立 CSP `sandbox="allow-scripts"` 返回产物，避免继承宿主严格 CSP 而导致内联样式/脚本失效，同时保持零 token 隔离。
- `launcher.py`：`.eext` 源码收集与清单/资源/入口校验、固定时间戳确定性打包、`boardbringup://launch` 严格解析、已运行实例的认证探测与单实例复用，以及当前 Windows 用户 HKCU 协议注册/回读校验。
- `server.py`：仅绑定 `127.0.0.1` 的标准库 loopback HTTP 服务与优雅停机，无外链、无动态 `innerHTML`。
- `static/{index.html,app.css,app.js}`：中文三步向导（工程选择、SVG DFT 地图 + 5 门禁进度卡片、零 YAML Spec 表格编辑器与工作台预览）；Spec 编辑 350 ms 防抖 + 编辑序号防竞态，页面刷新经 `sessionStorage` 恢复会话。

**`tests/`**：`unit/test_ir_normalize.py`（9 项）、`unit/test_dft_geometry_and_strategies.py`（43 项）、`unit/test_diagnosis_engine.py`（15 项）、`unit/test_spec_inference_and_confirmation.py`（25 项）、`contract/test_offline_readers.py`（18 项）、`contract/test_lceda_cli_adapter.py`（44 项，含单文件 `.eprj2` 活跃会话探测）、`contract/test_llm_grounding_contract.py`（13 项）、`contract/test_verification_gates.py`（49 项）、`contract/test_dft_cli_and_write_adapter.py`（20 项）、`contract/test_workbench_and_phase3_cli.py`（17 项）、`contract/test_application_services.py`（36 项）、`contract/test_studio_server.py`（29 项，CLI 复用隔离、停机守卫与 HTTP/安全合约）、`contract/test_eext_package.py`（16 项，覆盖 V2.0 打包与 `panel.html`/`guide.html` 严格 CSP、独立隔离的写入/撤销事务状态机场景 A/B1/B2、逐字段快照指纹防过期拦截、CSV 全局唯一编号、开源板信号网过滤、焊接防呆分类优先级与双路径离线导出严格 CSP），合计 **334 项**。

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
| **单元与契约测试** | `tests/` | `python -m unittest discover -s tests` 实测 **`Ran 334 tests`，`OK`**（退出码 `0`）；`node -c src/boardbringup/eda/bridge/read_board.js`、`node -c src/boardbringup/studio/static/app.js`、`node -c extensions/lceda-pro-entry/dist/index.js` 与 `panel.html`/`guide.html` 内联 `<script>` 语法检查均通过（退出码 `0`）；`.epcb2` 原生字段离线解析已由 `BoardA_L3` / `BoardB_L4` / `BoardC_Refusal` 三个真实工程的网络 / 焊盘 / 走线离线核对；Phase 3 回归由 `tests/unit/test_diagnosis_engine.py` 与 `tests/contract/test_workbench_and_phase3_cli.py`（17 项）覆盖；V1.5/V2.0 由 `tests/contract/test_application_services.py`（36 项）、`tests/unit/test_spec_inference_and_confirmation.py`（25 项）、`tests/contract/test_studio_server.py`（29 项）、`tests/contract/test_lceda_cli_adapter.py`（44 项）与 `tests/contract/test_eext_package.py`（16 项，覆盖独立隔离写入/撤销事务状态机场景 A/B1/B2、逐字段快照指纹防过期拦截、CSV 全局唯一编号、开源板信号网过滤、焊接防呆分类优先级与双路径离线导出严格 CSP）覆盖 | 仅 Python 标准库 `unittest` 与 Node 语法/合同检验；UI V3 与 V2.0 面板的键盘/画布/视觉行为由外部 Edge + Playwright 回归覆盖，不进入 `unittest` 统计；不含物理样板实测 |
| **本地 Studio 活体冒烟** | `studio/server.py` + `studio/routes.py` + `application/` | 真机启动 `python -m boardbringup ui --no-browser --port 0`：完成 `auth/exchange` 一次性 token 交换、`BoardA_L3` 在线检查与 `L3` DFT 规划、自动推断并确认 Spec、导出离线 HTML 工作台与优雅停机；全程源工程 SHA256 零变动 | 单机单用户、仅 `127.0.0.1`；未覆盖多人并发与公网暴露 |
| **隔离工作台预览** | `studio/routes.py` + `studio/security.py` | 一次性 `preview-ticket`（60 s TTL、单次消费）换取 `/preview/<ticket>`；响应独立使用 `sandbox allow-scripts` CSP，内联样式/脚本可运行，且预览不携带 `X-Studio-Token`；`contract/test_studio_server.py` 覆盖无 token 拒绝与 ticket 消费 | 预览与 Studio 同源部署；未覆盖跨用户/跨主机场景 |
| **V2.0 原生内置 `.eext` 插件与 8 轮 Codex 互审真机复验** | `extensions/lceda-pro-entry/` + `studio/launcher.py` + `scripts/build_eext.py` | `dist/boardbringup-entry_v2.0.0.eext`（7 成员、固定 2026-01-01 时间戳、SHA256 `0fe2375eb526645493ab6d7e51275380f9055209ff46f48339bc88e63f33a38e`）两次构建及与 `launcher.py` `_BUNDLED_EXTENSION` 字节 100% 一致；完成 8 轮 Codex 独立只读交叉审查（终审 0 严重 / 0 一般 / 0 建议，前端/引擎/综合易用性 9/10）；在真实 `lceda-pro`（4.1.100）三板复验中：`BoardA_L3`（L3）与 `BoardB_L4`（L4 短支路+丝印）均通过 4 道原地 Fail-Closed 门禁（`created_readback` / `ratline_zero` / `detailed_drc` / `testpoint_export`）、过期快照全几何指纹 Fail-Closed 拦截、精确 ID 独立命令组撤销（零全局误撤、不伤用户编辑）与保存关闭重开持久化回读；`BoardC_Refusal` 4/4 安全拒写；另在两块 MIT 开源复杂板卡（[`FlipFlopszzz/esp32-weather-station`](https://github.com/FlipFlopszzz/esp32-weather-station) 29 网络/35 器件/165 焊盘、[`kevin03L/TSX-Link`](https://github.com/kevin03L/TSX-Link) 63 网络/333 焊盘/3 地线）完成真机复验：解析真实芯片型号替换 `={Manufacturer Part}`、识别 `BAT`/`SYS`/`V24_IN`/`VISO`/`ETH_1V2` 电源轨、精准点名稳压芯片 `U3 (HE9073A33PR)`、满铺铜提供「一键改找现成可戳的大焊盘 →」引导、覆铜前一次新增 4 测点通过 4/4 门禁，仓库附带 MIT 开源演示工程 [`examples/demo_oshw/esp32-weather-station/`](examples/demo_oshw/esp32-weather-station/ATTRIBUTION.md)（含 [`LICENSE`](examples/demo_oshw/esp32-weather-station/LICENSE)）；源工程 SHA256 零变动、残留 headless 会话为 0；Playwright Edge 端到端实测 0 报错且多轮界面截图逐张目检通过 | 扩展在真实桌面嘉立创 EDA 专业版中的菜单与浮窗呈现仍需按「设置 → 扩展 → 扩展管理器 → 加载扩展」人工加载确认；原地补点不强制覆写原文件，需严格独立副本 5 门禁时请使用高级 CLI/Studio 模式 |
| **当前 EDA 工程只读导入** | `eda/lceda_cli.py`（`list_user_sessions`）+ `studio/state.py` | 仅读取 `lceda-pro session list` 中 `status=alive`、`origin=user` 的活跃 GUI 会话路径，登记为只读授权后在独立副本上分析；界面只显示父目录名/工程名摘要 | 依赖官方 CLI 会话可见性；不接管、不关闭也不写入 GUI 会话 |
| **本地单文件活跃会话识别** | `eda/lceda_cli.py`（`_local_session_project`）+ `eda/bridge/probe_user_project.js` + `studio/state.py` | 会话无本地路径时只读探测 `getCurrentProjectInfo().name`；对无扩展名工程名追加 `.eprj3` / `.eprj2` 后缀探针，命中本机工作区单文件工程即按本地会话导入，不再误判云端；严格符号链接校验且 `is_relative_to(team_root)` 防越界，源工程 SHA256 零变动；`test_lceda_cli_adapter.py::test_list_user_sessions_probes_a_pathless_single_file_eprj2` 覆盖 | 依赖官方会话 API 与本机工作区布局；纯云端工程仍需先导出/另存 |
| **Studio UI V3 三标签工作台** | `studio/static/{index.html,app.css,app.js}` | 紧凑吸顶壳 `.chrome-top`；WAI-ARIA `tab`/`tabpanel` 三标签（工程与体检 / DFT 画布与交付 / 规格与排障），`aria-selected` + `tabindex` 同步，左右键 / Home / End 导航，`hidden="until-found"` 与 `beforematch` 延迟渲染 | 仅桌面浏览器；未覆盖移动端与触控手势 |
| **交互式 CAD 画布与决策联动** | `studio/static/app.js` | 滚轮围绕指针缩放、拖拽平移、自适应窗口；`TopLayer` / `BottomLayer` / `Vias` / `Refs` / `Pours` 五类图层开关；图元与决策表双向网络高亮聚焦；渲染过孔与覆铜数据 | 渲染为只读可视化，不承担几何写入判定；最终门禁仍在服务端 |
| **UI 信息降噪与预设** | `studio/static/{index.html,app.js}` | 多告警折叠汇总与英文几何提示中文翻译；逐网络决策筛选（全部 / 电源轨 / 需补点 / 仅复用）+ 搜索；一键「电源轨推荐（仅 L0/L3/L4）」与「全部默认」预设；快照与审计指纹默认折叠 | 预设只改规划选项，不跳过 `PlanApproval` 与 `options_hash` 校验 |
| **Edge（Playwright）端到端回归** | `studio/` 活体服务 + Edge | 覆盖键盘标签切换、画布缩放、图层切换、决策筛选、离线/自动模式 `BoardC_Refusal` 拒写、`BoardA_L3` 5 道 Fail-Closed 门禁交付与离线 HTML 沙盒预览；实测 `CONSOLE_ERRORS=[]`、`PAGE_ERRORS=[]`、`HTTP_ERRORS=[]`，源工程 SHA256 零变动 | 仅 Edge/Chromium 内核实测；未覆盖 Firefox/Safari |
| **零 YAML Spec 推断与确认** | `diagnosis/inference.py` + `spec_document.py` | 对 `BoardA_L3` / `BoardB_L4` 快照确定性推断草稿：电源轨/角色识别、多地网络要求显式参考地、默认 50Ω 列为待确认项；`draft` → `confirmed` 需显式确认，内容或覆盖变化转 `stale`；`PlanApproval` 以 `options_hash` 拒绝过期批准；编辑采用 350 ms 防抖与编辑序号校验 | 仅基于当前快照的已建模网络；未观测约束不推断、不写默认值 |
| **纯云端工程回退提示** | `studio/state.py` + `eda/lceda_cli.py` | 本地文件无法定位时明确标记为「纯云端工程」，提示先在嘉立创 EDA 中导出或另存为本地 `.eprj3` / `.eprj2` 后再导入；界面只显示父目录/工程名摘要，不展示本机完整路径 | 纯云端工程仍不支持直接只读解析 |
| **同源同模式体检快照秒级复用** | `studio/state.py`（`create_plan`） | 刷新规划时若同一工程、同一模式的已存体检快照仍与源工程 `source_sha256` 一致，则跳过一次完整在线采集，直接复用快照生成新规划；真机实测刷新规划由约 12 秒降至 <0.1 秒 | 仅同源同模式命中；源文件 SHA256 或选择器变化即重新采集，不复用旧快照 |
| **Studio 交互与交付门禁加固** | `studio/static/{app.css,app.js}` | 顶部状态区吸顶常驻；体检/规划/交付等并发操作互斥防抖，过期响应按操作代数丢弃（消除 `STALE_PLAN` 误报）；体检成功后自动串联规划与 Spec 草稿；策略等级 / 网络筛选 / 复用偏好任一变更都会禁用旧规划的交付按钮，并提示重新生成规划 | 仅前端按钮级门禁；最终写入仍以服务端 `PlanApproval` 的 `options_hash` 校验为准 |
| **Spec 角色、退出与发布安全加固** | `diagnosis/spec_document.py` + `studio/state.py` + `application/coordinator.py` | `SpecDocument` 要求纳入检查的供电轨保持 power/input/output 角色，改角色不能绕过断电电阻检查；安全退出先等待串行工作线程收敛，活动 EDA 会话在收尾阶段正常 `close_destroy`；隔离工作台导出在提交前于锁内复核工程代次、体检快照与 Spec 文档，输出以独占创建方式落盘，复核不一致即拒绝发布 | 仅覆盖 Studio 本机单用户流程；跨进程并发与公网场景未覆盖 |
| **5 路审计复查与 8 组安全/交互加固** | `eda/` + `dft/` + `diagnosis/` + `studio/` + `extensions/` | 拦截原生 DRC `state="failed"` 且 `totalCount=0` 矛盾响应；`list_user_sessions` 直接路径拒绝非法字符、UNC、设备前缀与非 `.eprj3`/`.eprj2` 工程；交付 `rename` 后输出 SHA256 失配立即删除回滚目标并置 `rejected`；铜层 `opaque_records` `line` 纳入 `KEEPOUT_OR_FILL_COLLISION`；`SpecDocument` 将 `required_nets` 纳入内容哈希、`apply_spec_edits` 校验 `board_name` 变更；负压正则补全识别 `V-5V0`/`AVDD-5V`/`VCC-12V`；`StudioState._inspection` 增 `_stopped` 守卫；`launch_from_uri` 超时二次探测失败后终止孤儿子进程；Studio 板图拖拽加 `setPointerCapture`/`buttons===0` 与重绘清 `is-panning`、`performSpecSync` 保留在途编辑输入、`confirmSpec` 锁定确认表单、`.eext` `openGuide` 容错保护；6 个测试文件新增 9 项回归覆盖并重跑 Edge E2E（`E2E_STUDIO_V3_PASS`） | 仅覆盖本轮 5 路只读审计复查确认的缺陷与单机场景 |
| **第二轮全仓审计复查与 7 组加固** | `eda/offline/` + `application/` + `diagnosis/` + `studio/` | `eprj3` 确立 `manifest` 单位优先（单条 `unit` 冲突改为告警不静默覆盖）；`eprj2` 检查路径及全部祖先目录符号链接/reparse point；`ExecutionCoordinator.cancel` 对 `queued` 任务立即解绑幂等键且 `_work` 增 `BaseException` 清理；`PathGrantStore.register_artifact` 强制校验 `workspace_id` 范围边界（`submit_dft_apply` / `export_workbench_artifact` 传入）；`confirmSpec` `finally` 不再因 `generation` 变化遗留禁用态（保护 `#ack-defaults`）；`inference` 负压前缀收窄为 `VEE/VSS/VNEG/V` 避免 `AVDD-3.3`/`VDD-1.8`/`VCC-5V` 误判；`launch_from_uri` `terminate()` 后调用 `wait(timeout=2.0)`/`kill()` 回收进程；新增 4 项回归覆盖并重跑 `330` 项单测与 Edge E2E（`E2E_STUDIO_V3_PASS`） | 仅覆盖本轮只读审计复查确认的缺陷与单机场景 |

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

### 4.6 Studio UI V3 工作台（已实测）

**（A）结构、可访问性与状态常驻**

- 紧凑吸顶壳 `.chrome-top` 常驻顶部，承载工程摘要、告警胶囊与阶段状态，滚动时不丢失上下文。
- WAI-ARIA 三标签页：`1. 工程与体检`、`2. 投板前 · DFT 画布与交付`、`3. 回板后 · 规格与排障工作台`；`role="tab"` / `role="tabpanel"`、`aria-selected` 与 `tabindex` 同步，支持左右键、`Home`、`End` 键盘导航。
- 未激活面板使用 `hidden="until-found"`，配合 `beforematch` 在浏览器页内查找命中时按需激活，避免一次性渲染全部重面板。

**（B）交互式 CAD 板图画布**

- 滚轮围绕指针位置缩放、按住拖拽平移、一键自适应窗口，缩放与平移均限定在画布视口内。
- 图层开关覆盖 `TopLayer`、`BottomLayer`、`Vias`、`Refs`、`Pours`；位号在缩放过小时按阈值精简，避免密集板面拖慢渲染。
- 图元与决策表双向网络高亮聚焦：点击画布图元可定位决策行，点击决策行可反向高亮画布网络，并可一键清除。
- 画布渲染载荷中补充的过孔与覆铜数据；渲染仅为只读可视化，不参与几何写入判定。

**（C）复杂度与可读性优化**

- 多告警折叠汇总，避免长列表撑爆页面；英文几何提示按固定规则翻译为中文，未命中规则时保留原文。
- 逐网络决策分类筛选（全部 / 电源轨 / 需补点 / 仅复用）与网络名搜索，筛选结果实时计数。
- 一键「电源轨推荐（仅 L0/L3/L4）」与「全部默认」预设只调整规划选项，仍须重新规划并受 `PlanApproval` / `options_hash` 约束。
- 快照与审计指纹默认折叠，需要核对时再展开。

**（D）Edge（Playwright）端到端回归**

| 回归场景 | 实测结果 |
| --- | --- |
| 键盘标签切换（左右键 / `Home` / `End`） | 通过，焦点与 `aria-selected` 同步 |
| 画布滚轮缩放与图层开关 | 通过，五类图层均可独立显隐 |
| 逐网络决策筛选与预设 | 通过，筛选计数与预设选项一致 |
| 离线 / 自动模式 `BoardC_Refusal` 拒写 | 通过，拒写原因中文化展示，0 个误放行副本 |
| `BoardA_L3` 5 道 Fail-Closed 门禁交付 | 通过，`delivered=True`，源工程 SHA256 零变动 |
| 离线 HTML 沙盒预览 | 通过，预览独立 CSP 生效且不携带宿主 token |

> 口径：上述回归在真实 Edge（Playwright 驱动）内核实测，浏览器侧 `CONSOLE_ERRORS=[]`、`PAGE_ERRORS=[]`、`HTTP_ERRORS=[]`，全程源工程 SHA256 零变动。该回归为外部浏览器验证，不计入 `unittest` 的 334 项统计。

### 4.7 界面与演示预览（截图与视频槽位）

> 以下演示素材槽位由 [`docs/demo/media_checklist.md`](docs/demo/media_checklist.md) 统一约定；截图与视频尚未录屏落盘，状态统一诚实标注为 `待采集`，不虚标已完成。

| 编号 | 目标路径 / 位置 | 画面要点 | 当前状态 |
| --- | --- | --- | --- |
| 01 | `docs/demo/images/01_eda_eext_menu.png` | 嘉立创 EDA 专业版顶部 `BoardBringup` 菜单六项入口 | 待采集 |
| 02 | `docs/demo/images/02_studio_inspect_and_sessions.png` | Studio 标签 1 只读体检与 `lceda-pro` 状态 | 待采集 |
| 03 | `docs/demo/images/03_studio_dft_canvas.png` | Studio 标签 2 交互式 CAD 画布与 5 图层开关 | 待采集 |
| 04 | `docs/demo/images/04_dft_gates_and_refusal.png` | 5 道 Fail-Closed 门禁全绿与 `BoardC_Refusal` 中文拒写原因 | 待采集 |
| 05 | `docs/demo/images/05_studio_spec_and_preview.png` | Studio 标签 3 Spec 确认与离线工作台沙盒预览 | 待采集 |
| 06 | `docs/demo/images/06_eda_delivery_testpoint.png` | EDA 交付副本原生 `TEST` 焊盘 / `L4` 短支路与丝印 | 待采集 |
| 视频 | 演示视频（完整版 3–5 分钟 + 2 分钟快览） | 端到端串联镜段 1–6 与一键复跑结论 | 待采集 |

> 截图落盘后移除外层注释即可在 GitHub 展示，当前保持注释以避免破图。

<!-- ![嘉立创 EDA 专业版顶部 BoardBringup 菜单](docs/demo/images/01_eda_eext_menu.png) -->
<!-- ![Studio 标签 1 只读体检与 lceda-pro 状态](docs/demo/images/02_studio_inspect_and_sessions.png) -->
<!-- ![Studio 标签 2 交互式 CAD 画布](docs/demo/images/03_studio_dft_canvas.png) -->
<!-- ![5 道门禁与中文拒写原因](docs/demo/images/04_dft_gates_and_refusal.png) -->
<!-- ![Studio 标签 3 Spec 确认与沙盒预览](docs/demo/images/05_studio_spec_and_preview.png) -->
<!-- ![EDA 交付副本原生 TEST 焊盘与丝印](docs/demo/images/06_eda_delivery_testpoint.png) -->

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

**反例覆盖**：`tests/contract/test_verification_gates.py` 共 **49 项**契约测试，覆盖 DRC 不完整/`INCOMPLETE_RESULT`、`save=False`、重开回读不一致与漂移、飞线分页停滞与残留飞线、CSV 导出不完整、源 SHA256 篡改、`pcb_uuid` 漂移、DRC 严重度升级/网络漂移，以及自定义假门禁绕过防护。

---

## 7. 嘉立创 EDA 专业版 `.eext` 原生内置插件（V2.0 · 推荐日常用法）

V2.0 将新手向 4 步进度向导、DFT 规划引擎、红/黑表笔画布高亮定位、精确 ID 独立 `CommandGroup` 事务 + 4 道原地门禁严格回滚重读核验，以及易焊反元件「焊接防呆清单」（`soldering_watchlist`）、断电防冒烟安全锁与上下游拓扑芯片级排障工作台完整内嵌进单个 `.eext` 扩展：**普通用户无需安装 Python、无需跳出外部浏览器网页，加载 1 个 `.eext` 即可全程在嘉立创 EDA 专业版内部完成全部操作**。插件经过 **8 轮自研升级与本机 Codex 独立只读交叉审查**（终审 0 严重 / 0 一般 / 0 建议，前端/引擎/综合易用性 9/10），不读写嘉立创 EDA IndexedDB；高级「高级：外部独立副本工具（可选）」菜单仍完整保留供需要独立副本 5 门禁时使用。

### 7.1 包结构与顶部 6 项菜单

| 路径 | 职责 |
| --- | --- |
| `extensions/lceda-pro-entry/extension.json` | 插件清单：`name=boardbringup-entry`、`version=2.0.0`、`engines.eda >= 3.2.0`、`uuid`，以及 `home` / `schematic` / `pcb` 三处顶部 6 项菜单 |
| `extensions/lceda-pro-entry/dist/index.js` | 纯 JS 内嵌核心与 RPC 宿主：提供 `openPanel` / `openDft` / `openWorkbench` / `openGuide` / `openStudio` / `about`，实现保守几何 `L0/L1/L3/L4`、开源板信号网过滤、全几何字段快照指纹防过期、红/黑表笔（含地线）画布定位、精确 ID 独立命令组写入/撤销（零全局误撤）+ 4 道原地 Fail-Closed 门禁与严格回滚重读核验、RFC4180 CSV 全局唯一匹配、零 YAML 电源轨推断、易焊反元件 `soldering_watchlist` 分类与电源上下游拓扑芯片位号级修板建议；不含网络端点、凭证或本机绝对路径 |
| `extensions/lceda-pro-entry/iframe/panel.html` | 嘉立创 EDA 原生内嵌新手助手工作台（4 步进度向导 +「万用表速查」、内联 SVG 万用表档位示意、「显示 OL / 没响」快捷录入、焊接防呆清单、多地线内联引导卡、负电压表笔接反提醒、纯本地演示预览模式、宿主/演示双路径严格 CSP 离线导出），`default-src 'none'` + `connect-src 'none'`，无外链、无动态 `innerHTML`，支持 `rpcCall` 与 `pub/sub` 双通道自动兼容 |
| `extensions/lceda-pro-entry/iframe/guide.html` | 30 秒新手图解教程与高级外部独立副本回退入口（严格 CSP `default-src 'none'` + `connect-src 'none'`，无 `fetch` / `XHR` / `/api/`） |
| `extensions/lceda-pro-entry/images/logo.png` | 插件 Logo（PNG，PNG 魔数在校验中强制） |
| `extensions/lceda-pro-entry/locales/` | `zh-Hans.json` / `en.json` 中英文文案（与 `extension.json` 菜单键 100% 对齐） |
| `src/boardbringup/studio/launcher.py` | 扩展源码收集、清单/资源/入口安全校验、固定时间戳确定性打包与读回复核（内嵌 `_BUNDLED_EXTENSION` 与 `dist/boardbringup-entry_v2.0.0.eext` 字节一致）；`boardbringup://` 严格解析与 HKCU 协议注册（高级外部副本工具用） |
| `scripts/build_eext.py` | 确定性构建 CLI：`--source` / `--out` / `--force` / `--json`，输出归档路径、SHA256 与成员清单 |
| `scripts/install_eext.py` | 一键构建与高级协议配置 CLI：构建校验 + 可选注册当前用户协议 + 文件定位 |
| `安装EDA插件.bat` | Windows 双击构建与定位脚本（如需直接安装现成包，也可直接选用 `dist/boardbringup-entry_v2.0.0.eext`） |

**顶部 `BoardBringup` 菜单 6 项（与 `extension.json` 逐字对齐）**：

1. `打开新手助手（打板前 / 焊接通电）`（`openPanel`）
2. `① 还没打板 · 自动加万用表测点`（`openDft`）
3. `② 板子回来了 · 防冒烟通电排障`（`openWorkbench`）
4. `30 秒新手教程`（`openGuide`）
5. `高级：外部独立副本工具（可选）`（`openStudio`）
6. `关于 BoardBringup`（`about`）

**V2.0 新手极简体验与底层安全亮点（8 轮 Codex 互审落地）**：

- **新手友好交互**：4 步进度向导与「万用表速查」、红/黑表笔（含地线）画布一键高亮、「显示 OL / 没响」快捷录入、内联 SVG 万用表档位示意、易焊反元件「焊接防呆清单」（`soldering_watchlist`）、电源上下游拓扑点名具体芯片位号修板建议、多地线内联引导卡、负电压表笔接反提醒、纯本地演示预览模式（无需打开 PCB 也能完整体验）。
- **底层安全与事务门禁**：精确 ID 独立命令组撤销（零全局误撤，绝不误伤用户后续手动编辑）、全几何字段快照指纹防过期（画布变更后旧计划 Fail-Closed 拦截）、RFC4180 CSV 全局唯一匹配（跨页/全局唯一编号）、严格回滚重读核验（门禁失败删除后复读确认零残留）与宿主/演示双路径离线导出严格 CSP（`default-src 'none'` + `connect-src 'none'`）。

### 7.2 确定性打包

```powershell
# 仅构建并校验归档（不注册协议、不弹资源管理器）
python scripts/build_eext.py --force --json

# 构建 + 校验 + 注册当前 Windows 用户高级外部 Studio 协议（不自动打开文件定位）
python scripts/install_eext.py --no-reveal --json

# 与上面等价的内置 CLI 形态
python -m boardbringup install-eext --no-reveal --json
```

- 输出固定为 `dist/boardbringup-entry_v2.0.0.eext`（最终 SHA256：`0fe2375eb526645493ab6d7e51275380f9055209ff46f48339bc88e63f33a38e`，与 `src/boardbringup/studio/launcher.py` 中 `_BUNDLED_EXTENSION` 字节 100% 一致）；成员为 `dist/index.js`、`extension.json`、`iframe/guide.html`、`iframe/panel.html`、`images/logo.png`、`locales/en.json`、`locales/zh-Hans.json` 共 **7 项**。
- 归档使用固定时间戳 `2026-01-01`、按成员名排序、统一权限位，因此同一源码两次构建**字节一致**；构建后立即做 ZIP 完整性、成员集合与逐字节读回复核，任一不符即失败。
- 目标已存在时 `build_eext.py` 默认拒绝覆盖（`--force` 才替换）；`install_eext.py` / `install-eext` 内部使用受控覆盖以支持重复安装。
- 源码缺失或不合规（缺清单字段、Logo 非 PNG、资源路径逃逸、入口含网络/凭证/盘符路径、菜单元函数未定义、BAT 含 BOM 或裸 LF）一律拒绝打包。

### 7.3 在嘉立创 EDA 专业版加载与使用（2 步即用，零 Python 依赖）

1. **加载扩展**：打开嘉立创 EDA 专业版，依次进入 **设置 → 扩展 → 扩展管理器 → 加载扩展**，直接选择仓库内预构建的 [`dist/boardbringup-entry_v2.0.0.eext`](dist/boardbringup-entry_v2.0.0.eext)（开发者改源码后可运行 `python scripts/build_eext.py --force --json` 重建）；
2. **软件内直接使用**：打开任意 PCB 后，点击顶部菜单 **BoardBringup → 打开新手助手（打板前 / 焊接通电）**（或直接点「① 还没打板 · 自动加万用表测点」/「② 板子回来了 · 防冒烟通电排障」/「30 秒新手教程」）：
   - 面板按 4 步进度向导自动扫描当前画布（支持纯本地演示预览模式），点击红/黑表笔（含地线）一键高亮按钮即可直接在 EDA 画布选中并居中缩放；
   - 点击「执行补点并过 4 道门禁」在精确 ID 独立 `CommandGroup` 事务内写入（先校全几何字段快照指纹防过期），任一门禁不过自动回滚并重读核验零残留，全部通过后不强制覆写磁盘原文件，随时可点击撤销仅按精确 ID 移除本次新增图元，零全局误撤；
   - 切换到「② 板子回来了 · 防冒烟通电排障」即可先核对易焊反元件「焊接防呆清单」（`soldering_watchlist`）、参照内联 SVG 万用表档位示意执行断电防冒烟安全锁（支持「显示 OL / 没响」快捷录入与多地线内联引导）、录入电压后获得带具体芯片位号的上下游电源拓扑修板建议（含负电压表笔接反提醒），并可导出严格 CSP 单文件离线 HTML 带去实验台。

> 实测口径：归档确定性构建/校验（SHA256 与 `_BUNDLED_EXTENSION` 字节一致）、8 轮 Codex 独立只读交叉审查（终审 0 严重 / 0 一般 / 0 建议）、`test_eext_package.py` 16 项纯 Node/打包安全合同回归、Playwright Edge 端到端视觉与交互实测（0 报错），以及真实 `lceda-pro` 三块原创板（`BoardA_L3`/`BoardB_L4`/`BoardC_Refusal`）端到端扫描/定位/4 门禁写入/过期拦截/精确 ID 撤销/保存重开持久化/三态诊断均已实测通过；扩展菜单与内嵌浮窗在桌面端嘉立创 EDA 客户端内的点击加载仍需按上述步骤人工确认，本仓库不声称已自动完成该人工步骤。

---

## 8. 五项量化目标验收表（诚实状态）

> 状态口径：`已实证` = 已有可复现的本地执行记录；`进行中` = 部分基础已实证，端到端验收未完成；`待验证` = 尚未开始或尚无证据。

| # | 量化验收目标 | 核验证据 | 已实证基础 | 当前状态 |
| --- | --- | --- | --- | --- |
| ① | **2/2 严格写入正例**：A 板验 L3、B 板验 L4，均完成显式保存、销毁重开回读、目标网 0 飞线、0 新增 DRC，且新增测试点 CSV 唯一匹配 1 条 | 门禁记录、图元前后对照、CSV 差分、源 SHA256 指纹 | 原始 `BoardA_L3` 工程（`L3`，新增 `tp:43e45245aa568bcf` @ (400.0, 400.0)）与原始 `BoardB_L4` 工程（`L4`，新增 `tp:8f90aa2ac19b726a` @ (350.0, 335.0)，含单条短支路与 `TopSilkscreen` 丝印）均直接对 `.eprj3` 执行 `dft apply`，5/5 Fail-Closed 门禁全 `pass`（`RC=0`、`delivered=True`），重开 `inspect` 一致，源工程 SHA256 0 diff；直接以 `.eprj3` 清单调用的路径同样 5/5 通过。验收记录：[`docs/acceptance/board_a_l3.md`](docs/acceptance/board_a_l3.md)、[`docs/acceptance/board_b_l4.md`](docs/acceptance/board_b_l4.md) | `已实证` |
| ② | **6/6 反例拒绝交付**，产出 0 个被误放行的副本：C 板验同网满铺、禁布相交、板框越界、异网冲突；A/B 验分页不完整与 `INCOMPLETE_RESULT` 注入 | 拒写原因、阶段记录、隔离副本清单 | 6/6 拒绝且 0 个泄漏副本：`BoardC_Refusal` 4 项几何拒写（`NET_POUR` → `POUR_COLLISION`；`NET_KEEPOUT` → `KEEPOUT_OR_FILL_COLLISION`；`NET_EDGE` 主因 `KEEPOUT_OR_FILL_COLLISION`、`detail_codes` 含 `OUTLINE_OR_CLEARANCE_COLLISION`；`NET_DENSE` → `FOREIGN_COPPER_COLLISION`，均 `RC=2`）+ 2 项真实后端注入失败（`BoardA_L3` 的 `ratline_zero` 分页不完整、`BoardB_L4` 的 `detailed_drc` `INCOMPLETE_RESULT`，均 `rejected`、0 输出）。验收记录：[`docs/acceptance/board_c_refusal.md`](docs/acceptance/board_c_refusal.md) | `已实证` |
| ③ | **3/3 原创工程**（A/B/C）在干净环境各复跑 2 次，得到一致的规范化结论，源 SHA256 改动为 0 | 输入指纹、运行记录、输出摘要（含复用/补点/拒写三类结果） | 3 个原始 `.eprj3` 工程（`BoardA_L3`、`BoardB_L4`、`BoardC_Refusal`）均连续 2 次执行 `inspect --mode online`、`inspect --mode offline` 与 `dft plan --mode online`，`snapshot_id` 与各项决策完全一致，源工程 SHA256 0 改动 | `已实证` |
| ④ | **2/2 带电样板**各记录至少 2 组真实工况，并各验证至少 1 次故障域与下一测量建议切换 | 测量值、时间、规则命中、推荐变更记录 | 核心软件诊断引擎、断电电阻前置门禁、前置阶段锁与离线 HTML5/SVG 工作台均已实现，并在真实 `BoardA_L3` / `BoardB_L4` 快照 + `examples/specs/*.yaml` 上验证（多工况切换：断电阶段锁定 → 电阻阶段解锁 → 压降故障域 `rail:3V3_LDO = suspect`、`rail:VIN_5V = ruled_out`）；已备齐标准化实物采集与回归模板 [`docs/acceptance/live_bench_template.md`](docs/acceptance/live_bench_template.md)，待补 2 块带电物理样板实测数据 | `进行中` |
| ⑤ | **1 段端到端演示、3 份样板验收记录、1 份可复跑 README**，能逐项追溯目标 ①–④ | 演示视频、验收记录、版本与证据位置索引 | 3 份实证样板验收记录（`docs/acceptance/`）与可复跑 `README.md` 已完成；已备齐 V2.0 双轨分镜脚本 [`docs/demo/demo_script.md`](docs/demo/demo_script.md)、Skydive 录屏操控套件 [`docs/demo/skydive_demo_prompt.md`](docs/demo/skydive_demo_prompt.md)、参赛提交文案 [`docs/demo/submission_post.md`](docs/demo/submission_post.md) 与 6 图+1 视频采集清单 [`docs/demo/media_checklist.md`](docs/demo/media_checklist.md)，以及已真机跑通的一键演示脚本 [`scripts/run_demo.py`](scripts/run_demo.py)，待完成视频录制与截图回填 | `进行中` |

### 8.1 V1.5 + `.eext` 验证实证清单

| 验证项 | 命令 / 方式 | 实测结果 |
| --- | --- | --- |
| 前端脚本语法 | `node -c src/boardbringup/studio/static/app.js` | 退出码 `0` |
| 插件入口语法 | `node -c extensions/lceda-pro-entry/dist/index.js` | 退出码 `0` |
| 全量单元与契约测试 | `python -m unittest discover -s tests` | **`Ran 334 tests`，`OK`**，退出码 `0`；含 `test_eext_package.py` **16 项**（独立隔离的写入/撤销事务状态机场景 A/B1/B2、逐字段快照指纹防过期拦截、CSV 全局唯一编号、开源板信号网过滤、焊接防呆分类优先级与双路径离线导出严格 CSP）、`test_studio_server.py` 29 项与 `test_lceda_cli_adapter.py` 44 项 |
| 本地单文件 `.eprj2` 会话探测 | `python -m unittest tests.contract.test_lceda_cli_adapter` | **`Ran 44 tests`，`OK`**；`test_list_user_sessions_probes_a_pathless_single_file_eprj2` 通过，后缀探针命中本地单文件工程且不误判云端 |
| Studio CLI 复用隔离与安全合约 | `python -m unittest tests.contract.test_studio_server` | **`Ran 29 tests`，`OK`**；含单实例复用不覆盖运行时、停机 `STALE_PLAN` 守卫、Host/Origin/token 拒绝、静态白名单与 request 上限 |
| V2.0 原生插件确定性构建、8 轮 Codex 互审与真机三板复验 | `python scripts/build_eext.py --force --json` + `lceda-pro invoke` + Playwright Edge | 退出码 `0`；输出 `dist/boardbringup-entry_v2.0.0.eext`（7 成员、固定时间戳、SHA256 `0fe2375eb526645493ab6d7e51275380f9055209ff46f48339bc88e63f33a38e`，与 `launcher.py` `_BUNDLED_EXTENSION` 字节一致）；8 轮 Codex 独立只读交叉审查终审通过（0 严重 / 0 一般 / 0 建议，易用性全维 9/10）；三块原创板（`BoardA_L3`/`BoardB_L4`/`BoardC_Refusal`）端到端复验通过 4 门禁原子补点、过期指纹拦截、精确 ID 独立命令组撤销与保存重开持久化，源工程 SHA256 零变动、0 残留 headless 会话；Playwright Edge 视觉与交互实测 0 报错 |
| 协议唤起校验 | `python -m boardbringup launch --uri "boardbringup://launch?v=1&action=open" --dry-run --json` | 退出码 `0`；`mode=cold_dry_run`、`uri_valid=true`，未打开浏览器、未启动新实例 |
| 真实 Edge + Playwright 端到端闭环 | 启动 `python -m boardbringup ui --no-browser --port 0` 后由 Edge 驱动 | V3 实测通过：键盘标签切换、画布滚轮缩放、图层开关、决策筛选、离线/自动模式 `BoardC_Refusal` 拒写、`BoardA_L3` **5 道门禁**交付与离线 HTML 沙盒预览；**`CONSOLE_ERRORS=[]`、`PAGE_ERRORS=[]`、`HTTP_ERRORS=[]`**，全程源工程 **SHA256 零变动** |

> 口径说明：①②③ 为 `已实证`；④ 带电样板实测与 ⑤ 演示视频录制仍为 `进行中`。上表只记录已实际执行并通过的验证，不把人工加载扩展或未执行的硬件/视频步骤标为完成。

---

## 9. 开发路线图

| 阶段 | 目标 | 关键产出 | 退出条件 |
| --- | --- | --- | --- |
| **Phase 0** | 官方 CLI 能力摸底与立项冻结 | 6 项冒烟实测记录、运行时特征与覆铜策略定案、架构定稿 | ✅ **已过关**：6/6 `PASS`、无头 10/10、源文件零改动 |
| **Phase 1** | 只读底座与 `CircuitIR` 骨架 | `ir/`、`eda/ports.py`、`lceda_cli.py` 与固定桥接、`eda/offline/` 两种格式读取、六个端口契约骨架 | ✅ **已验收**：双模式确定性快照、源 SHA256 零改动、Fail-Closed 翻译契约成立 |
| **Phase 2** | DFT 规划、受控 `L0/L1/L3/L4` 写入引擎、原生桥接与 5 道 Fail-Closed 门禁 + Codex 交叉审查加固 | `dft/` 几何/策略/规划/事务、`eda/` 写入与回读、`verification/gates.py`、`dft plan` / `dft apply` | ✅ **已验收**：指标 ① ② ③ 已在原始 A/B/C `.eprj3` 工程上实证，当前全量 334 项测试通过、`node -c` 通过，并完成 Codex 交叉审查加固 |
| **Phase 3** | 表驱动诊断、LLM 下一步测量 Grounding 与离线交互式上电工作台 | `diagnosis/` 规则引擎与五类模板、`llm/` Grounding 接入、离线工作台、演示材料 | 核心软件闭环与多工况仿真回归已验证；真实硬件样板实测与演示视频仍待完成 |
| **V1.5 / V2.0** | 独立副本本地 Web Studio（V1.5）+ 零 Python 依赖的嘉立创 EDA 原生内置 `.eext` 新手助手（V2.0） | `application/`、`studio/`、`extensions/lceda-pro-entry/`（`dist/index.js` + `iframe/panel.html` + `iframe/guide.html`）与 `dist/boardbringup-entry_v2.0.0.eext` | ✅ **软件闭环与 8 轮 Codex 互审已放行**：334 项测试通过、三处 `node -c` 及内联脚本语法检查通过；V2.0 原生内置 `.eext`（SHA256 `0fe2375eb526645493ab6d7e51275380f9055209ff46f48339bc88e63f33a38e`，与 `_BUNDLED_EXTENSION` 字节一致）完成 8 轮 Codex 独立只读交叉审查（0 严重 / 0 一般 / 0 建议，全维 9/10）及三块原创板真机复验（4 门禁、指纹防过期、精确 ID 独立撤销、保存重开持久化）；V1.5 独立副本 Studio UI V3 与 Edge（Playwright）端到端回归通过；源工程 SHA256 零变动；真实硬件与视频仍按 ④⑤ 口径为 `进行中` |

> 路线图随实测结果调整；任何阶段的完成状态以证据为准，不以计划为准。

---

## 10. 可复现命令（Phase 1–3 与 V1.5 已验证）

```powershell
# 0) 图形化开箱入口（普通嘉立创 EDA 用户推荐）：双击 启动BoardBringup.bat，或运行：
python -m boardbringup ui              # 自动打开浏览器；仅绑定 127.0.0.1
python -m boardbringup ui --help       # 实测退出码 0；支持 --port / --no-browser / --project / --workspace
python -m boardbringup ui --no-browser --port 0   # 无浏览器/随机端口，用于活体冒烟与 CI

# 0.1) 嘉立创 EDA 专业版 .eext 入口插件（仅修改 README 之外的既有产物由安装器生成）
python scripts/install_eext.py --no-reveal --json              # 构建 + 校验 + 注册当前用户协议（实测退出码 0）
python -m boardbringup install-eext --no-reveal --json         # 与脚本等价的内置 CLI（实测退出码 0）
python -m boardbringup launch --uri "boardbringup://launch?v=1&action=open" --dry-run --json   # 实测 cold_dry_run

# 1) 可编辑安装（项目初始化时已按此方式完成；本机 pip show 显示 Editable project location 指向本仓库）
pip install --no-build-isolation --no-deps -e .

# 2) 固定桥、前端与插件入口脚本语法检查（实测退出码 0）
node -c src/boardbringup/eda/bridge/read_board.js
node -c src/boardbringup/studio/static/app.js
node -c extensions/lceda-pro-entry/dist/index.js

# 3) 单元与契约测试（实测：Ran 334 tests ... OK，退出码 0）
python -m unittest discover -s tests
python -m unittest tests.contract.test_eext_package -v           # 16 项：V2.0 打包安全、严格 CSP、独立命令组事务 A/B1/B2、指纹防过期、CSV 唯一编号、信号网过滤与焊接防呆回归
python -m unittest tests.contract.test_studio_server -v          # 29 项：CLI 复用隔离、停机守卫与 HTTP/安全合约
python -m unittest tests.contract.test_lceda_cli_adapter -v      # 44 项：含单文件 .eprj2 会话探测与 DRC 矛盾态拦截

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
#    在线 CLI 调用 7 次（doctor 1 + inspect 2 + dft plan 1 + dft apply 3）、lceda-pro 会话 8 次；
#    BoardC_Refusal 4 网拒写合并为 1 次 dft apply，diagnose / workbench 复用已落盘 CircuitIR 快照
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
- 一键演示脚本已优化为**单次合并** `BoardC_Refusal` 4 网拒写与**复用已落盘的 `CircuitIR` 快照**：在线 CLI 调用由 14 次压减至 7 次、`lceda-pro` 会话由 15 次压减至 8 次；`--skip-eda` 离线模式与完整 `lceda-pro` 模式均一次性实测通过（退出码 `0`、`ok: true`、源工程 SHA256 零变动）。对应契约用例见 `tests/contract/test_workbench_and_phase3_cli.py` 中的 `run_demo` 合并拒写、快照复用与在线调用上限断言。
- **Web Studio 真机活体冒烟已实证**：真实启动 `python -m boardbringup ui --no-browser --port 0`，完成一次性 `auth/exchange` token 交换、`BoardA_L3` 在线检查与 `L3` DFT 规划、自动推断并确认 Spec、导出离线 HTML 工作台与优雅停机；全程源工程 SHA256 零变动。Studio 仅绑定 `127.0.0.1`，严格校验 `Host` / `Origin`、要求 `X-Studio-Token`、静态资源走固定白名单、请求体上限 2 MiB，页面无外链且不动态拼接 `innerHTML`。
- 零 YAML 入口：在 Studio 中选择工程后会自动推断 Spec 草稿（`draft`）；需显式确认后才转 `confirmed`，任一内容或覆盖清单变化即转 `stale`，默认 50Ω 参考值与多地网络参考地必须人工确认；`PlanApproval` 校验 `options_hash`，避免批准与所见不一致的计划。
- **`.eext` 插件命令**：`install-eext` 支持 `--no-reveal` / `--out` / `--skip-protocol` / `--json`；`launch` 支持 `--uri` / `--dry-run` / `--json`。安装器只写 `dist/` 与当前用户 HKCU 注册表，不修改嘉立创 EDA 数据库；`launch --dry-run` 只解析并探测，不打开浏览器、不启动新进程。
- **Studio 真机修复已实证**：Windows 原生弹窗以独立 PowerShell `-STA` 进程 + 置顶隐藏 owner 窗口执行，不阻塞服务线程；样板按钮首次点击即可完成登记与只读体检；默认 `auto` 可取得完整快照并交付；Spec 编辑 350 ms 防抖 + 编辑序号校验，确认刷新不会被旧响应覆盖；刷新页面后经 `sessionStorage` 恢复会话；隔离预览走一次性 `preview-ticket` 且使用独立 `sandbox="allow-scripts"` CSP。
- **Studio UI V3 工作台已实测**：紧凑吸顶壳与 WAI-ARIA 三标签页支持左右键 / `Home` / `End` 导航及 `hidden="until-found"` 延迟渲染；交互式 CAD 画布支持围绕指针滚轮缩放、拖拽平移、自适应窗口、`TopLayer` / `BottomLayer` / `Vias` / `Refs` / `Pours` 图层开关，以及图元与决策表双向网络高亮；多告警折叠与中文化、逐网络决策筛选/搜索、电源轨与全部默认预设、审计指纹默认折叠均已落地。以上行为由真实 Edge（Playwright）端到端回归覆盖，`CONSOLE_ERRORS=[]`、`PAGE_ERRORS=[]`、`HTTP_ERRORS=[]`。
- **本地单文件活跃会话已修复**：会话无本地路径时只读读取 `getCurrentProjectInfo().name`，对无扩展名工程名追加 `.eprj3` / `.eprj2` 后缀探针定位本机工作区文件，不再误判云端；路径经严格符号链接校验与 `is_relative_to(team_root)` 防越界，源工程 SHA256 零变动。
- **Studio 闭环与安全加固已落地**：半离线活跃 EDA 会话只读检测（无本地路径时只读解析并定位本机工作区 `.eprj3`，否则提示纯云端工程）；同源同模式体检快照复用使刷新规划由约 12 秒降至 <0.1 秒；顶部吸顶状态栏、并发操作互斥防抖（消除 `STALE_PLAN` 误报）、体检自动串联规划与 Spec 草稿，以及规划选项变更后禁用旧交付按钮；`SpecDocument` 供电角色安全门禁（改角色不能绕过断电电阻检查）、安全退出等待活动 EDA 会话清理、隔离工作台提交前复核与独占发布。
- 所有桌面入口与 Studio 路径均不写源工程：写入仍只在独立交付副本中进行，交付前源工程 SHA256 复核为 0 改动。

---

## 11. 文档索引

| 文档 | 内容 |
| --- | --- |
| [`README.md`](README.md) | 实时阶段状态、已实证能力、量化验收表与可复现命令 |
| [`LICENSE`](LICENSE) | MIT 开源协议 |
| [`启动BoardBringup.bat`](启动BoardBringup.bat) | Windows 图形化开箱入口：双击即启动本地 Web Studio（`python -m boardbringup ui`） |
| [`安装EDA插件.bat`](安装EDA插件.bat) | Windows 一键插件安装器：构建并校验 `.eext`、仅注册当前用户 `boardbringup://` 协议（零管理员权限） |
| [`extensions/lceda-pro-entry/extension.json`](extensions/lceda-pro-entry/extension.json) | 嘉立创 EDA 专业版入口插件清单：`home` / `schematic` / `pcb` 顶部菜单与入口函数 |
| [`scripts/build_eext.py`](scripts/build_eext.py) | 确定性 `.eext` 构建与校验 CLI（输出归档路径、SHA256 与成员清单） |
| [`scripts/install_eext.py`](scripts/install_eext.py) | 一键安装 CLI：构建校验 + 当前用户协议注册 + 文件定位 |
| [`scripts/run_demo.py`](scripts/run_demo.py) | 一键可复现演示脚本：`--skip-eda` 离线模式与完整 `lceda-pro` 模式均已实测通过 |
| [`AGENTS.md`](AGENTS.md) | 多代理分工、`README` 同步纪律、写入安全与开源合规约束 |
| [`docs/architecture/v1_architecture.md`](docs/architecture/v1_architecture.md) | V1 分层架构、`CircuitIR` 规范、六个端口契约与 Fail-Closed 安全保证 |
| [`docs/phase0/phase0_summary.md`](docs/phase0/phase0_summary.md) | Phase 0 脱敏实测结论、运行时特征与对后续阶段的约束 |
| [`examples/specs/board_a_spec.yaml`](examples/specs/board_a_spec.yaml) / [`examples/specs/board_b_spec.yaml`](examples/specs/board_b_spec.yaml) | A/B 样板板级规格：供电轨、约束模板与诊断阈值样例 |
| [`docs/acceptance/board_a_l3.md`](docs/acceptance/board_a_l3.md) | A 板 strict `L3` 正例验收记录：5 道门禁、回读与 CSV 证据 |
| [`docs/acceptance/board_b_l4.md`](docs/acceptance/board_b_l4.md) | B 板 strict `L4` 正例验收记录：短支路 + 丝印与门禁证据 |
| [`docs/acceptance/board_c_refusal.md`](docs/acceptance/board_c_refusal.md) | C 板几何拒写与 A/B 后端注入失败共 6 项反例验收记录 |
| [`docs/acceptance/live_bench_template.md`](docs/acceptance/live_bench_template.md) | 带电样板实测采集与回归模板：工况记录、规则命中与测量建议变更的标准格式 |
| [`docs/demo/demo_script.md`](docs/demo/demo_script.md) | V2.0 双轨端到端演示录屏分镜脚本（原生内置新手插件主线 + V1.5 独立副本 5 门禁与一键复跑，对应量化目标 ⑤） |
| [`docs/demo/skydive_demo_prompt.md`](docs/demo/skydive_demo_prompt.md) | Windows Skydive / 桌面自动操控分段与串联录屏 Prompt 套件（配 OBS / `Win + Shift + R`） |
| [`docs/demo/submission_post.md`](docs/demo/submission_post.md) | 参赛提交帖与评审速览稿（含 `#嘉立创EDA AI生态热身赛`） |
| [`docs/demo/media_checklist.md`](docs/demo/media_checklist.md) | 6 图 + 1 视频演示素材采集、脱敏与回填清单 |

---

## 12. 开源与合规说明

- 所有代码、测试与文档均为原创或具有清晰开源许可，可安全提交至公开仓库。
- **源工程只读运行**：自动分析与写入绝不直接修改用户原始工程，所有写操作仅在独立副本目录执行；实测前后核验源工程文件 SHA256 保持 0 改动。
- **不包含未授权外部工程**：实测样本不在本仓库内，不会被复制、提交或混入参赛仓库；本文档不记录任何私有工程名、用户名或本地绝对路径。
- 真实保留自立项起的连续 Commit 记录与实测失败/修复日志，所有结果诚实标注为「实测通过 / 安全拒绝 / 未覆盖」。

### 12.1 已发现的残留风险与未覆盖项

1. **可写暂存副本清理已可观测，只读暂存仍不可观测**：`stage_writable_copy` 清理最多重试 **4 次**（间隔 0.25 s），仍失败时把 `WinError 32` 一类句柄占用信息作为可见的 `cleanup_warnings` 返回并进入交付报告，不再静默忽略；但 `stage_readonly_copy` 的清理仍依赖 `shutil.rmtree(..., ignore_errors=True)`，只读检查后仍可能在系统临时目录残留副本。后者不影响源工程只读性与快照确定性，但仍属数据卫生风险。
2. **离线 `.eprj2` 板级映射不足**：当前只解析数据库元数据，既有样本实测产出 0 个图元与 8 条不透明记录（`completeness=partial`）。离线模式目前适合元数据核对与确定性验证，**不足以支撑离线 DFT 分析**；`.eprj3` 侧仅覆盖已建模的 `.epcb2` 字段，未识别记录仍以不透明条目保留。
3. **物理样板实测与演示视频未完成**：核心软件闭环（诊断引擎、阶段锁、离线工作台）已在真实 `BoardA_L3` / `BoardB_L4` 快照与 `examples/specs/*.yaml` 上验证，但 2 块带电样板上的真实万用表/示波器读数、故障域切换与下一测量建议尚未实测；端到端演示视频也未录制，量化目标 ④ ⑤ 因此仍为 `进行中`。
4. **仅单一客户端与单一 `pro-api` 版本**：`JLCEDA Pro 4.1.100.53085c8e` / `pro-api 0.3.74`；旧版本、损坏工程、超大型工程与并发写入未覆盖。
5. **`.eext` 在 EDA 客户端内的加载为人工步骤**：归档构建/校验、当前用户协议注册、`launch --dry-run` 与单实例复用均已实测通过，但扩展菜单在真实嘉立创 EDA 专业版中的呈现需按「设置 → 扩展 → 扩展管理器 → 加载扩展」人工加载确认；协议注册仅覆盖当前 Windows 用户，不覆盖其他用户或跨机场景。

---

## 13. 文档维护纪律

- 每次冒烟实验、架构定稿、核心模块实现、Bug 修复、测试新增或阶段推进，**同一轮任务内同步更新本 README**。
- 必须始终保留官方必填话题 `#嘉立创EDA AI生态热身赛`。
- 5 项验收表状态只允许依据真实证据变更，**严禁虚标完成**；Phase 0/1/2 的实证只用于支撑对应阶段结论，不得外推为原创工程验收、真实硬件验收或诊断验收通过。
- 任何新增命令只有在实际执行通过后才可写入第 10 节；任何指标只有在对应证据可复现后才可变更状态。
