# BoardBringup 端到端演示录屏分镜脚本（V1.5 · 完整版 3–5 分钟）

> 定位：作为参赛提交（`#嘉立创EDA AI生态热身赛`）的**主演示分镜脚本**，用一段可复现的录屏把「投板前受控 DFT → 安全拒写 → 零 YAML 回板诊断 → 离线工作台现场交互 → 一键复跑」串成完整故事；同一脚本附 **2 分钟评委快览剪辑标记**（各镜段中以【快览必留】标注）。
> 录制原则：所有数字来自当次真实执行；不剪辑掉失败与拒写；画面中不出现私有板名、个人用户名、个人本机绝对路径或密钥。
> 路径约定：命令一律在仓库根目录执行；输出目录统一用 `$demoOut` 占位（例如 `$demoOut = Join-Path $env:TEMP "boardbringup-demo"`，仓库外临时目录），只引用仓库相对路径（`examples/boards/...`、`examples/specs/...`）。

---

## 0. 录制前检查清单

| 检查项 | 要求 | 确认 |
| --- | --- | --- |
| 工作区干净 | `git status --short` 无非预期改动；仓库内无未跟踪的本地日志目录（如 `_runs/`、`test-*.log`、`debug.log` 等临时产物先清理或忽略），`docs/demo` 下无临时录屏文件 | `[ ]` |
| 只读源码 | `examples/boards/` 下三块样板不得被修改；录制**开始前与结束后各记一次 SHA256**（见下方命令），用于“源工程 SHA256 零改动”口播 | `[ ]` |
| 环境就绪 | `python -m boardbringup doctor --json` 能发现 `lceda-pro`（离线段落可用 `--skip-eda` 兜底） | `[ ]` |
| 会话清理 | 录制前执行 `lceda-pro stop`，避免旧会话占用工程文件 | `[ ]` |
| `.eext` 人工加载已确认 | 已双击 `安装EDA插件.bat` 或运行 `python scripts/install_eext.py --no-reveal --json` 构建 `.eext`；并已在嘉立创 EDA 专业版按 **设置 → 扩展 → 扩展管理器 → 加载扩展** 人工加载 `dist/boardbringup-entry_v1.5.0.eext`，确认顶部出现 `BoardBringup` 菜单（此步骤为人工加载，脚本不自动完成） | `[ ]` |
| 电源安全 | 可调限流电源 **输出 OFF**、限流值已按板卡设定、探头与线束无短路 | `[ ]` |
| 桌面隐私 | 关闭聊天软件、通知、含个人信息的文件夹窗口与浏览器标签 | `[ ]` |
| 画面设置 | 分辨率 `1920×1080`；**Studio 浏览器缩放 `100%`**（按 `Ctrl+0`）；嘉立创 EDA 缩放到能看清 `TEST` 焊盘与丝印 | `[ ]` |
| 输出目录 | 使用仓库外临时目录或 `$demoOut`，录制后清理，不落仓库 | `[ ]` |
| 解说稿 | 每段时间轴与命令已对齐，字幕不出现个人绝对路径 | `[ ]` |

**录制前后源工程 SHA256 指纹命令（可直接复制）**

```powershell
# 录制前
$demoOut = Join-Path $env:TEMP "boardbringup-demo"
New-Item -ItemType Directory -Force -Path $demoOut | Out-Null
Get-ChildItem examples/boards -Recurse -File | Sort-Object FullName |
  ForEach-Object { "$($_.FullName)  $((Get-FileHash $_.FullName -Algorithm SHA256).Hash)" } |
  Tee-Object -FilePath "$demoOut\sha256_before.txt"

# 录制结束后重跑一次，写入 sha256_after.txt，并逐行对比
Get-ChildItem examples/boards -Recurse -File | Sort-Object FullName |
  ForEach-Object { "$($_.FullName)  $((Get-FileHash $_.FullName -Algorithm SHA256).Hash)" } |
  Tee-Object -FilePath "$demoOut\sha256_after.txt"
Compare-Object (Get-Content "$demoOut\sha256_before.txt") (Get-Content "$demoOut\sha256_after.txt")
```

