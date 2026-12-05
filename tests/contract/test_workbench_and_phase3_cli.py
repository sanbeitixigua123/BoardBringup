"""Contract tests for the Phase 3 offline workbench and bring-up CLI."""

from __future__ import annotations

import io
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import ModuleType
from typing import Literal
from unittest import mock

from boardbringup.cli import main
from boardbringup.dft import plan_dft
from boardbringup.diagnosis.engine import BringupState, diagnose_board
from boardbringup.diagnosis.spec import BringupSpec, RailSpec, StageSpec
from boardbringup.eda.offline import read_project
from boardbringup.ir.models import (
    BoardSelector,
    CircuitIR,
    RawBoard,
    RawNet,
    RawPad,
)
from boardbringup.ir.normalize import normalize_raw_board
from boardbringup.workbench import export_workbench_html

_REPO_ROOT = Path(__file__).resolve().parents[2]
_RUN_DEMO_SCRIPT = _REPO_ROOT / "scripts" / "run_demo.py"


def _load_run_demo_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("run_demo_under_test", _RUN_DEMO_SCRIPT)
    if spec is None or spec.loader is None:
        raise AssertionError(f"cannot load demo runner from {_RUN_DEMO_SCRIPT}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

_DATA_SCRIPT = '<script id="boardbringup-data" type="application/json">'
_EVALUATION_SCRIPT = '<script id="boardbringup-evaluation" type="application/json">'
_INJECTION = "</script><script>alert(1)</script>"
_BREAKOUT = "</script><script>alert(1)"
_URL = "https://evil.example/probe?next=http://evil.example"

_SPEC_YAML = """\
schema_version: "1.0"
board_name: Phase3CLI
ground_nets:
  - GND
stages:
  - stage_id: power_input
    label: Power input
    order: 0
    net_names: [VCC]
    safety_note: Inspect polarity before energizing.
rails:
  - net_name: VCC
    nominal_voltage_v: 5.0
    stage_id: power_input
"""

_PCB_LINES = [
    '{"type":"NET","ticket":1,"id":"[\\"NET\\",\\"VCC\\"]"}'
    '||{"name":"VCC","netType":null}|',
    '{"type":"NET","ticket":2,"id":"[\\"NET\\",\\"GND\\"]"}'
    '||{"name":"GND","netType":null}|',
    '{"type":"PAD","ticket":3,"id":"vcc-pad-1"}'
    '||{"layer":"TopLayer","net":"VCC","x":100,"y":100,"width":20,"height":20,'
    '"pad_type":"TEST"}|',
    '{"type":"PAD","ticket":4,"id":"gnd-pad-1"}'
    '||{"layer":"TopLayer","net":"GND","x":200,"y":100,"width":20,"height":20,'
    '"pad_type":"TEST"}|',
]


def _raw_board(
    *,
    board_name: str = "Phase3Board",
    warnings: tuple[str, ...] = (),
    completeness: Literal["full", "partial"] = "partial",
) -> RawBoard:
    pads = (
        RawPad(
            id="VCC_1", number="1", net="VCC", layer="TopLayer",
            x=100.0, y=100.0, width=40.0, height=40.0, pad_type="SMD", exposed=True,
        ),
        RawPad(
            id="VCC_2", number="2", net="VCC", layer="TopLayer",
            x=200.0, y=100.0, width=40.0, height=40.0, pad_type="SMD", exposed=True,
        ),
        RawPad(
            id="GND_1", number="3", net="GND", layer="TopLayer",
            x=100.0, y=160.0, width=40.0, height=40.0, pad_type="SMD", exposed=True,
        ),
        RawPad(
            id="GND_2", number="4", net="GND", layer="TopLayer",
            x=200.0, y=160.0, width=40.0, height=40.0, pad_type="SMD", exposed=True,
        ),
    )
    nets = (
        RawNet(name="VCC", id="net-vcc", pad_ids=("VCC_1", "VCC_2")),
        RawNet(name="GND", id="net-gnd", pad_ids=("GND_1", "GND_2")),
    )
    return RawBoard(
        board_name=board_name,
        source_kind="offline_eprj3",
        completeness=completeness,
        pcb_uuid="pcb-phase3",
        unit="mil",
        nets=nets,
        pads=pads,
        warnings=warnings,
    )


def _synthetic_ir(
    *, board_name: str = "Phase3Board", warnings: tuple[str, ...] = (),
) -> CircuitIR:
    return normalize_raw_board(_raw_board(board_name=board_name, warnings=warnings))


def _synthetic_spec(*, board_name: str = "Phase3CLI", safety_note: str = "") -> BringupSpec:
    return BringupSpec(
        board_name=board_name,
        stages=(
            StageSpec(
                stage_id="power_input", label="Power input", order=0,
                net_names=("VCC",), safety_note=safety_note,
            ),
        ),
        rails=(
            RailSpec(net_name="VCC", nominal_voltage_v=5.0, stage_id="power_input"),
        ),
    )


def _embedded_payload(document: str, marker: str) -> dict[str, object]:
    start = document.index(marker) + len(marker)
    end = document.index("</script>", start)
    parsed = json.loads(document[start:end])
    if not isinstance(parsed, dict):
        raise AssertionError("Embedded workbench payload must be a JSON object")
    return parsed


def _object(value: object, label: str) -> dict[str, object]:
    if not isinstance(value, dict):
        raise AssertionError(f"{label} must be a JSON object")
    return value


def _list(value: object, label: str) -> list[object]:
    if not isinstance(value, list):
        raise AssertionError(f"{label} must be a JSON array")
    return value


def _build_project(root: Path) -> Path:
    project = root / "ManifestProject"
    pcb_dir = project / "pcb"
    pcb_dir.mkdir(parents=True)
    manifest = project / f"{project.name}.eprj3"
    manifest.write_text(
        json.dumps(
            {
                "name": project.name,
                "format": "folder",
                "unit": "mil",
                "profile": {
                    "pcbs": {
                        "pcb-phase3": {
                            "uuid": "pcb-phase3",
                            "title": "Phase3Board",
                            "path": "pcb/Phase3Board.epcb2",
                        },
                    },
                },
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    (pcb_dir / "Phase3Board.epcb2").write_text(
        "\n".join(_PCB_LINES) + "\n", encoding="utf-8",
    )
    return project


class WorkbenchHtmlContractTest(unittest.TestCase):
    def test_export_is_self_contained_with_embedded_snapshot_and_dft_plan(self) -> None:
        ir = _synthetic_ir()
        spec = _synthetic_spec()
        state = diagnose_board(ir, spec=spec)
        plan = plan_dft(ir, net_names=("VCC", "GND"))

        document = export_workbench_html(ir, state, dft_plan=plan)

        self.assertIn("<svg", document)
        self.assertIn(_DATA_SCRIPT, document)
        self.assertIn(_EVALUATION_SCRIPT, document)
        self.assertEqual(document.count("http://"), 0)
        self.assertEqual(document.count("https://"), 0)

        payload = _embedded_payload(document, _DATA_SCRIPT)
        ir_payload = _object(payload["ir"], "ir")
        state_payload = _object(payload["state"], "state")
        self.assertEqual(ir_payload["snapshot_id"], ir.snapshot_id)
        self.assertEqual(state_payload["snapshot_id"], ir.snapshot_id)
        self.assertEqual(state_payload["board_name"], spec.board_name)
        dft_payload = _object(payload["dft_plan"], "dft_plan")
        self.assertEqual(dft_payload["snapshot_id"], ir.snapshot_id)

        evaluation = _embedded_payload(document, _EVALUATION_SCRIPT)
        self.assertEqual(evaluation["evidence_ids"], list(ir.evidence_ids))

    def test_export_escapes_script_breakout_and_keeps_embedded_json_valid(self) -> None:
        board_name = f"Board {_INJECTION} {_URL}"
        spec_board_name = f"Spec {_INJECTION} {_URL}"
        safety_note = f"Safety {_INJECTION} {_URL}"
        unknown_stage = f"stage {_INJECTION} {_URL}"
        ir = _synthetic_ir(
            board_name=board_name,
            warnings=(f"Snapshot warning {_INJECTION} {_URL}",),
        )
        spec = _synthetic_spec(board_name=spec_board_name, safety_note=safety_note)
        state = diagnose_board(ir, spec=spec, completed_stages=(unknown_stage,))
        plan = plan_dft(ir, net_names=("VCC", "GND"))

        document = export_workbench_html(ir, state, dft_plan=plan)

        self.assertNotIn(_BREAKOUT, document)
        self.assertEqual(document.count("http://"), 0)
        self.assertEqual(document.count("https://"), 0)

        payload = _embedded_payload(document, _DATA_SCRIPT)
        ir_payload = _object(payload["ir"], "ir")
        state_payload = _object(payload["state"], "state")
        self.assertEqual(ir_payload["board_name"], board_name)
        self.assertEqual(state_payload["board_name"], spec_board_name)
        warnings = _list(state_payload["warnings"], "state warnings")
        self.assertTrue(any(unknown_stage in str(warning) for warning in warnings))
        serialized = json.dumps(payload, ensure_ascii=False)
        self.assertIn(_URL, serialized)
        self.assertIn(safety_note, serialized)

        _embedded_payload(document, _EVALUATION_SCRIPT)

    def test_export_aligns_cartesian_y_up_axis_and_syncs_clicked_net_options(self) -> None:
        ir = _synthetic_ir()
        spec = _synthetic_spec()
        state = diagnose_board(ir, spec=spec)
        document = export_workbench_html(
            ir, state, dft_plan=plan_dft(ir, net_names=("VCC", "GND")),
        )

        # Cartesian Y-up source coordinates are flipped once for the SVG viewport.
        self.assertIn("const sy = y => -y;", document)
        self.assertIn("points.map(([x, y]) => [x, sy(y)])", document)
        self.assertIn('groups.get("BoardOutline")', document)

        # Every net label is rendered as an SVG <text> node tied to its pad/point.
        self.assertIn('shape("text"', document)
        self.assertIn("label.textContent = item.net", document)

        # Clicking a pad or test point selects the first compatible measurement option.
        self.assertIn("optionIndex.values()", document)
        self.assertIn("menu.value = match.option_id", document)
        self.assertIn('new Event("change")', document)

        self.assertEqual(document.count("http://"), 0)
        self.assertEqual(document.count("https://"), 0)

    def test_workbench_script_avoids_redundant_change_event_on_matching_pad_click(
        self,
    ) -> None:
        ir = _synthetic_ir()
        state = diagnose_board(ir, spec=_synthetic_spec())
        document = export_workbench_html(
            ir, state, dft_plan=plan_dft(ir, net_names=("VCC", "GND")),
        )

        guard = "if (match && menu.value !== match.option_id) {"
        assignment = "menu.value = match.option_id;"
        self.assertIn(guard, document)
        self.assertIn(assignment, document)
        # The change event must only be dispatched when the selection really moves.
        self.assertLess(document.index(guard), document.index(assignment))


class Phase3CliContractTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.root = Path(self.tempdir.name)
        self.ir = _synthetic_ir()
        self.ir_path = self.root / "board.ir.json"
        self.ir_path.write_text(
            self.ir.model_dump_json(indent=2) + "\n", encoding="utf-8",
        )
        self.spec_path = self.root / "spec.yaml"
        self.spec_path.write_text(_SPEC_YAML, encoding="utf-8")

    def _run(self, argv: list[str]) -> tuple[int, str, str]:
        stdout = io.StringIO()
        stderr = io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = main(argv)
        return code, stdout.getvalue(), stderr.getvalue()

    def test_diagnose_writes_a_bound_bringup_state_and_refuses_source_overwrite(self) -> None:
        out_path = self.root / "state.json"
        code, stdout, stderr = self._run([
            "diagnose", str(self.ir_path), "--spec", str(self.spec_path),
            "--json", "--out", str(out_path),
        ])
        self.assertEqual(code, 0, stderr)
        state = BringupState.model_validate_json(out_path.read_text(encoding="utf-8"))
        self.assertEqual(state.snapshot_id, self.ir.snapshot_id)
        self.assertEqual(state.board_name, "Phase3CLI")
        self.assertEqual(_object(json.loads(stdout), "stdout")["snapshot_id"],
                         self.ir.snapshot_id)

        source_bytes = self.ir_path.read_bytes()
        refused_code, _, refused_stderr = self._run([
            "diagnose", str(self.ir_path), "--spec", str(self.spec_path),
            "--json", "--out", str(self.ir_path),
        ])
        self.assertNotEqual(refused_code, 0)
        self.assertIn("--out must be outside the source project", refused_stderr)
        self.assertEqual(self.ir_path.read_bytes(), source_bytes)
        self.assertEqual(
            CircuitIR.model_validate_json(
                self.ir_path.read_text(encoding="utf-8"),
            ).snapshot_id,
            self.ir.snapshot_id,
        )

    def test_workbench_export_writes_html_and_rejects_outputs_inside_sources(self) -> None:
        out_path = self.root / "workbench.html"
        code, stdout, stderr = self._run([
            "workbench", "export", str(self.ir_path), "--spec", str(self.spec_path),
            "--out", str(out_path), "--json",
        ])
        self.assertEqual(code, 0, stderr)
        self.assertTrue(out_path.is_file())
        document = out_path.read_text(encoding="utf-8")
        self.assertIn("<svg", document)
        self.assertIn(_DATA_SCRIPT, document)
        payload = _object(json.loads(stdout), "stdout")
        self.assertEqual(payload["output_path"], str(out_path))
        self.assertEqual(payload["snapshot_id"], self.ir.snapshot_id)

        project = _build_project(self.root / "project")
        inside_output = project / "workbench.html"
        refused_code, _, refused_stderr = self._run([
            "workbench", "export", str(project), "--mode", "offline",
            "--spec", str(self.spec_path), "--out", str(inside_output), "--json",
        ])
        self.assertNotEqual(refused_code, 0)
        self.assertIn("--out must be outside the source project", refused_stderr)
        self.assertFalse(inside_output.exists())

    def test_workbench_export_embeds_a_dft_plan(self) -> None:
        plan = plan_dft(self.ir, net_names=("VCC", "GND"))
        plan_path = self.root / "dft-plan.json"
        plan_path.write_text(plan.model_dump_json(indent=2) + "\n", encoding="utf-8")
        out_path = self.root / "workbench-with-plan.html"
        code, stdout, stderr = self._run([
            "workbench", "export", str(self.ir_path), "--spec", str(self.spec_path),
            "--out", str(out_path), "--json", "--dft-plan", str(plan_path),
        ])
        self.assertEqual(code, 0, stderr)
        self.assertTrue(out_path.is_file())
        document = out_path.read_text(encoding="utf-8")
        payload = _embedded_payload(document, _DATA_SCRIPT)
        dft_payload = _object(payload["dft_plan"], "dft_plan")
        self.assertEqual(dft_payload["snapshot_id"], self.ir.snapshot_id)
        self.assertEqual(_object(json.loads(stdout), "stdout")["snapshot_id"],
                         self.ir.snapshot_id)
        self.assertEqual(document.count("http://"), 0)
        self.assertEqual(document.count("https://"), 0)

    def test_partial_llm_cli_configuration_is_rejected(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True):
            base_only, _, base_stderr = self._run([
                "diagnose", str(self.ir_path), "--spec", str(self.spec_path),
                "--llm-base-url", "http://127.0.0.1:9/v1", "--json",
            ])
            model_only, _, model_stderr = self._run([
                "diagnose", str(self.ir_path), "--spec", str(self.spec_path),
                "--llm-model", "demo", "--json",
            ])
        self.assertNotEqual(base_only, 0)
        self.assertIn("must be configured together", base_stderr)
        self.assertNotEqual(model_only, 0)
        self.assertIn("must be configured together", model_stderr)

    def test_diagnose_overriding_llm_base_url_isolates_inherited_api_key(self) -> None:
        environment = {
            "BOARDBRINGUP_LLM_BASE_URL": "https://primary.example/v1",
            "BOARDBRINGUP_LLM_MODEL": "primary-model",
            "BOARDBRINGUP_LLM_API_KEY": "secret-primary",
            "CUSTOM_LLM_KEY": "custom-secret",
        }
        argv = [
            "diagnose", str(self.ir_path), "--spec", str(self.spec_path),
            "--llm-base-url", "https://other.example/v1", "--json",
        ]
        with mock.patch.dict(os.environ, environment, clear=True), mock.patch(
            "boardbringup.cli.OpenAICompatibleLLMClient",
        ) as client_cls:
            client_cls.return_value = mock.Mock()

            code, _, stderr = self._run(argv)
            self.assertEqual(code, 0, stderr)
            self.assertIsNone(client_cls.call_args.kwargs["api_key"])

            client_cls.reset_mock()
            code, _, stderr = self._run([*argv, "--llm-api-key-env", "CUSTOM_LLM_KEY"])
            self.assertEqual(code, 0, stderr)
            self.assertEqual(client_cls.call_args.kwargs["api_key"], "custom-secret")

    def test_unreachable_llm_falls_back_to_deterministic_recommendation(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True), self.assertLogs(
            "boardbringup.llm.client", level="WARNING",
        ) as captured:
            code, stdout, stderr = self._run([
                "diagnose", str(self.ir_path), "--spec", str(self.spec_path),
                "--llm-base-url", "http://127.0.0.1:9/v1",
                "--llm-model", "demo-model", "--json",
            ])
        self.assertEqual(code, 0, stderr)
        payload = _object(json.loads(stdout), "stdout")
        recommendation = _object(payload["recommended_option"], "recommended_option")
        self.assertEqual(recommendation["source"], "deterministic")
        decision = _object(payload["llm_decision"], "llm_decision")
        self.assertEqual(decision["kind"], "abstain")
        warnings = _list(payload["warnings"], "warnings")
        # An abstention is a valid grounded outcome, so the engine keeps the
        # deterministic recommendation. The transport failure is surfaced either
        # as a state warning or (today) as a WARNING log from the LLM client.
        warned = any("LLM" in str(item) or "fallback" in str(item).lower() for item in warnings)
        logged = any("abstained" in message for message in captured.output)
        self.assertTrue(warned or logged, f"missing LLM fallback warning: {warnings!r}")


class Phase3ProjectCliContractTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.root = Path(self.tempdir.name)
        self.project = _build_project(self.root / "project")
        self.spec_path = self.root / "spec.yaml"
        self.spec_path.write_text(_SPEC_YAML, encoding="utf-8")

    def test_diagnose_reads_the_manifest_project_offline(self) -> None:
        out_path = self.root / "project-state.json"
        code, _, stderr = self._run([
            "diagnose", str(self.project), "--mode", "offline",
            "--spec", str(self.spec_path), "--json", "--out", str(out_path),
        ])
        self.assertEqual(code, 0, stderr)
        state = BringupState.model_validate_json(out_path.read_text(encoding="utf-8"))
        raw = read_project(self.project, BoardSelector())
        self.assertEqual(state.snapshot_id, normalize_raw_board(raw).snapshot_id)
        self.assertEqual(state.board_name, "Phase3CLI")

    def _run(self, argv: list[str]) -> tuple[int, str, str]:
        stdout = io.StringIO()
        stderr = io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = main(argv)
        return code, stdout.getvalue(), stderr.getvalue()


class DemoRunnerContractTest(unittest.TestCase):
    def test_run_demo_skip_eda_ignores_partial_parent_llm_env(self) -> None:
        with tempfile.TemporaryDirectory() as tempdir:
            out_dir = Path(tempdir) / "demo_out"
            environment = {
                **os.environ,
                "PYTHONIOENCODING": "utf-8",
                "BOARDBRINGUP_LLM_BASE_URL": "http://127.0.0.1:9/v1",
            }
            result = subprocess.run(
                [
                    sys.executable, "scripts/run_demo.py", "--skip-eda",
                    "--out-dir", str(out_dir), "--json",
                ],
                cwd=str(_REPO_ROOT),
                env=environment,
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            summary = _object(
                json.loads(result.stdout.lstrip("\ufeff").strip()), "run_demo stdout",
            )
            self.assertIs(summary.get("ok"), True)
            self.assertIs(summary.get("source_sha256_unchanged"), True)

        refusal = subprocess.run(
            [
                sys.executable, "scripts/run_demo.py", "--skip-eda",
                "--out-dir", str(_REPO_ROOT / "scripts" / "demo_out"), "--json",
            ],
            cwd=str(_REPO_ROOT),
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(refusal.returncode, 2, refusal.stderr)
        self.assertIn("只读源码目录", refusal.stderr)
        self.assertFalse((_REPO_ROOT / "scripts" / "demo_out").exists())

        runner = _load_run_demo_module()
        with tempfile.TemporaryDirectory() as tempdir:
            root = Path(tempdir)
            with mock.patch.object(runner, "_is_link", return_value=True):
                with self.assertRaises(ValueError) as caught:
                    runner._assert_safe_path(root / "out", root=root)
            self.assertIn("重解析点", str(caught.exception))

    def test_run_demo_skip_eda_is_end_to_end_offline(self) -> None:
        with tempfile.TemporaryDirectory() as tempdir:
            out_dir = Path(tempdir) / "demo_out"
            result = subprocess.run(
                [
                    sys.executable, "scripts/run_demo.py", "--skip-eda",
                    "--out-dir", str(out_dir), "--json",
                ],
                cwd=str(_REPO_ROOT),
                env={**os.environ, "PYTHONIOENCODING": "utf-8"},
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            summary = _object(
                json.loads(result.stdout.lstrip("\ufeff").strip()), "run_demo stdout",
            )
            self.assertIs(summary.get("ok"), True)
            self.assertIs(summary.get("source_sha256_unchanged"), True)
            for name in ("workbench_board_a.html", "workbench_board_b.html"):
                workbench = out_dir / name
                self.assertTrue(workbench.is_file(), f"missing workbench: {workbench}")
                document = workbench.read_text(encoding="utf-8")
                self.assertIn("<svg", document)
                self.assertEqual(document.count("http://"), 0)
                self.assertEqual(document.count("https://"), 0)


if __name__ == "__main__":
    unittest.main()
