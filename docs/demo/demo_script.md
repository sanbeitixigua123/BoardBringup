# BoardBringup 端到端演示录屏分镜脚本（V2.0 双轨版 · 完整版 3–4 分钟 + 2 分钟评委快览版）

> 定位：作为参赛提交（`#嘉立创EDA AI生态热身赛`）的**主演示分镜脚本（V2.0 双轨版）**，用一段可复现的录屏把「V2.0 嘉立创 EDA 原生内置新手插件零 Python 全流程 → 高级 V1.5 独立副本正反例实证 → 一键复跑与诚实边界」串成完整故事；同一脚本附 **2 分钟评委快览剪辑标记**（各镜段中以【快览必留】标注）。
> 录制方式（二选一）：① **人工手点录屏**：按本脚本逐镜段在界面内操作；② **Skydive 自动演示 + OBS / `Win + Shift + R` 录屏**：直接使用 [`docs/demo/skydive_demo_prompt.md`](skydive_demo_prompt.md) 的 4 段独立精录 Prompt 或一镜到底串联版 Prompt 产出 `1920×1080` 素材，再按本脚本剪辑。两种方式均使用仓库外独立副本，绝不修改 `examples/boards/` 源工程。
> 录制原则：所有数字来自当次真实执行；不剪辑掉失败与拒写；画面中不出现私有板名、个人用户名、个人本机绝对路径或密钥。
> 路径约定：命令一律在仓库根目录执行；输出目录统一用 `$demoOut` 占位（例如 `$demoOut = Join-Path $env:TEMP "boardbringup-demo"`，仓库外临时目录），只引用仓库相对路径（`examples/boards/...`、`examples/specs/...`）。

---

## 0. 录制前检查清单

| 检查项 | 要求 | 确认 |
| --- | --- | --- |
| 工作区干净 | `git status --short` 无非预期改动；仓库内无未跟踪的本地日志目录（如 `_runs/`、`test-*.log`、`debug.log` 等临时产物先清理或忽略），`docs/demo` 下无临时录屏文件 | `[ ]` |
| 只读源码 | `examples/boards/` 下三块样板不得被修改；录制**开始前与结束后各记一次 SHA256**（见下方命令），用于“源工程 SHA256 零改动”口播 | `[ ]` |
| 独立副本已就绪 | 已在嘉立创 EDA 专业版中打开 `BoardA_L3` 或 `BoardB_L4`（及可选 `BoardC_Refusal`）的**独立副本**（另存到仓库外临时目录）；绝不在 `examples/boards/` 源工程上直接操作或保存 | `[ ]` |
| 环境就绪 | `python -m boardbringup doctor --json` 能发现 `lceda-pro`（V2.0 主线不强依赖 Python；离线段落可用 `--skip-eda` 兜底） | `[ ]` |
| 会话清理 | 录制前执行 `lceda-pro stop`，避免旧会话占用工程文件 | `[ ]` |
| `.eext` 人工加载已确认 | 已双击 `安装EDA插件.bat` 或运行 `python scripts/install_eext.py --no-reveal --json` 构建并校验 `.eext`；产物固定为 `dist/boardbringup-entry_v2.0.0.eext`（**7 个成员**、确定性打包、SHA256 `0fe2375eb526645493ab6d7e51275380f9055209ff46f48339bc88e63f33a38e`）；并已在嘉立创 EDA 专业版按 **设置 → 扩展 → 扩展管理器 → 加载扩展** 人工加载该包，确认顶部出现 `BoardBringup` 菜单与 6 项中文入口（此步骤为人工加载，脚本不自动完成） | `[ ]` |
| 录屏方式 | 人工手点录屏，或配合 [`docs/demo/skydive_demo_prompt.md`](skydive_demo_prompt.md) 使用 **Skydive 自动演示 + OBS Studio / `Win + Shift + R` 录屏**，统一 `1920×1080`；Skydive 运行期间可随时双击 `Esc` 或移动鼠标人工接管 | `[ ]` |
| 电源安全 | 可调限流电源 **输出 OFF**、限流值已按板卡设定、探头与线束无短路 | `[ ]` |
| 桌面隐私 | 关闭聊天软件、通知、含个人信息的文件夹窗口与浏览器标签，隐藏桌面隐私图标 | `[ ]` |
| 画面设置 | 分辨率 `1920×1080`；**Studio 浏览器缩放 `100%`**（按 `Ctrl+0`）；嘉立创 EDA 缩放到能看清 `TEST` 焊盘、面板按钮与丝印 | `[ ]` |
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