> 恢复窗口缩放：录制结束或中途切回 EDA/浏览器后，统一按 `Ctrl+0` 恢复 100%，避免下一段画面过小或过大。

---

## 1. 时间轴总览

全流程组织为 **6 个连贯镜段**（其中镜段 4 与 5 合计覆盖原 `2:30–3:35` 的 Phase 3 闭环）：

| 镜段 | 时间段 | 主题 | 对应目标 | 【快览必留】画面要点 |
| --- | --- | --- | --- | --- |
| 1 | `0:00–0:35` | 开场定位 + `.eext` 一键安装与 EDA 顶部 `BoardBringup` 菜单唤起 | 总体 / V1.5 | `.eext` 安装 JSON、`launch --dry-run`、EDA 顶部 `BoardBringup` 菜单展开 |
| 2 | `0:35–1:30` | Studio UI V3 标签 1+2：只读导入体检 + 交互式 CAD 板图与 DFT 规划 | ① / V1.5 | 标签 1 `只读体检当前工程`、标签 2 画布缩放/图层开关/双向高亮 |
| 3 | `1:30–2:30` | Phase 2 正反例实证：A/B 五门禁交付 + C 板四类几何拒写 | ①②③ | `BoardA_L3` 5 道门禁全绿卡片、`BoardC_Refusal` 中文拒写原因 |
| 4 | `2:30–3:05` | Studio 标签 3「零 YAML Spec 推断确认」 | ④（软件侧） | `自动推断 Spec 草稿` → 勾选确认 → `确认生效 Spec` |
| 5 | `3:05–3:35` | 离线工作台沙盒预览与三态诊断 | ④（软件侧） | `在下方隔离预览`、断电锁拦阻 → 解锁 → 故障域收敛 |
| 6 | `3:35–4:15` | 一键复跑与诚实边界 | ①–⑤ | `run_demo.py` 汇总 `ok=true`、`source_sha256_unchanged=true` |

> 剪辑说明：`2 分钟评委快览版` 取镜段 1（裁到 0:00–0:20）＋ 镜段 3 全部 ＋ 镜段 5 的断电锁与故障域收敛 ＋ 镜段 6 结论，合计约 2 分钟；其余镜段供完整版评审回看。

---

## 2. 分段脚本

### 2.1 `0:00–0:35` 开场定位 + `.eext` 一键安装与 EDA 顶部菜单唤起

**画面（【快览必留】取 0:00–0:20）**

1. 展示仓库根目录，口播一句话定位：面向低压直流板卡的「投板前受控 DFT + 回板交互式首次上电故障域排障」AI Agent。
2. 双击 `安装EDA插件.bat`（或运行下方 `install_eext.py`），终端显示 `.eext` 路径、SHA256、6 个成员与 `protocol_registered=true`。
3. 运行 `launch --dry-run`，展示 `mode=cold_dry_run`、`uri_valid=true`（不打开浏览器、不启动新实例）。
4. 切到嘉立创 EDA 专业版，展开顶部 `BoardBringup` 菜单，展示五项：`打开 Studio`、`投板前 DFT`、`回板排障工作台`、`安装与使用指引`、`关于 BoardBringup`（**须在按“设置 → 扩展 → 扩展管理器 → 加载扩展”人工加载 `.eext` 后录制**）。
5. 无 EDA 环境的兜底画面：双击 `启动BoardBringup.bat`，或运行 `python -m boardbringup ui`（自动打开本地 Web Studio，仅绑定 127.0.0.1）。

**PowerShell（可直接复制）**

```powershell
python scripts/install_eext.py --no-reveal --json
python -m boardbringup launch --uri "boardbringup://launch?v=1&action=open" --dry-run --json

# 无 EDA 时的图形化入口（二选一）
python -m boardbringup ui
```

**预期画面要点**

