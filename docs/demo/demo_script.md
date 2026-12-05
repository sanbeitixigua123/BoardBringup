# BoardBringup 端到端演示视频脚本（2–4 分钟）

> 目标：用一段可复现的录制，把量化目标 ①–④ 串成完整故事：**Phase 2 五门禁交付 → 安全拒写 → Phase 3 三态诊断 → 离线工作台现场交互 → 一键复跑**。
> 录制原则：所有数字来自当次真实执行；不剪辑掉失败与拒写；画面中不出现私有板名、用户名、个人 Windows 绝对路径或密钥。
> 路径约定：命令一律在仓库根目录执行，只引用仓库相对路径（`examples/boards/...`、`examples/specs/...`）。

---

## 0. 录制前检查清单

| 检查项 | 要求 | 确认 |
| --- | --- | --- |
| 工作区干净 | `git status --short` 无非预期改动；`docs/demo` 下无临时录屏文件 | `[ ]` |
| 只读源码 | `examples/boards/` 下三块样板不得被修改；录制前后各记一次 SHA256 | `[ ]` |
| 环境就绪 | `python -m boardbringup doctor --json` 能发现 `lceda-pro`（离线段落可用 `--skip-eda` 兜底） | `[ ]` |
| 会话清理 | 录制前执行 `lceda-pro stop`，避免旧会话占用工程文件 | `[ ]` |
| 电源安全 | 可调限流电源 **输出 OFF**、限流值已按板卡设定、探头与线束无短路 | `[ ]` |
| 桌面隐私 | 关闭聊天软件、通知、含个人信息的文件夹窗口与浏览器标签 | `[ ]` |
| 画面设置 | 分辨率 `1920×1080`，浏览器缩放 `100%`，嘉立创 EDA 缩放到能看清 `TEST` 焊盘与丝印 | `[ ]` |
| 输出目录 | 使用仓库外临时目录或 `demo_out/`，录制后清理 | `[ ]` |
| 解说稿 | 每段时间轴与命令已对齐，字幕不出现绝对路径 | `[ ]` |

> 恢复窗口缩放：录制结束或中途切回 EDA/浏览器后，统一按 `Ctrl+0` 恢复 100%，避免下一段画面过小或过大。

---

## 1. 时间轴总览

| 时间段 | 主题 | 对应目标 | 画面要点 |
| --- | --- | --- | --- |
| `0:00–0:30` | 项目定位与环境检查 | 总体 | 仓库结构、`doctor`、`inspect` 输出 `snapshot_id` |
| `0:30–1:30` | Phase 2：`BoardA_L3` 的 `L3` 与 `BoardB_L4` 的 `L4` 五门禁交付 | ① | 两条 `dft apply` 返回 `delivered=true`、5 道门禁 `pass`；嘉立创 EDA 中展示新增 `TEST` 焊盘与丝印 |
| `1:30–2:15` | `BoardC_Refusal` 四类几何拒写 + SHA256 零改动 | ②③ | 四个网络均 `RC=2`、`refused`、无输出目录；前后哈希一致 |
| `2:15–3:30` | Phase 3 三态 `diagnose` + 工作台现场交互 | ④ | 断电锁拦阻 → 录入阻值解锁 → 电压故障域收敛与建议切换 |
| `3:30–4:00` | 总结与一键复跑 | ①–④ | `run_demo.py` 汇总 `ok=true`、`source_sha256_unchanged=true` |

---

## 2. 分段脚本

### 2.1 `0:00–0:30` 项目定位与环境检查

**画面**

1. 展示仓库根目录与 `src/boardbringup`、`examples/boards`、`docs/acceptance` 三处结构。
2. 终端执行 `doctor` 与一次在线 `inspect`，高亮 `snapshot_id`、网络/焊盘统计。
3. 口播：这是“投板前 DFT 复用/补点 + 回板焊接指引与首次上电故障域排障”的闭环 Agent。

**PowerShell（可直接复制）**

```powershell
Set-Location <仓库根目录>
python -m boardbringup doctor --json
python -m boardbringup inspect examples/boards/BoardA_L3 --mode online --json
```

**预期画面要点**

