# 目标 ④ 带电样板实测模板（Live Bench Validation Template）

> 用途：在 **2 块真实带电硬件样板**上，按 ≥ 2 个测试工况/板、≥ 1 次故障域收敛与建议切换，完成目标 ④ 的可复核实证。
> 使用方式：复制本文件为 `docs/acceptance/live_bench_<YYYYMMDD>.md`，逐项填写 `<...>` 占位内容；**未实际执行的步骤不得勾选，未实测的读数不得编造**。
> 隐私约束：本模板只允许填写仓库相对路径（如 `examples/boards/BoardA_L3`）、脱敏板卡代号与网络名；**禁止填写真实客户板名、用户名、个人 Windows 绝对路径或任何私有工程信息**。
> 证据纪律：所有结论必须能追溯到命令、退出码、仪器读数、`snapshot_id` 与源工程 SHA256；失败与拒测同样如实记录。

---

## 0. 实测元信息

| 项目 | 填写内容 |
| --- | --- |
| 实测日期 / 时段 | `<YYYY-MM-DD HH:MM>` |
| 执行人（代号即可） | `<operator_id>` |
| 仓库版本 / Commit | `<git rev-parse --short HEAD 的输出>` |
| 测试环境 | `<Windows 版本> / Python <版本> / lceda-pro <版本> / unittest OK` |
| 本记录包含板卡数 | `2`（Board 1：`<...>`；Board 2：`<...>`） |
| 结论汇总 | `<通过 / 部分通过 / 不通过，并注明原因>` |

---

## 1. 板卡档案（每块板复制一份）

### 1.1 Board 1

| 字段 | 填写内容 | 复核对策 |
| --- | --- | --- |
| 板卡名称（脱敏代号） | `<BoardA_L3 / 自定义代号>` | 不得填写私有板名 |
| 工程路径（仓库相对路径） | `examples/boards/BoardA_L3` | 禁止个人绝对路径 |
| 工程输入类型 | `<目录 / .eprj3 清单 / CircuitIR .json>` | 与命令一致 |
| `snapshot_id`（在线） | `<diagnose/inspect 输出的 snapshot_id>` | 必须与观测文件一致 |
| `snapshot_id`（离线，如有） | `<...>` | 用于复核，不得冒充在线 |
| 供电拓扑 | `<LDO / DCDC；器件位号；输入-输出网络>` | 例：LDO，`VIN_5V` → `3V3_LDO` |
| 输入额定 / 限流设计 | `<5.0 V / <限流值> A>` | 与电源设置一致 |
| Spec YAML 路径 | `examples/specs/board_a_spec.yaml` | 与板卡网络一致 |
| 板卡状态 | `<回板裸板 / 已焊功率级 / 已焊全部>` | 影响工况设计 |
| 接地与测点 | `<GND 参考点、关键测试点网络>` | 记录实际探测位置 |

### 1.2 Board 2

| 字段 | 填写内容 | 复核对策 |
| --- | --- | --- |
| 板卡名称（脱敏代号） | `<BoardB_L4 / 自定义代号>` | 不得填写私有板名 |
| 工程路径（仓库相对路径） | `examples/boards/BoardB_L4` | 禁止个人绝对路径 |
| 工程输入类型 | `<目录 / .eprj3 清单 / CircuitIR .json>` | 与命令一致 |
| `snapshot_id`（在线） | `<...>` | 必须与观测文件一致 |
| `snapshot_id`（离线，如有） | `<...>` | 用于复核 |
| 供电拓扑 | `<LDO / DCDC；器件位号；输入-输出网络>` | 例：`VIN_5V` → `VOUT_3V3` |
| 输入额定 / 限流设计 | `<5.0 V / <限流值> A>` | 与电源设置一致 |
| Spec YAML 路径 | `examples/specs/board_b_spec.yaml` | 与板卡网络一致 |
| 板卡状态 | `<回板裸板 / 已焊功率级 / 已焊全部>` | 影响工况设计 |
| 接地与测点 | `<GND 参考点、关键测试点网络>` | 记录实际探测位置 |

---

## 2. 台架仪表与限流电源检查清单（每次上电前逐项确认）

### 2.1 仪表配置

