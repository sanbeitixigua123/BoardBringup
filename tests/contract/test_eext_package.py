"""Contract tests for the deterministic ``.eext`` entry extension and protocol launch.

The tests build the real checked-in extension sources into a temporary archive,
validate the packaged manifest and JavaScript/HTML safety properties, and
exercise the one-time-ticket launch path against a real loopback StudioServer.
Native browser opening is replaced by a desktop mock; no EDA client is started.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import re
import socket
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from boardbringup.studio import DesktopAdapter, StudioServer
from boardbringup.studio.launcher import (
    LaunchRequest,
    build_eext,
    launch_from_uri,
    parse_launch_uri,
    probe_and_launch_existing,
)

_REPO_ROOT = Path(__file__).resolve().parents[2]
_EXTENSION_ROOT = _REPO_ROOT / "extensions" / "lceda-pro-entry"
_BAT_PATH = _REPO_ROOT / "安装EDA插件.bat"
_MEMBERS = [
    "dist/index.js",
    "extension.json",
    "iframe/guide.html",
    "iframe/panel.html",
    "images/logo.png",
    "locales/en.json",
    "locales/zh-Hans.json",
]
_MANIFEST_FIELDS = {
    "name",
    "uuid",
    "displayName",
    "description",
    "version",
    "publisher",
    "engines",
    "license",
    "categories",
    "keywords",
    "images",
    "activationEvents",
    "entry",
    "dependentExtensions",
    "headerMenus",
}
_VALID_URI = (
    "boardbringup://launch?v=1&action=dft"
    "&project=%E7%94%B2%E8%8B%AF&uuid=abc_123"
)


def _register_functions(value: object) -> list[str]:
    functions: list[str] = []
    if isinstance(value, dict):
        function = value.get("registerFn")
        if isinstance(function, str):
            functions.append(function)
        for child in value.values():
            functions.extend(_register_functions(child))
    elif isinstance(value, list):
        for child in value:
            functions.extend(_register_functions(child))
    return functions


class LaunchUriContractTest(unittest.TestCase):
    """``boardbringup://`` is a narrow, explicit and strictly parsed capability."""

    def test_valid_launch_uri_is_parsed(self) -> None:
        request = parse_launch_uri(_VALID_URI)
        self.assertEqual(request.action, "dft")
        self.assertEqual(request.project, "甲苯")
        self.assertEqual(request.uuid, "abc_123")

        self.assertEqual(parse_launch_uri("boardbringup://launch?v=1").action, "open")
        self.assertEqual(
            parse_launch_uri("boardbringup://launch/?v=1&action=workbench").action,
            "workbench",
        )

    def test_unsafe_or_unknown_launch_uris_are_rejected(self) -> None:
        invalid = {
            "empty": "",
            "blank": "   ",
            "other-host": "boardbringup://other?v=1&action=open",
            "other-scheme": "https://launch?v=1&action=open",
            "bare-scheme": "boardbringup://launch",
            "missing-version": "boardbringup://launch?action=open",
            "wrong-version": "boardbringup://launch?v=2&action=open",
            "unknown-action": "boardbringup://launch?v=1&action=delete",
            "token": "boardbringup://launch?v=1&action=open&token=secret",
            "path": "boardbringup://launch?v=1&action=open&path=C:/board",
            "url": "boardbringup://launch?v=1&action=open&url=https://example.test",
            "port": "boardbringup://launch?v=1&action=open&port=1234",
            "unknown-parameter": "boardbringup://launch?v=1&action=open&extra=1",
            "duplicate-key": "boardbringup://launch?v=1&v=1&action=open",
            "duplicate-action": "boardbringup://launch?v=1&action=open&action=dft",
            "duplicate-project": (
                "boardbringup://launch?v=1&action=open&project=a&project=b"
            ),
            "too-many-fields": (
                "boardbringup://launch?v=1&action=open&project=a&uuid=b&extra=c"
            ),
            "traversal": "boardbringup://launch?v=1&action=open&project=../escape",
            "traversal-encoded": (
                "boardbringup://launch?v=1&action=open&project=%2E%2E%2Fescape"
            ),
            "slash": "boardbringup://launch?v=1&action=open&project=a/b",
            "backslash": "boardbringup://launch?v=1&action=open&project=a%5Cb",
            "dot-dot-in-name": "boardbringup://launch?v=1&action=open&project=a..b",
            "control": "boardbringup://launch?v=1&action=open&project=a%0Ab",
            "invalid-uuid": "boardbringup://launch?v=1&action=open&uuid=bad!",
            "long-uuid": (
                "boardbringup://launch?v=1&action=open&uuid=" + "a" * 65
            ),
            "empty-project": "boardbringup://launch?v=1&action=open&project=",
            "empty-uuid": "boardbringup://launch?v=1&action=open&uuid=",
            "fragment": "boardbringup://launch?v=1&action=open#fragment",
            "path-suffix": "boardbringup://launch/child?v=1&action=open",
            "invalid-percent": "boardbringup://launch?v=1&action=open&project=%ZZ",
            "leading-space": " boardbringup://launch?v=1&action=open",
            "trailing-space": "boardbringup://launch?v=1&action=open ",
            "control-in-uri": "boardbringup://launch?v=1&action=open\x00",
        }
        for label, uri in invalid.items():
            with self.subTest(case=label):
                with self.assertRaises(ValueError):
                    parse_launch_uri(uri)

    def test_launch_request_model_rejects_invalid_fields(self) -> None:
        for values in (
            {"action": "unknown"},
            {"action": "open", "project": ".."},
            {"action": "open", "project": "a/b"},
            {"action": "open", "uuid": "bad uuid"},
        ):
            with self.subTest(values=values):
                with self.assertRaises(ValueError):
                    LaunchRequest(**values)


