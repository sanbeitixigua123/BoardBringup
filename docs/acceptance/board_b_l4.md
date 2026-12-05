# BoardB_L4 Phase 2 验收记录（L4 短支路落盘）

- 用例：Phase 2 / 目标 ① 严格 `L4` 短支路落盘、目标 ② 写后重开 DRC 不完整拦截、目标 ③ 确定性重跑
- 结论：**L4 短支路交付通过**；写后重开 `INCOMPLETE_RESULT` 被按预期拦截；连续重跑一致，源工程零改动。
- 记录性质：本文为实测记录摘录，命令、状态码与关键字段均来自当次实际运行，不对未执行的步骤作推断。

## 1. 源工程与快照

| 项目 | 值 |
| --- | --- |
| 源工程 | `examples/boards/BoardB_L4/BoardB_L4.eprj3` |
| 源工程 SHA256 | `aa8266a2dda7ffc8b0d9d20d6c3f3cce9130e630dc0bc44ca9402a5d86ee26d2` |
| 在线 `snapshot_id` | `e0a35891511b4eacb003b1e4ade2f612b81cfe35bb88c3c0b62c3a79fcd6e4c7` |
| 离线 `snapshot_id` | `706d8afaad67a8c2d6d840e0691a192cdb5b1d47e37973b77ddec88527a75c73` |
| 配套 BringupSpec | `examples/specs/board_b_spec.yaml` |

## 2. 基础网表

网络清单：`GND`、`VIN_5V`、`VOUT_3V3`。

| 统计项 | 实测值 |
| --- | ---: |
| 网络数 | 3 |
| 焊盘数 | 6 |
| 走线数 | 3 |

## 3. 目标 ①：严格 L4 短支路落盘

执行命令：

```powershell
python -m boardbringup dft apply examples/boards/BoardB_L4 `
  --out-project <temp>/BoardB_out `
  --net VOUT_3V3 `
  --allow-levels L3,L4 `
  --no-prefer-reuse `
  --json
```

关键结果：

| 字段 | 实测值 |
| --- | --- |
| 退出码 | `RC=0` |
| `status` | `delivered` |
| `delivered` | `true` |
| `selected_level` | `L4` |
| `action` | `add_l4` |

### 3.1 交付门禁（5/5 通过）

| 门禁 | 结果 | 说明 |
| --- | --- | --- |
| `explicit_save` | `pass` | 保存接口明确返回成功 |
| `reopen_readback` | `pass` | 关闭后重开回读新增图元一致 |
| `ratline_zero` | `pass` | 目标网络飞线分页读全且为零 |
| `detailed_drc` | `pass` | 完整 DRC 执行且无新增违例 |
| `testpoint_export` | `pass` | 测试点导出包含预期新增记录 |

### 3.2 重开在线实证

对落盘副本重新执行在线 `inspect`，读出新增原生测试点与短支路：

| 字段 | 实测值 |
| --- | --- |
| 测试点 ID | `tp:8f90aa2ac19b726a` |
| 网络 | `VOUT_3V3` |
| 坐标 | `(350.0, 335.0) mil` |
| 层 | `TopLayer` |
| 新增短支路走线 | 有，已随 L4 落盘 |
| 走线总数 | 由 `3` 增至 `5` |
| 顶层丝印 | 已新增，在线回读可见 |

## 4. 目标 ②：写后重开 DRC 不完整拦截

使用 `IncompletePostWriteDrcBackend` 注入“写后重开 DRC 返回 `INCOMPLETE_RESULT`”的真实后端行为：

| 字段 | 实测值 |
| --- | --- |
| `status` | `rejected` |
| `delivered` | `false` |
| 拦截门禁 | `detailed_drc` 报错拦截 |
| 目标目录产物 | 未产出任何文件 |

结论：写后重开 DRC 结果不完整时不放行，目标目录没有残留半成品交付物。

## 5. 目标 ③：确定性重跑

连续 2 次执行以下三组命令：

```powershell
python -m boardbringup inspect examples/boards/BoardB_L4 --mode online
python -m boardbringup inspect examples/boards/BoardB_L4 --mode offline
python -m boardbringup dft plan --mode online examples/boards/BoardB_L4
```

结果：

- 两次在线 `inspect` 输出完全一致；
- 两次离线 `inspect` 输出完全一致；
- 两次 `dft plan --mode online` 一致，均为 `decisions=3`、`refusals=0`；
- 重跑前后源工程 `BoardB_L4.eprj3` SHA256 保持
  `aa8266a2dda7ffc8b0d9d20d6c3f3cce9130e630dc0bc44ca9402a5d86ee26d2`，零变动。

## 6. 复核与取证边界

本记录整理时实际复核了以下项目：

| 复核项 | 命令/方法 | 结果 |
| --- | --- | --- |
| 源工程指纹 | `Get-FileHash ... -Algorithm SHA256` | 与记录一致 |
| 离线快照 | `python -m boardbringup inspect examples/boards/BoardB_L4 --mode offline` | `snapshot_id` 与记录一致 |
| Spec 可加载 | `load_bringup_spec(Path("examples/specs/board_b_spec.yaml"))` | 解析成功，`components=()` |

在线快照、测试点 ID、短支路与丝印属于原在线实测取证范围；本次离线复核不重新拉起官方 CLI 会话，因此不对在线数值作二次推断。