- `install_eext.py --json`：`dist/boardbringup-entry_v1.5.0.eext`，6 个成员、固定时间戳、SHA256 可复核、`protocol_registered=true`（仅当前 Windows 用户 HKCU）。
- `launch --dry-run`：`mode=cold_dry_run`、`uri_valid=true`，退出码 `0`，未打开浏览器。
- EDA 顶部三处菜单（`home` / `schematic` / `pcb`）均为 `BoardBringup`，子项逐字如上。
- 口播边界：**扩展在真实 EDA 内的菜单呈现需人工加载确认，本演示已在检查清单中人工完成该步骤，脚本不声称自动加载。**

---

### 2.2 `0:35–1:30` Studio UI V3 标签 1+2：只读导入体检 + 交互式 CAD 板图与 DFT 规划

**画面（【快览必留】取标签 2 画布缩放与图层开关）**

1. 打开 Studio（`python -m boardbringup ui`），落在标签 `1. 工程与体检`。
2. 通过「嘉立创 EDA 中已打开的工程」旁的 `刷新检测` 选中已打开工程做只读导入；或使用内置样板，或用 `选择 .eprj3 工程文件夹` / `选择 .eprj3/.eprj2 文件` / `打开最近工程`。
3. 读取模式选 `自动：在线优先，失败回退离线`（讲解另有 `在线：完整快照，允许写入`、`离线：仅只读分析，写入须在线模式`），点击主按钮 `只读体检当前工程`，展示体检摘要（`snapshot_id`、网络/焊盘统计）。
4. 切到标签 `2. 投板前 · DFT 画布与交付`：展示交互式 CAD 板图，用滚轮缩放、拖拽平移、点 `适应窗口`；手动逐个切换 5 个图层开关：`顶层铜`、`底层铜`、`过孔`、`器件位号`、`覆铜区`。
5. 点选图元与决策表行，展示**双向网络高亮**；点规划预设 `仅电源轨补原生 TEST（推荐打样前）`，再用逐网络决策筛选 `全部` / `电源轨` / `需补点(L3/L4)` / `仅复用(L0/L1)` 与搜索框定位网络。
6. 触发 `生成 / 刷新 DFT 规划`，展开多告警折叠区，示范中文解释。

**PowerShell（可直接复制）**

```powershell
python -m boardbringup ui            # 自动打开浏览器；仅绑定 127.0.0.1
# 或用内置样板/在线工程在界面中完成只读体检与 DFT 规划
```

**预期画面要点**

- 标签 1 主按钮为 `只读体检当前工程`；三种读取模式文案与界面逐字一致。
- 标签 2 预设按钮为 `仅电源轨补原生 TEST（推荐打样前）`；筛选分类为 `全部` / `电源轨` / `需补点(L3/L4)` / `仅复用(L0/L1)` + 搜索框。
- 图层开关 5 项与“双向网络高亮”可见；体检前后源工程 SHA256 零变动（切回终端展示 `Compare-Object` 无输出）。

---

### 2.3 `1:30–2:30` Phase 2 正反例实证：A/B 五门禁交付 + C 板四类几何拒写

**画面（【快览必留】整段保留）**

1. **Studio 正例**：在标签 2 对 `BoardA_L3` 点击 `在独立副本补点并验证`，演示 `异步任务门禁` 5 道 Fail-Closed 门禁进度卡片依次转绿：`explicit_save`、`reopen_readback`、`ratline_zero`、`detailed_drc`、`testpoint_export`；展示 `在资源管理器定位副本` 与 `使用该交付副本建立回板工作台`。
2. **CLI 正例（B 板）**：运行下方 B 板 strict `L4` 命令，终端指出 `status=delivered`、`delivered=true`、`selected_level=L4` 与 5/5 门禁 `pass`；切到嘉立创 EDA 打开交付副本，展示新增原生 `TEST` 焊盘、单条短支路与 `TopSilkscreen` 丝印。
3. **反例（C 板）**：Studio 中切换到 `BoardC_Refusal` 展示中文 `拒写原因（中文解释）`；再用 CLI 以**一次性合并单次** `dft apply` 传入 4 个高风险网络（`NET_POUR` / `NET_KEEPOUT` / `NET_EDGE` / `NET_DENSE`），确认合并调用返回 `RC=2`、`status=refused`、`delivered=false`、目标目录不存在（0 泄漏副本），并解析返回的 JSON 逐条核验 `plan.decisions` 为空且 `plan.refusals` 包含全部 4 个网络及各自预期拒写原因码。
4. 回到终端，重算 C 板整树 SHA256 与录制前一致，口播 Fail-Closed：宁可拒写也不产出半成品副本。

