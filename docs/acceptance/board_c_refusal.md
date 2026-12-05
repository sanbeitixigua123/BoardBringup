# BoardC_Refusal Phase 2 验收记录（几何边界安全拒写）

- 用例：Phase 2 / 目标 ② 4 类几何边界安全拒写、目标 ③ 确定性重跑
- 结论：4 个高风险网络全部按 Fail-Closed 拒绝，均未产出目标工程目录；连续重跑一致，源工程零改动。
- 记录性质：本文为实测记录摘录，命令、状态码、主因与细节码均来自当次实际运行；本文沿用任务给定的目标编号（②、③）。

## 1. 源工程与快照

| 项目 | 值 |
| --- | --- |
| 源工程 | `examples/boards/BoardC_Refusal/BoardC_Refusal.eprj3` |
| 源工程 SHA256 | `57672620bc1a21a50893ca924d53420debb71b2dc1d677e8889bc9138b996745` |
| 在线 `snapshot_id` | `54c6e77036de79737929036239cda2bd94ee3784eca1baa5d413083f22c6b7f7` |
| 离线 `snapshot_id` | `91d6447d18c72c3721f911f80728338792e265f59d323d96f5520dfdd924a092` |

## 2. 基础网表

网络清单（8 个）：`GUARD_A`、`GUARD_B`、`GUARD_C`、`GUARD_D`、`NET_POUR`、`NET_KEEPOUT`、`NET_EDGE`、`NET_DENSE`。

| 统计项 | 实测值 |
| --- | ---: |
| 网络数 | 8 |
| 焊盘数 | 14 |
| 走线数 | 10 |

## 3. 目标 ②：4 类几何边界安全拒写

统一命令形态：

```powershell
python -m boardbringup dft apply examples/boards/BoardC_Refusal `
  --out-project <temp>/BoardC_out `
  --net <NET> `
  --allow-levels L3,L4 `
  --no-prefer-reuse `
  --json
```

四个网络分别执行，结果均为 `RC=2`、`status="refused"`、`delivered=false`、`out_exists=false`。

| 目标网络 | 主因 | 细节码 | 退出码 | `status` | `delivered` | `out_exists` |
| --- | --- | --- | ---: | --- | --- | --- |
| `NET_POUR` | `POUR_COLLISION` | `FOREIGN_COPPER_COLLISION`, `NO_SAFE_SITE`, `OUTLINE_OR_CLEARANCE_COLLISION`, `POUR_COLLISION` | 2 | `refused` | `false` | `false` |
| `NET_KEEPOUT` | `KEEPOUT_OR_FILL_COLLISION` | `FOREIGN_COPPER_COLLISION`, `KEEPOUT_OR_FILL_COLLISION`, `NO_SAFE_SITE` | 2 | `refused` | `false` | `false` |
| `NET_EDGE` | `KEEPOUT_OR_FILL_COLLISION` | `OUTLINE_OR_CLEARANCE_COLLISION`, `FOREIGN_COPPER_COLLISION`, `KEEPOUT_OR_FILL_COLLISION`, `NO_SAFE_SITE` | 2 | `refused` | `false` | `false` |
| `NET_DENSE` | `FOREIGN_COPPER_COLLISION` | `FOREIGN_COPPER_COLLISION`, `NO_SAFE_SITE` | 2 | `refused` | `false` | `false` |

补充说明：

- 主因是本次拒写的首要归类；细节码同时保留触发该拒写的全部边界冲突，二者不互斥。
- `NET_EDGE` 的主因为 `KEEPOUT_OR_FILL_COLLISION`，同时细节码明确包含 `OUTLINE_OR_CLEARANCE_COLLISION`，如实记录主因与板边/外接框冲突细节码共存。
- 四次拒写均未创建 `<temp>/BoardC_out` 目标目录，`out_exists=false` 与“目标目录未产出任何文件”一致。

## 4. 目标 ③：确定性重跑

连续 2 次执行以下三组命令：

```powershell
python -m boardbringup inspect examples/boards/BoardC_Refusal --mode online
python -m boardbringup inspect examples/boards/BoardC_Refusal --mode offline
python -m boardbringup dft plan --mode online examples/boards/BoardC_Refusal
```

结果：

- 两次在线 `inspect` 输出完全一致；
- 两次离线 `inspect` 输出完全一致；
- 两次 `dft plan --mode online` 一致，均为 `decisions=2`、`refusals=4`；
- 重跑前后源工程 `BoardC_Refusal.eprj3` SHA256 保持
  `57672620bc1a21a50893ca924d53420debb71b2dc1d677e8889bc9138b996745`，零变动。

## 5. 复核与取证边界

本记录整理时实际复核了以下项目：

| 复核项 | 命令/方法 | 结果 |
| --- | --- | --- |
| 源工程指纹 | `Get-FileHash ... -Algorithm SHA256` | 与记录一致 |
| 离线快照 | `python -m boardbringup inspect examples/boards/BoardC_Refusal --mode offline` | `snapshot_id` 与记录一致 |

在线快照与四次拒写的运行时输出属于原在线实测取证范围；本次离线复核不重新拉起官方 CLI 会话，因此不对在线数值作二次推断。
