# BoardBringup 演示素材采集与回填清单（6 图 + 1 视频）

> 用途：统一约定截图与演示视频的采集、脱敏与回填流程，供参赛提交（`#嘉立创EDA AI生态热身赛`）与 README 展示使用。
> 统一图片目录：所有截图最终存放在 **`docs/demo/images/`**。
> 重要：截图 PNG 尚未录制落盘前，三份文档中均不得出现裸写的图片链接；本文档与其它文档统一使用「结构化表格 + 注释掉的 Markdown 占位」，待截图落盘后再取消注释，避免破图。
> 通用脱敏红线（**每张图都必须遵守**）：不出现个人用户名、个人本机绝对路径（盘符用户目录）、私有工程名、密钥/token；终端只保留仓库相对路径或 `$demoOut`；画面保留说明性 `demo` 字样可，但不得暴露真实身份信息。

---

## 0. 统一采集约定

| 项目 | 约定 |
| --- | --- |
| 图片目录 | `docs/demo/images/`（不存在时先创建；`images/` 随仓库提交，仅放脱敏后图片） |
| 截图分辨率 | `1920×1080`（或至少 `1600×900`，保持 16:9） |
| 浏览器缩放 | Studio 页面统一 `Ctrl+0` 恢复 `100%`；EDA 缩放到能清晰看清 `TEST` 焊盘与丝印 |
| 命名规范 | `01_eda_eext_menu.png` … `06_eda_delivery_testpoint.png`（与下表一一对应） |
| 视频格式 | `.mp4`（H.264），完整版 3–5 分钟 + 2 分钟快览剪辑各一份 |
| 脱敏复核 | 每张图落盘前逐项核对下方「必须避开的隐私项」 |
| 回填顺序 | 先落盘 → 校验无隐私项 → 再取消注释/插入正文 |

---

## 1. `docs/demo/images/01_eda_eext_menu.png`

| 字段 | 内容 |
| --- | --- |
| 展示目标 | 证明普通嘉立创 EDA 用户可通过顶部 `BoardBringup` 菜单一键进入 Studio / DFT / 回板排障工作台 |
| 捕获步骤 | 1) 双击 `安装EDA插件.bat` 或运行 `python scripts/install_eext.py --no-reveal --json`；2) 打开嘉立创 EDA 专业版，按 **设置 → 扩展 → 扩展管理器 → 加载扩展** 人工加载 `dist/boardbringup-entry_v1.5.0.eext`；3) 在 `home`（或 `schematic` / `pcb`）顶部点开 `BoardBringup` 菜单，展开全部五项后截图 |
| 画面必须包含 | 菜单标题 `BoardBringup` 与五项：`打开 Studio`、`投板前 DFT`、`回板排障工作台`、`安装与使用指引`、`关于 BoardBringup` |
| 分辨率/缩放建议 | `1920×1080`，EDA 100% 缩放，菜单完整展开不被裁切 |
| 必须避开的隐私项 | 顶部菜单栏个人账号名/头像、工程名、绝对路径、任何云同步账号信息 |
| 回填到 `README.md` | 在 **第 4.7 节「界面与演示预览（截图与视频槽位）」** 将槽位 `01` 状态改为 `已回填`，并取消对应 `<!-- ![...](docs/demo/images/01_eda_eext_menu.png) -->` 外层注释（**确认文件存在后**再操作） |
| 回填到 `submission_post.md` | 在“第 5 节 演示视频与截图回填位”表格槽位 1 标记为已回填，并取消对应 `<!-- ... -->` 注释 |

## 2. `docs/demo/images/02_studio_inspect_and_sessions.png`