**PowerShell（可直接复制）**

```powershell
# A 板：严格 L3，目标网络 3V3_LDO（Studio 亦可直接演示）
python -m boardbringup dft apply examples/boards/BoardA_L3 `
  --out-project "$demoOut\board_a_l3" `
  --net 3V3_LDO `
  --allow-levels L3 `
  --no-prefer-reuse `
  --json

# B 板：严格 L4（短支路 + 丝印），目标网络 VOUT_3V3
python -m boardbringup dft apply examples/boards/BoardB_L4 `
  --out-project "$demoOut\board_b_l4" `
  --net VOUT_3V3 `
  --allow-levels L3,L4 `
  --no-prefer-reuse `
  --json

# C 板：4 类高风险网络合并为单次 dft apply，校验合并调用 RC=2 并逐条核验 plan.refusals
$refusalRaw = python -m boardbringup dft apply examples/boards/BoardC_Refusal `
  --out-project "$demoOut\refusal_merged" `
  --net NET_POUR --net NET_KEEPOUT --net NET_EDGE --net NET_DENSE `
  --allow-levels L3,L4 `
  --no-prefer-reuse `
  --json
if ($LASTEXITCODE -ne 2) { throw "预期安全拒写 RC=2，实际 RC=$LASTEXITCODE" }
if (Test-Path "$demoOut\refusal_merged") { throw "拒写后不应产出目标目录" }
$refusalJson = $refusalRaw | ConvertFrom-Json
if ($refusalJson.status -ne "refused" -or $refusalJson.delivered -ne $false -or $refusalJson.plan.decisions.Count -ne 0) {
  throw "合并拒写外层契约不符"
}
$expected = @{
  NET_POUR    = "POUR_COLLISION"
  NET_KEEPOUT = "KEEPOUT_OR_FILL_COLLISION"
  NET_EDGE    = "KEEPOUT_OR_FILL_COLLISION"
  NET_DENSE   = "FOREIGN_COPPER_COLLISION"
}
foreach ($net in $expected.Keys) {
  $hit = @($refusalJson.plan.refusals | Where-Object { $_.net_name -eq $net })
  if ($hit.Count -ne 1 -or $hit[0].reason_code -ne $expected[$net]) {
    throw "拒写校验失败：$net 预期 $($expected[$net])，实际 $($hit[0].reason_code)"
  }
  if ($net -eq "NET_EDGE" -and ($hit[0].detail_codes -notcontains "OUTLINE_OR_CLEARANCE_COLLISION")) {
    throw "NET_EDGE 缺少 detail_codes: OUTLINE_OR_CLEARANCE_COLLISION"
  }
}
$refusalJson.plan.refusals | Select-Object net_name, reason_code, detail_codes | Format-Table -AutoSize
```

**预期画面要点**

| 板卡 | `status` | `delivered` | `selected_level` | 门禁 |
| --- | --- | --- | --- | --- |
| `BoardA_L3` | `delivered` | `true` | `L3` | 5/5 `pass` |
| `BoardB_L4` | `delivered` | `true` | `L4` | 5/5 `pass` |
| `BoardC_Refusal` | `refused` | `false` | — | 合并调用 `RC=2`，4 网 `plan.refusals` 逐条核验拒写、0 泄漏副本 |

- 五门禁名称逐字：`explicit_save`、`reopen_readback`、`ratline_zero`、`detailed_drc`、`testpoint_export`。
- 四类拒写原因码：`NET_POUR` → `POUR_COLLISION`（同网满铺）、`NET_KEEPOUT` → `KEEPOUT_OR_FILL_COLLISION`（禁布相交）、`NET_EDGE` → 主因 `KEEPOUT_OR_FILL_COLLISION`、`detail_codes` 含 `OUTLINE_OR_CLEARANCE_COLLISION`（板框越界）、`NET_DENSE` → `FOREIGN_COPPER_COLLISION`（异网冲突）。

---

### 2.4 `2:30–3:05` Studio 标签 3「零 YAML Spec 推断确认」

**画面（【快览必留】取推断与勾选确认）**

1. 切到标签 `3. 回板后 · 规格与排障工作台`，点击 `自动推断 Spec 草稿`，展示电源轨表格（网络名/角色/标称电压/容差/断电最小阻值/参考地/纳入检查/排除原因）。
2. 逐行核对参考地与默认 50Ω 断电安全参考值，勾选 `我已核对所有电源轨、参考地及默认 50Ω 断电安全参考值`，再点 `确认生效 Spec`。
3. 口播：零手写 YAML，草稿需显式确认才生效；任一内容或覆盖清单变化即转回待确认。

**PowerShell（可直接复制）**

> 该镜段主要在 Studio 界面内完成；等价 CLI 三态诊断脚本见镜段 2.5。

**预期画面要点**

- 按钮逐字：`自动推断 Spec 草稿`、`确认生效 Spec`。
- 勾选框逐字：`我已核对所有电源轨、参考地及默认 50Ω 断电安全参考值`。
- 表格列含“参考地”“断电最小阻值 Ω”“纳入检查”“排除原因”。

---

### 2.5 `3:05–3:35` 离线工作台沙盒预览与三态诊断

**画面（【快览必留】取断电锁 → 解锁 → 故障域收敛）**

1. 点 `导出离线 HTML 工作台`，用 `定位 HTML 文件` / `下载离线 HTML`，再点 `在下方隔离预览` 在 Studio 内嵌入预览（说明：预览先取一次性 `preview-ticket`，再以独立 `sandbox="allow-scripts"` CSP 渲染，不继承宿主严格 CSP，零 token 隔离）。
2. 在预览中先演示**断电安全锁**：未录阻值时任何 `requires_power=true` 的测量被拦阻。
3. 依次录入 `VIN_5V` 对地 `1500 Ω`、`3V3_LDO` 对地 `1200 Ω`，两项完成后门禁徽标切换为 `POWER CHECKS PASS`，解锁可录入电压。
4. 录入欠压观测 `VIN_5V≈5.02 V`、`3V3_LDO≈0.12 V`，故障域收敛：`rail:VIN_5V` → `ruled_out`、`rail:3V3_LDO` → `suspect`，推荐测量同步切换。
5. 画面角落保留 CLI 三态 `diagnose` 可复现脚本（下方），口播工作台单文件、零外链、无网络依赖。

**PowerShell（可直接复制，可复现三态）**

```powershell
$specA = "examples/specs/board_a_spec.yaml"

