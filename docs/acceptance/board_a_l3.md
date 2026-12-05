# BoardA_L3 Phase 2 验收记录（L3 严格落盘）

- 用例：Phase 2 / 目标 ① 严格 `L3` 落盘、目标 ② 后端分页未读全拦截、目标 ③ 确定性重跑
- 结论：**L3 交付通过**；注入拦截按预期拒绝；连续重跑结果一致，源工程零改动。
- 记录性质：本文为实测记录摘录，命令、状态码与关键字段均来自当次实际运行，不对未执行的步骤作推断。

## 1. 源工程与快照

| 项目 | 值 |
| --- | --- |
| 源工程 | `examples/boards/BoardA_L3/BoardA_L3.eprj3` |
| 源工程 SHA256 | `d53e56f812625ac85f8115591aad0286eda056529993988971048c016e27040c` |
| 在线 `snapshot_id` | `663639d311a6617959e0bde26c26f04e5aae747620a135a820296274092ad7f5` |
| 离线 `snapshot_id` | `1efbd22633db3e07d4a19648300feeb6cbd64bc5474b765e7f774afbdbe27354` |
| 配套 BringupSpec | `examples/specs/board_a_spec.yaml` |

## 2. 基础网表

在线读取得到 5 个网络、10 个焊盘、5 条走线：

网络清单：`3V3_LDO`、`EN_LDO`、`FB_DIV`、`GND`、`VIN_5V`。

| 统计项 | 实测值 |
| --- | ---: |
| 网络数 | 5 |
| 焊盘数 | 10 |
| 走线数 | 5 |

## 3. 目标 ①：严格 L3 落盘

执行命令：

```powershell
python -m boardbringup dft apply examples/boards/BoardA_L3 `
  --out-project <temp>/BoardA_out `
  --net 3V3_LDO `
  --allow-levels L3 `
  --no-prefer-reuse `
  --json
```

关键结果：

| 字段 | 实测值 |
| --- | --- |
| 退出码 | `RC=0` |
| `status` | `delivered` |
| `delivered` | `true` |
| `selected_level` | `L3` |
| `action` | `add_l3` |

### 3.1 交付门禁（5/5 通过）

| 门禁 | 结果 | 说明 |
| --- | --- | --- |
| `explicit_save` | `pass` | 保存接口明确返回成功 |
| `reopen_readback` | `pass` | 关闭后重开回读新增图元一致 |
| `ratline_zero` | `pass` | 目标网络飞线分页读全且为零 |
| `detailed_drc` | `pass` | 完整 DRC 执行且无新增违例 |
| `testpoint_export` | `pass` | 测试点导出包含预期新增记录 |

### 3.2 重开在线实证

对落盘副本重新执行在线 `inspect`，读出新增原生测试点：

| 字段 | 实测值 |
| --- | --- |
| 测试点 ID | `tp:43e45245aa568bcf` |
| 网络 | `3V3_LDO` |
| 坐标 | `(400.0, 400.0) mil` |
| 层 | `TopLayer` |
| 走线总数 | `6` |

新增测试点为原生 `TEST` 焊盘，坐标与层均来自重开后的在线回读，而非写入前内存态。

## 4. 目标 ②：真实后端分页未读全拦截

使用 `IncompleteRatlineBackend` 注入“`ratline` 分页未读全”的真实后端行为：

| 字段 | 实测值 |
| --- | --- |
| `status` | `rejected` |
| `delivered` | `false` |
| 拦截门禁 | `ratline_zero` 报错拦截 |
| 目标目录产物 | 未产出任何文件 |

结论：飞线数据不完整时系统按 Fail-Closed 拒绝交付，未生成半成品工程副本。

## 5. 目标 ③：确定性重跑

连续 2 次执行以下三组命令：

```powershell
python -m boardbringup inspect examples/boards/BoardA_L3 --mode online
python -m boardbringup inspect examples/boards/BoardA_L3 --mode offline
python -m boardbringup dft plan --mode online examples/boards/BoardA_L3
```

结果：

- 两次在线 `inspect` 输出完全一致；
- 两次离线 `inspect` 输出完全一致；
- 两次 `dft plan --mode online` 一致，均为 `decisions=5`、`refusals=0`；
- 重跑前后源工程 `BoardA_L3.eprj3` SHA256 保持
  `d53e56f812625ac85f8115591aad0286eda056529993988971048c016e27040c`，零变动。

## 6. 复核与取证边界

本记录整理时实际复核了以下项目：

| 复核项 | 命令/方法 | 结果 |
| --- | --- | --- |
| 源工程指纹 | `Get-FileHash ... -Algorithm SHA256` | 与记录一致 |
| 离线快照 | `python -m boardbringup inspect examples/boards/BoardA_L3 --mode offline` | `snapshot_id` 与记录一致 |
| Spec 可加载 | `load_bringup_spec(Path("examples/specs/board_a_spec.yaml"))` | 解析成功，`components=()` |

在线快照、原生测试点 ID 与门禁时序属于原在线实测取证范围；本次离线复核不重新拉起官方 CLI 会话，因此不对在线数值作二次推断。
