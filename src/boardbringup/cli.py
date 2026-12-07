"""Board inspection, DFT, diagnosis, and offline workbench commands."""

from __future__ import annotations

import argparse
import importlib
import json
import os
import sys
from pathlib import Path
from typing import Protocol, runtime_checkable

from yaml import YAMLError

from boardbringup import __version__
from boardbringup.dft import DftPlanReport, StrategyLevel, plan_dft, run_dft_apply
from boardbringup.dft.workflow import validate_dft_output_path
from boardbringup.diagnosis.engine import BringupState, diagnose_board
from boardbringup.diagnosis.spec import load_bringup_spec, load_observations
from boardbringup.eda.lceda_cli import (
    DoctorReport, LcedaCliBackend, LcedaCliError, _resolve_staging_source, stage_readonly_copy,
)
from boardbringup.eda.ports import EditorSession
from boardbringup.ir.models import BoardSelector, CircuitIR, RawBoard
from boardbringup.ir.normalize import normalize_raw_board
from boardbringup.llm.client import OpenAICompatibleLLMClient
from boardbringup.workbench import write_workbench_html


from boardbringup.application.inspection import (
    CleanupError as _CleanupError, read_offline_project, read_online_project, inspect_project,
)


def _read_offline(path: Path, selector: BoardSelector) -> RawBoard:
    return read_offline_project(path, selector)


def _read_online(path: Path, selector: BoardSelector, backend: LcedaCliBackend) -> RawBoard:
    return read_online_project(path, selector, backend)


def _inspect(path: Path, selector: BoardSelector, mode: str) -> CircuitIR:
    if mode not in ("auto", "online", "offline"):
        raise ValueError(f"Unknown inspection mode: {mode}")
    # Keep the CLI's backend symbol patchable for existing integrations and tests.
    return inspect_project(path, selector, mode, backend=LcedaCliBackend()).ir


def _doctor() -> DoctorReport:
    try:
        return LcedaCliBackend().doctor()
    except LcedaCliError as error:
        return DoctorReport(available=False, errors=(str(error),))


def _validate_output_path(source: Path, output: Path) -> None:
    resolved_source, resolved_output = source.resolve(), output.resolve()
    if resolved_output == resolved_source or (
        resolved_source.is_dir() and resolved_output.is_relative_to(resolved_source)
    ):
        raise ValueError("--out must be outside the source project; source projects are read-only")
    if output.exists() and resolved_source.is_file() and output.samefile(resolved_source):
        raise ValueError("--out must not be a link to the source project")
    if output.exists() and resolved_source.is_dir():
        for entry in resolved_source.rglob("*"):
            if entry.is_file() and output.samefile(entry):
                raise ValueError("--out must not be a hard link to a source project file")


def _summary(ir: CircuitIR) -> str:
    return "\n".join([
        f"Board: {ir.board_name}", f"Snapshot: {ir.snapshot_id}",
        f"Source: {ir.source_kind}; completeness: {ir.completeness}; units: {ir.unit}",
        f"Nets: {len(ir.nets)}; pads: {len(ir.pads)}; testpoints: {len(ir.testpoints)}; "
        f"pours: {len(ir.pours)}; poured regions: {len(ir.poured_regions)}; "
        f"ratlines: {len(ir.ratlines)}",
        *(f"Warning: {warning}" for warning in ir.warnings),
    ])


_DEFAULT_DFT_LEVELS: tuple[StrategyLevel, ...] = ("L0", "L1", "L3", "L4")
_DFT_LEVELS: dict[str, StrategyLevel] = {level: level for level in (*_DEFAULT_DFT_LEVELS, "L2", "L_EXT")}


def _strategy_levels(value: str) -> tuple[StrategyLevel, ...]:
    levels = []
    for token in value.split(","):
        level = _DFT_LEVELS.get(token.strip())
        if level is None:
            raise argparse.ArgumentTypeError(f"Unknown DFT strategy level: {token!r}")
        levels.append(level)
    return tuple(levels)


