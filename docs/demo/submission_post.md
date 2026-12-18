# BoardBringup｜低压直流板卡「投板前 DFT + 回板首次上电排障」AI Agent

> **参赛话题：`#嘉立创EDA AI生态热身赛`**
>
> 赛道：AI Agent 赛道 ｜ 开源协议：MIT ｜ 运行形态：本地 Web Studio + 嘉立创 EDA 专业版 `.eext` 顶部菜单入口
>
> 说明：本文为可直接复制发布的参赛帖与评审速览稿；发布时仅需回填文末「演示视频与截图」表格中的视频链接与 6 张截图（槽位定义见 `docs/demo/media_checklist.md`）。

---

## 1. 项目简介与核心痛点

BoardBringup 是面向低压直流板卡的 AI Agent：**投板前可测性（DFT）复用/受限补全 + 回板交互式焊接指引与首次上电故障域排障**。我们聚焦三类真实痛点：

1. **投板前缺测点**：低压直流板卡量产后才发现关键电源轨、参考地无可探测点，飞线难测、返工代价高，人工补点又怕画坏板。
2. **回板上电排障无序**：回板首次上电若直接带电乱测，既危险又低效，缺少“先断电测阻值、再上电测电压、按故障域收敛”的规范流程与下一步建议。
3. **AI 直接改板不可信**：让大模型直接生成坐标或改板，缺乏安全护栏，容易误写、误放行、无法审计。

BoardBringup 的回答是：**所有写操作只在独立副本执行、源工程只读且 SHA256 零改动、交付前经 5 道 Fail-Closed 门禁；诊断侧零手写 YAML、断电电阻前置安全锁、确定性推理 + Grounded LLM 推荐。**

---

## 2. 核心方案与四大工程亮点

### 亮点一：投板前受控 DFT（可测性复用与受限补全）

- **`L0/L1/L3/L4` 分层策略**：`L0` 复用已有原生 `TEST`；`L1` 复用裸露可达普通焊盘；`L3` 同层连通端点补原生 SMD `TEST`；`L4` 单条短直线支路补原生 `TEST` + `TopSilkscreen` 丝印。
- **保守覆铜避让**：写入链默认避开同层既有覆铜、已填铜区与禁布区外接框，不依赖覆铜重铺作为交付前提。
- **5 道 Fail-Closed 交付门禁**：`explicit_save`（显式保存返回 `true`）、`reopen_readback`（销毁重开回读一致）、`ratline_zero`（目标网 0 飞线）、`detailed_drc`（无新增违例，`INCOMPLETE_RESULT` 一律拦截）、`testpoint_export`（导出结果核实含预期新增测试点）。任一不过即拒写。
- **源工程只读**：所有分析与写入不改原始工程，实测前后源工程 **SHA256 0 改动**；高风险网络直接拒写并给出**中文原因**。

### 亮点二：零手写 YAML 的回板诊断与 100% 离线 HTML5/SVG 工作台

- **确定性 Spec 推断**：从真实快照自动推断电源轨、参考地、默认 50Ω 断电安全参考值，草稿需人工勾选确认才生效（`draft → confirmed`，内容变化即转 `stale`）。
- **断电电阻前置安全锁**：未录入合格对地阻值前，任何 `requires_power=true` 的测量被拦阻；两项断电检查通过后才显示 `POWER CHECKS PASS` 并解锁带电测量。
- **五类表驱动故障域收缩与信息增益推荐**：LDO / DCDC / 分压 / 负载开关 / 使能复位模板驱动；实测可将 `rail:VIN_5V → ruled_out`、`rail:3V3_LDO → suspect` 并切换下一测量建议。
- **Grounded 封闭决策空间 LLM 接入**：LLM 只在受约束的候选空间内做单步结构化决策，失败即 `abstain` 回退确定性路径；不生成坐标、不绕过门禁。
- **100% 离线工作台**：单文件 HTML5/SVG、零外链、无网络依赖，现场可直接用于排障。