# 可选：核对 V2.0 插件包指纹（应与下方 SHA256 一致）
Get-FileHash dist/boardbringup-entry_v2.0.0.eext -Algorithm SHA256 | Format-List
```

> 恢复窗口缩放：录制结束或中途切回 EDA/浏览器后，统一按 `Ctrl+0` 恢复 100%，避免下一段画面过小或过大。

---

## 1. 时间轴总览

全流程组织为 **5 个连贯镜段（完整版约 3 分 45 秒）**：**V2.0 主线（镜段 1–3，覆盖零 Python 全程嘉立创 EDA 内操作）** 与 **高级双轨实证（镜段 4–5，覆盖 V1.5 独立副本 5 门禁、`BoardC_Refusal` 4 网合并拒写与 `run_demo.py` 一键复跑）**：

| 镜段 | 时间段 | 主题 | 对应目标 | 【快览必留】画面要点 |
| --- | --- | --- | --- | --- |
| 1 | `0:00–0:35` | 开场定位 + V2.0 `.eext` 加载与 6 项中文菜单唤起 + 4 步进度向导与「万用表速查」 | 总体 / V2.0 | `dist/boardbringup-entry_v2.0.0.eext` 指纹与 7 个成员、顶部 `BoardBringup` 菜单 6 项、面板 4 步进度条与 `万用表速查` |
| 2 | `0:35–1:25` | 打板前一键加万用表测点（`BoardA_L3`/`BoardB_L4` 副本 4 道原地门禁全绿 + 精确 ID 独立撤销 + `BoardC_Refusal` 副本「太挤自动跳过」安全拒写） | ①②③ / V2.0 | `一键给电源线加测点（自动跑 4 项安全检查）` → 4 道门禁全绿 → `撤销本次插件加点` → 补回 → C 板 `太挤自动跳过` |
| 3 | `1:25–2:25` | 回板防冒烟焊接与通电排障（`🧲 焊接防呆清单` 画布高亮 → 红/黑表笔双高亮 → 断电安全锁与「显示 OL / 没响」快捷录入 → 通电欠压芯片位号定位 → 导出严格 CSP 离线检查单） | ④（软件侧）/ V2.0 | `🧲 焊接防呆清单 · 这些元件最容易焊反或连锡` 画布高亮 → 红/黑表笔高亮 → 断电确认与 OL 快捷录入 → 解锁后 5.02 V / 0.12 V 欠压定位芯片位号 → `导出离线检查单（带去焊接台）` |
| 4 | `2:25–3:05` | 高级模式双轨实证（可选）：CLI / Studio V1.5 独立副本 5 门禁交付（`BoardA_L3` / `BoardB_L4`）与 `BoardC_Refusal` 单次合并 4 网拒写校验（完整保留原有 PowerShell 逐网校验脚本） | ①②③ / V1.5 | `BoardA_L3` 5 道门禁全绿卡片、`BoardB_L4` strict `L4` 交付、`BoardC_Refusal` 合并调用 `RC=2` 与 4 网拒写原因 |
| 5 | `3:05–3:45` | 一键复跑（`scripts/run_demo.py`）与诚实边界收尾（①②③=`已实证`，④⑤=`进行中`，`source_sha256_unchanged=true`） | ①–⑤ | `run_demo.py` 汇总 `ok=true`、`source_sha256_unchanged=true` 与诚实边界口播 |

> 剪辑说明：`2 分钟评委快览版` 取镜段 1 的菜单与 4 步向导 ＋ 镜段 2 的 4 门禁全绿与精确撤销 ＋ 镜段 3 的断电安全锁、OL 快捷录入、欠压芯片位号定位与离线检查单导出 ＋ 镜段 4 的 A/B 5 门禁与 C 板 4 网拒写 ＋ 镜段 5 的最终 JSON 结论，合计约 2 分钟；其余细节供完整版评审回看。使用 Skydive 时可直接按 [`docs/demo/skydive_demo_prompt.md`](skydive_demo_prompt.md) 的段 A–D 或一镜到底串联版 Prompt 采集素材。

---

## 2. 分段脚本

### 2.1 `0:00–0:35` 镜段 1：开场定位 + V2.0 `.eext` 加载与 6 项中文菜单唤起 + 4 步进度向导与「万用表速查」

**画面（【快览必留】取 `.eext` 指纹 + 菜单 6 项 + 4 步进度与 `万用表速查`）**

1. 展示仓库根目录，口播一句话定位：面向低压直流板卡的「投板前可测性（DFT）复用/补全 + 回板交互式焊接指引与首次上电故障域排障」AI Agent；V2.0 主打普通用户零 Python、全程在嘉立创 EDA 专业版内完成。
2. 展示预构建插件产物 `dist/boardbringup-entry_v2.0.0.eext`：**7 个成员**、确定性打包、SHA256 `0fe2375eb526645493ab6d7e51275380f9055209ff46f48339bc88e63f33a38e`；口播已在嘉立创 EDA 专业版按 **设置 → 扩展 → 扩展管理器 → 加载扩展** 人工加载确认（脚本不声称自动加载）。
3. 切到嘉立创 EDA 专业版（打开 `BoardA_L3` 或 `BoardB_L4` 的**独立副本**），展开顶部 `BoardBringup` 菜单，逐字展示 6 项中文入口：
   1. `打开新手助手（打板前 / 焊接通电）`
   2. `① 还没打板 · 自动加万用表测点`
   3. `② 板子回来了 · 防冒烟通电排障`
   4. `30 秒新手教程`
   5. `高级：外部独立副本工具（可选）`
   6. `关于 BoardBringup`
4. 点击 `打开新手助手（打板前 / 焊接通电）`，等待面板加载完成；展示顶部栏 `万用表速查`、`重新检查当前板子`，以及全局 4 步进度条：`1 打板前加测点`、`2 核对易焊反元件`、`3 断电测短路`、`4 通电查电压`；展示双大标签 `① 还没打板 · 留好万用表测点`、`② 板子回来了 · 防冒烟焊接与通电`。
5. 点击 `万用表速查` 展开速查卡片，展示红黑表笔插孔、断电电阻/蜂鸣档、通电直流电压档提示后停顿 2 秒；口播 V2.0 原生内嵌工作台零 Python 依赖、纯本地无外链。

**PowerShell（可直接复制）**

```powershell
# 确定性构建并校验 V2.0 插件包（使用仓库内预构建包时可跳过构建，仅核对 SHA256）
python scripts/build_eext.py --force --json
Get-FileHash dist/boardbringup-entry_v2.0.0.eext -Algorithm SHA256 | Format-List