# 状态 1：无观测，断电安全门禁锁定
python -m boardbringup diagnose examples/boards/BoardA_L3 --mode online --spec $specA --json

# 状态 2：断电电阻观测（解锁前置安全门禁）
@'
{
  "schema_version": "1.0",
  "observations": [
    {"kind": "resistance", "value": 1500, "unit": "ohm", "net_names": ["VIN_5V", "GND"]},
    {"kind": "resistance", "value": 1200, "unit": "ohm", "net_names": ["3V3_LDO", "GND"]}
  ]
}
'@ | Set-Content -Path "$demoOut\obs_2.json" -Encoding utf8
python -m boardbringup diagnose examples/boards/BoardA_L3 --mode online --spec $specA `
  --observations "$demoOut\obs_2.json" --json

# 状态 3：上电后 3V3_LDO 欠压，故障域收敛
@'
{
  "schema_version": "1.0",
  "observations": [
    {"kind": "resistance", "value": 1500, "unit": "ohm", "net_names": ["VIN_5V", "GND"]},
    {"kind": "resistance", "value": 1200, "unit": "ohm", "net_names": ["3V3_LDO", "GND"]},
    {"kind": "voltage", "value": 5.02, "unit": "V", "net_names": ["VIN_5V", "GND"]},
    {"kind": "voltage", "value": 0.12, "unit": "V", "net_names": ["3V3_LDO", "GND"]}
  ]
}
'@ | Set-Content -Path "$demoOut\obs_3.json" -Encoding utf8
python -m boardbringup diagnose examples/boards/BoardA_L3 --mode online --spec $specA `
  --observations "$demoOut\obs_3.json" --json