### 亮点三：真正面向普通嘉立创 EDA 用户的开箱体验

- **V1.5 Studio UI V3 三标签交互式工作台**：标签 `1. 工程与体检`、`2. 投板前 · DFT 画布与交付`、`3. 回板后 · 规格与排障工作台`；交互式 CAD 板图支持滚轮缩放、拖拽平移、`适应窗口`，5 个图层开关（`顶层铜`/`底层铜`/`过孔`/`器件位号`/`覆铜区`），图元与决策表双向网络高亮。
- **零管理员 `.eext` 顶部菜单入口**：`dist/boardbringup-entry_v1.5.0.eext` 确定性构建（6 个成员、固定时间戳），在 `home`/`schematic`/`pcb` 注册 `BoardBringup` 菜单（`打开 Studio`、`投板前 DFT`、`回板排障工作台`、`安装与使用指引`、`关于 BoardBringup`），仅注册当前 Windows 用户 `boardbringup://` 协议。
- **「当前 EDA 已打开工程」只读导入**：Studio 通过 `刷新检测` 识别嘉立创 EDA 中已打开的工程并只读导入，无需手动找路径。
- **一次性 `preview-ticket` 沙盒预览**：工作台预览先换取 60 s 单次消费票据，再以独立 `sandbox="allow-scripts"` CSP 渲染，不继承宿主严格 CSP，零 token 隔离。

### 亮点四：可持续演进的 6 端口分层架构

核心能力以清晰接口解耦，后续升级无需推翻重来：

| 端口 | 职责 |
| --- | --- |
| `EDABackend` | 隔离官方 `lceda-pro` CLI 桥接、文档读写、原生 DRC/飞线/导出与后续 MCP/新版客户端适配 |
| `CircuitIR` | 显式 `schema_version` + `snapshot_id` + `evidence_ids` 的连接图、供电/信号角色、PCB 几何、探测点与实测观测分层存储 |
| `PlacementStrategy` | 注册表驱动，内置 `L0/L1/L3/L4`，预留 `L2` 过孔开窗、背面布放、受控覆铜等插槽 |
| `VerificationGate` | 可插拔叠加飞线清空、原生 DRC、测试点导出、关闭重开持久化、DFM 可选检查 |
| `DiagnosisRuleProvider` | 表驱动电路约束模板（LDO/DCDC/分压/负载开关/使能复位），持续扩充 |
| `LLMClient` | 统一单步结构化决策接口，便于未来无缝接入多模型评测 |

---

## 3. 已实证成果与诚实边界表

> 状态口径：`已实证` = 已有可复现本地执行记录；`进行中` = 部分基础已实证、端到端验收未完成。**严禁虚标完成。**