class EextBuildContractTest(unittest.TestCase):
    """Packaging is reproducible and the archive contents are contract-checked."""

    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self._temporary.cleanup)
        self.root = Path(self._temporary.name)

    def build(self, name: str, *, force: bool = False) -> Path:
        target = self.root / name
        result = build_eext(source_dir=_EXTENSION_ROOT, out=target, force=force)
        self.assertEqual(Path(str(result["path"])), target)
        return target

    def test_build_is_byte_deterministic_and_contains_every_member(self) -> None:
        first = self.build("first.eext")
        second = self.build("second.eext")
        first_bytes = first.read_bytes()
        second_bytes = second.read_bytes()

        self.assertEqual(hashlib.sha256(first_bytes).hexdigest(),
                         hashlib.sha256(second_bytes).hexdigest())
        self.assertEqual(first_bytes, second_bytes)
        with zipfile.ZipFile(first) as archive:
            self.assertIsNone(archive.testzip())
            self.assertEqual(archive.namelist(), _MEMBERS)
            self.assertTrue(all(info.date_time == (2026, 1, 1, 0, 0, 0)
                                for info in archive.infolist()))

        result = build_eext(source_dir=_EXTENSION_ROOT, out=self.root / "third.eext")
        self.assertEqual(result["members"], _MEMBERS)
        self.assertEqual(result["version"], "2.0.0")
        self.assertEqual(result["sha256"], hashlib.sha256(first_bytes).hexdigest())

    def test_build_refuses_to_overwrite_without_force(self) -> None:
        target = self.build("existing.eext")
        original = target.read_bytes()

        with self.assertRaises(FileExistsError):
            build_eext(source_dir=_EXTENSION_ROOT, out=target)

        forced = self.build("existing.eext", force=True)
        self.assertEqual(forced.read_bytes(), original)

    def test_packaged_manifest_and_entry_contract(self) -> None:
        archive_path = self.build("contract.eext")
        with zipfile.ZipFile(archive_path) as archive:
            manifest = json.loads(archive.read("extension.json").decode("utf-8"))
            entry = archive.read("dist/index.js").decode("utf-8")
            guide = archive.read("iframe/guide.html").decode("utf-8")
            panel = archive.read("iframe/panel.html").decode("utf-8")

        self.assertIsInstance(manifest, dict)
        if not isinstance(manifest, dict):
            self.fail("extension.json must be an object")
        self.assertEqual(set(manifest) - _MANIFEST_FIELDS, set())
        missing = _MANIFEST_FIELDS - set(manifest)
        self.assertEqual(missing, set())

        uuid = manifest.get("uuid")
        self.assertIsInstance(uuid, str)
        if not isinstance(uuid, str):
            self.fail("manifest uuid is missing")
        self.assertRegex(uuid, r"^[0-9a-f]{32}$")

        engines = manifest.get("engines")
        self.assertIsInstance(engines, dict)
        if not isinstance(engines, dict):
            self.fail("manifest engines is missing")
        eda_engine = engines.get("eda")
        self.assertIsInstance(eda_engine, str)
        self.assertTrue(eda_engine)

        menus = manifest.get("headerMenus")
        self.assertIsInstance(menus, dict)
        if not isinstance(menus, dict):
            self.fail("manifest headerMenus is missing")
        for context in ("home", "schematic", "pcb"):
            with self.subTest(menu=context):
                self.assertIn(context, menus)
                self.assertIsInstance(menus[context], list)
                self.assertTrue(menus[context])
        functions = sorted(set(_register_functions(menus)))
        self.assertEqual(
            functions,
            ["about", "openDft", "openGuide", "openPanel", "openStudio", "openWorkbench"],
        )

        self.assertIn("var edaEsbuildExportName = (function (", entry)
        self.assertNotRegex(entry, r"https?://")
        self.assertNotRegex(entry, r"(?i)token")
        self.assertNotRegex(entry, r"\b[A-Za-z]:[\\/]")
        for function in ("activate", *functions):
            with self.subTest(function=function):
                self.assertRegex(entry, r"\bfunction\s+" + re.escape(function) + r"\s*\(")
                self.assertRegex(
                    entry,
                    r"\b" + re.escape(function) + r"\s*:\s*" + re.escape(function) + r"\b",
                )

        for page_name, html in (("guide.html", guide), ("panel.html", panel)):
            with self.subTest(page=page_name):
                self.assertNotRegex(html, r"https?://")
                self.assertNotRegex(html, r"(?:href|src)\s*=\s*[\"']https?://")
                self.assertNotIn("fetch(", html)
                self.assertNotIn("XMLHttpRequest", html)
                self.assertNotIn("/api/", html)
                self.assertNotIn(".innerHTML", html)
                self.assertIn("connect-src 'none'", html)
        self.assertIn("boardbringup://launch", guide)
        self.assertIn("boardbringup_rpc_v2", panel)
        demo_export_match = re.search(
            r"function\s+buildDemoOfflineHtml\s*\([^)]*\)\s*\{[\s\S]*?\n\s{6}\}",
            panel,
        )
        self.assertIsNotNone(demo_export_match, "panel.html demo offline export builder missing")
        demo_export_src = demo_export_match.group(0) if demo_export_match else ""
        self.assertIn("Content-Security-Policy", demo_export_src)
        self.assertIn("default-src 'none'", demo_export_src)
        self.assertIn("connect-src 'none'", demo_export_src)
        self.assertIn("escDemoHtml(", demo_export_src)

    def test_embedded_js_engine_plan_and_bringup_contract(self) -> None:
        script = r"""
const fs = require('fs'), vm = require('vm');
const code = fs.readFileSync(process.argv[1], 'utf8');
const ctx = {};
vm.runInNewContext(code, ctx);
const eng = ctx.edaEsbuildExportName._engine;
const board = {
  board_name: 'UnitBoard',
  pcb_uuid: 'pcb-1',
  completeness: 'full',
  nets: [{name: 'GND', pad_ids: ['p1']}, {name: 'VIN_5V', pad_ids: ['p2']}, {name: 'AVDD-3.3V', pad_ids: ['p3']}, {name: 'VEE-5V', pad_ids: ['p4']}],
  pads: [
    {id: 'p1', net: 'GND', layer: 'TopLayer', x: 100, y: 100, width: 40, height: 40, hole_diameter: 0, rotation: 0, shape: 'ELLIPSE', pad_type: 'NORMAL', exposed: true},
    {id: 'p2', net: 'VIN_5V', layer: 'TopLayer', x: 100, y: 200, width: 40, height: 40, hole_diameter: 0, rotation: 0, shape: 'ELLIPSE', pad_type: 'NORMAL', exposed: true},
    {id: 'p3', net: 'AVDD-3.3V', layer: 'TopLayer', x: 100, y: 300, width: 40, height: 40, hole_diameter: 0, rotation: 0, shape: 'ELLIPSE', pad_type: 'NORMAL', exposed: true},
    {id: 'p4', net: 'VEE-5V', layer: 'TopLayer', x: 100, y: 400, width: 40, height: 40, hole_diameter: 0, rotation: 0, shape: 'ELLIPSE', pad_type: 'NORMAL', exposed: true},
  ],
  tracks: [{id: 't1', net: 'VIN_5V', layer: 'TopLayer', start: [200, 200], end: [400, 200], width: 10}],
  vias: [], pours: [], poured_regions: [], fills: [], regions: [], ratlines: [], testpoints: [],
  opaque_records: [
    {id: 'o1', kind: 'line', layer: 'BoardOutline', start: [0, 0], end: [600, 0]},
    {id: 'o2', kind: 'line', layer: 'BoardOutline', start: [600, 0], end: [600, 600]},
    {id: 'o3', kind: 'line', layer: 'BoardOutline', start: [600, 600], end: [0, 600]},
    {id: 'o4', kind: 'line', layer: 'BoardOutline', start: [0, 600], end: [0, 0]},
  ],
};
const plan = eng.planDft(board, {allowLevels: ['L3'], preferReuse: false, nets: ['VIN_5V']});
if (plan.decisions.length !== 1 || plan.decisions[0].level !== 'L3') process.exit(2);
const spec = eng.inferBringupSpec(board);
const avdd = spec.rails.find(r => r.net_name === 'AVDD-3.3V');
const vee = spec.rails.find(r => r.net_name === 'VEE-5V');
if (!avdd || avdd.nominal_voltage_v !== 3.3) process.exit(3);
if (!vee || vee.nominal_voltage_v !== null) process.exit(4);
const s1 = eng.evaluateBringup(board, spec, []);
if (s1.power_safe_to_energize !== false) process.exit(5);
const obsRes = spec.rails.map(r => ({kind: 'resistance', net_name: r.net_name, value: 999999, unit: 'ohm', is_ol: true}));
const s2 = eng.evaluateBringup(board, spec, obsRes);
if (s2.power_safe_to_energize !== true) process.exit(6);
if (!s2.recommended || !s2.recommended.ground_pad_ids || !s2.recommended.ground_pad_ids.length) process.exit(10);
const s3 = eng.evaluateBringup(board, spec, obsRes.concat([
  {kind: 'voltage', net_name: 'VIN_5V', value: 5.0, unit: 'V'},
  {kind: 'voltage', net_name: 'AVDD-3.3V', value: 0.2, unit: 'V'},
]));
const dVin = s3.fault_domains.find(d => d.domain_id === 'rail:VIN_5V');
const dAvdd = s3.fault_domains.find(d => d.domain_id === 'rail:AVDD-3.3V');
if (dVin.status !== 'ruled_out' || dAvdd.status !== 'suspect') process.exit(7);
if (!Array.isArray(dAvdd.fix_hints) || dAvdd.fix_hints.length < 2 || dAvdd.measured_is_ol !== true) process.exit(11);
const multiGndBoard = Object.assign({}, board, {
  nets: board.nets.concat([{name: 'AGND', pad_ids: []}]),
});
const multiSpec = eng.inferBringupSpec(multiGndBoard);
const multiObs = multiSpec.rails.map(r => ({kind: 'resistance', net_name: r.net_name, value: 1200, unit: 'ohm'}));
const sMultiBlocked = eng.evaluateBringup(multiGndBoard, multiSpec, multiObs);
if (sMultiBlocked.power_safe_to_energize !== false || sMultiBlocked.recommended !== null) process.exit(8);
const html = eng.buildOfflineWorkbenchHtml(board, spec, s3);
if (/https?:\/\//i.test(html) || !html.includes('UnitBoard')) process.exit(9);
console.log('EMBEDDED_ENGINE_CONTRACT_OK');
"""
        run = subprocess.run(
            ["node", "-e", script, str(_EXTENSION_ROOT / "dist" / "index.js")],
            capture_output=True, text=True, encoding="utf-8", check=False,
        )
        self.assertEqual(run.returncode, 0, run.stderr or run.stdout)
        self.assertIn("EMBEDDED_ENGINE_CONTRACT_OK", run.stdout)

    def test_embedded_js_engine_opensource_rails_watchlist_topology_and_guards(self) -> None:
        script = r"""
const fs = require('fs'), vm = require('vm');
const code = fs.readFileSync(process.argv[1], 'utf8');
let rpcHandler = null;
let undoCalled = 0;
let lastToast = '';
let lastSelected = [];
const mockEda = {
  sys_MessageBus: {
    rpcService: (ch, fn) => { rpcHandler = fn; },
    subscribe: () => {},
    publish: () => {},
  },
  pcb_Document: {
    undoLastCommandGroup: async () => { undoCalled += 1; return true; },
    navigateToCoordinates: async () => true,
  },
  pcb_SelectControl: {
    clearSelected: async () => {},
    doSelectPrimitives: async (ids) => { lastSelected = ids.slice(); },
  },
  dmt_EditorControl: {
    zoomToSelectedPrimitives: async () => {},
  },
  sys_Message: {
    showToastMessage: async (m) => { lastToast = String(m); },
  },
};
const ctx = { eda: mockEda };
vm.runInNewContext(code, ctx);
ctx.edaEsbuildExportName.activate();
const eng = ctx.edaEsbuildExportName._engine;

// 1. Open-source power/ground recognition & positive hyphenated voltage safety
const railExpect = [
  ['+5V', 'output', 5],
  ['+3.3V', 'output', 3.3],
  ['3V3', 'output', 3.3],
  ['5V0', 'output', 5],
  ['VBAT', 'input', null],
  ['VBUS', 'input', null],
  ['USB_5V', 'input', 5],
  ['SYS_3V3', 'output', 3.3],
  ['VCC_3V3', 'output', 3.3],
  ['AVDD-3.3V', 'output', 3.3],
  ['VDD-1.8V', 'output', 1.8],
  ['VCC-5V', 'output', 5],
  ['VEE-5V', 'output', null],
  ['VSS-5V', 'output', null],
  ['-5V', 'output', null],
  ['N12V', 'output', null],
  ['V-5V', 'output', null],
  ['PGND', 'ground', null],
  ['GND_POWER', 'ground', null],
  ['I2C_SDA_3V3', 'other', 3.3],
  ['UART_TX_3V3', 'other', 3.3],
  ['ADC1_3V3', 'other', 3.3],
  ['USART1_TX_3V3', 'other', 3.3],
  ['SPI2_SCK_3V3', 'other', 3.3],
  ['TIM1_CH1_5V', 'other', 5],
  ['PA1_3V3', 'other', 3.3],
  ['VBUS_DETECT', 'other', null],
  ['VIN_SENSE', 'other', null],
  ['P3V3', 'output', 3.3],
  ['BAT', 'input', null],
  ['SYS', 'output', null],
  ['V24_IN', 'input', 24],
  ['V24_F', 'output', 24],
  ['VISO', 'output', null],
  ['ETH_1V2', 'output', 1.2],
  ['USB_DP', 'other', null],
  ['GND_DETECT', 'other', null],
];
for (const [name, expRole, expV] of railExpect) {
  const role = eng.inferNetRole(name);
  if (role !== expRole) { console.error('ROLE_MISMATCH', name, role, expRole); process.exit(20); }
  if (expRole === 'input' || expRole === 'output') {
    const v = eng.extractRailVoltage(name);
    if (v !== expV) { console.error('VOLT_MISMATCH', name, v, expV); process.exit(21); }
  }
}
for (const posName of ['AVDD-3.3V', 'VDD-1.8V', 'VCC-5V']) {
  if (eng.hasNegativeVoltage(posName)) { console.error('FALSE_NEG', posName); process.exit(22); }
}

// 2. Watchlist + Power Topology (direct LDO + 1-hop Buck inductor bridge)
const board = {
  board_name: 'OpenSourceDemo',
  pcb_uuid: 'pcb-os-1',
  completeness: 'full',
  nets: [
    {name: 'GND_POWER', pad_ids: []},
    {name: 'USB_5V', pad_ids: []},
    {name: 'SYS_3V3', pad_ids: []},
    {name: 'VIN_12V', pad_ids: []},
    {name: 'SW_NODE', pad_ids: []},
    {name: '5V0', pad_ids: []},
  ],
  components: [
    {id: 'c_u1', reference: 'U1', value: 'AMS1117-3.3', footprint: 'SOT-223', pad_ids: ['p_u1_1', 'p_u1_2', 'p_u1_3']},
    {id: 'c_j1', reference: 'J1', value: 'TYPE-C-16P', footprint: 'USB-C-SMD', pad_ids: ['p_j1_1', 'p_j1_2']},
    {id: 'c_d1', reference: 'D1', value: 'SS34', footprint: 'SMA', pad_ids: ['p_d1_1', 'p_d1_2']},
    {id: 'c_led1', reference: 'LED1', value: 'WS2812B', footprint: 'LED-5050', pad_ids: ['p_led1']},
    {id: 'c_c2', reference: 'C2', value: '100uF', footprint: 'CASE-B', pad_ids: ['p_c2_1', 'p_c2_2']},
    {id: 'c_c1', reference: 'C1', value: '100nF', footprint: '0603', pad_ids: ['p_c1_1']},
    {id: 'c_r1', reference: 'R1', value: '10k', footprint: '0603', pad_ids: ['p_r1_1']},
    {id: 'c_u2', reference: 'U2', value: 'STM32F103C8T6', footprint: 'LQFP-48', pad_ids: ['p_u2_1', 'p_u2_2']},
    {id: 'c_u3', reference: 'U3', value: 'MP1584EN', footprint: 'SOIC-8', pad_ids: ['p_u3_1', 'p_u3_2', 'p_u3_3']},
    {id: 'c_l1', reference: 'L1', value: '22uH', footprint: 'IND-SMD', pad_ids: ['p_l1_1', 'p_l1_2']},
    {id: 'c_u4', reference: 'U4', value: 'CH340C', footprint: 'USB-SOIC16', pad_ids: ['p_u4_1']},
    {id: 'c_d2', reference: 'D2', value: 'USBLC6-2SC6', footprint: 'SOT-23-6', pad_ids: ['p_d2_1']},
  ],
  pads: [
    {id: 'p_u1_1', component_id: 'c_u1', net: 'GND_POWER', layer: 'TopLayer', x: 100, y: 100, width: 40, height: 40, hole_diameter: 0, rotation: 0, shape: 'RECT', pad_type: 'NORMAL', exposed: true},
    {id: 'p_u1_2', component_id: 'c_u1', net: 'SYS_3V3', layer: 'TopLayer', x: 140, y: 100, width: 40, height: 40, hole_diameter: 0, rotation: 0, shape: 'RECT', pad_type: 'NORMAL', exposed: true},
    {id: 'p_u1_3', component_id: 'c_u1', net: 'USB_5V', layer: 'TopLayer', x: 180, y: 100, width: 40, height: 40, hole_diameter: 0, rotation: 0, shape: 'RECT', pad_type: 'NORMAL', exposed: true},
    {id: 'p_j1_1', component_id: 'c_j1', net: 'USB_5V', layer: 'TopLayer', x: 50, y: 100, width: 40, height: 40, hole_diameter: 0, rotation: 0, shape: 'RECT', pad_type: 'NORMAL', exposed: true},
    {id: 'p_j1_2', component_id: 'c_j1', net: 'GND_POWER', layer: 'TopLayer', x: 50, y: 140, width: 40, height: 40, hole_diameter: 0, rotation: 0, shape: 'RECT', pad_type: 'NORMAL', exposed: true},
    {id: 'p_d1_1', component_id: 'c_d1', net: 'USB_5V', layer: 'TopLayer', x: 80, y: 100, width: 40, height: 40, hole_diameter: 0, rotation: 0, shape: 'RECT', pad_type: 'NORMAL', exposed: true},
    {id: 'p_d1_2', component_id: 'c_d1', net: 'GND_POWER', layer: 'TopLayer', x: 80, y: 140, width: 40, height: 40, hole_diameter: 0, rotation: 0, shape: 'RECT', pad_type: 'NORMAL', exposed: true},
    {id: 'p_led1', component_id: 'c_led1', net: '5V0', layer: 'TopLayer', x: 220, y: 100, width: 40, height: 40, hole_diameter: 0, rotation: 0, shape: 'RECT', pad_type: 'NORMAL', exposed: true},
    {id: 'p_c2_1', component_id: 'c_c2', net: 'SYS_3V3', layer: 'TopLayer', x: 160, y: 140, width: 40, height: 40, hole_diameter: 0, rotation: 0, shape: 'RECT', pad_type: 'NORMAL', exposed: true},
    {id: 'p_c2_2', component_id: 'c_c2', net: 'GND_POWER', layer: 'TopLayer', x: 160, y: 180, width: 40, height: 40, hole_diameter: 0, rotation: 0, shape: 'RECT', pad_type: 'NORMAL', exposed: true},
    {id: 'p_c1_1', component_id: 'c_c1', net: 'SYS_3V3', layer: 'TopLayer', x: 170, y: 140, width: 30, height: 30, hole_diameter: 0, rotation: 0, shape: 'RECT', pad_type: 'NORMAL', exposed: true},
    {id: 'p_r1_1', component_id: 'c_r1', net: 'SYS_3V3', layer: 'TopLayer', x: 180, y: 140, width: 30, height: 30, hole_diameter: 0, rotation: 0, shape: 'RECT', pad_type: 'NORMAL', exposed: true},
    {id: 'p_u2_1', component_id: 'c_u2', net: 'SYS_3V3', layer: 'TopLayer', x: 260, y: 200, width: 30, height: 30, hole_diameter: 0, rotation: 0, shape: 'RECT', pad_type: 'NORMAL', exposed: true},
    {id: 'p_u2_2', component_id: 'c_u2', net: 'USB_5V', layer: 'TopLayer', x: 280, y: 200, width: 30, height: 30, hole_diameter: 0, rotation: 0, shape: 'RECT', pad_type: 'NORMAL', exposed: true},
    {id: 'p_u3_1', component_id: 'c_u3', net: 'VIN_12V', layer: 'TopLayer', x: 300, y: 100, width: 40, height: 40, hole_diameter: 0, rotation: 0, shape: 'RECT', pad_type: 'NORMAL', exposed: true},
    {id: 'p_u3_2', component_id: 'c_u3', net: 'SW_NODE', layer: 'TopLayer', x: 320, y: 100, width: 40, height: 40, hole_diameter: 0, rotation: 0, shape: 'RECT', pad_type: 'NORMAL', exposed: true},
    {id: 'p_u3_3', component_id: 'c_u3', net: 'GND_POWER', layer: 'TopLayer', x: 340, y: 100, width: 40, height: 40, hole_diameter: 0, rotation: 0, shape: 'RECT', pad_type: 'NORMAL', exposed: true},
    {id: 'p_l1_1', component_id: 'c_l1', net: 'SW_NODE', layer: 'TopLayer', x: 360, y: 100, width: 40, height: 40, hole_diameter: 0, rotation: 0, shape: 'RECT', pad_type: 'NORMAL', exposed: true},
    {id: 'p_l1_2', component_id: 'c_l1', net: '5V0', layer: 'TopLayer', x: 380, y: 100, width: 40, height: 40, hole_diameter: 0, rotation: 0, shape: 'RECT', pad_type: 'NORMAL', exposed: true},
    {id: 'p_u4_1', component_id: 'c_u4', net: 'USB_5V', layer: 'TopLayer', x: 400, y: 140, width: 30, height: 30, hole_diameter: 0, rotation: 0, shape: 'RECT', pad_type: 'NORMAL', exposed: true},
    {id: 'p_d2_1', component_id: 'c_d2', net: 'USB_5V', layer: 'TopLayer', x: 420, y: 140, width: 30, height: 30, hole_diameter: 0, rotation: 0, shape: 'RECT', pad_type: 'NORMAL', exposed: true},
  ],
  tracks: [], vias: [], pours: [], poured_regions: [], fills: [], regions: [], ratlines: [], testpoints: [], opaque_records: [],
};

const spec = eng.inferBringupSpec(board);
const wl = spec.soldering_watchlist;
const byRef = Object.fromEntries(wl.map(w => [w.ref, w]));
if (!byRef.U1 || byRef.U1.category !== 'regulator' || byRef.U1.pad_ids.length !== 3) process.exit(30);
if (!byRef.U3 || byRef.U3.category !== 'regulator') process.exit(31);
if (!byRef.J1 || byRef.J1.category !== 'connector') process.exit(32);
if (!byRef.D1 || byRef.D1.category !== 'diode_led') process.exit(33);
if (!byRef.LED1 || byRef.LED1.category !== 'diode_led') process.exit(34);
if (!byRef.C2 || byRef.C2.category !== 'capacitor') process.exit(35);
if (!byRef.U2 || byRef.U2.category !== 'ic' || byRef.U2.risk !== 'high') process.exit(36);
if (!byRef.U4 || byRef.U4.category !== 'ic') { console.error('CH340_MISCLASS', byRef.U4); process.exit(51); }
if (!byRef.D2 || byRef.D2.category !== 'diode_led') { console.error('USBLC6_MISCLASS', byRef.D2); process.exit(52); }
if (!eng.REASON_ZH.POUR_COLLISION.includes('设计规则错误')) process.exit(53);
if (byRef.C1 || byRef.R1) { console.error('FALSE_WATCHLIST'); process.exit(37); }

// 3. Upstream normal + downstream low -> pinpoint U1 & 1-hop U3
const allResOk = spec.rails.map(r => ({kind: 'resistance', net_name: r.net_name, value: 999999, unit: 'ohm', is_ol: true}));
const stLow = eng.evaluateBringup(board, spec, allResOk.concat([
  {kind: 'voltage', net_name: 'USB_5V', value: 5.0, unit: 'V'},
  {kind: 'voltage', net_name: 'SYS_3V3', value: 0.15, unit: 'V'},
  {kind: 'voltage', net_name: 'VIN_12V', value: 12.0, unit: 'V'},
  {kind: 'voltage', net_name: '5V0', value: 0.1, unit: 'V'},
]));
if (stLow.safety_gate_reason.includes('POWER CHECKS PASS')) process.exit(38);
const d33 = stLow.fault_domains.find(d => d.net_name === 'SYS_3V3');
if (!d33 || d33.upstream_status !== 'ok' || !d33.upstream_nets.includes('USB_5V')) process.exit(39);
if (!d33.suspect_components.some(c => c.ref === 'U1' && c.pad_ids.length === 3)) process.exit(40);
if (!d33.fix_hints.join(' ').includes('U1') || !d33.fix_hints.join(' ').includes('AMS1117-3.3')) process.exit(41);
const d50 = stLow.fault_domains.find(d => d.net_name === '5V0');
if (!d50 || !d50.linked_regulators.some(c => c.ref === 'U3') || !d50.fix_hints.join(' ').includes('U3')) process.exit(42);

// 4. Upstream faulty -> blame upstream first, not downstream chip
const stUpBad = eng.evaluateBringup(board, spec, allResOk.concat([
  {kind: 'voltage', net_name: 'USB_5V', value: 0.3, unit: 'V'},
  {kind: 'voltage', net_name: 'SYS_3V3', value: 0.0, unit: 'V'},
]));
const d33UpBad = stUpBad.fault_domains.find(d => d.net_name === 'SYS_3V3');
if (!d33UpBad || d33UpBad.upstream_status !== 'fault' || !d33UpBad.fix_hints[0].includes('USB_5V')) process.exit(43);

// 5. Negative voltage -> reversed probe hint (both known nominal and unknown nominal like VBAT=null)
const stNegV = eng.evaluateBringup(board, spec, allResOk.concat([
  {kind: 'voltage', net_name: 'SYS_3V3', value: -3.3, unit: 'V'},
]));
const d33Neg = stNegV.fault_domains.find(d => d.net_name === 'SYS_3V3');
if (!d33Neg || !d33Neg.fix_hints[0].includes('接反') || d33Neg.needs_voltage_confirm !== false) process.exit(44);
const vbatBoard = {
  board_name: 'VbatBoard',
  pcb_uuid: 'pcb-vbat',
  nets: [{name: 'GND', pad_ids: []}, {name: 'VBAT', pad_ids: []}],
  components: [],
  pads: [],
};
const vbatSpec = eng.inferBringupSpec(vbatBoard);
const vbatEval = eng.evaluateBringup(vbatBoard, vbatSpec, [
  {kind: 'resistance', net_name: 'VBAT', value: 999999, unit: 'ohm', is_ol: true},
  {kind: 'voltage', net_name: 'VBAT', value: -4.0, unit: 'V'},
]);
const dVbat = vbatEval.fault_domains.find(d => d.net_name === 'VBAT');
if (!dVbat || dVbat.nominal_voltage_v !== null || dVbat.needs_voltage_confirm !== true || dVbat.status !== 'suspect' || !dVbat.fix_hints[0].includes('接反')) process.exit(54);

// 6. Security guards: null/0 resistance threshold cannot disable short check; negative resistance rejected; null nominal voltage stays null
const badSpec = JSON.parse(JSON.stringify(spec));
badSpec.rails[0].min_gnd_resistance_ohm = null;
badSpec.rails[0].nominal_voltage_v = null;
const stGuard = eng.evaluateBringup(board, badSpec, [
  {kind: 'resistance', net_name: badSpec.rails[0].net_name, value: 5, unit: 'ohm'},
  {kind: 'resistance', net_name: badSpec.rails[1].net_name, value: -10, unit: 'ohm'},
]);
const dG0 = stGuard.fault_domains.find(d => d.net_name === badSpec.rails[0].net_name);
const dG1 = stGuard.fault_domains.find(d => d.net_name === badSpec.rails[1].net_name);
if (stGuard.power_safe_to_energize !== false || dG0.status !== 'confirmed' || dG0.nominal_voltage_v !== null) process.exit(45);
if (dG1.measured_ohm !== null) process.exit(46);

// 7. Offline HTML CSP + Watchlist + Staged Modular Bring-up Plan
if (!spec.bringup_plan || !Array.isArray(spec.bringup_plan.steps)) { console.error('MISSING_BRINGUP_PLAN'); process.exit(55); }
const stepIds = spec.bringup_plan.steps.map(s => s.step_id);
if (!stepIds.includes('stage_bare_pcb') || !stepIds.includes('stage_power') || !stepIds.includes('stage_mcu') || !stepIds.includes('stage_final_soak')) {
  console.error('MISSING_CORE_STAGES', stepIds); process.exit(56);
}
if (stLow.power_stage_verified !== false || stLow.power_stage_status !== 'blocked_fault') {
  console.error('POWER_STAGE_GATE_FAIL', stLow.power_stage_verified, stLow.power_stage_status); process.exit(57);
}
const stAllOk = eng.evaluateBringup(board, spec, allResOk.concat([
  {kind: 'voltage', net_name: 'USB_5V', value: 5.0, unit: 'V'},
  {kind: 'voltage', net_name: 'SYS_3V3', value: 3.3, unit: 'V'},
  {kind: 'voltage', net_name: 'VIN_12V', value: 12.0, unit: 'V'},
  {kind: 'voltage', net_name: '5V0', value: 5.0, unit: 'V'},
]));
if (stAllOk.power_stage_verified !== true || stAllOk.power_stage_status !== 'passed') {
  console.error('POWER_STAGE_PASS_FAIL', stAllOk.power_stage_verified, stAllOk.power_stage_status); process.exit(58);
}
const html = eng.buildOfflineWorkbenchHtml(board, spec, stLow);
if (!html.includes("connect-src 'none'") || !html.includes('AMS1117-3.3') || !html.includes('分阶段模块化焊接与测试清单') || /https?:\/\//i.test(html)) process.exit(47);

// 8. RPC undoLastApply guard & locate label
(async () => {
  const undoRes = await rpcHandler({ action: 'undoLastApply', data: {} });
  if (undoRes.ok !== false || undoRes.canUndo !== false || undoCalled !== 0) process.exit(48);
  const locRes = await rpcHandler({ action: 'locate', data: { primitiveIds: ['p_u1_1'], label: 'U1 (AMS1117-3.3)', x: 140, y: 100 } });
  if (!locRes.ok || !locRes.message.includes('U1 (AMS1117-3.3)') || !lastToast.includes('U1 (AMS1117-3.3)') || lastSelected[0] !== 'p_u1_1') process.exit(49);
  console.log('OPENSOURCE_ENGINE_CONTRACT_OK');
})().catch(e => { console.error(e); process.exit(50); });
"""
        run = subprocess.run(
            ["node", "-e", script, str(_EXTENSION_ROOT / "dist" / "index.js")],
            capture_output=True, text=True, encoding="utf-8", check=False,
        )
        self.assertEqual(run.returncode, 0, run.stderr or run.stdout)
        self.assertIn("OPENSOURCE_ENGINE_CONTRACT_OK", run.stdout)

    def test_embedded_js_engine_codex_hardening_guards(self) -> None:
        script = r'''
const fs = require('fs'), vm = require('vm');
const code = fs.readFileSync(process.argv[1], 'utf8');

// Stateful mock EDA host to test stale-plan rejection, CSV gate uniqueness, rollback readback, and surgical undo
let rpcHandler = null;
let undoGroupCalls = 0;
let padSeq = 1;
const padStore = new Map();
const lineStore = new Map();
const strStore = new Map();
let failNextRollbackDelete = false;
let duplicateCsvNumber = false;
let extraUserPadAdded = false;
let beginGroupMode = 'ok';
let commitGroupMode = 'ok';
let rollbackGroupMode = 'lie';
let grpSeq = 1;
let lastDeletedPadBackup = null;
let lastCommittedGroupId = null;
let throwPadGetCount = 0;

const fillRec = { id: 'fill-1', net: 'GND', layerId: 1, clearance: 10, pts: [[500, 450], [560, 450], [560, 510], [500, 510]] };
const regionRec = { id: 'reg-1', net: 'GND', layerId: 1, clearance: 12, pts: [[500, 350], [560, 350], [560, 410], [500, 410]] };
const silkRec = { id: 'str-1', layerId: 3, x: 520, y: 550, fontSize: 40, width: 6, rotation: 0, text: 'REF1' };

function makeFillPrim(f) {
  return {
    getState_PrimitiveId: () => f.id,
    getState_Net: () => f.net,
    getState_Layer: () => f.layerId,
    getState_Clearance: () => f.clearance,
    getState_Polygon: () => ({ getSource: () => f.pts }),
  };
}
function makeRegionPrim(r) {
  return {
    getState_PrimitiveId: () => r.id,
    getState_Net: () => r.net,
    getState_Layer: () => r.layerId,
    getState_Clearance: () => r.clearance,
    getState_Polygon: () => ({ getSource: () => r.pts }),
  };
}
function makeStrPrim(s) {
  return {
    getState_PrimitiveId: () => s.id,
    getState_Layer: () => s.layerId,
    getState_X: () => s.x,
    getState_Y: () => s.y,
    getState_FontSize: () => s.fontSize,
    getState_LineWidth: () => s.width,
    getState_Rotation: () => s.rotation,
    getState_Text: () => s.text,
  };
}

function makePadPrim(p) {
  return {
    getState_PrimitiveId: () => p.id,
    getState_PadNumber: () => p.number,
    getState_Net: () => p.net,
    getState_Layer: () => p.layerId,
    getState_X: () => p.x,
    getState_Y: () => p.y,
    getState_Pad: () => p.shape,
    getState_PadType: () => p.padType,
    getState_Hole: () => p.hole || 0,
    getState_Rotation: () => p.rotation || 0,
    getState_SolderMaskAndPasteMaskExpansion: () => ({ topSolderMask: 2, bottomSolderMask: 2 }),
  };
}
function makeLinePrim(l) {
  return {
    getState_PrimitiveId: () => l.id,
    getState_Net: () => l.net,
    getState_Layer: () => l.layerId,
    getState_StartX: () => l.sx,
    getState_StartY: () => l.sy,
    getState_EndX: () => l.ex,
    getState_EndY: () => l.ey,
    getState_LineWidth: () => l.w,
  };
}
padStore.set('p_gnd', { id: 'p_gnd', number: '1', net: 'GND', layerId: 1, x: 100, y: 100, shape: ['ELLIPSE', 40, 40], padType: 0, rotation: 0 });
padStore.set('p_vin', { id: 'p_vin', number: '2', net: 'VIN_5V', layerId: 1, x: 100, y: 200, shape: ['ELLIPSE', 40, 40], padType: 0, rotation: 0 });
lineStore.set('t_vin', { id: 't_vin', net: 'VIN_5V', layerId: 1, sx: 200, sy: 200, ex: 400, ey: 200, w: 10 });
lineStore.set('o1', { id: 'o1', net: '', layerId: 11, sx: 0, sy: 0, ex: 600, ey: 0, w: 5 });
lineStore.set('o2', { id: 'o2', net: '', layerId: 11, sx: 600, sy: 0, ex: 600, ey: 600, w: 5 });
lineStore.set('o3', { id: 'o3', net: '', layerId: 11, sx: 600, sy: 600, ex: 0, ey: 600, w: 5 });
lineStore.set('o4', { id: 'o4', net: '', layerId: 11, sx: 0, sy: 600, ex: 0, ey: 0, w: 5 });

const mockEda = {
  sys_MessageBus: { rpcService: (ch, fn) => { rpcHandler = fn; }, subscribe: () => {}, publish: () => {} },
  dmt_Project: { getCurrentProjectInfo: async () => ({ friendlyName: 'MockProj', uuid: 'proj-1' }) },
  dmt_Pcb: { getAllPcbsInfo: async () => [{ uuid: 'pcb-mock-1', name: 'MockBoard' }] },
  dmt_SelectControl: { getCurrentDocumentInfo: async () => ({ uuid: 'pcb-mock-1' }) },
  pcb_Net: { getAllNetsName: async () => ['GND', 'VIN_5V'] },
  pcb_PrimitiveComponent: { getAll: async () => [] },
  pcb_PrimitiveVia: { getAll: async () => [] },
  pcb_PrimitivePour: { getAll: async () => [] },
  pcb_PrimitivePoured: { getAll: async () => [] },
  pcb_PrimitiveFill: { getAll: async () => [makeFillPrim(fillRec)] },
  pcb_PrimitiveRegion: { getAll: async () => [makeRegionPrim(regionRec)] },
  pcb_PrimitiveArc: { getAll: async () => [] },
  pcb_PrimitivePolyline: { getAll: async () => [] },
  pcb_PrimitivePad: {
    getAll: async () => Array.from(padStore.values()).map(makePadPrim),
    get: async (id) => {
      if (throwPadGetCount > 0) {
        throwPadGetCount -= 1;
        throw new Error('simulated pad get failure');
      }
      return padStore.has(id) ? makePadPrim(padStore.get(id)) : null;
    },
    create: async (layerId, num, x, y, rot, shape, net, hole, a, b, c, lock, padType) => {
      const id = 'new-pad-' + (padSeq++);
      const rec = { id, number: String(num), net, layerId, x, y, shape, padType };
      padStore.set(id, rec);
      return makePadPrim(rec);
    },
    delete: async (id) => {
      if (failNextRollbackDelete) return false;
      if (padStore.has(id)) lastDeletedPadBackup = Object.assign({}, padStore.get(id));
      return padStore.delete(id);
    },
  },
  pcb_PrimitiveLine: {
    getAll: async () => Array.from(lineStore.values()).map(makeLinePrim),
    get: async (id) => lineStore.has(id) ? makeLinePrim(lineStore.get(id)) : null,
    create: async (net, layerId, sx, sy, ex, ey, w) => {
      const id = 'new-line-' + (padSeq++);
      const rec = { id, net, layerId, sx, sy, ex, ey, w };
      lineStore.set(id, rec);
      return makeLinePrim(rec);
    },
    delete: async (id) => lineStore.delete(id),
  },
  pcb_PrimitiveString: {
    getAll: async () => [makeStrPrim(silkRec)],
    get: async (id) => strStore.get(id) || null,
    create: async () => null,
    delete: async (id) => strStore.delete(id),
  },
  pcb_Document: {
    getRatlines: async () => ({ items: [], hasMore: false }),
    beginCommandGroup: async () => {
      if (beginGroupMode === 'throw') throw new Error('command group unavailable');
      if (beginGroupMode === 'empty') return {};
      return { groupId: 'grp-' + (grpSeq++) };
    },
    commitCommandGroup: async (gid) => {
      lastCommittedGroupId = gid;
      if (commitGroupMode === 'false') return false;
      if (commitGroupMode === 'throw') throw new Error('commit failed');
      return true;
    },
    rollbackCommandGroup: async () => {
      if (rollbackGroupMode === 'restore') {
        if (lastDeletedPadBackup) padStore.set(lastDeletedPadBackup.id, Object.assign({}, lastDeletedPadBackup));
        return true;
      }
      if (rollbackGroupMode === 'restore_then_throw_get') {
        if (lastDeletedPadBackup) padStore.set(lastDeletedPadBackup.id, Object.assign({}, lastDeletedPadBackup));
        throwPadGetCount = 1;
        return true;
      }
      if (rollbackGroupMode === 'false') return false;
      // Default 'lie': simulates a rollbackCommandGroup that returns true without deleting/restoring!
      return true;
    },
    undoLastCommandGroup: async () => { undoGroupCalls += 1; return true; },
  },
  pcb_Drc: {
    checkDetailed: async () => ({ state: 'passed', failedItems: 0, totalCount: 0, violations: [] }),
  },
  pcb_ManufactureData: {
    getTestPointFile: async () => {
      const rows = ['"Number","Net","Center X","Center Y"'];
      for (const p of padStore.values()) {
        if (p.padType === 1) {
          rows.push(`"${p.number}","${p.net}","${p.x}","${p.y}"`);
          if (duplicateCsvNumber) rows.push(`"${p.number}","OTHER_NET","0","0"`);
        }
      }
      return rows.join('\r\n');
    },
  },
  pcb_SelectControl: { clearSelected: async () => {}, doSelectPrimitives: async () => {} },
  dmt_EditorControl: { zoomToSelectedPrimitives: async () => {} },
  sys_Message: { showToastMessage: async () => {} },
};

const ctx = { eda: mockEda };
vm.runInNewContext(code, ctx);
ctx.edaEsbuildExportName.activate();
const eng = ctx.edaEsbuildExportName._engine;

// 1. RFC4180 CSV parsing with commas and escaped quotes
const parsed = eng.parseCsvTestpoints('"Number","Net","Comment"\r\n"900001","NET,A","say ""hi"""\r\n');
if (!parsed.hasNumberCol || !parsed.hasNetCol || parsed.rows.length !== 1 || parsed.rows[0].net !== 'NET,A') process.exit(60);

// 2. Unit/kind mismatch strictly rejected
const miniBoard = { board_name: 'U', pcb_uuid: 'u1', nets: [{name: 'GND', pad_ids: []}, {name: 'VIN_5V', pad_ids: []}], pads: [], components: [] };
const miniSpec = eng.inferBringupSpec(miniBoard);
const miniEval = eng.evaluateBringup(miniBoard, miniSpec, [
  { kind: 'resistance', net_name: 'VIN_5V', value: 500, unit: 'V' },
  { kind: 'voltage', net_name: 'VIN_5V', value: 5, unit: 'ohm' },
]);
if (miniEval.power_safe_to_energize !== false || miniEval.fault_domains[0].measured_ohm !== null || miniEval.fault_domains[0].measured_v !== null) process.exit(61);

(async () => {
  // 3. Scan & plan -> fingerprint present
  const scan = await rpcHandler({ action: 'scanBoard', data: { planOptions: { allowLevels: ['L3'], preferReuse: false, nets: ['VIN_5V'] } } });
  if (!scan.ok || !scan.plan.snapshot_fingerprint || scan.plan.write_plan.pcb_uuid !== 'pcb-mock-1') process.exit(62);

  // 4. Stale writePlan rejected (explicit mismatch + real pad rotation mutating fingerprint)
  const staleWp = Object.assign({}, scan.plan.write_plan, { snapshot_fingerprint: 'stale-fp' });
  const staleRes = await rpcHandler({ action: 'applyDft', data: { writePlan: staleWp } });
  if (staleRes.ok !== false || staleRes.stalePlan !== true || padStore.size !== 2) process.exit(63);
  padStore.get('p_vin').rotation = 45;
  const rotStaleRes = await rpcHandler({ action: 'applyDft', data: { writePlan: scan.plan.write_plan } });
  if (rotStaleRes.ok !== false || rotStaleRes.stalePlan !== true || padStore.size !== 2) process.exit(69);
  padStore.get('p_vin').rotation = 0;

  // 4b. Single-field mutations on fills.clearance, regions.net, regions.clearance, silkscreen string.width all invalidate fingerprint & reject applyDft!
  const fieldCases = [
    ['fills.clearance', () => { fillRec.clearance = 25; }, () => { fillRec.clearance = 10; }],
    ['regions.net', () => { regionRec.net = 'VIN_5V'; }, () => { regionRec.net = 'GND'; }],
    ['regions.clearance', () => { regionRec.clearance = 30; }, () => { regionRec.clearance = 12; }],
    ['string.width', () => { silkRec.width = 9; }, () => { silkRec.width = 6; }],
  ];
  for (const [label, mutate, restore] of fieldCases) {
    mutate();
    const resMut = await rpcHandler({ action: 'applyDft', data: { writePlan: scan.plan.write_plan } });
    restore();
    if (resMut.ok !== false || resMut.stalePlan !== true || padStore.size !== 2) {
      console.error('FP_FIELD_MISSED', label, resMut);
      process.exit(70);
    }
  }

  // 4c. applyDft MUST fail-closed when beginCommandGroup throws or returns empty (0 primitives created)
  for (const mode of ['throw', 'empty']) {
    beginGroupMode = mode;
    const blockedApply = await rpcHandler({ action: 'applyDft', data: { writePlan: scan.plan.write_plan } });
    beginGroupMode = 'ok';
    if (blockedApply.ok !== false || blockedApply.committed !== false || padStore.size !== 2) {
      console.error('APPLY_BEGIN_GROUP_FAIL_CLOSED_BROKEN', mode, blockedApply);
      process.exit(72);
    }
  }

  // 5. Duplicate pad number in CSV triggers Gate 4 fail + rollback readback catches lying rollbackCommandGroup!
  duplicateCsvNumber = true;
  failNextRollbackDelete = true;
  const dupRes = await rpcHandler({ action: 'applyDft', data: { writePlan: scan.plan.write_plan } });
  if (dupRes.ok !== false || dupRes.rolledBack !== false || !dupRes.rollbackFailures.length) process.exit(64);
  // Clean up surviving pad from simulated failed delete
  for (const k of Array.from(padStore.keys())) { if (k.startsWith('new-pad-')) padStore.delete(k); }
  duplicateCsvNumber = false;
  failNextRollbackDelete = false;

  // 6. Clean apply succeeds, then:
  //    a) beginCommandGroup throws / returns empty -> undoLastApply MUST fail-closed (no delete, canUndo stays true)
  //    b) user rotates existing pad AND adds a pad -> undoLastApply MUST NOT call undoLastCommandGroup, preserves user rotation & pad, only deletes plugin pad!
  const scan2 = await rpcHandler({ action: 'scanBoard', data: { planOptions: { allowLevels: ['L3'], preferReuse: false, nets: ['VIN_5V'] } } });
  const okRes = await rpcHandler({ action: 'applyDft', data: { writePlan: scan2.plan.write_plan } });
  if (!okRes.ok || !okRes.committed || !okRes.canUndo || okRes.createdPads.length !== 1) process.exit(65);
  const createdPadId = okRes.createdPads[0].id;
  for (const mode of ['throw', 'empty']) {
    beginGroupMode = mode;
    const blockedUndo = await rpcHandler({ action: 'undoLastApply', data: {} });
    beginGroupMode = 'ok';
    if (blockedUndo.ok !== false || blockedUndo.canUndo !== true || !padStore.has(createdPadId)) {
      console.error('UNDO_FAIL_CLOSED_BROKEN', mode, blockedUndo);
      process.exit(71);
    }
  }
  //    b) transient delete failure during undoLastApply MUST keep lastApplyRecord & canUndo: true so retry succeeds!
  failNextRollbackDelete = true;
  const failedUndo = await rpcHandler({ action: 'undoLastApply', data: {} });
  failNextRollbackDelete = false;
  if (failedUndo.ok !== false || failedUndo.canUndo !== true || !padStore.has(createdPadId)) {
    console.error('UNDO_RETRY_PRESERVE_BROKEN', failedUndo);
    process.exit(73);
  }
  //    c) user rotates existing pad AND adds a pad -> retry undoLastApply MUST NOT call undoLastCommandGroup, preserves user rotation & pad, only deletes plugin pad!
  padStore.get('p_vin').rotation = 90;
  padStore.set('user-pad-after', { id: 'user-pad-after', number: '99', net: 'GND', layerId: 1, x: 500, y: 500, shape: ['ELLIPSE', 30, 30], padType: 0, rotation: 0 });
  const undoAfterEdit = await rpcHandler({ action: 'undoLastApply', data: {} });
  if (!undoAfterEdit.ok || undoAfterEdit.canUndo !== false || undoAfterEdit.committed !== true || undoGroupCalls !== 0) process.exit(66);
  if (padStore.has(createdPadId) || !padStore.has('user-pad-after') || padStore.get('p_vin').rotation !== 90) process.exit(67);

  console.log('CODEX_HARDENING_GUARDS_OK');
})().catch(e => { console.error(e); process.exit(68); });
'''
        run = subprocess.run(
            ["node", "-e", script, str(_EXTENSION_ROOT / "dist" / "index.js")],
            capture_output=True, text=True, encoding="utf-8", check=False,
        )
        self.assertEqual(run.returncode, 0, run.stderr or run.stdout)
        self.assertIn("CODEX_HARDENING_GUARDS_OK", run.stdout)

    def test_embedded_js_engine_undo_transaction_scenarios_isolated(self) -> None:
        script = r'''
const fs = require('fs'), vm = require('vm');
const code = fs.readFileSync(process.argv[1], 'utf8');

async function createIsolatedFixture() {
  let rpcHandler = null;
  let undoGroupCalls = 0;
  let padSeq = 1;
  let grpSeq = 1;
  let commitGroupMode = 'ok';
  let rollbackGroupMode = 'lie';
  let throwPadGetCount = 0;
  let lastDeletedPadBackup = null;
  let lastCommittedGroupId = null;

  const padStore = new Map();
  const lineStore = new Map();
  const strStore = new Map();
  padStore.set('p_gnd', { id: 'p_gnd', number: '1', net: 'GND', layerId: 1, x: 100, y: 100, shape: ['ELLIPSE', 40, 40], padType: 0, rotation: 0 });
  padStore.set('p_vin', { id: 'p_vin', number: '2', net: 'VIN_5V', layerId: 1, x: 100, y: 200, shape: ['ELLIPSE', 40, 40], padType: 0, rotation: 0 });
  lineStore.set('t_vin', { id: 't_vin', net: 'VIN_5V', layerId: 1, sx: 200, sy: 200, ex: 400, ey: 200, w: 10 });
  lineStore.set('o1', { id: 'o1', net: '', layerId: 11, sx: 0, sy: 0, ex: 600, ey: 0, w: 5 });
  lineStore.set('o2', { id: 'o2', net: '', layerId: 11, sx: 600, sy: 0, ex: 600, ey: 600, w: 5 });
  lineStore.set('o3', { id: 'o3', net: '', layerId: 11, sx: 600, sy: 600, ex: 0, ey: 600, w: 5 });
  lineStore.set('o4', { id: 'o4', net: '', layerId: 11, sx: 0, sy: 600, ex: 0, ey: 0, w: 5 });

  function makePadPrim(p) {
    return {
      getState_PrimitiveId: () => p.id,
      getState_PadNumber: () => p.number,
      getState_Net: () => p.net,
      getState_Layer: () => p.layerId,
      getState_X: () => p.x,
      getState_Y: () => p.y,
      getState_Pad: () => p.shape,
      getState_PadType: () => p.padType,
      getState_Hole: () => 0,
      getState_Rotation: () => p.rotation || 0,
      getState_SolderMaskAndPasteMaskExpansion: () => ({ topSolderMask: 2, bottomSolderMask: 2 }),
    };
  }
  function makeLinePrim(l) {
    return {
      getState_PrimitiveId: () => l.id,
      getState_Net: () => l.net,
      getState_Layer: () => l.layerId,
      getState_StartX: () => l.sx,
      getState_StartY: () => l.sy,
      getState_EndX: () => l.ex,
      getState_EndY: () => l.ey,
      getState_LineWidth: () => l.w,
    };
  }

  const mockEda = {
    sys_MessageBus: { rpcService: (ch, fn) => { rpcHandler = fn; }, subscribe: () => {}, publish: () => {} },
    dmt_Project: { getCurrentProjectInfo: async () => ({ friendlyName: 'IsoProj', uuid: 'proj-iso' }) },
    dmt_Pcb: { getAllPcbsInfo: async () => [{ uuid: 'pcb-iso-1', name: 'IsoBoard' }] },
    dmt_SelectControl: { getCurrentDocumentInfo: async () => ({ uuid: 'pcb-iso-1' }) },
    pcb_Net: { getAllNetsName: async () => ['GND', 'VIN_5V'] },
    pcb_PrimitiveComponent: { getAll: async () => [] },
    pcb_PrimitiveVia: { getAll: async () => [] },
    pcb_PrimitivePour: { getAll: async () => [] },
    pcb_PrimitivePoured: { getAll: async () => [] },
    pcb_PrimitiveFill: { getAll: async () => [] },
    pcb_PrimitiveRegion: { getAll: async () => [] },
    pcb_PrimitiveArc: { getAll: async () => [] },
    pcb_PrimitivePolyline: { getAll: async () => [] },
    pcb_PrimitivePad: {
      getAll: async () => Array.from(padStore.values()).map(makePadPrim),
      get: async (id) => {
        if (throwPadGetCount > 0) {
          throwPadGetCount -= 1;
          throw new Error('simulated pad get failure');
        }
        return padStore.has(id) ? makePadPrim(padStore.get(id)) : null;
      },
      create: async (layerId, num, x, y, rot, shape, net, hole, a, b, c, lock, padType) => {
        const id = 'iso-pad-' + (padSeq++);
        const rec = { id, number: String(num), net, layerId, x, y, shape, padType, rotation: 0 };
        padStore.set(id, rec);
        return makePadPrim(rec);
      },
      delete: async (id) => {
        if (padStore.has(id)) lastDeletedPadBackup = Object.assign({}, padStore.get(id));
        return padStore.delete(id);
      },
    },
    pcb_PrimitiveLine: {
      getAll: async () => Array.from(lineStore.values()).map(makeLinePrim),
      get: async (id) => lineStore.has(id) ? makeLinePrim(lineStore.get(id)) : null,
      create: async () => null,
      delete: async (id) => lineStore.delete(id),
    },
    pcb_PrimitiveString: {
      getAll: async () => [],
      get: async (id) => strStore.get(id) || null,
      create: async () => null,
      delete: async (id) => strStore.delete(id),
    },
    pcb_Document: {
      getRatlines: async () => ({ items: [], hasMore: false }),
      beginCommandGroup: async () => ({ groupId: 'iso-grp-' + (grpSeq++) }),
      commitCommandGroup: async (gid) => {
        lastCommittedGroupId = gid;
        if (commitGroupMode === 'false') return false;
        return true;
      },
      rollbackCommandGroup: async () => {
        if (rollbackGroupMode === 'restore') {
          if (lastDeletedPadBackup) padStore.set(lastDeletedPadBackup.id, Object.assign({}, lastDeletedPadBackup));
          return true;
        }
        if (rollbackGroupMode === 'restore_then_throw_get') {
          if (lastDeletedPadBackup) padStore.set(lastDeletedPadBackup.id, Object.assign({}, lastDeletedPadBackup));
          throwPadGetCount = 1;
          return true;
        }
        if (rollbackGroupMode === 'false') return false;
        return true;
      },
      undoLastCommandGroup: async () => { undoGroupCalls += 1; return true; },
    },
    pcb_Drc: { checkDetailed: async () => ({ state: 'passed', failedItems: 0, totalCount: 0, violations: [] }) },
    pcb_ManufactureData: {
      getTestPointFile: async () => {
        const rows = ['"Number","Net","Center X","Center Y"'];
        for (const p of padStore.values()) {
          if (p.padType === 1) rows.push(`"${p.number}","${p.net}","${p.x}","${p.y}"`);
        }
        return rows.join('\r\n');
      },
    },
    pcb_SelectControl: { clearSelected: async () => {}, doSelectPrimitives: async () => {} },
    dmt_EditorControl: { zoomToSelectedPrimitives: async () => {} },
    sys_Message: { showToastMessage: async () => {} },
  };

  const ctx = { eda: mockEda };
  vm.runInNewContext(code, ctx);
  ctx.edaEsbuildExportName.activate();
  const scan = await rpcHandler({ action: 'scanBoard', data: { planOptions: { allowLevels: ['L3'], preferReuse: false, nets: ['VIN_5V'] } } });
  const applied = await rpcHandler({ action: 'applyDft', data: { writePlan: scan.plan.write_plan } });
  if (!applied.ok || !applied.committed || !applied.canUndo || applied.createdPads.length !== 1) {
    throw new Error('fixture initial apply failed');
  }
  return {
    rpcHandler,
    padStore,
    createdPadId: applied.createdPads[0].id,
    setCommitMode: (m) => { commitGroupMode = m; },
    setRollbackMode: (m) => { rollbackGroupMode = m; },
    getLastCommittedGroupId: () => lastCommittedGroupId,
    getUndoGroupCalls: () => undoGroupCalls,
  };
}

(async () => {
  // Scenario A (completely isolated VM + fresh apply): commit fails + rollback restores all -> recover commit -> retry undo succeeds!
  const fixA = await createIsolatedFixture();
  fixA.setCommitMode('false');
  fixA.setRollbackMode('restore');
  const a1 = await fixA.rpcHandler({ action: 'undoLastApply', data: {} });
  if (a1.ok !== false || a1.canUndo !== true || a1.committed !== false || a1.rolledBack !== true || !fixA.padStore.has(fixA.createdPadId)) {
    console.error('ISO_A1_FAILED', a1);
    process.exit(91);
  }
  fixA.setCommitMode('ok');
  fixA.setRollbackMode('lie');
  const a2 = await fixA.rpcHandler({ action: 'undoLastApply', data: {} });
  if (!a2.ok || a2.canUndo !== false || a2.committed !== true || fixA.padStore.has(fixA.createdPadId) || fixA.getUndoGroupCalls() !== 0) {
    console.error('ISO_A2_FAILED', a2);
    process.exit(92);
  }

  // Scenario B1 (completely isolated VM + fresh apply): commit fails + rollback returns true while get() throws -> rolledBack MUST be false & canUndo true -> recover commit -> retry undo succeeds!
  const fixB1 = await createIsolatedFixture();
  fixB1.setCommitMode('false');
  fixB1.setRollbackMode('restore_then_throw_get');
  const b1First = await fixB1.rpcHandler({ action: 'undoLastApply', data: {} });
  if (b1First.ok !== false || b1First.canUndo !== true || b1First.committed !== false || b1First.rolledBack !== false) {
    console.error('ISO_B1_FIRST_FAILED', b1First);
    process.exit(93);
  }
  fixB1.setCommitMode('ok');
  fixB1.setRollbackMode('lie');
  const b1Retry = await fixB1.rpcHandler({ action: 'undoLastApply', data: {} });
  if (!b1Retry.ok || b1Retry.canUndo !== false || b1Retry.committed !== true || fixB1.padStore.has(fixB1.createdPadId) || fixB1.getUndoGroupCalls() !== 0) {
    console.error('ISO_B1_RETRY_FAILED', b1Retry);
    process.exit(94);
  }

  // Scenario B2 (completely isolated VM + fresh apply): commit fails + rollback fails (pad deleted, uncommitted!) ->
  // second call while commit still fails keeps canUndo: true & retries same groupId -> recover commit -> third call succeeds!
  const fixB2 = await createIsolatedFixture();
  fixB2.setCommitMode('false');
  fixB2.setRollbackMode('false');
  const b2First = await fixB2.rpcHandler({ action: 'undoLastApply', data: {} });
  const pendingGid = fixB2.getLastCommittedGroupId();
  if (b2First.ok !== false || b2First.canUndo !== true || b2First.committed !== false || b2First.rolledBack !== false || fixB2.padStore.has(fixB2.createdPadId)) {
    console.error('ISO_B2_FIRST_FAILED', b2First);
    process.exit(95);
  }
  const b2Second = await fixB2.rpcHandler({ action: 'undoLastApply', data: {} });
  if (b2Second.ok !== false || b2Second.canUndo !== true || b2Second.committed !== false || fixB2.getLastCommittedGroupId() !== pendingGid) {
    console.error('ISO_B2_SECOND_FAILED', b2Second);
    process.exit(96);
  }
  fixB2.setCommitMode('ok');
  fixB2.setRollbackMode('lie');
  fixB2.padStore.get('p_vin').rotation = 90;
  const b2Third = await fixB2.rpcHandler({ action: 'undoLastApply', data: {} });
  if (!b2Third.ok || b2Third.canUndo !== false || b2Third.committed !== true || fixB2.getLastCommittedGroupId() !== pendingGid ||
      fixB2.padStore.has(fixB2.createdPadId) || fixB2.padStore.get('p_vin').rotation !== 90 || fixB2.getUndoGroupCalls() !== 0) {
    console.error('ISO_B2_THIRD_FAILED', b2Third);
    process.exit(97);
  }

  console.log('ISOLATED_UNDO_TX_SCENARIOS_OK');
})().catch(e => { console.error(e); process.exit(98); });
'''
        run = subprocess.run(
            ["node", "-e", script, str(_EXTENSION_ROOT / "dist" / "index.js")],
            capture_output=True, text=True, encoding="utf-8", check=False,
        )
        self.assertEqual(run.returncode, 0, run.stderr or run.stdout)
        self.assertIn("ISOLATED_UNDO_TX_SCENARIOS_OK", run.stdout)

    def test_packaged_archive_hashes_match_the_checked_in_sources(self) -> None:
        archive_path = self.build("hashes.eext")
        with zipfile.ZipFile(archive_path) as archive:
            for member in _MEMBERS:
                with self.subTest(member=member):
                    self.assertEqual(
                        archive.read(member), (_EXTENSION_ROOT / member).read_bytes()
                    )

    def test_install_batch_file_is_bom_free_and_uses_crlf(self) -> None:
        raw = _BAT_PATH.read_bytes()
        self.assertTrue(raw, "The EDA installer BAT file must not be empty")
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"),
                         "BAT file must not contain a UTF-8 BOM")
        without_crlf = raw.replace(b"\r\n", b"")
        self.assertNotIn(b"\n", without_crlf, "BAT file must not contain a bare LF")
        self.assertNotIn(b"\r", without_crlf, "BAT file must not contain a bare CR")
        self.assertTrue(raw.endswith(b"\r\n"), "BAT file must end with CRLF")