- `doctor`：`available: true`，显示 `lceda-pro` 版本。
- `inspect`：`board_name` 为 `BoardA_L3`，`snapshot_id` 稳定；后续观测文件必须绑定同一 `snapshot_id`。
- 若现场没有 `lceda-pro`：把 `--mode online` 改为 `--mode offline`，并说明“离线只读解析，不替代在线实证”。

---

### 2.2 `0:30–1:30` Phase 2：A 板 `L3`、B 板 `L4` 五门禁交付

**画面**

1. 执行 A 板严格 `L3` 写入与 B 板严格 `L4` 写入。
2. 终端逐行指出 `status=delivered`、`delivered=true`、`selected_level`、以及 5 道门禁：
   `explicit_save`、`reopen_readback`、`ratline_zero`、`detailed_drc`、`testpoint_export` 全部 `pass`。
3. 切换到嘉立创 EDA，打开输出副本：
   - 展示 A 板新增的原生 `TEST` 焊盘与所在网络；
   - 展示 B 板新增的 `TEST` 焊盘、单条短支路与 `TopSilkscreen` 丝印文字；
   - 说明所有写操作都发生在独立副本，源工程只读。
4. 口播：`L4` 采用 `--allow-levels L3,L4`，让规划器在“短支路补点”与“同层连通端点补点”之间安全选择，命中 `L4`。

**PowerShell（可直接复制）**

```powershell
$demoOut = Join-Path $env:TEMP "boardbringup-demo"
New-Item -ItemType Directory -Force -Path $demoOut | Out-Null

# A 板：严格 L3，目标网络 3V3_LDO
python -m boardbringup dft apply examples/boards/BoardA_L3 `
  --out-project "$demoOut\board_a_l3" `
  --net 3V3_LDO `
  --allow-levels L3 `
  --no-prefer-reuse `
  --json

# B 板：严格 L4，目标网络 VOUT_3V3
python -m boardbringup dft apply examples/boards/BoardB_L4 `
  --out-project "$demoOut\board_b_l4" `
  --net VOUT_3V3 `
  --allow-levels L3,L4 `
  --no-prefer-reuse `
  --json
```

**预期画面要点**

| 板卡 | `status` | `delivered` | `selected_level` | 五门禁 |
| --- | --- | --- | --- | --- |
| `BoardA_L3` | `delivered` | `true` | `L3` | 5/5 `pass` |
| `BoardB_L4` | `delivered` | `true` | `L4` | 5/5 `pass` |

**嘉立创 EDA 展示步骤（口播 + 鼠标）**

1. 在 EDA 中打开 `$demoOut\board_a_l3` 下的 `.eprj3` 副本（用资源管理器定位，不显示完整个人路径）。
2. 放大到目标网络，指出新增原生 `TEST` 焊盘；再打开 B 板副本，指出 `TEST` 焊盘、短支路与丝印。
3. 回到终端，强调“源工程 SHA256 未变”，为下一段拒写做对照。

---

### 2.3 `1:30–2:15` `BoardC_Refusal` 四类几何拒写 + `SHA256` 零改动

**画面**

1. 先记录 `BoardC_Refusal` 的整树 SHA256，再依次对四个高风险网络执行 `dft apply`。
2. 每个网络都显示 `RC=2`、`status=refused`、`delivered=false`，且目标目录不存在。
3. 再算一次 SHA256，前后完全一致；口播四类边界：同网满铺、禁布相交、板框越界、异网冲突。
4. 强调 Fail-Closed：宁可拒写，也不产出半成品副本。

**PowerShell（可直接复制）**

```powershell
# 记录拒写前整树指纹
$before = Get-ChildItem examples/boards/BoardC_Refusal -Recurse -File |
  Sort-Object FullName |
  ForEach-Object { (Get-FileHash $_.FullName -Algorithm SHA256).Hash }

$nets = "NET_POUR", "NET_KEEPOUT", "NET_EDGE", "NET_DENSE"
foreach ($net in $nets) {
  $out = "$demoOut\refusal_$($net.ToLower())"
  python -m boardbringup dft apply examples/boards/BoardC_Refusal `
    --out-project $out `
    --net $net `
    --allow-levels L3,L4 `
    --no-prefer-reuse `
    --json
  if ($LASTEXITCODE -ne 2) { throw "预期安全拒写 RC=2，实际 RC=$LASTEXITCODE（$net）" }
  if (Test-Path $out) { throw "拒写后不应产出目标目录：$net" }
}