| 类别 | 已实证内容 | 状态 |
| --- | --- | --- |
| 单元与契约测试 | `python -m unittest discover -s tests` 实测 **`Ran 330 tests`，`OK`**（退出码 `0`），含 Studio 服务 29 项、CLI 适配器 44 项、`.eext` 打包 12 项等 | `已实证` |
| 前端与插件语法 | 3 处 `node -c`（`read_board.js` / `app.js` / `index.js`）通过，退出码 `0` | `已实证` |
| Edge 端到端回归 | Edge（Playwright）V3 端到端回归通过，`CONSOLE_ERRORS=[]`、`PAGE_ERRORS=[]`、`HTTP_ERRORS=[]`，源工程 SHA256 零变动 | `已实证` |
| 目标① 严格写入正例 | `BoardA_L3`（`L3`）、`BoardB_L4`（`L4` 短支路 + 丝印）均 5/5 门禁 `pass`、`delivered=true`，重开回读一致，源 SHA256 0 diff | `已实证` |
| 目标② 反例拒写 | `BoardC_Refusal` 4 类几何拒写（`NET_POUR`/`NET_KEEPOUT`/`NET_EDGE`/`NET_DENSE`，`RC=2`）+ A/B 2 项真实后端注入失败，共 **6/6 拒写且 0 泄漏副本** | `已实证` |
| 目标③ 确定性重跑 | A/B/C 三块原创工程连续 2 次在线/离线重跑，`snapshot_id` 与结论一致，源 SHA256 0 改动 | `已实证` |
| 一键演示脚本 | `scripts/run_demo.py` 完整模式在线 CLI **7 次**、`lceda-pro` 会话 **8 次**（C 板 4 网合并单次拒写并复用快照）；`--skip-eda` 离线模式均实测通过 | `已实证` |
| `.eext` 归档与协议 | `install_eext.py --no-reveal --json` 构建校验 `dist/boardbringup-entry_v1.5.0.eext`（6 成员、固定时间戳）、注册当前用户 HKCU `boardbringup://`；`launch --dry-run` 与单实例复用实测通过 | `已实证` |
| 目标④ 带电样板台架实测 | 2 块真实带电物理样板台架实测（真实万用表/示波器读数、故障域切换与下一测量建议）**尚未完成**，读数以 `docs/acceptance/live_bench_<日期>.md` 为准 | `进行中` |
| 目标⑤ 端到端演示视频 | 分镜脚本、验收记录与可复跑脚本已备齐，**演示视频尚未录制** | `进行中` |
| `.eext` 客户端菜单呈现 | 归档/协议/`launch` 已实测，但扩展在真实嘉立创 EDA 专业版内的菜单呈现需按 **设置 → 扩展 → 扩展管理器 → 加载扩展** **人工加载确认**，不声称自动完成该人工步骤 | `进行中`（人工步骤） |

---

## 4. 3 分钟本地复现指南

> 以下命令均在仓库根目录执行，均来自 `README.md` 第 10 节已实测命令。`$demoOut` 为仓库外临时输出目录。

```powershell
# 准备仓库外临时输出目录
$demoOut = Join-Path $env:TEMP "boardbringup-demo"
New-Item -ItemType Directory -Force -Path $demoOut | Out-Null

# 0) 图形化开箱入口（普通嘉立创 EDA 用户推荐）
python -m boardbringup ui            # 自动打开本地 Web Studio；仅绑定 127.0.0.1

# 0.1) 嘉立创 EDA 专业版 .eext 入口插件（确定性构建 + 注册当前用户协议）
python scripts/install_eext.py --no-reveal --json
python -m boardbringup launch --uri "boardbringup://launch?v=1&action=open" --dry-run --json

# 1) 单元与契约测试（实测 Ran 330 tests ... OK）
python -m unittest discover -s tests

# 2) 只读检查（离线/在线，均不改动源工程）
python -m boardbringup inspect examples/boards/BoardA_L3 --mode online --json

# 3) DFT 写入与交付（只在独立副本写入，5 道门禁全通过才交付）
python -m boardbringup dft apply examples/boards/BoardA_L3 --out-project "$demoOut\board_a_l3" --net 3V3_LDO --allow-levels L3 --no-prefer-reuse --json
python -m boardbringup dft apply examples/boards/BoardB_L4 --out-project "$demoOut\board_b_l4" --net VOUT_3V3 --allow-levels L3,L4 --no-prefer-reuse --json

# 4) 三态诊断与离线工作台（已在 BoardA_L3 / BoardB_L4 快照上实测）
python -m boardbringup diagnose examples/boards/BoardA_L3 --mode online --spec examples/specs/board_a_spec.yaml --json
python -m boardbringup workbench export examples/boards/BoardA_L3 --mode online --spec examples/specs/board_a_spec.yaml --out "$demoOut\workbench_board_a.html" --json

# 5) 一键复现演示（完整模式；无 EDA 时用 --skip-eda 兜底）
python scripts/run_demo.py --out-dir "$demoOut\one_shot" --stop-eda --json
python scripts/run_demo.py --skip-eda --out-dir "$demoOut\one_shot_offline" --json
```