| 字段 | 内容 |
| --- | --- |
| 展示目标 | 证明「当前嘉立创 EDA 已打开工程」只读导入与只读体检能力 |
| 捕获步骤 | 1) `python -m boardbringup ui`；2) 落在标签 `1. 工程与体检`；3) 通过 `刷新检测` 选中嘉立创 EDA 中已打开的工程，或使用内置样板；4) 点击 `只读体检当前工程`，展示体检摘要与 `lceda-pro` 状态徽标后截图 |
| 画面必须包含 | 标签 `1. 工程与体检`、`嘉立创 EDA 中已打开的工程` + `刷新检测`、主按钮 `只读体检当前工程`、体检摘要（`snapshot_id`、网络/焊盘统计）、`lceda-pro` 状态徽标 |
| 分辨率/缩放建议 | `1920×1080`，浏览器 `Ctrl+0` 100%；摘要卡片完整可见 |
| 必须避开的隐私项 | 浏览器地址栏中的个人绝对路径、收藏夹/账号、工程真实绝对路径（用 `$demoOut` 占位或裁切） |
| 回填到 `README.md` | 在 **第 4.7 节「界面与演示预览（截图与视频槽位）」** 将槽位 `02` 状态改为 `已回填`，并取消对应 `<!-- ![...](docs/demo/images/02_studio_inspect_and_sessions.png) -->` 外层注释（确认存在后） |
| 回填到 `submission_post.md` | 槽位 2 标记已回填并取消对应注释 |

## 3. `docs/demo/images/03_studio_dft_canvas.png`

| 字段 | 内容 |
| --- | --- |
| 展示目标 | 证明交互式 CAD 板图、5 图层开关与图元/决策表双向网络高亮 |
| 捕获步骤 | 1) 完成第 1 步只读体检；2) 切到标签 `2. 投板前 · DFT 画布与交付`；3) 滚轮缩放/拖拽并用 `适应窗口`，点选某带网络图元触发双向高亮，展开逐网络决策筛选后截图 |
| 画面必须包含 | 标签 `2. 投板前 · DFT 画布与交付`、画布缩放（`+`、`−`、`适应窗口`）、5 图层开关（`顶层铜`、`底层铜`、`过孔`、`器件位号`、`覆铜区`）、逐网络决策筛选（`全部`/`电源轨`/`需补点(L3/L4)`/`仅复用(L0/L1)` + 搜索框）、当前高亮网络名 |
| 分辨率/缩放建议 | `1920×1080`；浏览器 100%；画布铺满主区域、图例可见 |
| 必须避开的隐私项 | 输出目录绝对路径（`输出目录` 字段）、浏览器个人路径、真实私有网络名（如需可用脱敏样板网络名） |
| 回填到 `README.md` | 在 **第 4.7 节「界面与演示预览（截图与视频槽位）」** 将槽位 `03` 状态改为 `已回填`，并取消对应 `<!-- ![...](docs/demo/images/03_studio_dft_canvas.png) -->` 外层注释（确认存在后） |
| 回填到 `submission_post.md` | 槽位 3 标记已回填并取消对应注释 |

## 4. `docs/demo/images/04_dft_gates_and_refusal.png`

| 字段 | 内容 |
| --- | --- |
| 展示目标 | 证明 `BoardA_L3` 5 道 Fail-Closed 门禁全绿交付，以及 `BoardC_Refusal` 中文拒写原因 |
| 捕获步骤 | 1) 标签 2 对 `BoardA_L3` 点 `在独立副本补点并验证`，待 `异步任务门禁` 5 道门禁全部转绿后截取门禁卡片；2) 切换到 `BoardC_Refusal`，展开 `拒写原因（中文解释）` 截取中文拒写说明；3) 若两张信息量太大，可分别截为两张子图并在此槽位说明“分图 A/B” |
| 画面必须包含 | 门禁名称逐字：`explicit_save`、`reopen_readback`、`ratline_zero`、`detailed_drc`、`testpoint_export` 全绿；`BoardC_Refusal` 的中文拒写原因（对应 `NET_POUR`/`NET_KEEPOUT`/`NET_EDGE`/`NET_DENSE` 四类） |
| 分辨率/缩放建议 | `1920×1080`；门禁卡片与拒写列表同屏或分两图；文字清晰不压缩糊化 |
| 必须避开的隐私项 | 交付副本绝对路径（用相对路径/`$demoOut` 占位）、浏览器账号、私有工程名 |
| 回填到 `README.md` | 在 **第 4.7 节「界面与演示预览（截图与视频槽位）」** 将槽位 `04` 状态改为 `已回填`，并取消对应 `<!-- ![...](docs/demo/images/04_dft_gates_and_refusal.png) -->` 外层注释（确认存在后） |
| 回填到 `submission_post.md` | 槽位 4 标记已回填并取消对应注释 |

