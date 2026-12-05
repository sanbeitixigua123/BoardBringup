"""Render a self-contained HTML/SVG workbench from a bring-up snapshot."""

from __future__ import annotations

import html
import re
from pathlib import Path

from boardbringup.dft.planner import DftPlanReport
from boardbringup.diagnosis.engine import BringupState, _measurements
from boardbringup.diagnosis.templates import _domain_ids
from boardbringup.ir.models import CircuitIR

from ._script import _SCRIPT
from .payload import JsonValue, build_workbench_payload, safe_json_for_html

_URL_SCHEME = re.compile(r"(https?):(?=//)", re.IGNORECASE)


def _encode_json(data: JsonValue) -> str:
    # Escape the colon in URL-like strings and preserve the original data after JSON.parse.
    return _URL_SCHEME.sub(lambda match: match[1] + r"\u003a", safe_json_for_html(data))


def _evaluation_payload(ir: CircuitIR, state: BringupState) -> dict[str, JsonValue]:
    """Include canonical IDs for the retests that the engine leaves out of its queue."""
    ranked = {option.option_id for option in state.options}
    retests: list[JsonValue] = []
    priorities: dict[str, JsonValue] = {}
    for measurement in _measurements(ir, state.rules):
        option = measurement.option
        priorities[option.option_id] = measurement.priority
        if option.option_id in ranked:
            continue
        retests.append({
            "option_id": option.option_id, "label": option.label, "kind": option.kind,
            "testpoint_ids": list(option.testpoint_ids), "component_ids": list(option.component_ids),
            "net_names": list(option.net_names), "unit": option.unit, "requires_power": option.requires_power,
            "evidence_ids": list(option.evidence_ids), "rule_ids": [rule.rule_id for rule in measurement.rules],
        })
    rule_domains: dict[str, JsonValue] = {rule.rule_id: list(_domain_ids(rule)) for rule in state.rules}
    return {"retests": retests, "priorities": priorities, "rule_domains": rule_domains,
            "evidence_ids": list(ir.evidence_ids), "warnings": list(ir.warnings)}


def export_workbench_html(
    ir: CircuitIR, state: BringupState, *, dft_plan: DftPlanReport | None = None, title: str | None = None,
) -> str:
    """Return the complete offline HTML5 document for this snapshot."""
    payload = build_workbench_payload(ir, state, dft_plan=dft_plan)
    page_title = f"{ir.board_name} | BoardBringup" if title is None else title
    safe_title = _URL_SCHEME.sub(lambda match: match[1] + "&#58;", html.escape(page_title, quote=True))
    return (
        '<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        '<meta http-equiv="Content-Security-Policy" '
        'content="default-src \'none\'; script-src \'unsafe-inline\'; style-src \'unsafe-inline\'; '
        'base-uri \'none\'; form-action \'none\'">\n'
        f"<title>{safe_title}</title>\n" + _PAGE
        + f'<script id="boardbringup-data" type="application/json">{_encode_json(payload)}</script>\n'
        + '<script id="boardbringup-evaluation" type="application/json">'
        + _encode_json(_evaluation_payload(ir, state)) + '</script>\n'
        + '<script>\n' + _SCRIPT + '</script>\n</body>\n</html>\n'
    )


def write_workbench_html(
    out_path: Path, ir: CircuitIR, state: BringupState, *, dft_plan: DftPlanReport | None = None,
    title: str | None = None,
) -> Path:
    """Write the offline workbench as UTF-8 and return its path."""
    path = Path(out_path)
    document = export_workbench_html(ir, state, dft_plan=dft_plan, title=title)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(document, encoding="utf-8")
    return path