# 构建校验 + 注册当前 Windows 用户高级外部 Studio 协议（不自动打开资源管理器）
python scripts/install_eext.py --no-reveal --json
python -m boardbringup launch --uri "boardbringup://launch?v=1&action=open" --dry-run --json

# 无 EDA 时的外部 Studio 图形化入口（高级模式，V1.5 独立副本；仅绑定 127.0.0.1）
python -m boardbringup ui
```

**预期画面要点**

- `build_eext.py --force --json` / `install_eext.py --no-reveal --json`：`dist/boardbringup-entry_v2.0.0.eext`，**7 个成员**（`dist/index.js`、`extension.json`、`iframe/guide.html`、`iframe/panel.html`、`images/logo.png`、`locales/en.json`、`locales/zh-Hans.json`）、固定时间戳、确定性打包、SHA256 `0fe2375eb526645493ab6d7e51275380f9055209ff46f48339bc88e63f33a38e`；`install_eext.py` 额外显示 `protocol_registered=true`（仅当前 Windows 用户 HKCU）。
- `launch --dry-run`：`mode=cold_dry_run`、`uri_valid=true`，退出码 `0`，未打开浏览器。
- EDA 顶部三处菜单（`home` / `schematic` / `pcb`）均为 `BoardBringup`，子项逐字为上述 6 项。
- 面板顶部栏含 `万用表速查`、`重新检查当前板子`，4 步进度条与双大标签逐字如上；`万用表速查` 展开可见红黑表笔插孔、断电电阻/蜂鸣档与通电直流电压档要点。
- 口播边界：**扩展在真实桌面嘉立创 EDA 专业版内的菜单呈现需按「设置 → 扩展 → 扩展管理器 → 加载扩展」人工加载确认，本演示已在检查清单中人工完成该步骤，脚本不声称自动加载。**

---

### 2.2 `0:35–1:25` 镜段 2：打板前一键加万用表测点（4 道原地门禁全绿 + 精确 ID 独立撤销 + C 板安全拒写）

**画面（【快览必留】取 4 门禁全绿 + 精确撤销与补回 + `太挤自动跳过`）**

1. 在 `BoardA_L3`（或 `BoardB_L4`）**独立副本**上，点击标签 `① 还没打板 · 留好万用表测点`，停顿 2 秒展示 `一句话体检结果` 与列表标题 `这几条重要线路的测点情况（点按钮在板子上直接标出来）`；口播源工程只读、所有操作仅在独立副本画布进行。
2. 展示筛选按钮 `全部`、`建议新加测点`、`已经有地方戳`、`太挤自动跳过` 与搜索框占位 `搜索线路名…`；展开「高级选项」指出 `推荐：只给电源线加专用圆测点`、`检查整块板子的全部线路`、`按此重新检查`（只展示，不随意扫描全部信号线）。
3. 点击主按钮 `一键给电源线加测点（自动跑 4 项安全检查）`，停顿 3 秒展示 4 道原地 Fail-Closed 门禁全部变绿：`① 新测点位置核对`、`② 没有产生断开飞线`、`③ 设计规则零新增报错`、`④ 测试点清单核验`（对应内部 ID `created_readback`、`ratline_zero`、`detailed_drc`、`testpoint_export`），并在画布上展示新增的原生圆测点；若画布刚有改动导致快照过期，插件会 Fail-Closed 拦截并提示重新检查，点 `重新检查当前板子` 后重来。
4. 点击 `撤销本次插件加点`，展示按精确 ID 独立撤销本次插件新增图元、零全局误撤、不伤原图与用户手工编辑；再点 `一键给电源线加测点（自动跑 4 项安全检查）` 重新补回并再次看到 4 道门禁全绿；展示 `保存当前板子` 与 `去 ② 防冒烟焊接与通电 →`（录制中不强制保存，保持副本可复现）。
5. 切到 `BoardC_Refusal` **独立副本**，在标签 ① 点击筛选按钮 `太挤自动跳过`，停顿 2–3 秒展示被安全跳过的线路与原因（拥挤/满铜/禁布/板框等几何拒写保护），口播「宁可跳过也绝不冒险落点」；回到终端展示源工程 SHA256 与录制前一致。

**PowerShell（可直接复制，复核源工程零改动）**

```powershell
# 本镜段在嘉立创 EDA 原生插件内完成，无命令行依赖；
# 录制前后各跑一次并 Compare-Object（完整脚本见第 0 节）
Get-ChildItem examples/boards -Recurse -File | Sort-Object FullName |
  ForEach-Object { "$($_.FullName)  $((Get-FileHash $_.FullName -Algorithm SHA256).Hash)" }