| 检查项 | 要求 | 实测/确认 |
| --- | --- | --- |
| 万用表型号与校准状态 | 记录型号；校准在有效期内 | `<型号 / 有效期>` |
| 直流电压量程 | 覆盖 `0–20 V`，优先手动量程，避免自动换挡跳变 | `<量程>` |
| 电阻/通断量程 | 覆盖 `0–2 MΩ`；测阻值前短接表笔校零 | `<量程 / 校零值>` |
| 表笔与探针 | 表笔无破损；探针适配新增 `TEST` 焊盘间距 | `<确认>` |
| 示波器（可选） | 探头衰减、带宽与地线连接方式已记录 | `<型号 / 设置>` |

### 2.2 可调限流电源（PSU）

| 检查项 | 要求 | 实测/确认 |
| --- | --- | --- |
| 输出电压设定 | 首次上电从 `<4.5 V / 额定值>` 起，逐步逼近额定 | `<设定值>` |
| 限流值设定 | 不超过板卡设计电流与线束额定值的较小者；建议 `<0.2–0.5 A>` 起 | `<限流值>` |
| 过压保护（OVP） | 设定为额定电压的 `<110%>` | `<OVP 值>` |
| 输出开关状态 | **上电前必须 OFF**，接线完成并复核后才允许 ON | `<OFF 确认>` |
| 极性复核 | 红/黑表笔与板卡 `VIN`/`GND` 一一对应 | `<确认>` |
| 线束与夹子 | 无裸露、无短路风险；夹持可靠 | `<确认>` |

### 2.3 操作纪律（断电先于上电）

1. **先断电、后接线**：任何改接、换探针、插拔排线前，PSU 输出必须 OFF 并确认电压已跌落。
2. **先测阻、后上电**：每个供电网络先断电测对地阻值，低于 `min_gnd_resistance_ohm`（默认 50 Ω）一律禁止上电。
3. **先限流、后加压**：首次上电必须限流；出现电流顶到限流值、冒烟、异味或异常发热立即断电。
4. **先记录、后动作**：每个工况先写清测点、量程、命令，再操作；读数与时间同步记录。
5. **断电放电**：容性网络断电后等待 `<≥ 10 s>` 或用合适电阻放电，再测阻值。
6. **单点接地**：示波器与 PSU 地只保留一个参考点，避免地环路影响读数。

---

## 3. 多工况测量记录（Board 1）

> 每块板至少覆盖 3 个工况：**断电阻值检查 → 上电正常工况 → 上电故障工况**。故障工况优先选择可安全复现的 `EN` 下拉或限流跌落，禁止强行短路。
> `fault_domains` 只记录发生变化的域（`domain_id: 旧状态 → 新状态`）；`recommended_option` 记录切换前后 `option_id`。

| # | 阶段 | 时间 | 测点 / 网络 | 仪器 / 量程 | 读数 | 单位 | 执行的命令 | `power_safe_to_energize` | `fault_domains` 收敛变化 | `recommended_option` 切换 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | 断电：对地阻值 | `<HH:MM:SS>` | `VIN_5V` → `GND` | 万用表 / `<2 kΩ>` | `<...>` | `ohm` | `diagnose ... --observations obs_1.json --json` | `<false>` | `<rail:VIN_5V: candidate → ...>` | `<option_id 旧 → 新>` |
| 2 | 断电：输出对地阻值 | `<HH:MM:SS>` | `<3V3_LDO>` → `GND` | 万用表 / `<2 kΩ>` | `<...>` | `ohm` | 同上（合并观测） | `<false / true>` | `<...>` | `<...>` |
| 3 | 上电：正常工况 | `<HH:MM:SS>` | `<VIN_5V>` / `<3V3_LDO>` | 万用表 / `<20 VDC>` | `<...>` | `V` | `diagnose ... --observations obs_2.json --json` | `<true>` | `<...>` | `<...>` |
| 4 | 上电：故障工况（EN 下拉 / 限流跌落） | `<HH:MM:SS>` | `<EN_LDO>` / `<3V3_LDO>` | 万用表 / 示波器 | `<...>` | `V` | `diagnose ... --observations obs_3.json --json` | `<true / false>` | `<rail:3V3_LDO: ruled_out → suspect>` | `<option_id 旧 → 新>` |

### 3.1 Board 1 关键结论

