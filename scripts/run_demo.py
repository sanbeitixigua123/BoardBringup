#!/usr/bin/env python3
"""Run the BoardBringup end-to-end demo with the Python standard library only.

The demo never writes inside the source projects. It calls the installed
``boardbringup`` CLI module through a subprocess with ``PYTHONPATH=src`` and
verifies that the SHA256 tree of every example board is unchanged afterwards.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
EXAMPLES_DIR = REPO_ROOT / "examples"
BOARDS_DIR = EXAMPLES_DIR / "boards"
SPECS_DIR = EXAMPLES_DIR / "specs"
TESTS_DIR = REPO_ROOT / "tests"

BOARD_A = BOARDS_DIR / "BoardA_L3"
BOARD_B = BOARDS_DIR / "BoardB_L4"
BOARD_C = BOARDS_DIR / "BoardC_Refusal"
SPEC_A = SPECS_DIR / "board_a_spec.yaml"
SPEC_B = SPECS_DIR / "board_b_spec.yaml"

PROTECTED_BOARDS = (BOARD_A, BOARD_B, BOARD_C)
PROTECTED_SOURCE_DIRS = (
    EXAMPLES_DIR,
    SRC_DIR,
    TESTS_DIR,
    REPO_ROOT / "docs",
    REPO_ROOT / "scripts",
    REPO_ROOT / ".git",
)
REFUSAL_NETS = ("NET_POUR", "NET_KEEPOUT", "NET_EDGE", "NET_DENSE")
# Primary refusal reason and the detail codes each BoardC_Refusal net must report.
REFUSAL_EXPECTATIONS: dict[str, tuple[str, tuple[str, ...]]] = {
    "NET_POUR": ("POUR_COLLISION", ()),
    "NET_KEEPOUT": ("KEEPOUT_OR_FILL_COLLISION", ()),
    "NET_EDGE": ("KEEPOUT_OR_FILL_COLLISION", ("OUTLINE_OR_CLEARANCE_COLLISION",)),
    "NET_DENSE": ("FOREIGN_COPPER_COLLISION", ()),
}
# ``stat.FILE_ATTRIBUTE_REPARSE_POINT`` is only exported on Windows hosts.
_FILE_ATTRIBUTE_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x00000400)


class DemoError(RuntimeError):
    """A demo precondition or assertion failed."""


def _progress(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise DemoError(message)


def _is_link(path: Path) -> bool:
    """Detect symlinks, Windows junctions and other reparse points."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & _FILE_ATTRIBUTE_REPARSE_POINT
    )


def _assert_safe_path(path: Path, *, root: Path) -> None:
    """Reject linked output paths and anything overlapping protected sources."""

    if path != root and not path.is_relative_to(root):
        raise ValueError(f"输出路径必须位于输出目录内：{path}")
    current = root
    chain = [root]
    for part in path.relative_to(root).parts:
        current = current / part
        chain.append(current)
    for candidate in chain:
        if _is_link(candidate):
            raise ValueError(f"输出路径不能是符号链接、目录联接或重解析点：{candidate}")
    resolved = path.resolve()
    for protected in PROTECTED_SOURCE_DIRS:
        protected_resolved = protected.resolve()
        if resolved == protected_resolved or resolved.is_relative_to(protected_resolved):
            raise ValueError(f"输出路径不能位于只读源码目录：{protected_resolved}")
        if path.exists() and protected.exists() and os.path.samefile(path, protected):
            raise ValueError(f"输出路径与只读源码路径相同：{protected_resolved}")


def _cli_environment() -> dict[str, str]:
    environment = dict(os.environ)
    # Parent LLM settings must never leak into the demo subprocesses.
    for name in (
        "BOARDBRINGUP_LLM_BASE_URL",
        "BOARDBRINGUP_LLM_MODEL",
        "BOARDBRINGUP_LLM_API_KEY",
    ):
        environment.pop(name, None)
    existing = environment.get("PYTHONPATH")
    environment["PYTHONPATH"] = str(SRC_DIR) + (os.pathsep + existing if existing else "")
    environment["PYTHONIOENCODING"] = "utf-8"
    return environment