def _add_dft_commands(parser: argparse.ArgumentParser) -> None:
    commands = parser.add_subparsers(dest="dft_command", required=True)
    plan = commands.add_parser("plan", help="Inspect and plan safe testpoint placement")
    plan.add_argument("--mode", choices=("auto", "online", "offline"), default="auto")
    plan.add_argument("--out", type=Path, metavar="PATH", help="Write the DFT plan as JSON")
    apply = commands.add_parser("apply", help="Publish an independently verified project copy")
    apply.add_argument("--out-project", required=True, type=Path, metavar="PATH")
    apply.add_argument("--report", type=Path, metavar="PATH", help="Write the transaction report as JSON")
    for command in (plan, apply):
        command.add_argument("project_path", type=Path)
        command.add_argument("--board", metavar="NAME")
        command.add_argument("--pcb-uuid", metavar="UUID")
        command.add_argument("--net", action="append", metavar="NET", help="Select a net (repeatable)")
        command.add_argument("--allow-levels", type=_strategy_levels, default=_DEFAULT_DFT_LEVELS,
                             metavar="L0,L1,L3,L4")
        command.add_argument("--side", choices=("top", "bottom", "either"), default="top")
        command.add_argument("--no-prefer-reuse", dest="prefer_reuse", action="store_false")
        command.add_argument("--json", action="store_true", help="Print structured JSON")


def _dft_plan_summary(plan: DftPlanReport) -> str:
    return "\n".join([
        f"Snapshot: {plan.snapshot_id or 'unavailable'}",
        f"Selected nets: {len(plan.selected_nets)}; decisions: {len(plan.decisions)}; "
        f"refusals: {len(plan.refusals)}",
        *(f"{decision.net.name}: {decision.selected_level} ({decision.action})" for decision in plan.decisions),
        *(f"Refused {refusal.net_name}: {refusal.reason_code}" for refusal in plan.refusals),
        *(f"Warning: {warning}" for warning in plan.warnings),
    ])


def _validate_report_path(source: Path, target: Path, report: Path) -> None:
    _validate_output_path(source, report)
    resolved_report = validate_dft_output_path(source, report)
    if (resolved_report.is_relative_to(target) or target.is_relative_to(resolved_report) or
            (target.exists() and resolved_report.exists() and resolved_report.samefile(target))):
        raise ValueError("--report must be separate from --out-project")
    if not resolved_report.parent.is_dir() or (resolved_report.exists() and not resolved_report.is_file()):
        raise ValueError("--report must be a file in an existing directory")


def _run_dft(options: argparse.Namespace) -> int:
    source = options.project_path.expanduser()
    selector = BoardSelector(board_name=options.board, pcb_uuid=options.pcb_uuid)
    if options.dft_command == "plan":
        source = source.resolve(strict=True)
        output = options.out.expanduser() if options.out is not None else None
        if output is not None:
            _validate_output_path(_resolve_staging_source(source), output)
        plan = plan_dft(_inspect(source, selector, options.mode), net_names=options.net,
                        allowed_levels=options.allow_levels, side=options.side, prefer_reuse=options.prefer_reuse)
        if output is not None:
            output.write_text(plan.model_dump_json(indent=2) + "\n", encoding="utf-8")
        print(plan.model_dump_json(indent=2) if options.json else _dft_plan_summary(plan))
        return 2 if not plan.decisions and plan.refusals else 0

    source_root = _resolve_staging_source(source.resolve(strict=True))
    target = validate_dft_output_path(source_root, options.out_project)
    report = options.report.expanduser() if options.report is not None else None
    if report is not None:
        _validate_report_path(source_root, target, report)
    result = run_dft_apply(source, out_project=options.out_project, selector=selector,
                           net_names=options.net, allowed_levels=options.allow_levels,
                           side=options.side, prefer_reuse=options.prefer_reuse)
    if report is not None:
        _validate_report_path(source_root, target, report)
        report.write_text(result.model_dump_json(indent=2) + "\n", encoding="utf-8")
    if options.json:
        print(result.model_dump_json(indent=2))
    else:
        print(f"DFT apply: {result.status}")
        print(_dft_plan_summary(result.plan))
        if result.output_path is not None:
            print(f"Output: {result.output_path}")
        if result.verification is not None:
            for gate in result.verification.results:
                detail = f" ({gate.message})" if gate.message else ""
                print(f"{gate.gate_id}: {gate.status}{detail}")
        for warning in result.cleanup_warnings:
            print(f"Warning: {warning}")
        for error in result.errors:
            print(f"Error: {error}")
    return 0 if result.status in ("delivered", "reuse_only") else 2