- 工况 1–2 是否全部通过断电安全门禁：`<是 / 否，原因>`
- 故障工况的可复现条件：`<EN 下拉电阻值 / 限流值 / 负载条件>`
- 故障域收敛链路：`<domain_id 状态变化序列>`
- 建议切换链路：`<recommended_option option_id 变化序列，附 source=deterministic/llm_grounded>`
- 证据文件：`<obs_1.json / obs_2.json / obs_3.json / state_*.json 路径>`

---

## 4. 多工况测量记录（Board 2）

| # | 阶段 | 时间 | 测点 / 网络 | 仪器 / 量程 | 读数 | 单位 | 执行的命令 | `power_safe_to_energize` | `fault_domains` 收敛变化 | `recommended_option` 切换 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | 断电：对地阻值 | `<HH:MM:SS>` | `VIN_5V` → `GND` | 万用表 / `<2 kΩ>` | `<...>` | `ohm` | `diagnose ... --observations obs_1.json --json` | `<false>` | `<...>` | `<...>` |
| 2 | 断电：输出对地阻值 | `<HH:MM:SS>` | `<VOUT_3V3>` → `GND` | 万用表 / `<2 kΩ>` | `<...>` | `ohm` | 同上（合并观测） | `<false / true>` | `<...>` | `<...>` |
| 3 | 上电：正常工况 | `<HH:MM:SS>` | `<VIN_5V>` / `<VOUT_3V3>` | 万用表 / `<20 VDC>` | `<...>` | `V` | `diagnose ... --observations obs_2.json --json` | `<true>` | `<...>` | `<...>` |
| 4 | 上电：故障工况（EN 下拉 / 限流跌落） | `<HH:MM:SS>` | `<使能网络>` / `<输出网络>` | 万用表 / 示波器 | `<...>` | `V` | `diagnose ... --observations obs_3.json --json` | `<true / false>` | `<...>` | `<...>` |

### 4.1 Board 2 关键结论

- 工况 1–2 是否全部通过断电安全门禁：`<是 / 否，原因>`
- 故障工况的可复现条件：`<EN 下拉电阻值 / 限流值 / 负载条件>`
- 故障域收敛链路：`<domain_id 状态变化序列>`
- 建议切换链路：`<recommended_option option_id 变化序列，附 source=deterministic/llm_grounded>`
- 证据文件：`<obs_1.json / obs_2.json / obs_3.json / state_*.json 路径>`

---

## 5. 标准化 `observations.json` 片段

> 字段约束：顶层 `snapshot_id` 必须与本次 `diagnose` 读取的快照一致；`observations[].kind` 支持 `resistance` / `continuity` / `voltage` / `enable` / `ratio` 等；`unit` 与 `value` 必须成对且量纲正确。
> 每行观测会由加载器补齐 `observation_id` 与 `snapshot_id`，因此最小可用文件只需 `kind` / `value` / `unit` / `net_names`。

```json
{
  "schema_version": "1.0",
  "snapshot_id": "<与 diagnose 输出一致的 snapshot_id>",
  "observations": [
    {
      "kind": "resistance",
      "value": 1500,
      "unit": "ohm",
      "net_names": ["VIN_5V", "GND"]
    },
    {
      "kind": "resistance",
      "value": 1200,
      "unit": "ohm",
      "net_names": ["3V3_LDO", "GND"]
    },
    {
      "kind": "voltage",
      "value": 5.02,
      "unit": "V",
      "net_names": ["VIN_5V", "GND"]
    },
    {
      "kind": "voltage",
      "value": 0.12,
      "unit": "V",
      "net_names": ["3V3_LDO", "GND"]
    }
  ]
}
```

填写检查：

- [ ] `snapshot_id` 与当次在线快照一致，不是上一块板或上一次重跑的旧值。
- [ ] 每个 `net_names` 组合都出现在板卡网表中（拼写与大小写一致）。
- [ ] 阻值使用 `ohm`（或 `kOhm` / `MOhm` 并在记录中注明换算），电压使用 `V` / `mV`。
- [ ] 故障工况读数单独成文件，不覆盖正常工况，便于复算收敛链路。
- [ ] 未实际测量的行已删除，不以示例值占位。

---

## 6. 精确命令

以下命令均在仓库根目录执行；`<...>` 按本次实测替换，**不得写入个人绝对路径**。