class ExistingStudioLaunchContractTest(unittest.TestCase):
    """A live Studio is reused through its authenticated internal launch route."""

    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self._temporary.cleanup)
        self.root = Path(self._temporary.name)
        self.runtime_path = self.root / "state" / "runtime.json"
        self.desktop = mock.Mock(spec=DesktopAdapter)
        self.server = StudioServer(
            port=0,
            workspace_dir=self.root / "workspace",
            desktop=self.desktop,
            write_runtime=True,
        )
        self.runtime_patch = mock.patch(
            "boardbringup.studio.launcher.runtime_file_path",
            return_value=self.runtime_path,
        )
        self.runtime_patch.start()
        self.addCleanup(self.runtime_patch.stop)
        self.server.start()
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.desktop.open_browser.assert_not_called)

    def _request(
        self,
        method: str,
        path: str,
        payload: object | None = None,
        *,
        token: str | None = None,
    ) -> tuple[int, dict[str, object]]:
        body = b"" if payload is None else json.dumps(payload).encode("utf-8")
        headers = {
            "Host": f"127.0.0.1:{self.server.port}",
            "Origin": self.server.url,
            "Content-Type": "application/json",
            "Connection": "close",
        }
        if token is not None:
            headers["X-Studio-Token"] = token
        connection = http.client.HTTPConnection("127.0.0.1", self.server.port, timeout=5)
        try:
            connection.request(method, path, body=body, headers=headers)
            response = connection.getresponse()
            raw = response.read()
            return response.status, json.loads(raw.decode("utf-8"))
        finally:
            connection.close()

    def _exchange(self, ticket: str) -> tuple[int, dict[str, object]]:
        return self._request("POST", "/api/v1/auth/exchange", {"token": ticket})

    def _write_runtime(self, value: object) -> None:
        self.runtime_path.parent.mkdir(parents=True, exist_ok=True)
        self.runtime_path.write_text(json.dumps(value), encoding="utf-8")

    def _closed_port(self) -> int:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind(("127.0.0.1", 0))
            return int(probe.getsockname()[1])

    def _token_from_url(self, launch_url: str) -> str:
        match = re.search(r"[#&]token=([A-Za-z0-9_-]+)", launch_url)
        self.assertIsNotNone(match, launch_url)
        if match is None:
            self.fail("launch URL has no bootstrap ticket")
        return match.group(1)

    def test_probe_reuses_the_port_and_issues_a_single_use_ticket(self) -> None:
        request = LaunchRequest(action="dft", project="甲苯", uuid="abc_123")
        launch_url = probe_and_launch_existing(request)
        self.assertIsNotNone(launch_url)
        if not isinstance(launch_url, str):
            self.fail("probe_and_launch_existing did not return a launch URL")
        self.assertRegex(
            launch_url,
            rf"^http://127\.0\.0\.1:{self.server.port}/#token=[A-Za-z0-9_-]+&action=dft$",
        )

        status, payload = self._exchange(self._token_from_url(launch_url))
        self.assertEqual(status, 200, payload)
        session_token = payload.get("session_token")
        self.assertIsInstance(session_token, str)

        status, payload = self._exchange(self._token_from_url(launch_url))
        self.assertEqual(status, 403, payload)
        self.assertEqual(payload.get("code"), "FORBIDDEN")

        environment_status, environment = self._request(
            "GET", "/api/v1/environment", token=str(session_token),
        )
        self.assertEqual(environment_status, 200, environment)
        self.assertEqual(
            environment.get("launch_hint"),
            {"action": "dft", "project": "甲苯", "uuid": "abc_123"},
        )

    def test_launch_from_uri_dry_run_reuses_the_existing_server(self) -> None:
        result = launch_from_uri(_VALID_URI, dry_run=True, desktop=self.desktop)
        self.assertEqual(result["mode"], "reused")
        self.assertEqual(result["action"], "dft")
        self.assertEqual(result["project"], "甲苯")
        self.assertEqual(result["uuid"], "abc_123")
        launch_url = result.get("url")
        self.assertIsInstance(launch_url, str)
        if not isinstance(launch_url, str):
            self.fail("launch_from_uri did not return a launch URL")
        self.assertIn(f"http://127.0.0.1:{self.server.port}/#token=", launch_url)
        self.assertTrue(launch_url.endswith("&action=dft"))

        status, payload = self._exchange(self._token_from_url(launch_url))
        self.assertEqual(status, 200, payload)
        status, payload = self._exchange(self._token_from_url(launch_url))
        self.assertEqual(status, 403, payload)
        self.assertEqual(payload.get("code"), "FORBIDDEN")

        # No new Studio process is started for a discovered live instance.
        self.assertEqual(self.server.state.default_workspace.root_path,
                         (self.root / "workspace").resolve())

    def test_forged_runtime_state_falls_back_without_leaking_credentials(self) -> None:
        request = LaunchRequest(action="open")
        wrong_port = self._closed_port()
        cases = {
            "wrong-secret": {
                "pid": os.getpid(), "port": self.server.port,
                "control_secret": "not-the-live-control-secret",
                "url": f"http://127.0.0.1:{self.server.port}",
            },
            "wrong-port": {
                "pid": os.getpid(), "port": wrong_port,
                "control_secret": self.server.control_secret,
                "url": f"http://127.0.0.1:{wrong_port}",
            },
        }
        for label, state in cases.items():
            with self.subTest(case=label):
                self._write_runtime(state)
                self.assertIsNone(probe_and_launch_existing(request))
                result = launch_from_uri(
                    "boardbringup://launch?v=1&action=open", dry_run=True,
                    desktop=self.desktop,
                )
                self.assertEqual(result["mode"], "cold_dry_run")
                self.assertNotIn("url", result)
                rendered = json.dumps(result, ensure_ascii=False)
                self.assertNotIn(self.server.control_secret, rendered)
                self.assertNotIn("not-the-live-control-secret", rendered)
                self.assertNotIn(str(wrong_port), rendered)

        malformed = {
            "duplicate-field": (
                '{"pid": 1, "port": ' + str(self.server.port)
                + ', "port": ' + str(self.server.port) + '}'
            ).encode("utf-8"),
            "truncated-json": b'{"port": ',
            "non-object": b'["not-an-object"]',
            "control-credential": json.dumps({
                "pid": os.getpid(), "port": self.server.port,
                "control_secret": "bad\nsecret",
            }).encode("utf-8"),
        }
        for label, raw in malformed.items():
            with self.subTest(case=label):
                self.runtime_path.parent.mkdir(parents=True, exist_ok=True)
                self.runtime_path.write_bytes(raw)
                self.assertIsNone(probe_and_launch_existing(request))
                result = launch_from_uri(
                    "boardbringup://launch?v=1&action=open", dry_run=True,
                    desktop=self.desktop,
                )
                self.assertEqual(result["mode"], "cold_dry_run")
                self.assertNotIn("url", result)
                self.assertNotIn(self.server.control_secret,
                                 json.dumps(result, ensure_ascii=False))

    def test_launch_from_uri_terminates_child_when_startup_times_out(self) -> None:
        fake_child = mock.MagicMock()
        fake_child.pid = 43210
        fake_child.poll.return_value = None
        monotonic_ticks = iter([0.0, 1.0, 9.0])

        with mock.patch(
            "boardbringup.studio.launcher.probe_and_launch_existing",
            side_effect=[None, None],
        ), mock.patch(
            "boardbringup.studio.launcher.read_runtime_state",
            return_value=None,
        ), mock.patch(
            "boardbringup.studio.launcher.subprocess.Popen",
            return_value=fake_child,
        ), mock.patch(
            "boardbringup.studio.launcher.time.monotonic",
            side_effect=lambda: next(monotonic_ticks, 9.0),
        ), mock.patch("boardbringup.studio.launcher.time.sleep"):
            result = launch_from_uri(
                "boardbringup://launch?v=1&action=open",
                desktop=self.desktop,
            )

        fake_child.terminate.assert_called_once_with()
        fake_child.wait.assert_called_once_with(timeout=2.0)
        self.assertEqual(result["mode"], "new")
        self.assertEqual(result["pid"], 43210)
        self.assertIs(result["started"], False)


if __name__ == "__main__":
    unittest.main()