# 记录拒写后整树指纹并对比
$after = Get-ChildItem examples/boards/BoardC_Refusal -Recurse -File |
  Sort-Object FullName |
  ForEach-Object { (Get-FileHash $_.FullName -Algorithm SHA256).Hash }
if (($before -join ",") -ne ($after -join ",")) { throw "源工程 SHA256 发生变化" }
Write-Host "BoardC_Refusal SHA256 零改动：PASS"
```

**预期画面要点**

- 四次拒写的原因码不同，但都落在 `refused` 与 `RC=2`。
- 目标目录 `Test-Path` 全部为 `False`，没有泄漏副本。
- 整树哈希列表逐项相同，画面打出 `PASS`。

---

### 2.4 `2:15–3:30` Phase 3 三态 `diagnose` + 打开工作台现场交互

**画面**

1. 先做“无观测”的断电安全态：`power_safe_to_energize=false`，所有故障域为 `candidate`。
2. 写入断电电阻观测，再诊断：门禁解锁为 `true`，推荐测量仍为断电类。
3. 写入上电观测（`VIN_5V≈5.02 V`、`3V3_LDO≈0.12 V`），诊断后展示：
   `rail:VIN_5V` 收敛为 `ruled_out`，`rail:3V3_LDO` 变为 `suspect`，`recommended_option` 随之切换。
4. 导出 `workbench_board_a.html` 并双击打开，现场演示：
   - 点击 SVG 中的焊盘/测试点，测量下拉框自动同步到对应网络；
   - 未录入阻值时，任何 `requires_power=true` 的测量被断电锁拦阻；
   - 录入合格阻值后门禁解锁，再录入电压读数；
   - 故障域表格从 `candidate` 收敛到 `suspect` / `ruled_out`，建议测量发生切换。
5. 口播：工作台是单文件、零外链、无网络依赖，现场可直接用于排障。

**PowerShell（可直接复制）**

```powershell
$specA = "examples/specs/board_a_spec.yaml"

# 状态 1：无观测，断电安全门禁锁定
python -m boardbringup diagnose examples/boards/BoardA_L3 `
  --mode online --spec $specA --json

# 状态 2：断电电阻测量
@'
{
  "schema_version": "1.0",
  "observations": [
    {"kind": "resistance", "value": 1500, "unit": "ohm", "net_names": ["VIN_5V", "GND"]},
    {"kind": "resistance", "value": 1200, "unit": "ohm", "net_names": ["3V3_LDO", "GND"]}
  ]
}
'@ | Set-Content -Path "$demoOut\obs_2.json" -Encoding utf8

python -m boardbringup diagnose examples/boards/BoardA_L3 `
  --mode online --spec $specA `
  --observations "$demoOut\obs_2.json" --json

# 状态 3：上电后 3V3_LDO 欠压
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

python -m boardbringup diagnose examples/boards/BoardA_L3 `
  --mode online --spec $specA `
  --observations "$demoOut\obs_3.json" --json

# 导出离线工作台（不预置观测，便于现场演示断电锁）
python -m boardbringup workbench export examples/boards/BoardA_L3 `
  --mode online --spec $specA `
  --out "$demoOut\workbench_board_a.html" --json

Start-Process "$demoOut\workbench_board_a.html"
```

**工作台交互步骤（鼠标 + 口播）**

| 步骤 | 操作 | 画面上应出现 |
| --- | --- | --- |
| 1 | 放大板框，点击 `3V3_LDO` 的 `TEST` 焊盘或测试点 | 右侧 `Selection` 显示网络/层/坐标；测量下拉框同步到该网络 |
| 2 | 尝试选择 `requires_power=true` 的电压测量 | “Blocked by the power safety gate.”，录制按钮禁用 |
| 3 | 依次录入**两项**断电对地阻值：`VIN_5V` 对地 `1500` `ohm`，再切到 `3V3_LDO` 对地 `1200` `ohm`，两项都提交后再确认 | 断电检查通过数先增后满；全部录入完成后门禁徽标才切换为 `POWER CHECKS PASS`，带电解锁可录入电压 |
| 4 | 确认解锁后录制 `VIN_5V` 对地 `5.02 V`、`3V3_LDO` 对地 `0.12 V` | 故障域表更新：`VIN_5V` → `ruled_out`，`3V3_LDO` → `suspect` |
| 5 | 点击“Next recommended”推荐的测量 | 下拉框与建议卡同步，说明建议切换链路 |