### 6.1 在线三态诊断

```powershell
# 工况 1：仅断电安全门禁（无观测）
python -m boardbringup diagnose examples/boards/BoardA_L3 `
  --mode online `
  --spec examples/specs/board_a_spec.yaml `
  --json

# 工况 2：断电电阻测量
python -m boardbringup diagnose examples/boards/BoardA_L3 `
  --mode online `
  --spec examples/specs/board_a_spec.yaml `
  --observations bench/board_a/obs_2.json `
  --json

# 工况 3：上电正常 / 故障工况
python -m boardbringup diagnose examples/boards/BoardA_L3 `
  --mode online `
  --spec examples/specs/board_a_spec.yaml `
  --observations bench/board_a/obs_3.json `
  --json
```

### 6.2 Board 2 同构命令

```powershell
python -m boardbringup diagnose examples/boards/BoardB_L4 `
  --mode online `
  --spec examples/specs/board_b_spec.yaml `
  --observations bench/board_b/obs_3.json `
  --json
```

### 6.3 导出离线工作台（用于现场点击复核与留档）

```powershell
python -m boardbringup workbench export examples/boards/BoardA_L3 `
  --mode online `
  --spec examples/specs/board_a_spec.yaml `
  --observations bench/board_a/obs_3.json `
  --out bench/board_a/workbench_board_a.html `
  --json
```

> `--out` 必须位于源工程之外；命令会拒绝写入源工程目录。导出的 HTML 为单文件、零外链，可直接双击打开。

### 6.4 命令结果记录要求

| 字段 | 从何处取 | 必须一致 |
| --- | --- | --- |
| `snapshot_id` | 命令 stdout 的 JSON | 与观测文件顶层一致 |
| `power_safe_to_energize` | 命令 stdout 的 JSON | 与上电动作实际许可一致 |
| `fault_domains[].status` | 命令 stdout 的 JSON | 与表格收敛链路一致 |
| `recommended_option.option_id` / `.source` | 命令 stdout 的 JSON | 与建议切换链路一致 |
| 退出码 | `$LASTEXITCODE` | 成功为 `0`；失败必须记录原因 |

---

## 7. 完成清单

### 7.1 目标 ④ 最低门槛

- [ ] 已对 **2 块真实带电硬件样板**完成实测，板卡档案与 `snapshot_id` 均已记录。
- [ ] 每块板完成 **≥ 2 个测试工况**，且覆盖“断电阻值检查 → 上电正常工况 → 上电故障工况”链路。
- [ ] 至少完成 **1 次故障域收敛与建议切换**：`fault_domains` 有状态变化，且 `recommended_option` 随之切换。
- [ ] 每块板均有独立的 `observations.json` 与 `diagnose --json` 输出留档。
- [ ] 每块板至少导出 1 份离线工作台 HTML，并现场验证点击焊盘/测试点可同步测量选项。
- [ ] 断电锁在未通过阻值检查时确实阻止了通电测量；录入合格阻值后解锁行为与记录一致。

### 7.2 安全与证据

- [ ] 全部上电操作均在 PSU 限流与 OVP 设置完成后进行，且上电前 PSU 输出为 OFF。
- [ ] 未发生强行短接、绕过限流或带电改线。
- [ ] 源工程 SHA256 在实测前后保持一致（如涉及 `dft apply`，另附源 SHA256 对比）。
- [ ] 失败、拒测、异常读数均已如实记录，未用“通过”覆盖。

### 7.3 文档与隐私

- [ ] 本记录只使用仓库相对路径与脱敏板卡代号。
- [ ] 未出现真实客户板名、用户名、个人 Windows 绝对路径或私有工程内容。
- [ ] 截图/视频已裁掉与实测无关的桌面、通知与个人信息。
- [ ] 本模板中的 `<...>` 占位符已全部替换为真实内容，或明确标注“未执行”。

---

## 8. 复核签字

| 角色 | 代号 | 日期 | 结论 |
| --- | --- | --- | --- |
| 实测执行 | `<...>` | `<...>` | `<通过 / 不通过>` |
| 安全复核 | `<...>` | `<...>` | `<确认限流与断电纪律>` |
| 证据复核 | `<...>` | `<...>` | `<snapshot_id / SHA256 / 命令输出一致>` |