# 导出离线工作台（不预置观测，便于现场演示断电锁）
python -m boardbringup workbench export examples/boards/BoardA_L3 --mode online --spec $specA `
  --out "$demoOut\workbench_board_a.html" --json
```

**预期画面要点**

- 三态依次为：`power_safe_to_energize=false`（全 `candidate`）→ 电阻解锁（`POWER CHECKS PASS`）→ `rail:VIN_5V=ruled_out`、`rail:3V3_LDO=suspect`，`recommended_option` 随之切换。
- 预览面板经一次性 `preview-ticket` + 独立 `sandbox="allow-scripts"` CSP 渲染，画面无外链请求。

---

### 2.6 `3:35–4:15` 一键复跑与诚实边界

**画面（【快览必留】取最终 JSON 结论）**

1. 运行完整模式一键复跑脚本，展示最终 JSON：`ok=true`、`source_sha256_unchanged=true`，三态诊断与工作台产物汇总；口播在线 CLI 调用 **7 次**、`lceda-pro` 会话 **8 次**（`BoardC_Refusal` 4 网合并单次拒写并复用已落盘快照）。
2. 若现场无 EDA，演示 `--skip-eda` 离线兜底，同等产物、模式标注 `skip-eda`。
3. 快速回放时间轴：目标 ① 五门禁 → ② 六项拒写 → ③ 确定性重跑 → ④ 软件侧三态诊断与工作台 → ⑤ 录屏与验收记录。
4. **诚实边界口播**：当前目标 ①②③ 已实证，④ 实体带电样板台架读数以 `docs/acceptance/live_bench_<日期>.md` 为准（当前为 `进行中`，不编造万用表读数），⑤ 演示视频录制为 `进行中`。

**PowerShell（可直接复制）**

```powershell
# 有 lceda-pro 的完整演示
python scripts/run_demo.py --out-dir "$demoOut\one_shot" --stop-eda --json

# 无 EDA 环境的离线兜底（仅跳过在线写入门禁）
python scripts/run_demo.py --skip-eda --out-dir "$demoOut\one_shot_offline" --json
```

**预期画面要点**

- 完整模式：`doctor` 可用，A/B 五门禁通过，C 板 4 网合并拒写，三态诊断与工作台 HTML 生成，`source_sha256_unchanged=true`。
- 离线模式：`mode: "skip-eda"`，同样生成 `workbench_board_a.html` 与 `workbench_board_b.html`。
- 两种模式都必须 `source_sha256_unchanged: true`，否则视频结论作废并现场排查。

---

## 3. 录屏与剪辑规范

1. **一镜到底优先**：每段命令连续执行，不拼接伪造输出；确需加速时只加速等待，不剪掉错误行与拒写行。
2. **字幕只写结论**：不把含个人绝对路径的终端整屏放上字幕；需要引用路径时改用仓库相对路径或 `$demoOut`。
3. **拒绝画面不消音**：`RC=2`、`refused`、`delivered=false` 必须保留并口播解释。
4. **安全提示常驻**：涉及上电时画面角落保留“限流已设定 / 断电先于上电”提示。
5. **时长控制**：完整版 3–5 分钟；若超时，优先压缩环境检查与 EDA 展示，不压缩拒写、Spec 确认与工作台三态交互。
6. **收尾清理**：删除 `$demoOut` 下临时产物与录屏中间文件；仓库内只保留本脚本、`submission_post.md`、`media_checklist.md` 与验收记录。

### 3.1 2 分钟快览版必留镜头表