_PAGE = '''<style>
:root {
  color-scheme: dark;
  --bg: #0d131a; --panel: #151f2a; --inset: #101923; --line: #304153;
  --ink: #ecf3f9; --muted: #aec1d2; --accent: #78e8d6; --warn: #ffce88; --danger: #ffa8a1;
  font: 15px/1.5 Inter, system-ui, sans-serif;
}
* { box-sizing: border-box; }
body { margin: 0; color: var(--ink); background: var(--bg); }
header { border-bottom: 1px solid var(--line); background: #111a24; }
.masthead, main { max-width: 1540px; margin: auto; padding: 1.3rem clamp(.9rem, 3vw, 2rem); }
.masthead { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 1rem 2rem; }
h1, h2, h3, p { margin: 0; }
h1 { font-size: clamp(1.5rem, 3vw, 2.2rem); line-height: 1.2; overflow-wrap: anywhere; }
h2 { font-size: 1.08rem; }
h3 { font-size: .98rem; }
p, dd, td { overflow-wrap: anywhere; }
.kicker, th { color: var(--muted); font: 700 .73rem/1.4 "IBM Plex Mono", ui-monospace, monospace; letter-spacing: .09em; text-transform: uppercase; }
.meta, .hint { color: var(--muted); font-size: .86rem; }
.gate { max-width: 42ch; }
.gate p { margin-top: .35rem; }
.badge { display: inline-block; padding: .22rem .55rem; border: 1px solid currentColor; border-radius: .28rem; color: var(--warn); font: 700 .78rem/1.4 "IBM Plex Mono", ui-monospace, monospace; }
.badge[data-status="safe"], .badge[data-status="ruled_out"] { color: var(--accent); }
.badge[data-status="confirmed"] { color: var(--danger); }
.badge[data-status="candidate"] { color: var(--muted); }
main { display: grid; grid-template-columns: minmax(0, 1.65fr) minmax(0, 1fr); align-items: start; gap: 1rem; }
.panel { border: 1px solid var(--line); background: var(--panel); border-radius: .55rem; padding: 1rem; min-width: 0; }
.board { grid-row: span 2; }
.full { grid-column: 1 / -1; }
.section-head, .actions, .layers { display: flex; align-items: center; flex-wrap: wrap; gap: .5rem 1rem; }
.section-head { justify-content: space-between; margin-bottom: .7rem; }
.layers { border: 0; margin: 0 0 .65rem; padding: 0; }
.layers label, .stage label, button { cursor: pointer; }
input[type="checkbox"] { accent-color: var(--accent); }
button, input, select { font: inherit; }
button, select, input:not([type="checkbox"]) { min-width: 0; color: var(--ink); background: var(--inset); border: 1px solid var(--line); border-radius: .3rem; padding: .42rem .55rem; }
button:enabled:hover { border-color: var(--accent); }
:disabled { opacity: .58; cursor: not-allowed; }
:focus-visible { outline: 2px solid var(--accent); outline-offset: 3px; }
#board-svg { display: block; width: 100%; height: clamp(19rem, 52vh, 42rem); background: radial-gradient(circle at 50% 35%, #1e2a35, #0e171f 78%); border: 1px solid var(--line); border-radius: .35rem; }
.project-outline { fill: #293947; fill-opacity: .33; stroke: #a9baca; stroke-width: 1.35; vector-effect: non-scaling-stroke; }
.track { stroke: currentColor; stroke-opacity: .72; stroke-linecap: round; }
.pad { fill: currentColor; fill-opacity: .68; }
.point { fill: #14212b; stroke: currentColor; stroke-width: 2; vector-effect: non-scaling-stroke; }
.decision { fill: none; stroke-dasharray: 3 2; }
.hit { cursor: pointer; }
.hit:focus-visible, .hit.selected { outline: none; fill-opacity: 1; stroke: #fff; stroke-width: 2.5; vector-effect: non-scaling-stroke; }
#inspector, .notice { margin-top: .65rem; background: var(--inset); border: 1px solid var(--line); padding: .7rem; border-radius: .35rem; }
dl { margin: .35rem 0 0; display: grid; grid-template-columns: auto minmax(0, 1fr); gap: .15rem .7rem; }
dt { color: var(--muted); } dd { margin: 0; }
.stage { padding: .65rem 0; border-top: 1px solid var(--line); }
.stage p { margin-left: 1.5rem; }
.form { display: grid; gap: .5rem; margin-top: .7rem; }
.form select, .form input { width: 100%; }
.form label { display: grid; gap: .2rem; }
.entry { display: grid; grid-template-columns: minmax(0, 2fr) minmax(0, 1fr); gap: .5rem; }
[hidden] { display: none !important; }
.notice { border-left: 3px solid var(--accent); }
.warning { color: var(--warn); }
.actions { margin-top: .7rem; }
.actions input { max-width: 100%; }
.table-wrap { overflow: auto; }
table { width: 100%; border-collapse: collapse; text-align: left; }
th, td { padding: .55rem .65rem; border-bottom: 1px solid var(--line); vertical-align: top; }
td { min-width: 5ch; }
@media (max-width: 940px) { main { grid-template-columns: minmax(0, 1fr); } .board { grid-row: auto; } }
</style>
</head>
<body>
<header><div class="masthead">
  <div><p class="kicker">BoardBringup / Offline workbench</p><h1 id="board-name"></h1><p class="meta"><span id="snapshot-id"></span> | <span id="source-kind"></span> | <span id="completeness"></span></p></div>
  <div class="gate" aria-live="polite"><span id="safety-badge" class="badge">POWER-OFF ONLY</span><p id="safety-reason" class="hint"></p></div>
</div></header>
<main>
  <section class="panel board" aria-labelledby="pcb-heading">
    <div class="section-head"><h2 id="pcb-heading">PCB snapshot</h2><span id="geometry-unit" class="hint"></span></div>
    <fieldset class="layers" aria-label="Visible PCB layers">
      <label><input type="checkbox" id="layer-top" value="TopLayer" checked> Top layer</label>
      <label><input type="checkbox" id="layer-bottom" value="BottomLayer" checked> Bottom layer</label>
      <label><input type="checkbox" id="layer-outline" value="BoardOutline" checked> Board outline</label>
      <label><input type="checkbox" id="layer-planned" value="PlannedDFT" checked> Planned DFT</label>
      <button id="reset-view" type="button">Reset view</button>
    </fieldset>
    <svg id="board-svg" aria-labelledby="pcb-heading" viewBox="0 0 100 100"></svg>
    <div id="inspector" aria-live="polite"><h3>Selection</h3><p class="hint">Select a pad or test point on the board.</p></div>
  </section>
  <section class="panel" aria-labelledby="solder-heading">
    <div class="section-head"><h2 id="solder-heading">Soldering checklist</h2><span id="stage-count" class="hint"></span></div>
    <div id="soldering-list"></div><p id="stage-hint" class="hint" aria-live="polite"></p>
  </section>
  <section class="panel" aria-labelledby="measurement-heading">
    <div class="section-head"><h2 id="measurement-heading">Measurements</h2><span id="observation-count" class="hint"></span></div>
    <div id="recommended-card" class="notice"><h3>Next recommended</h3><p id="recommended-option" aria-live="polite"></p>
      <button type="button" id="select-recommendation" hidden>Select recommendation</button></div>
    <form id="measurement-form" class="form">
      <label>Measurement option <select id="measurement-option"></select></label>
      <div class="entry">
        <label>Reading <input id="measurement-value" required autocomplete="off"></label>
        <label id="unit-field">Unit <select id="measurement-unit"></select></label>
      </div>
      <p id="measurement-warning" class="hint warning" aria-live="polite"></p>
      <button id="record-measurement" type="submit" disabled>Record measurement</button>
    </form>
    <div class="actions"><button id="export-observations" type="button">Export observations JSON</button>
      <label for="import-observations">Import observations JSON (replace)</label>
      <input id="import-observations" type="file" accept=".json,application/json"></div>
    <p id="observation-message" class="hint" role="status"></p>
  </section>
  <section class="panel full" aria-labelledby="domain-heading">
    <div class="section-head"><h2 id="domain-heading">Fault domains</h2></div>
    <div class="table-wrap"><table><thead><tr><th scope="col">Domain</th><th scope="col">Status</th>
      <th scope="col">Score</th><th scope="col">Matched rules</th><th scope="col">Violated rules</th>
    </tr></thead><tbody id="fault-domains"></tbody></table></div>
    <ul id="snapshot-warnings" class="hint" hidden></ul>
  </section>
</main>
'''