## 5. `docs/demo/images/05_studio_spec_and_preview.png`

| 字段 | 内容 |
| --- | --- |
| 展示目标 | 证明零 YAML Spec 推断确认 + 离线工作台沙盒预览与故障域收敛 |
| 捕获步骤 | 1) 标签 `3. 回板后 · 规格与排障工作台`，点 `自动推断 Spec 草稿`，核对电源轨表格并勾选 `我已核对所有电源轨、参考地及默认 50Ω 断电安全参考值`，点 `确认生效 Spec`；2) 点 `导出离线 HTML 工作台` 后点 `在下方隔离预览`；3) 演示断电锁 → 录入 `VIN_5V`/`3V3_LDO` 对地阻值解锁 `POWER CHECKS PASS` → 录入欠压观测使 `rail:VIN_5V=ruled_out`、`rail:3V3_LDO=suspect` 后截图 |
| 画面必须包含 | 标签 `3. 回板后 · 规格与排障工作台`、`自动推断 Spec 草稿`、`确认生效 Spec`、勾选框文案、电源轨表格列、`导出离线 HTML 工作台`、`在下方隔离预览`、故障域收敛结果 |
| 分辨率/缩放建议 | `1920×1080`；如上下两部分信息量大，可截两张（Spec 确认表 / 沙盒预览与收敛），本槽位合并提交并在图注注明分图 |
| 必须避开的隐私项 | `定位 HTML 文件` 弹出的绝对路径、浏览器路径、真实板名如敏感则脱敏 |
| 回填到 `README.md` | 在 **第 4.7 节「界面与演示预览（截图与视频槽位）」** 将槽位 `05` 状态改为 `已回填`，并取消对应 `<!-- ![...](docs/demo/images/05_studio_spec_and_preview.png) -->` 外层注释（确认存在后） |
| 回填到 `submission_post.md` | 槽位 5 标记已回填并取消对应注释 |

## 6. `docs/demo/images/06_eda_delivery_testpoint.png`

| 字段 | 内容 |
| --- | --- |
| 展示目标 | 证明交付副本在嘉立创 EDA 内可见新增原生 `TEST` 焊盘 / `L4` 短支路与 `TopSilkscreen` 丝印 |
| 捕获步骤 | 1) 运行 B 板 strict `L4` 交付命令得到交付副本（`--out-project "$demoOut\board_b_l4"`）；2) 用嘉立创 EDA 打开该副本的 `.eprj3`；3) 放大到目标网络 `VOUT_3V3`，展示新增原生 `TEST` 焊盘、单条短支路与 `TopSilkscreen` 丝印文字后截图 |
| 画面必须包含 | 新增原生 `TEST` 焊盘（`padType=TEST`）、`L4` 单条短支路、`TopSilkscreen` 丝印文字 |
| 分辨率/缩放建议 | `1920×1080`；EDA 缩放至 `TEST` 焊盘与丝印清晰可辨 |
| 必须避开的隐私项 | EDA 工程树中的个人绝对路径、账号名、私有工程名（交付副本目录用相对路径/`$demoOut` 展示） |
| 回填到 `README.md` | 在 **第 4.7 节「界面与演示预览（截图与视频槽位）」** 将槽位 `06` 状态改为 `已回填`，并取消对应 `<!-- ![...](docs/demo/images/06_eda_delivery_testpoint.png) -->` 外层注释（确认存在后） |
| 回填到 `submission_post.md` | 槽位 6 标记已回填并取消对应注释 |

---

## 7. 演示视频（1 段完整版 + 2 分钟快览）