def _run_cli(arguments: Sequence[str], *, expect_rc: int = 0) -> subprocess.CompletedProcess[str]:
    command = [sys.executable, "-m", "boardbringup", *arguments]
    result = subprocess.run(
        command,
        cwd=str(REPO_ROOT),
        env=_cli_environment(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if result.returncode != expect_rc:
        raise DemoError(
            f"命令返回码 {result.returncode}（预期 {expect_rc}）：{' '.join(command)}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return result


def _parse_json(result: subprocess.CompletedProcess[str], label: str) -> dict[str, object]:
    text = result.stdout.lstrip("\ufeff").strip()
    try:
        payload: object = json.loads(text)
    except json.JSONDecodeError as error:
        raise DemoError(f"{label} 未返回合法 JSON：{error}") from error
    _require(isinstance(payload, dict), f"{label} 的 JSON 顶层必须是对象")
    return payload


def _snapshot_id(payload: dict[str, object], label: str) -> str:
    snapshot_id = payload.get("snapshot_id")
    _require(
        isinstance(snapshot_id, str) and snapshot_id != "",
        f"{label} 缺少有效的 snapshot_id",
    )
    return snapshot_id


def _fault_domain_statuses(state: dict[str, object], label: str) -> dict[str, str]:
    raw = state.get("fault_domains")
    _require(isinstance(raw, list), f"{label} 缺少 fault_domains 列表")
    statuses: dict[str, str] = {}
    for item in raw:
        _require(isinstance(item, dict), f"{label} 的 fault_domains 条目必须是对象")
        domain_id = item.get("domain_id")
        status = item.get("status")
        _require(
            isinstance(domain_id, str) and isinstance(status, str),
            f"{label} 的 fault_domains 条目缺少 domain_id/status",
        )
        statuses[domain_id] = status
    return statuses


def _require_power_gate(state: dict[str, object], expected: bool, label: str) -> None:
    actual = state.get("power_safe_to_energize")
    _require(
        actual is expected,
        f"{label}: power_safe_to_energize 预期 {expected}，实际 {actual!r}",
    )


def _sha256_tree() -> dict[str, str]:
    tree: dict[str, str] = {}
    for board in PROTECTED_BOARDS:
        for path in sorted(board.rglob("*")):
            if not path.is_file() or path.is_symlink():
                continue
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            tree[f"{board.name}/{path.relative_to(board).as_posix()}"] = digest
    return tree


def _resolve_out_dir(raw: str | None) -> tuple[Path, bool]:
    if raw is None:
        out_dir = Path(tempfile.mkdtemp(prefix="boardbringup-demo-")).resolve()
        _guard_output_paths(out_dir)
        return out_dir, True
    candidate = Path(raw).expanduser()
    if _is_link(candidate):
        raise ValueError(f"--out-dir 不能是符号链接、目录联接或重解析点：{candidate}")
    out_dir = candidate.resolve()
    _guard_output_paths(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    _guard_output_paths(out_dir)
    return out_dir, False


def _write_observations(path: Path, snapshot_id: str, observations: Sequence[dict[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"snapshot_id": snapshot_id, "observations": list(observations)}
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _resistance_observations() -> list[dict[str, object]]:
    return [
        {"kind": "resistance", "value": 1500, "unit": "ohm", "net_names": ["VIN_5V", "GND"]},
        {"kind": "resistance", "value": 1200, "unit": "ohm", "net_names": ["3V3_LDO", "GND"]},
    ]


def _powered_observations() -> list[dict[str, object]]:
    return [
        *_resistance_observations(),
        {"kind": "voltage", "value": 5.02, "unit": "V", "net_names": ["VIN_5V", "GND"]},
        {"kind": "voltage", "value": 0.12, "unit": "V", "net_names": ["3V3_LDO", "GND"]},
    ]


def _regime_observations_path(out_dir: Path, regime: int) -> Path:
    return out_dir / "observations" / f"regime_{regime}.json"


def _demo_output_paths(out_dir: Path) -> tuple[Path, ...]:
    """Every directory and file the demo creates or passes to the CLI."""

    return (
        out_dir / "doctor.json",
        out_dir / "plan_a.json",
        out_dir / "inspect_board_a.json",
        out_dir / "inspect_board_b.json",
        out_dir / "workbench_board_a.html",
        out_dir / "workbench_board_b.html",
        out_dir / "dft",
        out_dir / "dft" / "board_a_l3",
        out_dir / "dft" / "board_b_l4",
        out_dir / "dft" / "refusals",
        # All BoardC_Refusal nets are refused by one combined dft apply run.
        out_dir / "dft" / "refusals" / "board_c_all",
        out_dir / "observations",
        _regime_observations_path(out_dir, 2),
        _regime_observations_path(out_dir, 3),
    )


def _guard_output_paths(out_dir: Path) -> None:
    _assert_safe_path(out_dir, root=out_dir)
    for path in _demo_output_paths(out_dir):
        _assert_safe_path(path, root=out_dir)


def _diagnose(
    target: Path, spec: Path, observations: Path | None, label: str,
    *, mode: str | None = None,
) -> dict[str, object]:
    """Diagnose a project (with ``mode``) or reuse an already written CircuitIR."""

    arguments = ["diagnose", str(target), "--spec", str(spec), "--json"]
    if mode is not None:
        arguments.extend(["--mode", mode])
    if observations is not None:
        arguments.extend(["--observations", str(observations)])
    return _parse_json(_run_cli(arguments), label)


def _run_diagnose_regimes(
    target: Path, spec: Path, snapshot_id: str, out_dir: Path,
    artifacts: dict[str, str], *, mode: str | None = None,
) -> list[dict[str, object]]:
    regimes: list[dict[str, object]] = []

    _progress("运行诊断场景 1/3：未测量，仅验证断电安全门禁")
    regime_1 = _diagnose(target, spec, None, "diagnose regime 1", mode=mode)
    _require_power_gate(regime_1, False, "Regime 1")
    regimes.append({
        "regime": 1,
        "power_safe_to_energize": False,
        "fault_domains": _fault_domain_statuses(regime_1, "Regime 1"),
    })

    _progress("运行诊断场景 2/3：断电电阻测量通过")
    regime_2_path = _regime_observations_path(out_dir, 2)
    _write_observations(regime_2_path, snapshot_id, _resistance_observations())
    artifacts["observations_regime_2"] = str(regime_2_path)
    regime_2 = _diagnose(target, spec, regime_2_path, "diagnose regime 2", mode=mode)
    _require_power_gate(regime_2, True, "Regime 2")
    regimes.append({
        "regime": 2,
        "power_safe_to_energize": True,
        "fault_domains": _fault_domain_statuses(regime_2, "Regime 2"),
    })

    _progress("运行诊断场景 3/3：上电后 3V3_LDO 欠压")
    regime_3_path = _regime_observations_path(out_dir, 3)
    _write_observations(regime_3_path, snapshot_id, _powered_observations())
    artifacts["observations_regime_3"] = str(regime_3_path)
    regime_3 = _diagnose(target, spec, regime_3_path, "diagnose regime 3", mode=mode)
    statuses = _fault_domain_statuses(regime_3, "Regime 3")
    _require(
        statuses.get("rail:3V3_LDO") == "suspect",
        f"Regime 3: rail:3V3_LDO 预期 suspect，实际 {statuses.get('rail:3V3_LDO')!r}",
    )
    _require(
        statuses.get("rail:VIN_5V") == "ruled_out",
        f"Regime 3: rail:VIN_5V 预期 ruled_out，实际 {statuses.get('rail:VIN_5V')!r}",
    )
    regimes.append({
        "regime": 3,
        "power_safe_to_energize": regime_3.get("power_safe_to_energize"),
        "fault_domains": statuses,
    })
    return regimes


def _assert_offline_workbench(path: Path) -> None:
    _require(path.is_file(), f"工作台 HTML 未生成：{path}")
    text = path.read_text(encoding="utf-8")
    lowered = text.lower()
    _require(
        "http://" not in lowered and "https://" not in lowered,
        f"工作台 HTML 仍包含 http(s):// 外链：{path}",
    )
    _require("<svg" in lowered, f"工作台 HTML 缺少内嵌 <svg：{path}")


def _export_workbench(
    board: Path, spec: Path, output: Path, label: str, artifacts: dict[str, str],
    *, mode: str | None = None, observations: Path | None = None,
    dft_plan: Path | None = None,
) -> None:
    """Export a workbench for a project (with ``mode``) or a written CircuitIR."""

    arguments = [
        "workbench", "export", str(board), "--spec", str(spec),
        "--out", str(output), "--json",
    ]
    if mode is not None:
        arguments.extend(["--mode", mode])
    if observations is not None:
        arguments.extend(["--observations", str(observations)])
    if dft_plan is not None:
        arguments.extend(["--dft-plan", str(dft_plan)])
    payload = _parse_json(_run_cli(arguments), f"{label} workbench export")
    _require(payload.get("output_path") is not None, f"{label} 工作台导出未返回 output_path")
    _assert_offline_workbench(output)
    artifacts[f"workbench_{label}"] = str(output)


def _inspect(
    board: Path, mode: str, output: Path, label: str, artifacts: dict[str, str],
) -> str:
    payload = _parse_json(
        _run_cli(["inspect", str(board), "--mode", mode, "--json", "--out", str(output)]),
        f"{label} inspect",
    )
    _require(output.is_file(), f"{label} inspect 未写出快照：{output}")
    artifacts[f"inspect_{label}"] = str(output)
    return _snapshot_id(payload, f"{label} inspect")


def _apply_dft(
    source: Path, out_project: Path, nets: str | Sequence[str], levels: str, label: str,
    *, expect_rc: int = 0, expect_delivered: bool = True,
) -> dict[str, object]:
    selected = (nets,) if isinstance(nets, str) else tuple(nets)
    _require(selected != (), f"{label}: 至少需要指定一个网络")
    arguments = ["dft", "apply", str(source)]
    for net in selected:
        arguments.extend(["--net", net])
    arguments.extend([
        "--allow-levels", levels, "--no-prefer-reuse", "--json",
        "--out-project", str(out_project),
    ])
    payload = _parse_json(_run_cli(arguments, expect_rc=expect_rc), label)
    delivered = payload.get("delivered")
    _require(
        delivered is expect_delivered,
        f"{label}: delivered 预期 {expect_delivered}，实际 {delivered!r}",
    )
    return payload


def _plan_decisions(payload: dict[str, object], label: str) -> list[object]:
    plan = payload.get("plan")
    _require(isinstance(plan, dict), f"{label}: 缺少 plan 对象")
    decisions = plan.get("decisions")
    _require(isinstance(decisions, list), f"{label}: plan.decisions 必须是列表")
    return decisions


def _assert_l4_delivery(payload: dict[str, object], label: str) -> None:
    status = payload.get("status")
    _require(status == "delivered", f"{label}: status 预期 delivered，实际 {status!r}")
    _require(payload.get("delivered") is True, f"{label}: delivered 预期 True")

    target: dict[str, object] | None = None
    for item in _plan_decisions(payload, label):
        if not isinstance(item, dict):
            continue
        net = item.get("net")
        if isinstance(net, dict) and net.get("name") == "VOUT_3V3":
            target = item
            break
    if target is None:
        raise DemoError(f"{label}: plan.decisions 缺少 VOUT_3V3 的决策")
    selected_level = target.get("selected_level")
    _require(
        selected_level == "L4",
        f"{label}: VOUT_3V3 selected_level 预期 L4，实际 {selected_level!r}",
    )
    action = target.get("action")
    _require(action == "add_l4", f"{label}: VOUT_3V3 action 预期 add_l4，实际 {action!r}")


def _assert_refusals(
    payload: dict[str, object], nets: Sequence[str], output: Path, label: str,
) -> None:
    """Fail closed unless one combined apply refused exactly the expected nets."""

    _require(len(nets) > 0, f"{label}: 拒写校验至少需要一个网络")
    status = payload.get("status")
    _require(status == "refused", f"{label}: status 预期 refused，实际 {status!r}")
    _require(payload.get("delivered") is False, f"{label}: delivered 预期 False")
    _require(not output.exists(), f"{label}: 拒写后输出目录不应存在：{output}")
    _require(_plan_decisions(payload, label) == [], f"{label}: 拒写时 plan.decisions 必须为空")

    plan = payload.get("plan")
    _require(isinstance(plan, dict), f"{label}: 缺少 plan 对象")
    refusals = plan.get("refusals")
    _require(isinstance(refusals, list), f"{label}: plan.refusals 必须是列表")
    _require(
        len(refusals) == len(nets),
        f"{label}: plan.refusals 记录数为 {len(refusals)}，预期 {len(nets)}",
    )
    entries: list[dict[str, object]] = []
    for item in refusals:
        _require(isinstance(item, dict), f"{label}: plan.refusals 条目必须是对象")
        entries.append(item)

    for net in nets:
        expected = REFUSAL_EXPECTATIONS.get(net)
        if expected is None:
            raise DemoError(f"{label}: 未知的拒写网络 {net}")
        expected_reason, expected_details = expected
        matched = [item for item in entries if item.get("net_name") == net]
        if len(matched) != 1:
            raise DemoError(f"{label}: plan.refusals 中 {net} 的记录数为 {len(matched)}，预期 1")
        refusal = matched[0]
        reason_code = refusal.get("reason_code")
        _require(
            reason_code == expected_reason,
            f"{label}: {net} reason_code 预期 {expected_reason}，实际 {reason_code!r}",
        )
        detail_codes = refusal.get("detail_codes")
        _require(
            isinstance(detail_codes, list),
            f"{label}: {net} detail_codes 必须是列表",
        )
        reported = [code for code in detail_codes if isinstance(code, str)]
        _require(
            len(reported) == len(detail_codes),
            f"{label}: {net} detail_codes 必须全部是字符串，实际 {detail_codes!r}",
        )
        for code in expected_details:
            _require(
                code in reported,
                f"{label}: {net} detail_codes 缺少 {code}，实际 {reported!r}",
            )


def _stop_lceda() -> None:
    _progress("停止 lceda-pro 会话（若存在）")
    try:
        subprocess.run(["lceda-pro", "stop"], capture_output=True, check=False)
    except FileNotFoundError:
        _progress("未找到 lceda-pro，跳过会话停止")


def _run_full_mode(out_dir: Path, artifacts: dict[str, str], regimes: list[dict[str, object]]) -> None:
    _guard_output_paths(out_dir)
    _progress("步骤 1/7：检查 lceda-pro 环境")
    doctor_path = out_dir / "doctor.json"
    doctor = _parse_json(_run_cli(["doctor", "--json"]), "doctor")
    doctor_path.write_text(json.dumps(doctor, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    artifacts["doctor"] = str(doctor_path)
    _require(doctor.get("available") is True, "doctor 未检测到可用的 lceda-pro")

    _progress("步骤 2/7：BoardA_L3 执行 strict L3 写入")
    board_a_output = out_dir / "dft" / "board_a_l3"
    _apply_dft(BOARD_A, board_a_output, "3V3_LDO", "L3", "BoardA_L3 dft apply")
    artifacts["board_a_dft_output"] = str(board_a_output)

    _progress("步骤 3/7：BoardB_L4 执行 strict L4 写入")
    board_b_output = out_dir / "dft" / "board_b_l4"
    board_b_payload = _apply_dft(
        BOARD_B, board_b_output, "VOUT_3V3", "L3,L4", "BoardB_L4 dft apply",
    )
    _assert_l4_delivery(board_b_payload, "BoardB_L4 dft apply")
    artifacts["board_b_dft_output"] = str(board_b_output)

    _progress("步骤 4/7：BoardC_Refusal 4 网合并安全拒写反例")
    refusal_output = out_dir / "dft" / "refusals" / "board_c_all"
    _progress(f"  合并拒写验证：{', '.join(REFUSAL_NETS)}")
    refusal_payload = _apply_dft(
        BOARD_C, refusal_output, REFUSAL_NETS, "L3,L4", "BoardC_Refusal 全部网络",
        expect_rc=2, expect_delivered=False,
    )
    _assert_refusals(
        refusal_payload, REFUSAL_NETS, refusal_output, "BoardC_Refusal 全部网络",
    )

    _progress("步骤 5/7：BoardA_L3 / BoardB_L4 在线检查、DFT 规划与三阶段诊断")
    board_a_ir = out_dir / "inspect_board_a.json"
    board_b_ir = out_dir / "inspect_board_b.json"
    snapshot_id = _inspect(BOARD_A, "online", board_a_ir, "BoardA_L3", artifacts)
    _inspect(BOARD_B, "online", board_b_ir, "BoardB_L4", artifacts)
    plan_path = out_dir / "plan_a.json"
    _run_cli([
        "dft", "plan", str(BOARD_A), "--mode", "online", "--net", "3V3_LDO",
        "--allow-levels", "L3", "--no-prefer-reuse", "--out", str(plan_path), "--json",
    ])
    _require(plan_path.is_file(), f"DFT 规划未写出：{plan_path}")
    artifacts["plan_a"] = str(plan_path)
    regimes.extend(_run_diagnose_regimes(board_a_ir, SPEC_A, snapshot_id, out_dir, artifacts))

    _progress("步骤 6/7：导出离线 HTML 工作台")
    _export_workbench(
        board_a_ir, SPEC_A, out_dir / "workbench_board_a.html", "board_a", artifacts,
        observations=_regime_observations_path(out_dir, 3), dft_plan=plan_path,
    )
    _export_workbench(
        board_b_ir, SPEC_B, out_dir / "workbench_board_b.html", "board_b", artifacts,
    )


def _run_skip_eda_mode(
    out_dir: Path, artifacts: dict[str, str], regimes: list[dict[str, object]],
) -> None:
    _guard_output_paths(out_dir)
    _progress("离线模式：跳过 doctor / dft apply / lceda-pro stop")

    _progress("步骤 1/4：BoardA_L3 离线检查")
    board_a_ir = out_dir / "inspect_board_a.json"
    board_b_ir = out_dir / "inspect_board_b.json"
    snapshot_a = _inspect(BOARD_A, "offline", board_a_ir, "BoardA_L3", artifacts)

    _progress("步骤 2/4：BoardB_L4 离线检查")
    _inspect(BOARD_B, "offline", board_b_ir, "BoardB_L4", artifacts)

    _progress("步骤 3/4：BoardA_L3 三阶段离线诊断")
    regimes.extend(_run_diagnose_regimes(board_a_ir, SPEC_A, snapshot_a, out_dir, artifacts))

    _progress("步骤 4/4：导出离线 HTML 工作台")
    _export_workbench(
        board_a_ir, SPEC_A, out_dir / "workbench_board_a.html", "board_a", artifacts,
        observations=_regime_observations_path(out_dir, 3),
    )
    _export_workbench(
        board_b_ir, SPEC_B, out_dir / "workbench_board_b.html", "board_b", artifacts,
    )


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="run_demo",
        description="Run the BoardBringup end-to-end demo without touching source projects.",
    )
    parser.add_argument(
        "--out-dir", metavar="PATH", default=None,
        help="Output directory (default: a new temporary directory)",
    )
    parser.add_argument(
        "--keep", action="store_true",
        help="Keep the automatically created temporary directory",
    )
    parser.add_argument(
        "--skip-eda", action="store_true",
        help="Offline diagnostic quick mode without lceda-pro",
    )
    parser.add_argument(
        "--stop-eda", action="store_true",
        help="Explicitly stop any leftover lceda-pro session after the run",
    )
    parser.add_argument(
        "--json", action="store_true",
        help="Print the final structured summary as JSON on stdout",
    )
    return parser.parse_args(argv)


def _human_summary(
    mode: str, out_dir: Path, artifacts: dict[str, str],
    regimes: Sequence[dict[str, object]], unchanged: bool, ok: bool,
) -> str:
    lines = [
        f"模式: {mode}",
        f"输出目录: {out_dir}",
        "产物:",
        *(f"  {name}: {path}" for name, path in sorted(artifacts.items())),
        "诊断场景:",
        *(
            f"  Regime {item['regime']}: power_safe_to_energize={item['power_safe_to_energize']}"
            for item in regimes
        ),
        f"源工程 SHA256 未变: {'是' if unchanged else '否'}",
        f"结果: {'OK' if ok else 'FAILED'}",
    ]
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    options = _parse_args(argv)
    try:
        out_dir, is_temporary = _resolve_out_dir(options.out_dir)
    except (DemoError, ValueError, OSError) as error:
        print(f"run_demo: {error}", file=sys.stderr)
        return 2

    mode = "skip-eda" if options.skip_eda else "full"
    artifacts: dict[str, str] = {}
    regimes: list[dict[str, object]] = []
    before = _sha256_tree()
    error: Exception | None = None
    cleaned = False

    try:
        if options.skip_eda:
            _run_skip_eda_mode(out_dir, artifacts, regimes)
        else:
            _run_full_mode(out_dir, artifacts, regimes)
    except Exception as exc:
        # Record the failure, then still clean up and verify source integrity below.
        error = exc
    finally:
        if options.stop_eda and not options.skip_eda:
            _stop_lceda()
        after = _sha256_tree()
        unchanged = before == after
        if not unchanged and error is None:
            error = DemoError("源工程 SHA256 在演示过程中发生变化")
        if is_temporary and not options.keep:
            try:
                shutil.rmtree(out_dir)
                cleaned = True
            except OSError as cleanup_error:
                if error is None:
                    error = DemoError(f"清理临时目录失败：{cleanup_error}")
        ok = error is None and unchanged
        summary = {
            "mode": mode,
            "out_dir": str(out_dir),
            "artifacts": artifacts,
            "diagnose_regimes": regimes,
            "source_sha256_unchanged": unchanged,
            "ok": ok,
        }
        if options.json:
            print(json.dumps(summary, ensure_ascii=False, indent=2))
        else:
            print(_human_summary(mode, out_dir, artifacts, regimes, unchanged, ok))
        if error is not None:
            print(f"run_demo: {error}", file=sys.stderr)
        elif cleaned:
            _progress("已清理自动创建的临时目录")
        elif is_temporary:
            _progress(f"已保留临时目录：{out_dir}")

    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
