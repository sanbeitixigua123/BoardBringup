"""Offline workbench browser runtime."""

_SCRIPT = r'''"use strict";
(() => {
  const $ = id => document.getElementById(id);
  const parse = id => JSON.parse($(id).textContent);
  const {ir, state, dft_plan: plan} = parse("boardbringup-data");
  const meta = parse("boardbringup-evaluation");
  const node = (tag, text, parent) => {
    const el = document.createElement(tag);
    el.textContent = text ?? "";
    if (parent) parent.append(el);
    return el;
  };
  const join = items => items.join(", ") || "-";
  const svg = $("board-svg"), inspector = $("inspector");
  const sy = y => -y;
  const groups = new Map();
  const bounds = [Infinity, Infinity, -Infinity, -Infinity];
  let selection;
  function shape(tag, attrs, parent) {
    const el = document.createElementNS(svg.namespaceURI, tag);
    for (const [key, value] of Object.entries(attrs)) el.setAttribute(key, value);
    parent.append(el);
    return el;
  }
  function extend(x, y, radius = 0) {
    bounds[0] = Math.min(bounds[0], x - radius); bounds[1] = Math.min(bounds[1], y - radius);
    bounds[2] = Math.max(bounds[2], x + radius); bounds[3] = Math.max(bounds[3], y + radius);
  }
  for (const [layer, id, color] of [
    ["BoardOutline", "layer-outline", "#a9baca"], ["BottomLayer", "layer-bottom", "#91b6ff"],
    ["TopLayer", "layer-top", "#78e8d6"], ["PlannedDFT", "layer-planned", "#ffce88"],
  ]) {
    const group = shape("g", {color}, svg), control = $(id);
    const visible = () => { group.style.display = control.checked ? "" : "none"; };
    control.addEventListener("change", visible);
    visible();
    groups.set(layer, group);
  }
  function hit(el, title, detail, netName) {
    el.classList.add("hit");
    el.setAttribute("tabindex", "0");
    el.setAttribute("role", "button");
    el.setAttribute("aria-label", title);
    const select = () => {
      selection?.classList.remove("selected");
      selection = el;
      el.classList.add("selected");
      inspector.replaceChildren();
      node("h3", title, inspector);
      const list = node("dl", "", inspector);
      for (const [key, value] of Object.entries(detail)) {
        node("dt", key, list); node("dd", value ?? "-", list);
      }
      if (!netName) return;
      const matchingOptions = [...optionIndex.values()].filter(option => option.net_names.includes(netName));
      const allowedMatch = safe ? undefined : matchingOptions.find(option => !option.requires_power);
      const match = allowedMatch ?? matchingOptions[0];
      if (match && menu.value !== match.option_id) {
        menu.value = match.option_id;
        menu.dispatchEvent(new Event("change"));
      }
    };
    el.addEventListener("click", select);
    el.addEventListener("keydown", event => {
      if (event.key === "Enter" || event.key === " ") { event.preventDefault(); select(); }
    });
  }
  for (const region of ir.regions) {
    if (region.layer !== "BoardOutline" && !/outline/i.test(region.kind)) continue;
    const box = region.bounding_box;
    const points = region.points.length >= 3 ? region.points : box && [
      [box[0], box[1]], [box[2], box[1]], [box[2], box[3]], [box[0], box[3]],
    ];
    if (!points) continue;
    const svgPoints = points.map(([x, y]) => [x, sy(y)]);
    for (const [x, y] of svgPoints) extend(x, y);
    shape("polygon", {class: "project-outline", points: svgPoints.map(pair => pair.join(",")).join(" ")},
      groups.get("BoardOutline"));
  }
  function track(item, group) {
    if (!group) return;
    const [x1, y1] = item.start, [x2, y2] = item.end;
    extend(x1, sy(y1), item.width / 2); extend(x2, sy(y2), item.width / 2);
    shape("line", {class: "track", x1, y1: sy(y1), x2, y2: sy(y2), "stroke-width": item.width}, group);
  }
  for (const item of ir.tracks) track(item, groups.get(item.layer));
  for (const pad of ir.pads) {
    const layers = pad.layer === "MultiLayer" ? ["TopLayer", "BottomLayer"] : [pad.layer];
    for (const layer of layers) {
      if (!groups.has(layer)) continue;
      const {x, y} = pad, w = Math.max(1, pad.width), h = Math.max(1, pad.height);
      extend(x, sy(y), Math.max(w, h) / 2);
      const rect = shape("rect", {
        class: "pad", x: x - w / 2, y: sy(y) - h / 2, width: w, height: h,
      }, groups.get(layer));
      hit(rect, `Pad ${pad.id}`,
        {Net: pad.net, Layer: pad.layer, Type: pad.pad_type, Position: `${x}, ${y} ${ir.unit}`}, pad.net);
    }
  }
  function point(item, group, title, radius, detail = {}) {
    if (!group) return;
    extend(item.x, sy(item.y), radius);
    hit(shape("circle", {class: "point", cx: item.x, cy: sy(item.y), r: radius}, group), title,
      {Net: item.net, Layer: item.layer, Position: `${item.x}, ${item.y} ${ir.unit}`, ...detail}, item.net);
    if (item.net) {
      const label = shape("text", {x: item.x + radius + 3, y: sy(item.y) + 3,
        fill: "#e6edf3", "font-size": "11px", "pointer-events": "none"}, group);
      label.textContent = item.net;
    }
  }
  for (const item of ir.testpoints) point(item, groups.get(item.layer), `Test point ${item.id}`, 10);
  if (plan) {
    const group = groups.get("PlannedDFT");
    for (const item of plan.write_plan.tracks) track(item, group);
    for (const item of plan.write_plan.testpoints) {
      point(item, group, `Planned test point ${item.id}`, (plan.write_plan.pad_diameter_mil || 24) / 2);
    }
    for (const {candidate, net, action, selected_level} of plan.decisions) {
      point({...candidate, net}, group, candidate.label, 15, {Action: action, Strategy: selected_level});
    }
  }
  const [left, top, right, bottom] = bounds.every(Number.isFinite) ? bounds : [0, 0, 100, 100];
  const margin = Math.max(10, Math.max(right-left, bottom-top)*0.05);
  const fit = [left-margin, top-margin, right-left+2*margin, bottom-top+2*margin];
  let view = fit;
  const setView = box => { view = box; svg.setAttribute("viewBox", box.join(" ")); };
  $("reset-view").addEventListener("click", () => setView(fit));
  svg.addEventListener("wheel", event => {
    if (!event.ctrlKey) return;
    event.preventDefault();
    const [x, y, w, h] = view, scale = event.deltaY > 0 ? 1.2 : 1/1.2;
    if (w*scale < fit[2]/16 || w*scale > fit[2]*4) return;
    setView([x+w*(1-scale)/2, y+h*(1-scale)/2, w*scale, h*scale]);
  }, {passive: false});
  setView(fit);
  for (const [id, value] of Object.entries({
    "board-name": state.board_name, "snapshot-id": ir.snapshot_id, "source-kind": ir.source_kind,
    completeness: ir.completeness, "geometry-unit": ir.unit,
  })) $(id).textContent = value;
  const warnings = [...new Set([...meta.warnings, ...state.warnings, ...(plan?.warnings ?? []),
    ...(plan?.refusals ?? []).map(item => `${item.net}: ${item.message}`)])];
  $("snapshot-warnings").hidden = !warnings.length;
  for (const warning of warnings) node("li", warning, $("snapshot-warnings"));
  const stages = state.soldering_plan.steps.map(step => {
    const stage = node("div", "", $("soldering-list"));
    stage.className = "stage";
    const label = node("label", "", stage), checkbox = node("input", "", label);
    checkbox.type = "checkbox"; checkbox.checked = step.completed;
    label.append(node("strong", step.title));
    node("p", `Components: ${join(step.component_refs)} | Nets: ${join(step.net_names)}`, stage);
    node("p", `Probe points: ${join(step.testpoint_ids)}`, stage);
    node("p", step.verify_before_next, stage);
    node("p", step.safety_note, stage).className = "warning";
    checkbox.addEventListener("change", () => refresh());
    return {step, checkbox};
  });
  const options = [...state.options, ...meta.retests], rules = new Map(state.rules.map(rule => [rule.rule_id, rule]));
  const menu = $("measurement-option"), reading = $("measurement-value"), unit = $("measurement-unit");
  const button = $("record-measurement"), message = $("observation-message");
  const optionIndex = new Map(options.map(option => [option.option_id, option]));
  const scopes = {component_ids: new Set(ir.components.map(row => row.id)),
    net_names: new Set(ir.nets.map(row => row.name)), evidence_ids: new Set(meta.evidence_ids)};
  const powerOff = kind => kind === "resistance" || kind === "continuity";
  const electrical = kind => kind === "voltage" || kind === "enable";
  const scales = {voltage: {V: 1, v: 1, mV: 0.001, mv: 0.001},
    resistance: {ohm: 1, ohms: 1, "\u03a9": 1, kohm: 1e3, kOhm: 1e3, "k\u03a9": 1e3,
      MOhm: 1e6, "M\u03a9": 1e6}, ratio: {ratio: 1, "%": 0.01}};
  const units = kind => scales[electrical(kind) ? "voltage" : kind] ?? {};
  const equal = (a, b) => a.length === b.length && a.every((value, index) => value === b[index]);
  const subset = (a, b) => a.every(value => b.includes(value));
  const paths = new Map();
  for (const {net_names: nets, kind} of options) {
    if (!nets.length || kind === "ratio") continue;
    if (!paths.has(nets[0])) paths.set(nets[0], new Set());
    paths.get(nets[0]).add(JSON.stringify(nets.slice(1)));
  }
  function matches(obs, option, rule) {
    if (obs.kind !== option.kind && !(electrical(obs.kind) && electrical(option.kind))) return false;
    if (obs.option_id !== null && obs.option_id !== option.option_id) return false;
    const components = obs.option_id === null ? rule.component_ids : option.component_ids;
    if (obs.component_ids.length && (components.length ? !subset(obs.component_ids, components)
        : !obs.net_names.length && obs.option_id === null)) return false;
    const nets = option.net_names;
    if (!obs.net_names.length) return obs.option_id !== null || (!nets.length && obs.component_ids.length > 0);
    if (equal(obs.net_names, nets)) return true;
    if (powerOff(option.kind) && obs.net_names.length === nets.length && subset(nets, obs.net_names)
        && subset(obs.net_names, nets)) return true;
    return option.kind !== "continuity" && option.kind !== "ratio" && nets.length > 0
      && equal(obs.net_names, nets.slice(0, 1)) && (obs.option_id !== null || paths.get(nets[0])?.size === 1);
  }
  // Undefined is an invalid reading. Null is valid without a pass/fail constraint.
  function evaluate(rule, obs) {
    let value = obs.value;
    const {minimum, maximum, expected} = rule, limited = minimum !== null || maximum !== null;
    if (typeof value === "boolean") {
      if (limited || (expected !== null && typeof expected !== "boolean")
          || !["continuity", "enable"].includes(rule.kind)
          || (obs.unit !== null && obs.unit !== rule.unit)) return undefined;
      return expected === null ? null : value === expected;
    }
    if (typeof value === "string") return !limited && typeof expected === "string" ? value === expected : undefined;
    if (typeof value !== "number" || (expected !== null && typeof expected !== "number")) return undefined;
    if (obs.unit !== null && obs.unit !== rule.unit) {
      const scale = units(rule.kind), from = scale[obs.unit], to = scale[rule.unit];
      if (typeof from !== "number" || typeof to !== "number") return undefined;
      value *= from / to;
    }
    if (!Number.isFinite(value) || (rule.kind === "resistance" && value < 0)) return undefined;
    if (!limited && expected === null) return null;
    return (minimum === null || value >= minimum) && (maximum === null || value <= maximum)
      && (expected === null || value === expected);
  }
  let observations = [...state.observations], edited = false, safe = false, sequence = 0, recommendation;
  const currentOption = () => optionIndex.get(menu.value);
  const resultRow = (domain, status, score, passed, failed) => {
    const row = node("tr", "", $("fault-domains"));
    node("th", domain.label, row).scope = "row";
    const badge = node("span", status, node("td", "", row));
    badge.className = "badge"; badge.dataset.status = status;
    for (const value of [score.toFixed(2), join(passed), join(failed)]) node("td", value, row);
  };
  function configure() {
    const option = currentOption();
    unit.replaceChildren();
    for (const name of new Set([option?.unit ?? "", ...Object.keys(units(option?.kind))])) {
      node("option", name || "Default", unit).value = name;
    }
    $("unit-field").hidden = unit.options.length === 1 && !unit.value;
    reading.placeholder = ["enable", "continuity"].includes(option?.kind) ? "Value, true or false" : "Value";
    button.disabled = !option || (option.requires_power && !safe);
    $("measurement-warning").textContent = !option ? "No snapshot-bound measurement options."
      : option.requires_power ? (safe ? "This measurement requires power." : "Blocked by the power safety gate.")
      : "Disconnect power and discharge the board before measuring.";
  }
  function refresh() {
    const results = new Map();
    for (const option of options) for (const id of option.rule_ids) {
      const rule = rules.get(id);
      const obs = observations.findLast(item => matches(item, option, rule));
      if (obs) results.set(id, {value: evaluate(rule, obs), id: obs.observation_id});
    }
    const checks = state.rules.filter(rule => powerOff(rule.kind));
    const pending = checks.filter(rule => results.get(rule.rule_id)?.value !== true).length;
    const stageChanged = stages.some(({step, checkbox}) => step.completed !== checkbox.checked);
    const unknownStage = state.warnings.some(warning => warning.startsWith("Unknown completed stage:"));
    const specConfirmed = state.spec_confirmed !== false;
    safe = specConfirmed && !stageChanged && !unknownStage && (edited ? checks.length > 0 && !pending : state.power_safe_to_energize);
    $("safety-badge").textContent = safe ? "POWER CHECKS PASS" : "POWER-OFF ONLY";
    $("safety-badge").dataset.status = safe ? "safe" : "blocked";
    $("safety-reason").textContent = !specConfirmed ? (state.spec_gate_reasons?.join(" ") || state.safety_gate_reason || "Bring-up spec is not confirmed.") : stageChanged ? "Re-export for the updated soldering stages before applying power."
      : !edited || unknownStage ? state.safety_gate_reason
      : !checks.length ? "No active power-off checks."
      : pending ? `${pending} of ${checks.length} power-off checks still need a passing reading.`
      : "All active power-off checks have passing readings.";
    const nextStage = stages.find(({checkbox}) => !checkbox.checked);
    $("stage-count").textContent = `${stages.filter(({checkbox}) => checkbox.checked).length}/${stages.length}`;
    $("stage-hint").textContent = nextStage ? `Next: ${nextStage.step.title}` : "Checklist complete.";
    $("observation-count").textContent = `${observations.length} recorded`;
    $("fault-domains").replaceChildren();
    for (const domain of state.fault_domains) {
      if (!edited) {
        resultRow(domain, domain.status, domain.score, domain.matched_rule_ids, domain.violated_rule_ids);
        continue;
      }
      const ids = [...rules.keys()].filter(id => meta.rule_domains[id].includes(domain.domain_id));
      const passed = ids.filter(id => results.get(id)?.value === true);
      const failed = ids.filter(id => results.get(id)?.value === false);
      const failures = new Set(failed.map(id => results.get(id).id)).size;
      const [status, score] = failures > 1 ? ["confirmed", 1] : failures ? ["suspect", 0.75]
        : ids.length && passed.length === ids.length ? ["ruled_out", 0]
        : ["candidate", ids.length ? 0.5 - 0.25*passed.length/ids.length : 0.5];
      resultRow(domain, status, score, passed.sort(), failed.sort());
    }
    const eligible = option => option && (safe || !option.requires_power);
    recommendation = !edited ? state.recommended_option
      : [...options].sort((a, b) => meta.priorities[a.option_id] - meta.priorities[b.option_id])
        .find(option => eligible(option) && option.rule_ids.some(id => results.get(id)?.value === undefined));
    if (!eligible(recommendation)) recommendation = null;
    $("recommended-option").textContent = recommendation?.label ?? "No eligible pending measurement.";
    $("select-recommendation").hidden = !recommendation;
    configure();
  }
  for (const option of options) node("option", option.label, menu).value = option.option_id;
  menu.disabled = !options.length;
  if (state.recommended_option) menu.value = state.recommended_option.option_id;
  menu.addEventListener("change", () => { reading.value = ""; configure(); });
  $("select-recommendation").addEventListener("click", () => {
    if (!recommendation) return;
    menu.value = recommendation.option_id; reading.value = ""; configure(); reading.focus();
  });
  $("measurement-form").addEventListener("submit", event => {
    event.preventDefault();
    const option = currentOption(), raw = reading.value.trim();
    if (!option || (option.requires_power && !safe) || !raw) return;
    const members = option.rule_ids.map(id => rules.get(id));
    let value = raw;
    if (!members.every(rule => typeof rule.expected === "string")) {
      if (/^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?$/i.test(raw)) value = Number(raw);
      else if (/^(true|false)$/i.test(raw)) value = raw.toLowerCase() === "true";
    }
    const obs = {snapshot_id: ir.snapshot_id, option_id: option.option_id, kind: option.kind,
      component_ids: option.component_ids, net_names: option.net_names, evidence_ids: option.evidence_ids,
      unit: unit.value || null, value};
    if (!members.some(rule => evaluate(rule, obs) !== undefined)) {
      message.textContent = "Reading or unit is invalid for this measurement.";
      return;
    }
    do { obs.observation_id = `workbench-${Date.now()}-${++sequence}`; }
    while (observations.some(item => item.observation_id === obs.observation_id));
    observations.push(obs); edited = true; reading.value = "";
    refresh();
    message.textContent = "Measurement recorded.";
  });
  $("export-observations").addEventListener("click", () => {
    const body = JSON.stringify({schema_version: "1.0", snapshot_id: ir.snapshot_id, observations}, null, 2);
    const url = URL.createObjectURL(new Blob([body], {type: "application/json"}));
    const link = node("a", "", document.body);
    link.href = url; link.download = "observations.json"; link.click(); link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
  $("import-observations").addEventListener("change", async event => {
    const input = event.currentTarget, file = input.files[0];
    if (!file) return;
    input.disabled = true;
    try {
      const data = JSON.parse(await file.text());
      const rows = Array.isArray(data) ? data : data?.observations;
      if (!Array.isArray(rows) || (data.snapshot_id !== undefined && data.snapshot_id !== ir.snapshot_id)) {
        throw new Error("Expected observations for this snapshot.");
      }
      const imported = rows.map((item, index) => {
        const fail = () => { throw new Error(`Invalid or out-of-snapshot observation at row ${index + 1}.`); };
        if (!item || item.snapshot_id !== ir.snapshot_id || typeof item.observation_id !== "string"
            || !item.observation_id || typeof item.kind !== "string" || !item.kind) fail();
        const {observation_id, snapshot_id, kind, option_id = null, value = null, unit = null} = item;
        if ((option_id !== null && !optionIndex.has(option_id)) || (unit !== null && typeof unit !== "string")
            || !(value === null || typeof value === "string" || typeof value === "boolean"
              || Number.isFinite(value))) fail();
        const obs = {observation_id, snapshot_id, kind, option_id, value, unit};
        for (const [key, allowed] of Object.entries(scopes)) {
          const values = item[key] ?? [];
          if (!Array.isArray(values) || !values.every(id => allowed.has(id))) fail();
          obs[key] = values;
        }
        return obs;
      });
      observations = imported; edited = true; refresh();
      message.textContent = `Imported ${observations.length} observations.`;
    } catch (error) {
      message.textContent = `Import rejected: ${error.message}`;
    } finally {
      input.value = ""; input.disabled = false;
    }
  });
  refresh();
})();
'''