| 镜段 | 必留镜头 | 时长占比建议 |
| --- | --- | --- |
| 1 | `.eext` 安装 JSON + EDA 顶部 `BoardBringup` 菜单展开 | ~20 s |
| 3 | `BoardA_L3` 5 道门禁全绿卡片 + `BoardC_Refusal` 中文拒写原因 | ~50 s |
| 5 | 断电锁拦阻 → 录入阻值解锁 `POWER CHECKS PASS` → `rail:VIN_5V=ruled_out` / `rail:3V3_LDO=suspect` | ~35 s |
| 6 | `run_demo.py` 最终 JSON `ok=true`、`source_sha256_unchanged=true` + 诚实边界口播 | ~15 s |

> 快览版不牺牲“正例 + 反例 + 安全锁 + 收敛”四类关键证据；若必须再压缩，优先缩短镜段 1 的 `.bat` 双击与镜段 2 的画布漫游。

---

## 4. 失败兜底与重录判定

| 现象 | 处理 | 是否重录 |
| --- | --- | --- |
| `doctor` 找不到 `lceda-pro` | 改用 `--skip-eda` 录离线段，并明确说明未在线实证 | 在线段需补录 |
| EDA 顶部无 `BoardBringup` 菜单 | 按“设置 → 扩展 → 扩展管理器 → 加载扩展”人工加载 `.eext` 后重试；不得声称自动加载 | 是（若无法加载） |
| `dft apply` 门禁失败 | 停止录制，保留完整错误输出并排查；不得剪辑成通过 | 是 |
| 拒写返回码不是 `2` | 视为契约异常，保留现场并排查 | 是 |
| `snapshot_id` 与观测文件不一致 | 重新生成观测文件，禁止手改 `snapshot_id` 蒙混 | 是 |
| 隔离预览空白 / 样式异常 | 确认经 `在下方隔离预览`（一次性 `preview-ticket` + `sandbox="allow-scripts"` CSP）；换浏览器版本或 `Ctrl+0` 重试 | 否 |
| 源工程 SHA256 变化 | 立即停止，排查是否有写入落到源目录 | 是 |
| 画面出现个人信息（用户名/个人绝对路径/私有板名） | 裁切或重录该段 | 是 |
| 视频被误标为“已完成目标 ④⑤” | 立即更正口播与字幕，重申 ④⑤ 为 `进行中` | 是 |

---

## 5. 交付清单（与 `docs/demo/media_checklist.md` 编号对应）

- [ ] 成片 1 段完整版（3–5 分钟，覆盖镜段 1–6）＋ 1 段 2 分钟快览剪辑。
- [ ] 截图槽位 1：`docs/demo/images/01_eda_eext_menu.png`（EDA 顶部 `BoardBringup` 菜单，人工加载后）。
- [ ] 截图槽位 2：`docs/demo/images/02_studio_inspect_and_sessions.png`（标签 1 只读体检与 `lceda-pro` 状态）。
- [ ] 截图槽位 3：`docs/demo/images/03_studio_dft_canvas.png`（标签 2 交互式 CAD 画布、5 图层开关、双向高亮与筛选）。
- [ ] 截图槽位 4：`docs/demo/images/04_dft_gates_and_refusal.png`（`BoardA_L3` 5 门禁全绿 + `BoardC_Refusal` 中文拒写原因）。
- [ ] 截图槽位 5：`docs/demo/images/05_studio_spec_and_preview.png`（标签 3 零 YAML Spec 确认表 + 离线工作台沙盒预览与故障域收敛）。
- [ ] 截图槽位 6：`docs/demo/images/06_eda_delivery_testpoint.png`（EDA 交付副本的新增原生 `TEST` 焊盘 / `L4` 短支路与 `TopSilkscreen` 丝印）。
- [ ] 完整模式 `run_demo.py --json` 输出留档；若用离线兜底，另附说明。
- [ ] C 板四类拒写输出与前后 SHA256 对比截图。
- [ ] 物理样板实测记录指向 `docs/acceptance/live_bench_<日期>.md`（未实测则明确写“未执行”，目标 ④ 保持 `进行中`）。