| 字段 | 内容 |
| --- | --- |
| 展示目标 | 端到端串联镜段 1–6：`.eext` 入口 → Studio 标签 1+2 → A/B 正例 + C 反例 → 标签 3 Spec → 离线工作台三态 → 一键复跑结论 |
| 采集方式 | 按 `docs/demo/demo_script.md` 的分镜脚本录制；完整版 3–5 分钟，快览版约 2 分钟（必留镜头见表 3.1） |
| 格式与规格 | `.mp4` / H.264，`1920×1080`，≥ 30 fps，字幕只写结论 |
| 必须避开的隐私项 | 个人用户名、个人本机绝对路径、私有工程名、密钥/token；终端含路径处改用相对路径或 `$demoOut`；桌面通知/聊天窗口关闭 |
| 回填到 `README.md` | 在 **第 4.7 节「界面与演示预览（截图与视频槽位）」** 将“视频”行状态改为 `已回填` 并附上真实视频链接，同步按实际完成情况更新第 8 节验收表第 ⑤ 行 |
| 回填到 `submission_post.md` | 将“第 5 节 `demo_video_url: <在此粘贴演示视频链接>`”替换为真实链接 |
| 诚实边界 | 视频不得声称目标 ④ 带电样板实测或 ⑤ 视频录制“已完成”；④ 读数以 `docs/acceptance/live_bench_<日期>.md` 为准，均为 `进行中` |

---

## 8. 回填自检与破图规避

1. **先落盘再引用**：任何指向 `docs/demo/images/` 的图片引用，只在对应文件真实存在后才取消注释或插入正文，杜绝破图。
2. **占位统一用注释**：未落盘前一律保留注释形式的 Markdown 占位（示例见第 9 节代码块），不写成可直接渲染的图片。
3. **隐私二次核对**：逐图确认无用户名、个人绝对路径、私有工程名、密钥/token。
4. **回填一致性**：`README.md` 与 `docs/demo/submission_post.md` 两处引用同一文件名，编号与本文档槽位一致（01–06）。
5. **视频与截图对齐**：视频中出现的画面应与 6 张截图对应的功能一致，便于评审交叉核对。

---

## 9. 回填图片 Markdown 语法（确认文件存在后再取消注释使用）

> 以下代码块为**待用模板**，文件尚未落盘时请保持注释状态，避免破图。取消注释前逐一确认 `docs/demo/images/` 下文件已存在。
> 注意文档相对路径差异：根目录 `README.md` 使用 `docs/demo/images/...`；位于 `docs/demo/` 目录下的 `submission_post.md` 等文档使用 `images/...`。

**根目录 `README.md`（§4.7）回填语法：**

```markdown
<!-- 01 --> <!-- ![嘉立创 EDA 顶部 BoardBringup 菜单](docs/demo/images/01_eda_eext_menu.png) -->
<!-- 02 --> <!-- ![Studio 标签 1 只读体检与 lceda-pro 状态](docs/demo/images/02_studio_inspect_and_sessions.png) -->
<!-- 03 --> <!-- ![Studio 标签 2 交互式 CAD 画布](docs/demo/images/03_studio_dft_canvas.png) -->
<!-- 04 --> <!-- ![5 道门禁与中文拒写原因](docs/demo/images/04_dft_gates_and_refusal.png) -->
<!-- 05 --> <!-- ![Studio 标签 3 Spec 确认与沙盒预览](docs/demo/images/05_studio_spec_and_preview.png) -->
<!-- 06 --> <!-- ![EDA 交付副本原生 TEST 焊盘与丝印](docs/demo/images/06_eda_delivery_testpoint.png) -->
```

**`docs/demo/submission_post.md`（位于 `docs/demo/` 下）回填语法：**

```markdown
<!-- 01 --> <!-- ![嘉立创 EDA 顶部 BoardBringup 菜单](images/01_eda_eext_menu.png) -->
<!-- 02 --> <!-- ![Studio 标签 1 只读体检与 lceda-pro 状态](images/02_studio_inspect_and_sessions.png) -->
<!-- 03 --> <!-- ![Studio 标签 2 交互式 CAD 画布](images/03_studio_dft_canvas.png) -->
<!-- 04 --> <!-- ![5 道门禁与中文拒写原因](images/04_dft_gates_and_refusal.png) -->
<!-- 05 --> <!-- ![Studio 标签 3 Spec 确认与沙盒预览](images/05_studio_spec_and_preview.png) -->
<!-- 06 --> <!-- ![EDA 交付副本原生 TEST 焊盘与丝印](images/06_eda_delivery_testpoint.png) -->
```