```

**预期画面要点**

| 场景 | `预期结果` | 门禁 / 保护 |
| --- | --- | --- |
| `BoardA_L3` / `BoardB_L4` 独立副本 | 一键补点成功，画布出现新增原生圆测点，4 道原地门禁全绿 | `created_readback`、`ratline_zero`、`detailed_drc`、`testpoint_export` 4/4 `通过` |
| `撤销本次插件加点` | 仅精确移除本次插件新增图元，原图与手工编辑不受影响；可重新补回 | 独立 `CommandGroup` / 精确 ID 撤销，零全局误撤 |
| `BoardC_Refusal` 独立副本 | `太挤自动跳过` 筛选展示几何拒写原因，不产出半成品写入 | 几何安全拒写保护，源工程 SHA256 零改动 |

- 4 道门禁中文文案逐字：`① 新测点位置核对`、`② 没有产生断开飞线`、`③ 设计规则零新增报错`、`④ 测试点清单核验`。
- 高级选项按钮逐字：`推荐：只给电源线加专用圆测点`、`检查整块板子的全部线路`、`按此重新检查`。
- 若面板提示快照过期或需要重扫，使用顶部 `重新检查当前板子`；不要手改画布后继续提交旧计划。

---

### 2.3 `1:25–2:25` 镜段 3：回板防冒烟焊接与通电排障（焊接防呆清单 → 红/黑表笔双高亮 → 断电安全锁 → 欠压芯片位号定位 → 离线检查单）

**画面（【快览必留】取断电安全锁、OL 快捷录入、解锁电压、芯片位号定位与离线检查单导出）**

1. 点击标签 `② 板子回来了 · 防冒烟焊接与通电`；若板卡有多条地线，展示内联引导卡 `🧭 这块板子有多条地线：先选一下黑表笔要接哪条地线`，按默认主地线 GND 选定并停顿 2 秒。
2. 展示 `🧲 焊接防呆清单 · 这些元件最容易焊反或连锡`，演示 `收起清单` / 展开切换，并对 1–2 个易焊反元件点击定位高亮按钮 `在板子上亮出来`，让 EDA 画布高亮对应器件，每处停顿 2–3 秒；口播自动识别结果需对照板子丝印复核。
3. 点击红色按钮 `🔴 在板子上亮出红表笔位置` 停顿 2 秒，再点击黑色按钮 `⚫ 在板子上亮出黑表笔（地线）位置` 停顿 2 秒，让画布分别高亮红表笔测点与黑表笔地线位置。
4. **断电安全锁**：在尚未完成断电电阻测量时，第 4 步 `4 通电查电压` 处于锁定状态；将 `测的是` 临时切到 `通电电压（查供电）`，展示拦截提示「先别插电！防短路安全门还没解锁，请先把上面每路电源的断电电阻测完」且 `提交读数` 不可用；切回 `断电电阻（防短路）`。
5. 展示快捷录入与表单字段：`✅ 万用表显示 OL（无穷大）/ 没响（没短路，安全）`、`⚠️ 蜂鸣器长响 / 接近 0Ω（疑似短路）`；表单含 `线路`、`测的是`（`断电电阻（防短路）` / `通电电压（查供电）`）、`屏幕数字`（占位 `如 1200`）、`单位`（`Ω (欧姆)` / `kΩ (千欧)` / `V (伏特)` / `mV (毫伏)`）、`提交读数`、`全部重测`。
6. 勾选安全确认框 `🔌 我已拔掉 USB / 电池，确认板子完全断电（带电测电阻会烧万用表保险丝）`，停顿 1 秒；录入断电安全读数：对 `VIN_5V` 可直接点 `✅ 万用表显示 OL（无穷大）/ 没响（没短路，安全）`，或填 `1500`、单位 `Ω (欧姆)` 后点 `提交读数`；对 `3V3_LDO` 选 `线路`、`测的是` 为 `断电电阻（防短路）`、`屏幕数字` 填 `1200`、`单位` 选 `Ω (欧姆)`，点 `提交读数`。停顿 2 秒展示第 3 步 `3 断电测短路` 全绿并解锁第 4 步 `4 通电查电压`。
7. 将 `测的是` 切为 `通电电压（查供电）`、`单位` 选 `V (伏特)`：先录入输入轨 `VIN_5V` 为 `5.02` 点 `提交读数`，再录入下游轨 `3V3_LDO` 为 `0.12` 点 `提交读数`；停顿 3 秒展示 `各路电源检查结果与大白话修板建议`：输入轨正常、`3V3_LDO` 欠压异常，精准点名故障芯片位号（实际 LDO 器件位号，以真机画面为准，如 `U1`）并展示可疑元件定位按钮与修板建议。
8. 点击 `导出离线检查单（带去焊接台）`，展示导出成功提示并在浏览器/文件管理器打开验证：单文件离线 HTML、严格 CSP（`default-src 'none'` + `connect-src 'none'`）、无外链、断网可用。
9. 快速带过补充电源线区域 `没找到你想测的电源线？（兼容各种开源板命名）` 与 `加进检查清单`（不点击），口播未知电源线可手动补入检查清单；最后保留 2 秒诊断结果画面。

**PowerShell（可直接复制）**

> 该镜段全程在嘉立创 EDA 原生 V2.0 插件内完成，无需 Python；导出的离线检查单为严格 CSP 单文件 HTML。等价命令行三态诊断脚本见 `2.4.3`（高级实证与复现用）。

```powershell
# 可选：校验导出 HTML 为单文件且无外链脚本/请求（按实际文件名调整）
Select-String -Path "$demoOut\*.html" -Pattern "http://|https://|fetch\(|XMLHttpRequest" -SimpleMatch:$false
```

**预期画面要点**

- 断电安全锁必须可见：未测完断电电阻前 `通电电压（查供电）` 的 `提交读数` 被禁用，第 4 步锁定；勾选 `🔌 我已拔掉 USB / 电池，确认板子完全断电（带电测电阻会烧万用表保险丝）` 后才允许记录电阻。
- 快捷按钮逐字：`✅ 万用表显示 OL（无穷大）/ 没响（没短路，安全）`、`⚠️ 蜂鸣器长响 / 接近 0Ω（疑似短路）`；表单字段与单位逐字如画面步骤 5。
- 断电读数通过后，第 3 步全绿并解锁第 4 步；录入 `VIN_5V=5.02 V`、`3V3_LDO=0.12 V` 后，`各路电源检查结果与大白话修板建议` 给出欠压故障定位与具体芯片位号，不编造读数或位号。
- 安全边界口播：`OL` / 蜂鸣不长响及 50Ω 仅作防明显短路的初筛参考，不是绝对安全认证；读数飘忽或不确定时切勿急着插电。
- 导出按钮逐字：`导出离线检查单（带去焊接台）`；导出文件为严格 CSP 单文件，无外链请求，可离线带去焊接台。

---

### 2.4 `2:25–3:05` 镜段 4：高级模式双轨实证（可选）：CLI / Studio V1.5 独立副本 5 门禁与 `BoardC_Refusal` 合并拒写

**画面（【快览必留】取 A/B 5 门禁全绿 + C 板合并 `RC=2` 拒写）**

1. 口播进入高级模式：可从顶部 `高级：外部独立副本工具（可选）` 或运行 `python -m boardbringup ui` 使用 V1.5 独立副本 Studio，也可直接用 CLI；该路径保留严格的 **5 道 Fail-Closed 门禁**，与 V2.0 原生内嵌 4 道原地门禁并行不悖。
2. **Studio 正例**：在标签 2 对 `BoardA_L3` 点击 `在独立副本补点并验证`，演示 `异步任务门禁` 5 道 Fail-Closed 门禁进度卡片依次转绿：`explicit_save`、`reopen_readback`、`ratline_zero`、`detailed_drc`、`testpoint_export`；展示 `在资源管理器定位副本` 与 `使用该交付副本建立回板工作台`。
3. **CLI 正例（B 板）**：运行下方 B 板 strict `L4` 命令，终端指出 `status=delivered`、`delivered=true`、`selected_level=L4` 与 5/5 门禁 `pass`；切到嘉立创 EDA 打开交付副本，展示新增原生 `TEST` 焊盘、单条短支路与 `TopSilkscreen` 丝印。
4. **反例（C 板）**：Studio 中切换到 `BoardC_Refusal` 展示中文 `拒写原因（中文解释）`；再用 CLI 以**一次性合并单次** `dft apply` 传入 4 个高风险网络（`NET_POUR` / `NET_KEEPOUT` / `NET_EDGE` / `NET_DENSE`），确认合并调用返回 `RC=2`、`status=refused`、`delivered=false`、目标目录不存在（0 泄漏副本），并解析返回的 JSON 逐条核验 `plan.decisions` 为空且 `plan.refusals` 包含全部 4 个网络及各自预期拒写原因码。
5. 回到终端，重算 C 板整树 SHA256 与录制前一致，口播 Fail-Closed：宁可拒写也不产出半成品副本。

**PowerShell（可直接复制，完整保留原逐网校验脚本）**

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
- V2.0 原生 4 道原地门禁与此处 V1.5 独立副本 5 门禁口径不同：V2.0 为 `created_readback` / `ratline_zero` / `detailed_drc` / `testpoint_export`，V1.5 为 `explicit_save` / `reopen_readback` / `ratline_zero` / `detailed_drc` / `testpoint_export`；口播不得混用。

#### 2.4.1 V1.5 独立副本 Studio UI V3 标签 1+2：只读导入体检 + 交互式 CAD 板图与 DFT 规划（可选延展镜头）

**画面**

1. 打开 Studio（`python -m boardbringup ui` 或顶部菜单 `高级：外部独立副本工具（可选）`），落在标签 `1. 工程与体检`。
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

#### 2.4.2 V1.5 Studio 标签 3「零 YAML Spec 推断确认」（可选延展镜头）

**画面**

1. 切到标签 `3. 回板后 · 规格与排障工作台`，点击 `自动推断 Spec 草稿`，展示电源轨表格（网络名/角色/标称电压/容差/断电最小阻值/参考地/纳入检查/排除原因）。
2. 逐行核对参考地与默认 50Ω 断电安全参考值，勾选 `我已核对所有电源轨、参考地及默认 50Ω 断电安全参考值`，再点 `确认生效 Spec`。
3. 口播：零手写 YAML，草稿需显式确认才生效；任一内容或覆盖清单变化即转回待确认。

**PowerShell（可直接复制）**

> 该镜段主要在 Studio 界面内完成；等价 CLI 三态诊断脚本见下方 `2.4.3`。

**预期画面要点**

- 按钮逐字：`自动推断 Spec 草稿`、`确认生效 Spec`。
- 勾选框逐字：`我已核对所有电源轨、参考地及默认 50Ω 断电安全参考值`。
- 表格列含“参考地”“断电最小阻值 Ω”“纳入检查”“排除原因”。

#### 2.4.3 V1.5 离线工作台沙盒预览与三态诊断（可选延展镜头）

**画面**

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

### 2.5 `3:05–3:45` 镜段 5：一键复跑（`scripts/run_demo.py`）与诚实边界收尾

**画面（【快览必留】取最终 JSON 结论与诚实边界）**

1. 运行完整模式一键复跑脚本，展示最终 JSON：`ok=true`、`source_sha256_unchanged=true`，三态诊断与工作台产物汇总；口播在线 CLI 调用 **7 次**、`lceda-pro` 会话 **8 次**（`BoardC_Refusal` 4 网合并单次拒写并复用已落盘快照）。
2. 若现场无 EDA，演示 `--skip-eda` 离线兜底，同等产物、模式标注 `skip-eda`。
3. 快速回放时间轴：目标 ① 五门禁 → ② 六项拒写 → ③ 确定性重跑 → ④ 软件侧三态诊断与工作台 → ⑤ 录屏与验收记录；同时口播 V2.0 原生内置插件已在 `BoardA_L3`/`BoardB_L4`/`BoardC_Refusal` 三块原创板完成真机复验、8 轮互审放行、源工程 SHA256 零变动。
4. **诚实边界口播**：当前目标 ①②③ 已实证（`已实证`），④ 实体带电样板台架读数以 `docs/acceptance/live_bench_<日期>.md` 为准（当前为 `进行中`，不编造万用表读数），⑤ 演示视频录制为 `进行中`；V2.0 `.eext` 在桌面端嘉立创 EDA 专业版内的菜单与浮窗呈现仍需按「设置 → 扩展 → 扩展管理器 → 加载扩展」人工加载确认，脚本不声称自动完成该人工步骤；最终 JSON 必须保持 `source_sha256_unchanged=true`。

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
- 诚实边界：最终画面明确标注 ①②③=`已实证`、④⑤=`进行中`，不把 V2.0 软件复验外推为物理样板实测或视频已完成。

---

## 3. 录屏与剪辑规范

1. **一镜到底优先**：每段命令连续执行，不拼接伪造输出；确需加速时只加速等待，不剪掉错误行与拒写行；Skydive 自动操控画面如卡顿，按两次 `Esc` 或移动鼠标人工接管，不得用剪辑伪造操作成功。
2. **字幕只写结论**：不把含个人绝对路径的终端整屏放上字幕；需要引用路径时改用仓库相对路径或 `$demoOut`。
3. **拒绝画面不消音**：`RC=2`、`refused`、`delivered=false`、V2.0 门禁失败回滚与 C 板 `太挤自动跳过` 必须保留并口播解释。
4. **安全提示常驻**：涉及上电时画面角落保留“限流已设定 / 断电先于上电”提示；断电确认勾选与安全锁拦截画面不得跳过。
5. **时长控制**：完整版 3–4 分钟（本脚本约 3 分 45 秒）；若超时，优先压缩环境检查、菜单停留与画布漫游，不压缩 4 道门禁、精确撤销、C 板拒写、断电安全锁、故障芯片定位与离线检查单导出。
6. **录屏通道**：支持**人工手点录屏**，或配合 [`docs/demo/skydive_demo_prompt.md`](skydive_demo_prompt.md) 使用 **Skydive 自动演示 + OBS Studio / `Win + Shift + R` 录屏**，统一 `1920×1080`；后期可用 OBS / Remotion 拼接、加字幕与口播。
7. **收尾清理**：删除 `$demoOut` 下临时产物与录屏中间文件；仓库内只保留本脚本、`skydive_demo_prompt.md`、`submission_post.md`、`media_checklist.md` 与验收记录。

### 3.1 2 分钟评委快览版必留镜头表

| 镜段 | 必留镜头 | 时长占比建议 |
| --- | --- | --- |
| 1 | `dist/boardbringup-entry_v2.0.0.eext` 指纹 + EDA 顶部 `BoardBringup` 菜单 6 项 + 4 步进度向导与 `万用表速查` | ~15 s |
| 2 | `BoardA_L3`/`BoardB_L4` 独立副本 4 道原地门禁全绿 + `撤销本次插件加点` 精确撤销与补回 + `BoardC_Refusal` 独立副本 `太挤自动跳过` | ~30 s |
| 3 | `🧲 焊接防呆清单 · 这些元件最容易焊反或连锡` 画布高亮 → 红/黑表笔双高亮 → 断电安全锁与 `显示 OL` 快捷录入 → 解锁后 5.02 V / 0.12 V 欠压定位芯片位号 → 导出严格 CSP 离线检查单 | ~40 s |
| 4 | `BoardA_L3` 5 道门禁全绿 + `BoardC_Refusal` 4 网合并拒写（可选；若时长紧可压缩 Studio 漫游） | ~20 s |
| 5 | `run_demo.py` 最终 JSON `ok=true`、`source_sha256_unchanged=true` + 诚实边界口播 | ~15 s |

> 快览版不牺牲“V2.0 正向补点 + 精确撤销 + C 板安全拒写 + 断电安全锁 + 故障芯片定位 + 导出”关键证据；若必须再压缩，优先缩短镜段 1 的菜单说明与镜段 4 的画布漫游，不压缩拒写、安全锁与离线检查单导出画面。

---

## 4. 失败兜底与重录判定

| 现象 | 处理 | 是否重录 |
| --- | --- | --- |
| `doctor` 找不到 `lceda-pro` | 高级实证段改用 `--skip-eda` 录离线段，并明确说明未在线实证；V2.0 主线可在已加载插件的 EDA 内继续，但不得声称命令行在线实证通过 | 在线段需补录 |
| EDA 顶部无 `BoardBringup` 菜单或仍是旧五项菜单 | 按「设置 → 扩展 → 扩展管理器 → 加载扩展」人工加载 `dist/boardbringup-entry_v2.0.0.eext`（核对 SHA256 与 7 个成员）后重试；不得声称自动加载 | 是（若无法加载） |
| V2.0 4 道原地门禁出现红叉或自动回滚 | 停止录制，保留完整错误提示并排查；可点 `重新检查当前板子` 重试；不得剪辑成通过 | 是 |
| 精确撤销失败或提示需手动 `Ctrl+Z` | 停止录制，保留现场并排查；不得把未确认撤销说成已撤销 | 是 |
| Skydive 卡顿、失焦或误点 | 连续按两次 `Esc` 或移动鼠标人工接管；必要时从源工程重新另存独立副本后重录该段 | 该段重录 |
| `dft apply` 门禁失败 | 停止录制，保留完整错误输出并排查；不得剪辑成通过 | 是 |
| 拒写返回码不是 `2` | 视为契约异常，保留现场并排查 | 是 |
| C 板独立副本未出现 `太挤自动跳过` 拒写结果或试图写入 | 确认打开的是 `BoardC_Refusal` 独立副本并重新扫描；若仍写入则按安全异常中止并保留现场 | 是 |
| 断电安全锁未拦截或未解锁电压就必须先测电阻 | 点 `重新检查当前板子` 重新加载面板状态；保留拦截图，不得跳过安全锁 | 是 |
| 故障诊断未点出芯片位号或读数与输入不符 | 核对 `线路`、`测的是`、`屏幕数字`、`单位` 后重新提交；不得手改结果或杜撰位号 | 是 |
| 离线检查单导出失败或落进仓库 | 人工接管把下载目录改到仓库外临时目录，确认单文件严格 CSP 后重导；必要时补拍 | 否（可补拍） |
| `snapshot_id` 与观测文件不一致 | 重新生成观测文件，禁止手改 `snapshot_id` 蒙混 | 是 |
| 隔离预览空白 / 样式异常 | 确认经 `在下方隔离预览`（一次性 `preview-ticket` + `sandbox="allow-scripts"` CSP）；换浏览器版本或 `Ctrl+0` 重试 | 否 |
| 源工程 SHA256 变化 | 立即停止，排查是否有写入落到源目录 | 是 |
| 画面出现个人信息（用户名/个人绝对路径/私有板名） | 裁切或重录该段 | 是 |
| 录屏分辨率不是 `1920×1080` | 调整 OBS 或 `Win + Shift + R` 输出设置并试录确认后重录 | 是 |
| 视频被误标为“已完成目标 ④⑤”或声称自动加载扩展 | 立即更正口播与字幕，重申 ④⑤ 为 `进行中`、扩展加载为人工确认步骤 | 是 |

---

## 5. 交付清单（与 `docs/demo/media_checklist.md` 编号对应）

- [ ] 成片 1 段完整版（3–4 分钟，覆盖镜段 1–5：V2.0 主线镜段 1–3 + 高级双轨实证镜段 4–5）＋ 1 段 2 分钟快览剪辑。
- [ ] 录屏方式留档：人工手点录屏，或按 [`docs/demo/skydive_demo_prompt.md`](skydive_demo_prompt.md) 使用 Skydive 自动演示 + OBS Studio / `Win + Shift + R` 录制 `1920×1080` 素材（中间文件不落仓库）。
- [ ] V2.0 `.eext` 产物与人工加载确认记录：`dist/boardbringup-entry_v2.0.0.eext`（**7 个成员**、确定性打包、SHA256 `0fe2375eb526645493ab6d7e51275380f9055209ff46f48339bc88e63f33a38e`，按 **设置 → 扩展 → 扩展管理器 → 加载扩展** 人工加载确认，不声称自动加载）。
- [ ] 截图槽位 1：`docs/demo/images/01_eda_eext_menu.png`（EDA 顶部 `BoardBringup` 菜单，人工加载 V2.0 后应含 6 项中文入口；采集口径以 `docs/demo/media_checklist.md` 为准）。
- [ ] 截图槽位 2：`docs/demo/images/02_studio_inspect_and_sessions.png`（标签 1 只读体检与 `lceda-pro` 状态）。
- [ ] 截图槽位 3：`docs/demo/images/03_studio_dft_canvas.png`（标签 2 交互式 CAD 画布、5 图层开关、双向高亮与筛选）。
- [ ] 截图槽位 4：`docs/demo/images/04_dft_gates_and_refusal.png`（`BoardA_L3` 5 门禁全绿 + `BoardC_Refusal` 中文拒写原因；另补 V2.0 4 道原地门禁全绿与 `太挤自动跳过` 画面）。
- [ ] 截图槽位 5：`docs/demo/images/05_studio_spec_and_preview.png`（标签 3 零 YAML Spec 确认表 + 离线工作台沙盒预览与故障域收敛）。
- [ ] 截图槽位 6：`docs/demo/images/06_eda_delivery_testpoint.png`（EDA 交付副本的新增原生 `TEST` 焊盘 / `L4` 短支路与 `TopSilkscreen` 丝印）。
- [ ] V2.0 新手助手面板关键画面（4 步进度与 `万用表速查`、`🧲 焊接防呆清单` 画布高亮、红/黑表笔双高亮、断电安全锁与 OL 快捷录入、欠压芯片位号定位、导出严格 CSP 离线检查单），可按 `docs/demo/media_checklist.md` 的脱敏与回填规范补入对应槽位或作为补充素材。
- [ ] 完整模式 `run_demo.py --json` 输出留档；若用离线兜底，另附说明。
- [ ] C 板四类拒写输出与前后 SHA256 对比截图。
- [ ] 物理样板实测记录指向 `docs/acceptance/live_bench_<日期>.md`（未实测则明确写“未执行”，目标 ④ 保持 `进行中`）。