---

## 5. 演示视频与截图回填位

> 图片尚未录制落盘，以下为结构化槽位；**回填前请勿直接取消注释**，取消注释前先确认 `docs/demo/images/` 下文件已存在，避免破图。槽位细节见 `docs/demo/media_checklist.md`。

| 槽位 | 文件名 | 展示内容 | 回填状态 |
| --- | --- | --- | --- |
| 1 | `docs/demo/images/01_eda_eext_menu.png` | 嘉立创 EDA 顶部 `BoardBringup` 菜单（人工加载 `.eext` 后） | 待回填 |
| 2 | `docs/demo/images/02_studio_inspect_and_sessions.png` | Studio 标签 1 只读体检与 `lceda-pro` 状态徽标 | 待回填 |
| 3 | `docs/demo/images/03_studio_dft_canvas.png` | Studio 标签 2 交互式 CAD 画布、5 图层开关、双向高亮与筛选 | 待回填 |
| 4 | `docs/demo/images/04_dft_gates_and_refusal.png` | `BoardA_L3` 5 门禁全绿 + `BoardC_Refusal` 中文拒写原因 | 待回填 |
| 5 | `docs/demo/images/05_studio_spec_and_preview.png` | Studio 标签 3 零 YAML Spec 确认 + 离线工作台沙盒预览与故障域收敛 | 待回填 |
| 6 | `docs/demo/images/06_eda_delivery_testpoint.png` | EDA 交付副本新增原生 `TEST` 焊盘 / `L4` 短支路与 `TopSilkscreen` 丝印 | 待回填 |

**演示视频回填位**：`demo_video_url: <在此粘贴演示视频链接>`

截图取消注释模板（本文位于 `docs/demo/` 下，相对路径使用 `images/...`；确认 `docs/demo/images/` 下文件存在后再取消注释）：

```markdown
<!-- 槽位 1（确认 docs/demo/images/01_eda_eext_menu.png 存在后再取消注释）
![嘉立创 EDA 顶部 BoardBringup 菜单](images/01_eda_eext_menu.png)
-->
<!-- 槽位 2 ![Studio 标签 1 只读体检](images/02_studio_inspect_and_sessions.png) -->
<!-- 槽位 3 ![Studio 标签 2 交互式 CAD 画布](images/03_studio_dft_canvas.png) -->
<!-- 槽位 4 ![5 道门禁与中文拒写原因](images/04_dft_gates_and_refusal.png) -->
<!-- 槽位 5 ![Studio 标签 3 Spec 确认与沙盒预览](images/05_studio_spec_and_preview.png) -->
<!-- 槽位 6 ![EDA 交付副本原生 TEST 焊盘与丝印](images/06_eda_delivery_testpoint.png) -->
```

---

## 6. 仓库与开源协议信息

- **开源协议**：MIT（见仓库根目录 `LICENSE`）。
- **原创与脱敏合规声明**：仓库内代码、测试与文档均为原创或具有清晰开源许可；实测使用的三块样板为**原创脱敏样板**（`BoardA_L3` / `BoardB_L4` / `BoardC_Refusal`），不含任何未授权外部私有工程，不含个人用户名、个人本机绝对路径或密钥/token。
- **源工程只读**：全部自动分析与写入均在独立副本完成，实测前后源工程 SHA256 0 改动。
- **诚实标注**：所有结果按「实测通过 / 安全拒绝 / 未覆盖」诚实标注；目标 ④⑤ 与 `.eext` 人工加载步骤均如实标注为 `进行中`，不虚标完成。

> 欢迎评审在本地按第 4 节命令 3 分钟复现核心闭环；完整分镜与截图采集清单见 `docs/demo/demo_script.md` 与 `docs/demo/media_checklist.md`。