def _add_bringup_arguments(parser: argparse.ArgumentParser, *, export: bool = False) -> None:
    parser.add_argument("project_or_ir", type=Path, metavar="project_or_ir")
    parser.add_argument("--mode", choices=("auto", "online", "offline"), default="auto")
    parser.add_argument("--board", metavar="NAME")
    parser.add_argument("--pcb-uuid", metavar="UUID")
    parser.add_argument("--spec", type=Path, metavar="PATH")
    parser.add_argument("--observations", type=Path, metavar="PATH")
    parser.add_argument("--completed-stage", action="append", metavar="STAGE")
    parser.add_argument("--out", type=Path, required=export, metavar="PATH")
    parser.add_argument("--json", action="store_true", help="Print structured JSON")
    parser.add_argument("--llm-base-url", default=None,
                        help="API base URL (defaults to BOARDBRINGUP_LLM_BASE_URL if set)")
    parser.add_argument("--llm-model", default=None,
                        help="Model name (defaults to BOARDBRINGUP_LLM_MODEL if set)")
    parser.add_argument("--llm-api-key-env", default=None, metavar="NAME",
                        help="Environment variable holding the API key (defaults to "
                             "BOARDBRINGUP_LLM_API_KEY only when --llm-base-url does not "
                             "override BOARDBRINGUP_LLM_BASE_URL)")
    parser.add_argument("--llm-timeout", type=float, default=15.0, metavar="SECONDS",
                        help="LLM request timeout in seconds (default: %(default)s)")
    if export:
        parser.add_argument("--dft-plan", type=Path, metavar="PATH")


def _diagnosis_summary(state: BringupState) -> str:
    gate = "SAFE TO ENERGIZE" if state.power_safe_to_energize else "POWER-OFF ONLY"
    recommendation = state.recommended_option
    recommended = "No eligible measurement"
    if recommendation is not None:
        recommended = f"{recommendation.label} ({recommendation.option_id})"
        if recommendation.source == "llm_grounded":
            recommended += " [source: llm_grounded]"
    status_order = {"confirmed": 0, "suspect": 1, "candidate": 2, "ruled_out": 3}
    domains = sorted(state.fault_domains, key=lambda item: (status_order[item.status], -item.score, item.domain_id))
    return "\n".join([
        f"Board: {state.board_name}", f"Snapshot: {state.snapshot_id}",
        f"Power gate: {gate}. {state.safety_gate_reason}",
        f"Completed stages: {', '.join(state.completed_stages) or 'None'}",
        "Top fault domains:" if domains else "Fault domains: None",
        *(f"  {item.label}: {item.status} ({item.score:.2f})" for item in domains[:5]),
        f"Recommended: {recommended}",
        *(f"Warning: {warning}" for warning in state.warnings),
    ])