> 若现场只演示离线能力，可在导出命令中追加 `--mode offline`；口播需明确“这是离线只读快照，不代表在线写入已执行”。

---

### 2.5 `3:30–4:00` 总结与一键复跑

**画面**

1. 执行一键复跑脚本，展示最终 JSON：`ok=true`、`source_sha256_unchanged=true`、三态诊断汇总。
2. 快速回放时间轴：目标 ① 五门禁 → ② 四类拒写 → ③ 确定性重跑 → ④ 物理板三态诊断与工作台。
3. 口播边界：物理样板读数以 `docs/acceptance/live_bench_<日期>.md` 为准；未实测项不得标注完成。

**PowerShell（可直接复制）**

```powershell
# 有 lceda-pro 的完整演示
python scripts/run_demo.py --out-dir "$demoOut\one_shot" --json

# 无 EDA 环境的离线复跑（仅跳过在线写入门禁）
python scripts/run_demo.py --skip-eda --out-dir "$demoOut\one_shot_offline" --json
```

**预期画面要点**

- 完整模式：`doctor` 可用，A/B 五门禁通过，C 板四拒写，三态诊断与两份工作台 HTML 生成。
- 离线模式：`mode: "skip-eda"`，同样生成 `workbench_board_a.html` 与 `workbench_board_b.html`。
- 两种模式都必须 `source_sha256_unchanged: true`，否则视频结论作废并现场排查。

---

## 3. 录屏与剪辑规范

1. **一镜到底优先**：每段命令尽量连续执行，不拼接伪造输出；确需加速时只加速等待，不剪掉错误行。
2. **字幕只写结论**：不把包含个人路径的终端整屏放上字幕；需要引用路径时改为仓库相对路径。
3. **拒绝画面不消音**：`RC=2`、`refused`、`delivered=false` 必须保留并口播解释。
4. **安全提示常驻**：涉及上电时，画面角落保留“限流已设定 / 断电先于上电”提示。
5. **时长控制**：总长 2–4 分钟；若超时，优先压缩环境检查与 EDA 展示，不压缩拒写与工作台交互。
6. **收尾清理**：删除 `$demoOut` 下的临时产物与录屏中间文件；仓库内只保留本脚本与验收记录。

---

## 4. 失败兜底与重录判定

| 现象 | 处理 | 是否重录 |
| --- | --- | --- |
| `doctor` 找不到 `lceda-pro` | 改用 `--skip-eda` 录离线段，并明确说明未在线实证 | 在线段需补录 |
| `dft apply` 门禁失败 | 停止录制，保留完整错误输出并排查；不得剪辑成通过 | 是 |
| 拒写返回码不是 `2` | 视为契约异常，保留现场并排查 | 是 |
| `snapshot_id` 与观测文件不一致 | 重新生成观测文件，禁止手改 `snapshot_id` 蒙混 | 是 |
| 工作台无外链但样式异常 | 检查浏览器版本与缩放，`Ctrl+0` 后重试 | 否 |
| 源工程 SHA256 变化 | 立即停止，排查是否有写入落到源目录 | 是 |
| 画面出现个人信息 | 裁切或重录该段 | 是 |

---

## 5. 交付清单

- [ ] 成片 1 段（2–4 分钟，覆盖 `0:00–4:00` 五个段落）。
- [ ] 完整模式 `run_demo` 的 `--json` 输出留档；若用离线兜底，另附说明。
- [ ] A/B 两板的门禁截图与 EDA 新增 `TEST`/丝印截图。
- [ ] C 板四类拒写输出与前后 SHA256 对比截图。
- [ ] 工作台三态演示截图（断电锁、解锁、故障域收敛）。
- [ ] 物理样板实测记录指向 `docs/acceptance/live_bench_<日期>.md`（未实测则明确写“未执行”）。