def _run_bringup(options: argparse.Namespace, *, export: bool = False) -> int:
    env_base_url = os.environ.get("BOARDBRINGUP_LLM_BASE_URL")
    env_model = os.environ.get("BOARDBRINGUP_LLM_MODEL")
    base_url = options.llm_base_url or env_base_url
    model = options.llm_model or env_model
    llm_client = None
    if base_url and model:
        if options.llm_api_key_env is not None:
            api_key = os.environ.get(options.llm_api_key_env) or None
        elif options.llm_base_url is not None and options.llm_base_url != env_base_url:
            api_key = None
        else:
            api_key = os.environ.get("BOARDBRINGUP_LLM_API_KEY") or None
        llm_client = OpenAICompatibleLLMClient(
            base_url=base_url,
            model=model,
            api_key=api_key,
            timeout=options.llm_timeout,
        )
    elif base_url or model:
        raise ValueError("Both --llm-base-url and --llm-model must be configured together")

    selector = BoardSelector(board_name=options.board, pcb_uuid=options.pcb_uuid)
    input_path = options.project_or_ir.expanduser()
    source = input_path.resolve(strict=True)
    spec_path = options.spec.expanduser() if options.spec is not None else None
    observations_path = options.observations.expanduser() if options.observations is not None else None
    plan_path = options.dft_plan.expanduser() if export and options.dft_plan is not None else None
    output = options.out.expanduser() if options.out is not None else None
    if output is not None:
        if output.is_dir():
            raise ValueError("--out must be a file path")
        for protected in (_resolve_staging_source(source), spec_path, observations_path, plan_path):
            if protected is not None:
                _validate_output_path(protected, output)

    if input_path.suffix.lower() == ".json" and source.is_file():
        ir = CircuitIR.model_validate_json(source.read_text(encoding="utf-8-sig"))
    else:
        ir = _inspect(source, selector, options.mode)

    try:
        spec = load_bringup_spec(spec_path) if spec_path is not None else None
        observations = (load_observations(observations_path, expected_snapshot_id=ir.snapshot_id)
                        if observations_path is not None else ())
    except YAMLError as error:
        raise ValueError(f"Invalid bring-up specification or observations: {error}") from error
    state = diagnose_board(
        ir, spec=spec, observations=observations,
        completed_stages=tuple(options.completed_stage or ()), llm_client=llm_client,
    )
    if export:
        if output is None:
            raise ValueError("workbench export requires --out")
        dft_plan = (DftPlanReport.model_validate_json(plan_path.read_text(encoding="utf-8-sig"))
                    if plan_path is not None else None)
        written = write_workbench_html(output, ir, state, dft_plan=dft_plan)
        if options.json:
            print(json.dumps({"output_path": str(written), "snapshot_id": ir.snapshot_id,
                              "board_name": state.board_name,
                              "power_safe_to_energize": state.power_safe_to_energize},
                             ensure_ascii=False, indent=2))
        else:
            print(f"Workbench for {state.board_name}: {written}")
        return 0

    if output is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(state.model_dump_json(indent=2) + "\n", encoding="utf-8")
    print(state.model_dump_json(indent=2) if options.json else _diagnosis_summary(state))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="boardbringup", description="BoardBringup board inspection")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command")
    doctor = commands.add_parser("doctor", help="Discover lceda-pro and read its --help version banner")
    doctor.add_argument("--json", action="store_true", help="Print structured diagnostic JSON")
    inspect = commands.add_parser("inspect", help="Read an isolated project copy and normalize its snapshot")
    inspect.add_argument("project_path", type=Path)
    inspect.add_argument("--mode", choices=("auto", "online", "offline"), default="auto",
                         help="auto: online when CLI is found, otherwise offline; fallback on read failure")
    inspect.add_argument("--board", metavar="NAME")
    inspect.add_argument("--pcb-uuid", metavar="UUID")
    inspect.add_argument("--json", action="store_true", help="Print CircuitIR JSON")
    inspect.add_argument("--out", type=Path, metavar="PATH", help="Write canonical CircuitIR JSON")
    dft = commands.add_parser("dft", help="Plan and verify design-for-test placements")
    _add_dft_commands(dft)
    diagnose = commands.add_parser("diagnose", help="Evaluate the bring-up state for a project or CircuitIR")
    _add_bringup_arguments(diagnose)
    ui = commands.add_parser("ui", help="Start the local Web Studio")
    ui.add_argument("--port", type=int, default=0)
    ui.add_argument("--no-browser", action="store_true")
    ui.add_argument("--project", type=Path)
    ui.add_argument("--workspace", type=Path)
    ui.add_argument("--action", "--launch-action", choices=("open", "dft", "workbench"), default="open")
    ui.add_argument("--launch-project")
    ui.add_argument("--launch-uuid")
    launch = commands.add_parser("launch", help="Open Studio through its per-user launch protocol")
    launch.add_argument("--uri", required=True)
    launch.add_argument("--dry-run", action="store_true")
    launch.add_argument("--json", action="store_true")
    install = commands.add_parser("install-eext", help="Build the EDA entry extension and register its protocol")
    install.add_argument("--no-reveal", action="store_true")
    install.add_argument("--out", type=Path)
    install.add_argument("--skip-protocol", action="store_true")
    install.add_argument("--json", action="store_true")
    workbench = commands.add_parser("workbench", help="Build an offline board workbench")
    workbench_commands = workbench.add_subparsers(dest="workbench_command", required=True)
    export = workbench_commands.add_parser("export", help="Write a self-contained HTML workbench")
    _add_bringup_arguments(export, export=True)
    arguments = sys.argv[1:] if argv is None else argv
    try:
        options = parser.parse_args(arguments)
    except SystemExit as error:
        if arguments[:1] == ["dft"] and error.code == 2:
            return 1
        raise
    if options.command is None:
        parser.print_help()
        return 0
    try:
        if options.command == "doctor":
            report = _doctor()
            if options.json:
                print(report.model_dump_json(indent=2))
            else:
                print(f"lceda-pro: {report.executable or 'not found'}")
                if report.version:
                    print(f"Version: {report.version}")
                for error in report.errors:
                    print(f"Error: {error}")
            return 0 if report.available else 1
        if options.command == "dft":
            return _run_dft(options)
        if options.command == "diagnose":
            return _run_bringup(options)
        if options.command == "workbench":
            return _run_bringup(options, export=True)
        if options.command == "launch":
            from boardbringup.studio.launcher import launch_from_uri

            result = launch_from_uri(options.uri, dry_run=options.dry_run, public_result=True)
            print(json.dumps(result, ensure_ascii=False, indent=2) if options.json
                  else f"BoardBringup launch: {result['mode']} ({result['action']})")
            return 0
        if options.command == "install-eext":
            from boardbringup.studio.launcher import format_install_result, install_eext

            result = install_eext(out=options.out, no_reveal=options.no_reveal,
                                  skip_protocol=options.skip_protocol)
            print(format_install_result(result, as_json=options.json))
            return 0
        if options.command == "ui":
            from boardbringup.studio import StudioServer
            from boardbringup.studio.desktop import DesktopAdapter
            from boardbringup.studio.launcher import LaunchRequest, probe_and_launch_existing

            request = LaunchRequest(action=options.action, project=options.launch_project, uuid=options.launch_uuid)
            if (not options.no_browser and options.port == 0
                    and options.project is None and options.workspace is None):
                existing_url = probe_and_launch_existing(request)
                if existing_url is not None:
                    if not DesktopAdapter().open_browser(existing_url):
                        raise RuntimeError("Could not open the existing Studio browser tab")
                    print("BoardBringup Studio 已复用", flush=True)
                    return 0
            server = StudioServer(port=options.port, project=options.project,
                                  workspace_dir=options.workspace, write_runtime=True)
            try:
                server.start()
                launch_url = (server.build_launch_url(request.action, request.project, request.uuid)
                              if request.action != "open" or request.project or request.uuid
                              else server.bootstrap_url)
                if options.no_browser:
                    print(f"BoardBringup Studio: {launch_url}", flush=True)
                else:
                    if server.desktop.open_browser(launch_url):
                        print(f"BoardBringup Studio 已启动: {server.url}", flush=True)
                    else:
                        print(f"BoardBringup Studio: {launch_url}", flush=True)
                        print("未能自动拉起默认浏览器，请复制上方地址手动在浏览器中打开。", flush=True)
                server.wait()
            except KeyboardInterrupt:
                return 0
            finally:
                server.shutdown()
            return 0
        path = options.project_path.expanduser().resolve(strict=True)
        if options.out is not None:
            _validate_output_path(_resolve_staging_source(path), options.out)
        selector = BoardSelector(board_name=options.board, pcb_uuid=options.pcb_uuid)
        ir = _inspect(path, selector, options.mode)
        if options.out is not None:
            canonical = json.dumps(ir.model_dump(mode="json"), ensure_ascii=False,
                                   sort_keys=True, indent=2, allow_nan=False)
            options.out.write_text(canonical + "\n", encoding="utf-8")
        print(ir.model_dump_json(indent=2) if options.json else _summary(ir))
        return 0
    except (RuntimeError, ValueError, OSError, TypeError) as error:
        print(f"boardbringup: {error}", file=sys.stderr)
        return 1
