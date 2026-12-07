"use strict";

const STATUS_IDLE = "idle";
const TERMINAL_JOB_STATUS = new Set(["delivered", "reuse_only", "refused", "completed", "failed", "cancelled"]);
const GATES = [
  { id: "explicit_save", label: "1. 显式保存", detail: "save() 必须明确返回 true" },
  { id: "reopen_readback", label: "2. 关闭重开回读", detail: "磁盘重开回读新增 TEST 图元一致" },
  { id: "ratline_zero", label: "3. 飞线清零", detail: "目标网络无新增或残留飞线" },
  { id: "detailed_drc", label: "4. 原生 DRC", detail: "checkDetailed() 完整执行且无新增违例" },
  { id: "testpoint_export", label: "5. 测试点导出", detail: "制造数据导出包含预期新增测试点" }
];
const REFUSAL_REASONS = {
  PARTIAL_SNAPSHOT: "离线 / 部分快照禁止写入（只读分析仅可复用）",
  UNKNOWN_NET: "未知网络，无法绑定当前快照",
  UNROUTED_NET_HAS_RATLINES: "网络仍有未布通飞线，禁止追加短支路",
  BOARD_OUTLINE_UNAVAILABLE: "板框不可用，无法验证安全间距",
  STRATEGY_DISABLED_OR_NOT_ALLOWED: "策略等级未启用或不在允许范围",
  POUR_COLLISION: "同层覆铜阻挡",
  KEEPOUT_OR_FILL_COLLISION: "禁布区 / 填充阻挡",
  FOREIGN_COPPER_COLLISION: "异网铜间距不足",
  OUTLINE_OR_CLEARANCE_COLLISION: "靠板框过近",
  SILKSCREEN_COLLISION: "丝印区域碰撞",
  NO_ANCHOR_AVAILABLE: "没有可复用的焊盘或走线锚点",
  NO_SAFE_SITE: "搜索范围内没有安全落点"
};
const LEVEL_COLORS = { L0: "#3ddc97", L1: "#55b7ff", L3: "#ffb347", L4: "#ff7ad9" };
const ACTION_LABELS = {
  reuse_l0: "复用原生测试点",
  reuse_l1: "复用裸露焊盘",
  add_l3: "同层补原生 TEST",
  add_l4: "短直线支路 + 丝印"
};
const RAIL_ROLE_LABELS = {
  input: "输入电源 (input)",
  output: "稳压输出 (output)",
  power: "通用电源 (power)",
  enable: "使能信号 (enable)",
  feedback: "反馈引脚 (feedback)"
};
const RAIL_ROLE_ORDER = ["input", "output", "enable", "feedback", "power"];
const TAB_ORDER = [
  { tab: "tab-project", panel: "step-1" },
  { tab: "tab-dft", panel: "step-2" },
  { tab: "tab-spec", panel: "step-3" }
];
const BOARD_LAYER_KEYS = ["TopLayer", "BottomLayer", "Vias", "Refs", "Pours"];
const BOARD_MIN_ZOOM = 0.4;
const BOARD_MAX_ZOOM = 18;
const BOARD_DRAG_THRESHOLD = 3;
const BOARD_REFS_RENDER_LIMIT = 800;
const BOARD_REFS_DENSITY_LIMIT = 200;
const WARNING_RULES = [
  {
    test: /^preview estimate only/i,
    translate: () => "当前离线/局部快照仅作估算参考；正式补点与覆铜避让须在完整快照下执行"
  },
  {
    test: /^partial snapshot\b/i,
    translate: () => "部分快照仅可复用现有测试点，禁止新写铜皮"
  },
  {
    test: /\.eprj3 offline reading only maps/i,
    translate: () => ".eprj3 离线模式仅解析标准图元，其余记录以只读保留"
  },
  {
    test: /native via layer information unavailable/i,
    translate: (raw) => {
      const match = raw.match(/^e\d+/i);
      const prefix = match === null ? "" : match[0] + "：";
      return prefix + "原生过孔层信息不可用，已按通用过孔渲染";
    }
  },
  {
    test: /^board footprint .* not available/i,
    translate: () => "板框不可用，已按图元包围盒估算可视范围（写入仍按安全门禁判定）"
  },
  {
    test: /^planned writes require native save/i,
    translate: () => "拟执行的正式写入将在独立副本中完成原生保存、重开校验、飞线清空、完整 DRC 与测试点导出核验"
  }
];
const JOB_STATUS_LABELS = {
  queued: "排队中",
  running: "执行中",
  verifying: "门禁校验中",
  delivered: "已交付",
  reuse_only: "仅复用，无需写入",
  refused: "安全拒绝",
  completed: "已完成",
  failed: "失败",
  cancelling: "取消中",
  cancelled: "已取消"
};
const SPEC_STATUS_LABELS = {
  draft: "草稿待确认",
  stale: "修改待重确认",
  confirmed: "已确认"
};
const TOKEN_STORAGE_KEY = "boardbringup_studio_token";
const LAUNCH_ACTIONS = new Set(["open", "dft", "workbench"]);
const JOB_POLL_RETRY_LIMIT = 3;
const FRIENDLY_ERROR_CODES = {
  STALE_PLAN: "工程快照已更新，这次请求基于过期规划，页面已自动忽略；请以最新体检与规划结果为准重新操作。",
  DIALOG_BUSY: "本机已有文件或目录选择窗口处于打开状态，请稍候几秒再重试。",
  PARTIAL_SNAPSHOT: "当前是部分（partial）快照，只能做只读分析与 Spec 推断；如需补点交付，请切换到「在线」模式（或保持「自动」）重新体检。",
  SOURCE_CHANGED: "源工程在体检之后发生了变化，旧快照已失效；请重新体检以绑定最新文件（系统不会改动源工程）。",
  EDA_UNAVAILABLE: "未检测到可用的嘉立创 EDA 客户端；请先启动 EDA 并打开工程，再点击「刷新检测」重试。",
  JOB_BUSY: "已有交付或体检任务正在执行，请等它在门禁面板到达终态后再提交新的任务。",
  SPEC_UNCONFIRMED: "Spec 尚未确认，或草稿已被修改待重新确认；请核对电源轨后重新确认生效。",
  SPEC_COVERAGE_GAP: "Spec 的网络覆盖不完整，仍有网络未纳入检查；请逐行核对「纳入检查 / 排除原因」后再确认。",
  UNAUTHORIZED: "本机工作台凭据无效或已过期；请通过 BoardBringup 启动器重新打开工作台。",
  INVALID_ORIGIN: "请求来源未通过本机来源校验；请从 BoardBringup 启动器打开的页面访问，不要直接粘贴地址。"
};
const NETWORK_FAILURE_PATTERN = /failed to fetch|networkerror|network error|load failed|err_connection|fetch failed/i;

const state = {
  token: "",
  environment: null,
  project: null,
  inspection: null,
  plan: null,
  planOptionsSig: "",
  specDoc: null,
  job: null,
  jobArtifact: null,
  jobEvents: [],
  jobSeen: new Set(),
  jobPollTimer: 0,
  jobPollGen: 0,
  workbench: null,
  previewUrl: "",
  applying: false,
  applyJobId: "",
  applyKey: "",
  syncInFlight: false,
  syncPending: false,
  syncPromise: null,
  specDebounce: 0,
  specEditSeq: 0,
  specSyncedSeq: 0,
  railBaseline: new Map(),
  projectGen: 0,
  opGen: 0,
  busyOp: "",
  edaSessions: [],
  launchHint: null,
  launchAction: "open",
  stageIntent: "",
  tabId: "step-1",
  decisionFilter: "all",
  decisionQuery: "",
  storageNotice: ""
};

const boardView = {
  svg: null,
  bounds: null,
  baseViewBox: null,
  viewBox: null,
  boundsKey: "",
  layers: { TopLayer: true, BottomLayer: true, Vias: true, Refs: true, Pours: true },
  highlight: "",
  componentCount: 0,
  renderedRefs: 0,
  drag: null,
  suppressClick: false,
  layerGroups: new Map()
};

function byId(id) {
  const node = document.getElementById(id);
  if (node === null) {
    throw new Error("页面缺少必要元素 #" + id);
  }
  return node;
}

function create(tag, className, text) {
  const node = document.createElement(tag);
  if (className) {
    node.className = className;
  }
  if (text !== undefined) {
    node.textContent = text;
  }
  return node;
}

function clear(node) {
  node.replaceChildren();
}

function tabEntryForPanel(panelId) {
  const entry = TAB_ORDER.find((candidate) => candidate.panel === panelId);
  if (entry === undefined) {
    throw new Error("未知的阶段面板：" + String(panelId));
  }
  return entry;
}

function tabEntryForTab(tabId) {
  const entry = TAB_ORDER.find((candidate) => candidate.tab === tabId);
  if (entry === undefined) {
    throw new Error("未知的阶段标签：" + String(tabId));
  }
  return entry;
}

function activateTab(panelId, options) {
  const settings = options || {};
  const entry = tabEntryForPanel(panelId);
  TAB_ORDER.forEach((candidate) => {
    const tab = byId(candidate.tab);
    const selected = candidate.panel === panelId;
    tab.setAttribute("aria-selected", selected ? "true" : "false");
    tab.tabIndex = selected ? 0 : -1;
    const panel = byId(candidate.panel);
    if (selected) {
      panel.removeAttribute("hidden");
    } else {
      panel.setAttribute("hidden", "until-found");
    }
  });
  state.tabId = panelId;
  if (settings.focusTab === true) {
    byId(entry.tab).focus();
  }
}

function activateAdjacentTab(fromPanelId, delta) {
  const index = TAB_ORDER.findIndex((candidate) => candidate.panel === fromPanelId);
  if (index < 0) {
    throw new Error("未知的阶段面板：" + String(fromPanelId));
  }
  const count = TAB_ORDER.length;
  const next = TAB_ORDER[(index + delta + count) % count];
  activateTab(next.panel, { focusTab: true });
}

function focusStageAfterInspection() {
  const intent = state.stageIntent;
  state.stageIntent = "";
  if (state.tabId !== "step-1") {
    return;
  }
  activateTab(intent === "workbench" ? "step-3" : "step-2");
}

function wireTabs() {
  TAB_ORDER.forEach((entry) => {
    const tab = byId(entry.tab);
    tab.addEventListener("click", () => {
      activateTab(entry.panel);
    });
    tab.addEventListener("keydown", (event) => {
      if (event.key === "ArrowRight") {
        event.preventDefault();
        activateAdjacentTab(entry.panel, 1);
        return;
      }
      if (event.key === "ArrowLeft") {
        event.preventDefault();
        activateAdjacentTab(entry.panel, -1);
        return;
      }
      if (event.key === "Home") {
        event.preventDefault();
        activateTab(TAB_ORDER[0].panel, { focusTab: true });
        return;
      }
      if (event.key === "End") {
        event.preventDefault();
        activateTab(TAB_ORDER[TAB_ORDER.length - 1].panel, { focusTab: true });
      }
    });
    const panel = byId(entry.panel);
    panel.addEventListener("beforematch", () => {
      activateTab(entry.panel);
    });
  });
  activateTab(state.tabId);
}

function translateWarning(raw) {
  const text = typeof raw === "string" ? raw.trim() : "";
  if (text === "") {
    return "";
  }
  const rule = WARNING_RULES.find((candidate) => candidate.test.test(text));
  if (rule === undefined) {
    return text;
  }
  return rule.translate(text);
}

function collectWarnings(list) {
  const unique = [];
  const seen = new Set();
  asArray(list).forEach((item) => {
    const text = translateWarning(item);
    if (text === "" || seen.has(text)) {
      return;
    }
    seen.add(text);
    unique.push(text);
  });
  return unique;
}

function renderWarningBlock(host, title, rawWarnings) {
  const warnings = collectWarnings(rawWarnings);
  if (warnings.length === 0) {
    return;
  }
  if (warnings.length <= 2) {
    warnings.forEach((text) => {
      host.append(create("p", "summary-warning", title + "：" + text));
    });
    return;
  }
  const details = create("details", "warning-collapse");
  details.append(create("summary", "", "⚠ " + title + "（共 " + String(warnings.length)
    + " 条，点击展开代表性明细）"));
  const list = create("ul", "warning-list");
  warnings.slice(0, 20).forEach((text) => {
    list.append(create("li", "", text));
  });
  details.append(list);
  if (warnings.length > 20) {
    details.append(create("p", "warning-more",
      "其余 " + String(warnings.length - 20) + " 条已折叠，避免撑爆页面。"));
  }
  host.append(details);
}

function setStatus(message, kind) {
  const node = byId("status");
  node.textContent = message;
  node.className = "status status-" + (kind || "info");
}

function rawErrorMessage(error) {
  const record = asObject(error);
  if (record !== null && typeof record.message === "string" && record.message) {
    return record.message;
  }
  return String(error);
}

function friendlyErrorMessage(error) {
  const record = asObject(error);
  const raw = rawErrorMessage(error);
  const declared = record !== null && typeof record.code === "string" ? record.code : "";
  const upper = raw.toUpperCase();
  const matched = Object.keys(FRIENDLY_ERROR_CODES).find((candidate) => {
    return declared === candidate || upper.indexOf(candidate) >= 0;
  });
  if (matched !== undefined) {
    return FRIENDLY_ERROR_CODES[matched] + " [" + matched + "]";
  }
  if (NETWORK_FAILURE_PATTERN.test(raw)) {
    return "无法连接本机工作台服务（网络请求失败或服务已退出）；请确认服务仍在运行后重试。原始信息：" + raw;
  }
  return raw;
}

function errorMessage(error) {
  return friendlyErrorMessage(error);
}

function reportError(error, prefix) {
  setStatus((prefix ? prefix + "：" : "") + errorMessage(error), "error");
}

function setAuthenticated(authenticated) {
  document.body.classList.toggle("is-unauthenticated", !authenticated);
}

function modeLabel(mode) {
  if (mode === "online") {
    return "在线（完整快照，允许写入）";
  }
  if (mode === "offline") {
    return "离线（仅只读分析，写入须在线模式）";
  }
  return "自动（在线优先，失败回退离线）";
}

function currentMode() {
  const checked = document.querySelector('input[name="mode"]:checked');
  if (checked === null) {
    return "auto";
  }
  return checked.value;
}

function shortId(value) {
  if (typeof value !== "string" || value.length <= 16) {
    return typeof value === "string" ? value : "";
  }
  return value.slice(0, 16) + "…";
}

function numberOr(value, fallback) {
  return typeof value === "number" && Number.isFinite(value) ? value : fallback;
}

function asObject(value) {
  return value !== null && typeof value === "object" && !Array.isArray(value) ? value : null;
}

function asArray(value) {
  return Array.isArray(value) ? value : [];
}

function boardIr() {
  const plan = asObject(state.plan);
  if (plan !== null) {
    const planPayload = asObject(plan.board_payload);
    const planIr = planPayload === null ? null : asObject(planPayload.ir);
    if (planIr !== null) {
      return planIr;
    }
  }
  const inspection = asObject(state.inspection);
  if (inspection === null) {
    return null;
  }
  const payload = asObject(inspection.board_payload);
  if (payload === null) {
    return null;
  }
  return asObject(payload.ir);
}

function currentGeneration() {
  return state.projectGen;
}

function isStaleOperation(myOpGen, gen) {
  return myOpGen !== state.opGen || gen !== currentGeneration();
}

function workspaceGrant() {
  const environment = asObject(state.environment);
  if (environment === null) {
    return null;
  }
  const grant = asObject(environment.default_workspace);
  if (grant === null || typeof grant.workspace_id !== "string") {
    return null;
  }
  return grant;
}

function workspaceId() {
  const grant = workspaceGrant();
  return grant === null ? null : grant.workspace_id;
}

function workspacePath() {
  const grant = workspaceGrant();
  if (grant === null || typeof grant.root_path !== "string") {
    return "未载入";
  }
  return grant.root_path;
}

async function api(path, options) {
  const settings = options || {};
  const headers = {};
  if (state.token) {
    headers["X-Studio-Token"] = state.token;
  }
  const init = { method: typeof settings.method === "string" ? settings.method : "GET", headers };
  if (settings.body !== undefined) {
    headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(settings.body);
  }
  const response = await fetch(path, init);
  const text = await response.text();
  let payload = null;
  let parseError = null;
  if (text) {
    try {
      payload = JSON.parse(text);
    } catch (error) {
      parseError = error;
    }
  }
  if (!response.ok) {
    const bodyObject = asObject(payload);
    const errorText = bodyObject !== null && typeof bodyObject.error === "string"
      ? bodyObject.error
      : "请求失败（HTTP " + response.status + "）";
    const errorCode = bodyObject !== null && typeof bodyObject.code === "string" ? bodyObject.code : "";
    const suffix = errorCode ? " [" + errorCode + "]" : (parseError === null ? "" : "（响应不是 JSON）");
    const failure = new Error(errorText + suffix);
    failure.status = response.status;
    failure.code = errorCode;
    throw failure;
  }
  return payload;
}

function readLaunchParams() {
  const raw = location.hash.startsWith("#") ? location.hash.slice(1) : "";
  const parameters = new URLSearchParams(raw);
  const token = parameters.get("token") || "";
  const requested = parameters.get("action") || "";
  const action = LAUNCH_ACTIONS.has(requested) ? requested : "open";
  if (raw) {
    history.replaceState(null, "", location.pathname + location.search);
  }
  return { token, action };
}

function readStoredToken() {
  try {
    return window.sessionStorage.getItem(TOKEN_STORAGE_KEY) || "";
  } catch (error) {
    state.storageNotice = "浏览器禁用了 sessionStorage（" + errorMessage(error) + "）";
    return "";
  }
}

function storeSessionToken(token) {
  try {
    window.sessionStorage.setItem(TOKEN_STORAGE_KEY, token);
    return true;
  } catch (error) {
    state.storageNotice = "无法写入 sessionStorage（" + errorMessage(error) + "）";
    return false;
  }
}

function clearStoredToken() {
  try {
    window.sessionStorage.removeItem(TOKEN_STORAGE_KEY);
    return true;
  } catch (error) {
    state.storageNotice = "无法清理 sessionStorage（" + errorMessage(error) + "）";
    return false;
  }
}

async function bootstrap() {
  const launch = readLaunchParams();
  state.launchAction = launch.action;
  if (launch.token) {
    await bootstrapWithToken(launch.token);
    return;
  }
  const stored = readStoredToken();
  if (stored) {
    state.token = stored;
    try {
      await loadEnvironment();
    } catch (error) {
      const status = asObject(error) === null ? 0 : numberOr(asObject(error).status, 0);
      if (status === 401 || status === 403) {
        state.token = "";
        clearStoredToken();
        setAuthenticated(false);
        setStatus("本机保存的会话已失效；请通过 BoardBringup 启动器重新打开工作台。"
          + (state.storageNotice ? "（" + state.storageNotice + "）" : ""), "error");
        return;
      }
      setAuthenticated(false);
      reportError(error, "工作台初始化失败");
      return;
    }
    setAuthenticated(true);
    const notice = applyLaunchHint();
    const storageNote = state.storageNotice ? "（" + state.storageNotice + "，刷新后需重新启动）" : "";
    setStatus((notice || "已复用本机安全会话，可直接在下方导入已打开的嘉立创 EDA 工程。") + storageNote,
      notice ? "info" : "ok");
    return;
  }
  setAuthenticated(false);
  setStatus("缺少一次性启动凭据。请通过 BoardBringup 启动器重新打开工作台。", "error");
}

async function bootstrapWithToken(bootstrapToken) {
  try {
    const exchange = await api("/api/v1/auth/exchange", { method: "POST", body: { token: bootstrapToken } });
    const exchanged = asObject(exchange);
    if (exchanged === null || typeof exchanged.session_token !== "string") {
      throw new Error("启动凭据交换未返回会话令牌。");
    }
    state.token = exchanged.session_token;
    const remembered = storeSessionToken(state.token);
    setAuthenticated(true);
    await loadEnvironment();
    const notice = applyLaunchHint();
    const storageNote = remembered ? "" : "（" + (state.storageNotice || "无法写入 sessionStorage") + "，刷新后需重新启动）";
    setStatus((notice || "本机安全会话已建立。请选择工程，或直接使用内置样板。") + storageNote,
      notice ? "info" : "ok");
  } catch (error) {
    setAuthenticated(false);
    reportError(error, "工作台初始化失败");
  }
}

async function loadEnvironment() {
  const environment = await api("/api/v1/environment");
  const parsed = asObject(environment);
  if (parsed === null) {
    throw new Error("本地环境信息格式无效。");
  }
  state.environment = parsed;
  state.launchHint = asObject(parsed.launch_hint);
  const hintAction = state.launchHint === null ? "" : state.launchHint.action;
  if (typeof hintAction === "string" && LAUNCH_ACTIONS.has(hintAction) && state.launchAction === "open") {
    state.launchAction = hintAction;
  }
  state.stageIntent = state.launchAction === "workbench"
    ? "workbench"
    : (state.launchAction === "dft" ? "dft" : "");
  renderEnvironment();
  try {
    await refreshEdaSessions();
  } catch (error) {
    renderEdaSessionsFailure(error);
  }
  const initial = asObject(parsed.initial_project);
  if (initial !== null) {
    try {
      await adoptProject(initial, true);
    } catch (error) {
      reportError(error, "启动工程体检失败");
    }
    return;
  }
  const hintNotice = launchHintSessionNotice();
  if (hintNotice) {
    setStatus(hintNotice, "info");
  }
}

function renderEnvironment() {
  const environment = asObject(state.environment);
  if (environment === null) {
    return;
  }
  renderDoctor(asObject(environment.doctor));
  byId("workspace-path").textContent = workspacePath();
  byId("approval-workspace").textContent = workspacePath();
  renderSamples(asArray(environment.samples));
  renderRecentProjects();
  updateAvailability();
}

function renderDoctor(doctor) {
  const badge = byId("doctor-badge");
  if (doctor === null) {
    badge.textContent = "未检测到 lceda-pro：仅离线可用";
    badge.className = "badge badge-warn";
    badge.title = "";
    return;
  }
  if (doctor.available === true) {
    const version = typeof doctor.version === "string" && doctor.version ? " · " + doctor.version : "";
    badge.textContent = "lceda-pro 可用" + version;
    badge.className = "badge badge-ok";
    badge.title = typeof doctor.executable === "string" ? doctor.executable : "";
    return;
  }
  badge.textContent = "未检测到 lceda-pro：仅离线可用";
  badge.className = "badge badge-warn";
  const errors = asArray(doctor.errors).filter((item) => typeof item === "string");
  badge.title = errors.join("；");
}

function applyLaunchHint() {
  const action = state.launchAction;
  state.launchAction = "open";
  const environment = asObject(state.environment);
  const hasInitialProject = environment !== null && asObject(environment.initial_project) !== null;
  const hint = asObject(state.launchHint);
  const projectHint = hint === null || typeof hint.project !== "string" ? "" : hint.project.trim();
  if (action === "dft") {
    activateTab("step-2");
  } else if (action === "workbench") {
    activateTab("step-3");
  }
  const sessionNotice = hasInitialProject ? "" : launchHintSessionNotice();
  if (sessionNotice) {
    return sessionNotice;
  }
  if (projectHint && !hasInitialProject) {
    return "已捕获启动器工程提示：" + projectHint + "，可直接在「当前嘉立创 EDA 中已打开的工程」中只读导入。";
  }
  return "";
}

async function refreshEdaSessions() {
  const payload = await api("/api/v1/eda/sessions");
  const parsed = asObject(payload);
  if (parsed === null) {
    throw new Error("嘉立创 EDA 会话检测响应格式无效。");
  }
  state.edaSessions = asArray(parsed.sessions);
  renderEdaSessions();
  return state.edaSessions;
}

async function refreshEdaSessionsFromButton() {
  setStatus("正在检测嘉立创 EDA 中已打开的工程…", "busy");
  const sessions = await refreshEdaSessions();
  const records = sessions.filter((item) => asObject(item) !== null).length;
  setStatus(records === 0
    ? "未检测到已打开的嘉立创 EDA 工程；请在 EDA 中打开工程后再次点击「刷新检测」。"
    : "已检测到 " + String(records) + " 个已打开的嘉立创 EDA 工程，可只读导入。",
  records === 0 ? "warn" : "ok");
}

function renderEdaSessionsFailure(error) {
  const host = byId("eda-sessions-list");
  clear(host);
  host.append(create("p", "empty", "嘉立创 EDA 会话检测失败："
    + errorMessage(error) + "。可点击「刷新检测」重试。"));
  byId("eda-hint").textContent = "未能读取当前 EDA 已打开工程列表。";
}

function renderEdaSessions() {
  const host = byId("eda-sessions-list");
  clear(host);
  const records = [];
  asArray(state.edaSessions).forEach((item) => {
    const record = asObject(item);
    if (record !== null && typeof record.session_id === "string") {
      records.push(record);
    }
  });
  if (records.length === 0) {
    host.append(create("p", "empty",
      "未检测到已打开的嘉立创 EDA 工程。请先在 EDA 中打开工程，再点击「刷新检测」。"));
    renderEdaHint(0);
    return;
  }
  records.sort((left, right) => {
    const leftHinted = isHintedSession(left) ? 0 : 1;
    const rightHinted = isHintedSession(right) ? 0 : 1;
    if (leftHinted !== rightHinted) {
      return leftHinted - rightHinted;
    }
    const leftLocal = left.importable === false ? 1 : 0;
    const rightLocal = right.importable === false ? 1 : 0;
    return leftLocal - rightLocal;
  });
  records.forEach((record) => {
    const hinted = isHintedSession(record);
    const card = create("div", "eda-session-card");
    if (hinted) {
      card.classList.add("eda-session-hinted");
    }
    const head = create("div", "eda-session-head");
    head.append(create("p", "eda-session-title", sessionDisplayName(record)));
    const cloud = isCloudSession(record);
    head.append(create("span", cloud ? "badge badge-warn" : "badge badge-ok",
      cloud ? "云端工程" : "本地已打开"));
    card.append(head);
    const meta = [];
    if (typeof record.name === "string" && record.name) {
      meta.push(record.name);
    }
    if (typeof record.path_summary === "string" && record.path_summary) {
      meta.push(record.path_summary);
    }
    if (meta.length > 0) {
      card.append(create("p", "eda-session-meta mono", meta.join(" · ")));
    }
    if (typeof record.kind === "string" && record.kind) {
      card.append(create("p", "eda-session-kind", "类型：" + record.kind));
    }
    if (record.importable === false) {
      card.append(create("p", "eda-session-note",
        typeof record.note === "string" && record.note
          ? record.note
          : "当前为云端工程（无本地路径）；请在嘉立创 EDA 中导出或另存为本地 .eprj3/.eprj2 后再导入。"));
      const blocked = create("button", "btn btn-muted", "云端工程需先导出本地 .eprj3");
      blocked.type = "button";
      blocked.disabled = true;
      blocked.dataset.permanentDisabled = "1";
      card.append(blocked);
    } else {
      const button = create("button", hinted ? "btn btn-primary" : "btn", "只读导入此工程");
      button.type = "button";
      runAction(button, () => importEdaSession(record.session_id), "导入与体检中…");
      card.append(button);
    }
    host.append(card);
  });
  renderEdaHint(records.length);
}

function isCloudSession(record) {
  return record.importable === false || record.kind === "cloud" || record.storage === "cloud";
}

function sessionDisplayName(record) {
  if (typeof record.title === "string" && record.title) {
    return record.title;
  }
  if (typeof record.name === "string" && record.name) {
    return record.name;
  }
  return "未命名工程";
}

function isHintedSession(record) {
  const hint = asObject(state.launchHint);
  if (hint === null) {
    return false;
  }
  const hintUuid = typeof hint.uuid === "string" ? hint.uuid.trim() : "";
  const recordUuid = typeof record.project_uuid === "string" ? record.project_uuid.trim() : "";
  if (hintUuid !== "" && recordUuid !== "" && hintUuid === recordUuid) {
    return true;
  }
  if (typeof hint.project !== "string" || hint.project.trim() === "") {
    return false;
  }
  const needle = hint.project.trim().toLowerCase();
  const fields = [record.title, record.name, record.path_summary].filter((value) => {
    return typeof value === "string" && value !== "";
  });
  return fields.some((value) => {
    const lower = value.toLowerCase();
    return lower.indexOf(needle) >= 0 || needle.indexOf(lower) >= 0;
  });
}

function hintedImportableSession() {
  const records = asArray(state.edaSessions).map((item) => asObject(item)).filter((record) => {
    return record !== null && typeof record.session_id === "string";
  });
  return records.find((record) => record.importable !== false && isHintedSession(record)) || null;
}

function launchHintSessionNotice() {
  const environment = asObject(state.environment);
  if (environment !== null && asObject(environment.initial_project) !== null) {
    return "";
  }
  if (asObject(state.launchHint) === null) {
    return "";
  }
  const record = hintedImportableSession();
  if (record === null) {
    return "";
  }
  return "已检测到嘉立创 EDA 当前打开的工程「" + sessionDisplayName(record)
    + "」，点击下方「只读导入此工程」即可一键体检与规划。";
}

function renderEdaHint(count) {
  const node = byId("eda-hint");
  const hint = asObject(state.launchHint);
  if (hint === null || typeof hint.project !== "string" || hint.project.trim() === "") {
    node.textContent = count === 0 ? "" : "点击「只读导入此工程」可把已打开的工程登记为只读来源。";
    return;
  }
  node.textContent = "启动器提示工程：" + hint.project.trim()
    + "。若下方列表存在匹配会话，已优先高亮。";
}

async function importEdaSession(sessionId) {
  setStatus("正在只读导入嘉立创 EDA 中已打开的工程…", "busy");
  const grant = await api("/api/v1/projects/from-eda-session", {
    method: "POST",
    body: { session_id: sessionId }
  });
  await adoptProject(grant, true);
}

function renderSamples(samples) {
  const host = byId("sample-buttons");
  clear(host);
  if (samples.length === 0) {
    host.append(create("span", "empty", "没有可用的内置样板。"));
    return;
  }
  samples.forEach((sample) => {
    const record = asObject(sample);
    if (record === null || typeof record.name !== "string") {
      return;
    }
    const available = record.available === true;
    const button = create("button", available ? "btn" : "btn btn-muted",
      record.name + (available ? "" : "（不可用）"));
    button.type = "button";
    if (available) {
      runAction(button, () => openSample(record.name), "加载与体检中…");
    } else {
      button.disabled = true;
      button.dataset.permanentDisabled = "1";
    }
    host.append(button);
  });
}

function renderRecentProjects() {
  const environment = asObject(state.environment);
  const select = byId("recent-projects");
  clear(select);
  const projects = environment === null ? [] : asArray(environment.projects);
  if (projects.length === 0) {
    const option = create("option", "", "暂无最近工程");
    option.value = "";
    select.append(option);
    updateAvailability();
    return;
  }
  const placeholder = create("option", "", "选择最近工程…");
  placeholder.value = "";
  select.append(placeholder);
  projects.forEach((project) => {
    const record = asObject(project);
    if (record === null || typeof record.grant_id !== "string") {
      return;
    }
    const option = create("option", "", typeof record.source_path === "string" ? record.source_path : record.grant_id);
    option.value = record.grant_id;
    select.append(option);
  });
  if (state.project !== null) {
    select.value = state.project.grant_id;
  }
  updateAvailability();
}

function rememberProject(grant) {
  if (state.environment === null) {
    return;
  }
  const projects = asArray(state.environment.projects).filter((item) => {
    const record = asObject(item);
    return record !== null && record.grant_id !== grant.grant_id;
  });
  state.environment.projects = [grant, ...projects];
  renderRecentProjects();
}

function renderSelection() {
  const project = state.project;
  byId("approval-source").textContent = project === null || typeof project.source_path !== "string"
    ? "未选择"
    : project.source_path;
  byId("approval-workspace").textContent = workspacePath();
  byId("inspect-project").disabled = project === null;
  updateAvailability();
}

async function adoptProject(grant, autoInspect) {
  const record = asObject(grant);
  if (record === null || typeof record.grant_id !== "string") {
    throw new Error("工程授权信息无效。");
  }
  state.projectGen += 1;
  state.opGen += 1;
  const myOpGen = state.opGen;
  state.busyOp = "";
  state.project = record;
  state.inspection = null;
  resetDft();
  resetSpec();
  renderBoardMap();
  rememberProject(record);
  renderSelection();
  if (autoInspect) {
    await inspectCurrentProject();
    if (myOpGen !== state.opGen) {
      return;
    }
  } else {
    setStatus("已选择工程：" + (typeof record.source_path === "string" ? record.source_path : record.grant_id), "info");
  }
}

async function openSample(name) {
  setStatus("正在登记内置样板 " + name + "…", "busy");
  const grant = await api("/api/v1/projects/sample", { method: "POST", body: { name } });
  await adoptProject(grant, true);
}

async function pickProject(kind) {
  setStatus(kind === "file" ? "请选择 .eprj3/.eprj2 工程文件…" : "请选择 .eprj3 工程文件夹…", "busy");
  const result = await api("/api/v1/dialogs/project", { method: "POST", body: { kind } });
  const record = asObject(result);
  if (record === null) {
    throw new Error("工程选择结果格式无效。");
  }
  if (record.cancelled === true || asObject(record.project) === null) {
    setStatus("已取消选择工程。", "info");
    return;
  }
  await adoptProject(record.project, true);
}

async function changeWorkspace() {
  setStatus("请选择新的输出工作区目录…", "busy");
  const result = await api("/api/v1/dialogs/workspace", { method: "POST", body: {} });
  const record = asObject(result);
  if (record === null) {
    throw new Error("工作区选择结果格式无效。");
  }
  if (record.cancelled === true || asObject(record.workspace) === null) {
    setStatus("已取消更换输出目录。", "info");
    return;
  }
  if (state.environment === null) {
    throw new Error("本地环境尚未载入。");
  }
  state.environment.default_workspace = record.workspace;
  byId("workspace-path").textContent = workspacePath();
  byId("approval-workspace").textContent = workspacePath();
  setStatus("输出工作区已切换为：" + workspacePath(), "ok");
}

async function inspectCurrentProject() {
  if (state.project === null) {
    throw new Error("请先选择工程。");
  }
  if (state.busyOp !== "") {
    throw new Error("已有正在执行的体检或规划任务，请等待完成后再试。");
  }
  state.opGen += 1;
  const myOpGen = state.opGen;
  const gen = currentGeneration();
  const grantId = state.project.grant_id;
  const mode = currentMode();
  state.busyOp = "inspect";
  state.inspection = null;
  resetDft();
  resetSpec();
  renderBoardMap();
  renderSelection();
  updateAvailability();
  setStatus("正在以" + modeLabel(mode) + "执行只读体检…", "busy");
  try {
    let result;
    try {
      result = await api("/api/v1/projects/" + encodeURIComponent(grantId) + "/inspect", {
        method: "POST",
        body: { mode, selector: null }
      });
    } catch (error) {
      if (isStaleOperation(myOpGen, gen)) {
        return;
      }
      throw error;
    }
    if (isStaleOperation(myOpGen, gen)) {
      return;
    }
    const record = asObject(result);
    if (record === null || typeof record.snapshot_id !== "string") {
      throw new Error("体检结果缺少快照 ID。");
    }
    state.inspection = record;
    renderProjectSummary();
    populateNetFilter();
    renderBoardMap();
    renderSelection();
    updateAvailability();

    const problems = [];
    try {
      await executeGeneratePlan(gen, myOpGen, { silentStatus: true });
    } catch (error) {
      problems.push("DFT 规划未能自动生成：" + errorMessage(error));
    }
    if (isStaleOperation(myOpGen, gen)) {
      return;
    }
    try {
      await executeInferSpec(gen, myOpGen, { silentStatus: true });
    } catch (error) {
      problems.push("Spec 草稿未能自动推断：" + errorMessage(error));
    }
    if (isStaleOperation(myOpGen, gen)) {
      return;
    }
    if (problems.length > 0) {
      focusStageAfterInspection();
      setStatus("只读体检已完成并展示；自动串联部分失败：" + problems.join("；")
        + "。可在步骤 2/3 手动重试。", "warn");
      return;
    }
    focusStageAfterInspection();
    const ir = boardIr();
    if (ir !== null && ir.completeness === "full") {
      setStatus("只读体检、DFT 规划预览与 Spec 草稿已就绪（完整快照，可核对后补点交付或确认 Spec）。", "ok");
    } else {
      setStatus("只读体检与离线只读分析已就绪（部分快照，仅支持只读预览与 Spec 推断；若需补点交付请切到「在线」或「自动」模式重新体检）。", "warn");
    }
  } finally {
    if (myOpGen === state.opGen) {
      state.busyOp = "";
      updateAvailability();
    }
  }
}

function appendMeta(list, label, value, monospace) {
  const term = create("dt", "", label);
  const detail = create("dd", monospace ? "mono" : "", value);
  list.append(term, detail);
}

function appendKpi(host, label, value, options) {
  const settings = options || {};
  const card = create("div", settings.wide === true ? "kpi kpi-wide" : "kpi");
  if (typeof settings.title === "string" && settings.title !== "") {
    card.title = settings.title;
  }
  card.append(create("span", "kpi-label", label));
  card.append(create("span", settings.mono === true ? "kpi-value mono" : "kpi-value", value));
  host.append(card);
}

function renderProjectSummary() {
  const host = byId("project-summary");
  const inspection = asObject(state.inspection);
  if (inspection === null) {
    host.hidden = true;
    return;
  }
  const inspectionRecord = asObject(inspection.inspection);
  const boardPayload = asObject(inspection.board_payload);
  const ir = boardPayload === null ? null : asObject(boardPayload.ir);
  if (inspectionRecord === null || ir === null) {
    host.hidden = true;
    throw new Error("体检结果结构不完整。");
  }
  const summary = asObject(ir.summary) || {};
  const boardName = typeof ir.board_name === "string" ? ir.board_name : "未知";
  const completeness = ir.completeness === "full" ? "完整（full）" : "部分（partial）";
  const snapshotId = typeof inspection.snapshot_id === "string" ? inspection.snapshot_id : "未知";
  const sourceSha = typeof inspectionRecord.source_sha256 === "string" ? inspectionRecord.source_sha256 : "未知";
  const sourcePath = typeof inspectionRecord.source_path === "string" ? inspectionRecord.source_path : "未知";
  clear(host);
  const kpis = create("div", "kpi-grid");
  appendKpi(kpis, "板名", boardName, { wide: true, title: boardName });
  appendKpi(kpis, "完整性", completeness);
  appendKpi(kpis, "网络数", String(numberOr(summary.net_count, 0)));
  appendKpi(kpis, "焊盘数", String(numberOr(summary.pad_count, 0)));
  appendKpi(kpis, "走线数", String(numberOr(summary.track_count, 0)));
  appendKpi(kpis, "过孔数", String(numberOr(summary.via_count, 0)));
  appendKpi(kpis, "原生测试点", String(numberOr(summary.testpoint_count, 0)));
  host.append(kpis);

  const audit = create("details", "audit-collapse");
  audit.append(create("summary", "", "快照与审计指纹（只读绑定校验）"));
  const auditList = create("dl", "audit-list");
  appendMeta(auditList, "快照 ID", snapshotId, true);
  appendMeta(auditList, "源 SHA256", sourceSha, true);
  appendMeta(auditList, "读取模式", modeLabel(currentMode()));
  appendMeta(auditList, "源工程", sourcePath, true);
  appendMeta(auditList, "飞线 / 覆铜区", String(numberOr(summary.ratline_count, 0))
    + " / " + String(numberOr(summary.pour_count, 0)));
  appendMeta(auditList, "器件 / 板框", String(numberOr(summary.component_count, 0))
    + " / " + String(numberOr(summary.region_count, 0)));
  audit.append(auditList);
  host.append(audit);

  const boardState = asObject(boardPayload.state);
  const irRecord = asObject(inspectionRecord.ir);
  const warnings = [];
  if (irRecord !== null) {
    asArray(irRecord.warnings).forEach((item) => warnings.push(item));
  }
  if (boardState !== null) {
    asArray(boardState.warnings).forEach((item) => warnings.push(item));
  }
  renderWarningBlock(host, "解析与几何提示", warnings);
  host.hidden = false;
}

function populateNetFilter() {
  const select = byId("net-filter");
  clear(select);
  const inspection = asObject(state.inspection);
  if (inspection === null) {
    return;
  }
  const payload = asObject(inspection.board_payload);
  const ir = payload === null ? null : asObject(payload.ir);
  if (ir === null) {
    return;
  }
  asArray(ir.nets).forEach((net) => {
    const record = asObject(net);
    if (record === null || typeof record.name !== "string") {
      return;
    }
    const role = typeof record.role === "string" && record.role ? "（" + record.role + "）" : "";
    const option = create("option", "", record.name + role);
    option.value = record.name;
    select.append(option);
  });
}

function selectedLevels() {
  const values = [];
  byId("level-fieldset").querySelectorAll("input[type=checkbox]").forEach((node) => {
    if (node.checked) {
      values.push(node.value);
    }
  });
  return values;
}

function selectedNets() {
  const values = [];
  const select = byId("net-filter");
  Array.from(select.options).forEach((option) => {
    if (option.selected) {
      values.push(option.value);
    }
  });
  return values;
}

function currentPlanOptionsSignature() {
  return JSON.stringify({
    mode: currentMode(),
    levels: selectedLevels().slice().sort(),
    nets: selectedNets().slice().sort(),
    preferReuse: byId("prefer-reuse").checked
  });
}

async function executeGeneratePlan(gen, myOpGen, options) {
  if (state.project === null || state.inspection === null) {
    throw new Error("请先选择工程并完成只读体检。");
  }
  const settings = options || {};
  const levels = selectedLevels();
  if (levels.length === 0) {
    throw new Error("请至少选择一个策略等级（L0/L1/L3/L4）。");
  }
  const grantId = state.project.grant_id;
  const nets = selectedNets();
  const mode = currentMode();
  const optionsSig = currentPlanOptionsSignature();
  if (!settings.silentStatus) {
    setStatus("正在生成快照绑定的 DFT 规划…", "busy");
  }
  let result;
  try {
    result = await api("/api/v1/dft/plans", {
      method: "POST",
      body: {
        grant_id: grantId,
        mode,
        selector: null,
        net_names: nets.length > 0 ? nets : null,
        allowed_levels: levels,
        side: "top",
        prefer_reuse: byId("prefer-reuse").checked
      }
    });
  } catch (error) {
    if (isStaleOperation(myOpGen, gen)) {
      return false;
    }
    throw error;
  }
  if (isStaleOperation(myOpGen, gen)) {
    return false;
  }
  const record = asObject(result);
  if (record === null || typeof record.plan_id !== "string") {
    throw new Error("DFT 规划响应缺少 plan_id。");
  }
  state.plan = record;
  state.planOptionsSig = optionsSig;
  const snapshotChanged = adoptPlanSnapshot(record);
  renderPlan();
  if (!settings.silentStatus) {
    setStatus(snapshotChanged
      ? "DFT 规划已生成，并已把体检快照同步为规划所用快照；旧 Spec 与旧产物已失效，请重新推断 Spec。"
      : "DFT 规划已生成；请核对逐网络决策与拒写原因后再交付。", "ok");
  }
  return true;
}

async function generatePlan() {
  if (state.project === null || state.inspection === null) {
    throw new Error("请先选择工程并完成只读体检。");
  }
  if (state.busyOp !== "") {
    throw new Error("已有正在执行的体检或规划任务，请等待完成后再试。");
  }
  state.opGen += 1;
  const myOpGen = state.opGen;
  const gen = currentGeneration();
  state.busyOp = "plan";
  updateAvailability();
  try {
    await executeGeneratePlan(gen, myOpGen, { silentStatus: false });
  } finally {
    if (myOpGen === state.opGen) {
      state.busyOp = "";
      updateAvailability();
    }
  }
}

function adoptPlanSnapshot(record) {
  const inspection = asObject(state.inspection);
  const payload = asObject(record.board_payload);
  const ir = payload === null ? null : asObject(payload.ir);
  if (inspection === null || payload === null || ir === null || typeof record.snapshot_id !== "string") {
    return false;
  }
  const changed = inspection.snapshot_id !== record.snapshot_id;
  state.inspection = Object.assign({}, inspection, {
    snapshot_id: record.snapshot_id,
    board_payload: payload
  });
  if (!changed) {
    return false;
  }
  clearDeliveryState();
  resetSpec();
  renderProjectSummary();
  populateNetFilter();
  return true;
}

function clearDeliveryState() {
  state.job = null;
  state.jobArtifact = null;
  state.jobEvents = [];
  state.jobSeen = new Set();
  state.applyJobId = "";
  state.applyKey = "";
  stopJobPolling();
  byId("job-panel").hidden = true;
  byId("job-status").textContent = "—";
  byId("job-status").className = "badge badge-wait";
  byId("job-id").textContent = "";
  byId("job-events").replaceChildren();
  byId("gate-grid").replaceChildren();
  byId("delivery-actions").hidden = true;
}

function resetDft() {
  state.plan = null;
  state.planOptionsSig = "";
  byId("plan-summary").hidden = true;
  byId("plan-summary").replaceChildren();
  byId("decision-table").replaceChildren(create("p", "empty", "尚未生成规划。"));
  byId("refusal-list").replaceChildren(create("p", "empty", "尚未生成规划。"));
  byId("plan-id").textContent = "—";
  byId("plan-hash").textContent = "—";
  byId("approval-snapshot").textContent = state.inspection === null ? "—" : String(state.inspection.snapshot_id || "—");
  clearDeliveryState();
  byId("board-caption").textContent = state.inspection === null ? "请先完成第 1 步只读体检" : "板图已载入";
  updateAvailability();
}

function renderPlan() {
  const plan = asObject(state.plan);
  if (plan === null) {
    return;
  }
  const approval = asObject(plan.approval);
  byId("plan-id").textContent = typeof plan.plan_id === "string" ? plan.plan_id : "—";
  byId("plan-hash").textContent = approval !== null && typeof approval.canonical_plan_hash === "string"
    ? approval.canonical_plan_hash
    : "—";
  byId("approval-snapshot").textContent = typeof plan.snapshot_id === "string"
    ? plan.snapshot_id
    : "—";
  renderPlanSummary(plan);
  renderDecisionTable(plan);
  renderRefusals(plan);
  renderBoardMap();
  updateAvailability();
}

const BOARD_READOUT_HINT = "滚轮缩放 · 拖拽平移 · 点击带网络图元聚焦";
const POWER_NET_PATTERN = /VCC|VDD|VIN|VOUT|VBAT|3V3|5V|12V|1V|2V|GND/i;
const GROUND_NET_PATTERN = /^(AGND|DGND|PGND|GND|GNDA|GNDD|VSS|0V|EARTH|CHASSIS)/i;

function isGroundNet(name, role) {
  if (role === "ground") {
    return true;
  }
  const upper = typeof name === "string" ? name.trim().replace(/\s+/g, "").toUpperCase() : "";
  if (upper === "") {
    return false;
  }
  return GROUND_NET_PATTERN.test(upper);
}

function isPowerNet(name, role) {
  if (isGroundNet(name, role)) {
    return false;
  }
  if (role === "power") {
    return true;
  }
  return typeof name === "string" && POWER_NET_PATTERN.test(name);
}

function powerNetNames() {
  const ir = boardIr();
  if (ir === null) {
    return [];
  }
  const names = [];
  asArray(ir.nets).forEach((net) => {
    const record = asObject(net);
    if (record === null || typeof record.name !== "string" || record.name === "") {
      return;
    }
    const role = typeof record.role === "string" ? record.role : "";
    if (isPowerNet(record.name, role)) {
      names.push(record.name);
    }
  });
  return names;
}

function decisionRows() {
  return Array.from(document.querySelectorAll("#decision-table tbody tr"));
}

function refusalCards() {
  return Array.from(document.querySelectorAll("#refusal-list .refusal-card"));
}

function applyDecisionFilter() {
  const rows = decisionRows();
  const query = state.decisionQuery.trim().toLowerCase();
  let visible = 0;
  rows.forEach((row) => {
    const level = row.dataset.level || "";
    const netName = (row.dataset.net || "").toLowerCase();
    let show = true;
    if (state.decisionFilter === "power") {
      show = row.dataset.power === "1";
    } else if (state.decisionFilter === "write") {
      show = level === "L3" || level === "L4";
    } else if (state.decisionFilter === "reuse") {
      show = level === "L0" || level === "L1";
    }
    if (show && query !== "") {
      show = netName.indexOf(query) >= 0;
    }
    row.hidden = !show;
    if (show) {
      visible += 1;
    }
  });
  document.querySelectorAll("[data-decision-filter]").forEach((node) => {
    node.setAttribute("aria-pressed", node.dataset.decisionFilter === state.decisionFilter ? "true" : "false");
  });
  byId("decision-filter-count").textContent = rows.length === 0
    ? ""
    : "显示 " + String(visible) + " / " + String(rows.length) + " 条";
}

function syncDocumentNetHighlight(focus) {
  decisionRows().forEach((row) => {
    row.classList.toggle("is-net-focused", focus !== "" && row.dataset.net === focus);
  });
  refusalCards().forEach((card) => {
    card.classList.toggle("is-net-focused", focus !== "" && card.dataset.net === focus);
  });
}

function scrollToNetRecord(focus) {
  const row = decisionRows().find((node) => node.dataset.net === focus);
  if (row !== undefined) {
    row.scrollIntoView({ block: "nearest" });
    return;
  }
  const card = refusalCards().find((node) => node.dataset.net === focus);
  if (card !== undefined) {
    card.scrollIntoView({ block: "nearest" });
  }
}

function updateHighlightPill() {
  const pill = byId("net-highlight-pill");
  const label = byId("net-highlight-name");
  if (boardView.highlight === "") {
    label.textContent = "—";
    pill.hidden = true;
    return;
  }
  label.textContent = boardView.highlight;
  pill.hidden = false;
}

function setBoardReadout(text) {
  byId("board-readout").textContent = text;
}

function focusNet(netName) {
  const raw = typeof netName === "string" ? netName.trim() : "";
  if (raw === "") {
    clearNetFocus();
    return;
  }
  if (boardView.highlight === raw) {
    clearNetFocus();
    return;
  }
  boardView.highlight = raw;
  applyNetHighlight();
  updateHighlightPill();
  syncDocumentNetHighlight(raw);
  scrollToNetRecord(raw);
  setBoardReadout("已高亮网络：" + raw + " · 再次点击同一网络、点击空白画布或「清除」可取消");
}

function clearNetFocus() {
  if (boardView.highlight === "") {
    return;
  }
  boardView.highlight = "";
  applyNetHighlight();
  updateHighlightPill();
  syncDocumentNetHighlight("");
  setBoardReadout(BOARD_READOUT_HINT);
}

function renderPlanSummary(plan) {
  const host = byId("plan-summary");
  clear(host);
  const report = asObject(plan.plan);
  if (report === null) {
    host.hidden = true;
    return;
  }
  const decisions = asArray(report.decisions);
  const refusals = asArray(report.refusals);
  const writePlan = asObject(report.write_plan);
  const points = writePlan === null ? 0 : asArray(writePlan.testpoints).length;
  const completeness = report.completeness === "full" ? "完整（full）" : "部分（partial）";
  host.append(create("p", "plan-stats", "快照 " + completeness
    + " · 决策 " + String(decisions.length)
    + " 条 · 拒写 " + String(refusals.length)
    + " 条 · 拟补测试点 " + String(points) + " 个"));
  renderWarningBlock(host, "规划与几何提示", report.warnings);
  host.hidden = false;
}

function renderDecisionTable(plan) {
  const report = asObject(plan.plan);
  const host = byId("decision-table");
  clear(host);
  if (report === null) {
    host.append(create("p", "empty", "规划结构不完整。"));
    applyDecisionFilter();
    return;
  }
  const decisions = asArray(report.decisions);
  if (decisions.length === 0) {
    host.append(create("p", "empty", decisionsEmptyText(report)));
    applyDecisionFilter();
    return;
  }
  const table = create("table", "decision-table");
  const thead = create("thead");
  const headRow = create("tr");
  ["网络", "等级", "动作", "坐标（mil）", "层", "写入"].forEach((label) => {
    headRow.append(create("th", "", label));
  });
  thead.append(headRow);
  const tbody = create("tbody");
  decisions.forEach((decision) => {
    const record = asObject(decision);
    if (record === null) {
      return;
    }
    const net = asObject(record.net);
    const candidate = asObject(record.candidate);
    const netName = net !== null && typeof net.name === "string" ? net.name : "";
    const role = net !== null && typeof net.role === "string" ? net.role : "";
    const level = typeof record.selected_level === "string" ? record.selected_level : "";
    const row = create("tr");
    row.dataset.net = netName;
    row.dataset.level = level;
    row.dataset.power = isPowerNet(netName, role) ? "1" : "0";
    row.dataset.write = record.requires_write === true ? "1" : "0";
    row.tabIndex = 0;
    row.append(create("td", "mono", netName === "" ? "未知" : netName));
    const levelCell = create("td");
    if (level !== "") {
      levelCell.append(create("span", "pill pill-" + level.toLowerCase(), level));
    } else {
      levelCell.append(create("span", "hint", "—"));
    }
    row.append(levelCell);
    row.append(create("td", "",
      typeof record.action === "string" && ACTION_LABELS[record.action]
        ? ACTION_LABELS[record.action]
        : String(record.action)));
    const x = candidate === null ? null : numberOr(candidate.x, null);
    const y = candidate === null ? null : numberOr(candidate.y, null);
    row.append(create("td", "mono", x === null || y === null ? "—" : x.toFixed(1) + ", " + y.toFixed(1)));
    row.append(create("td", "", candidate !== null && typeof candidate.layer === "string" ? candidate.layer : "—"));
    const writeCell = create("td");
    writeCell.append(create("span",
      record.requires_write === true ? "pill pill-write" : "pill pill-reuse",
      record.requires_write === true ? "需要写入" : "仅复用"));
    row.append(writeCell);
    if (netName !== "") {
      const select = () => {
        focusNet(netName);
      };
      row.addEventListener("click", select);
      row.addEventListener("keydown", (event) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          select();
        }
      });
    }
    tbody.append(row);
  });
  table.append(thead, tbody);
  host.append(table);
  applyDecisionFilter();
  syncDocumentNetHighlight(boardView.highlight);
}

function decisionsEmptyText(report) {
  const refusals = asArray(report.refusals);
  if (refusals.length > 0) {
    return "没有任何网络通过安全门禁；请查看下方中文拒写原因。";
  }
  return "当前筛选没有产生可决策的网络（离线快照缺少每网络焊盘统计时会这样）。可勾选具体网络后重试。";
}

function renderRefusals(plan) {
  const report = asObject(plan.plan);
  const host = byId("refusal-list");
  clear(host);
  if (report === null) {
    host.append(create("p", "empty", "规划结构不完整。"));
    return;
  }
  const refusals = asArray(report.refusals);
  if (refusals.length === 0) {
    host.append(create("p", "empty", "没有拒写网络。"));
    return;
  }
  refusals.forEach((refusal) => {
    const record = asObject(refusal);
    if (record === null) {
      return;
    }
    const card = create("div", "refusal-card");
    const title = create("h4", "");
    const netName = typeof record.net_name === "string" ? record.net_name : "未知网络";
    const code = typeof record.reason_code === "string" ? record.reason_code : "";
    card.dataset.net = netName === "未知网络" ? "" : netName;
    card.tabIndex = 0;
    if (card.dataset.net !== "") {
      const select = () => {
        focusNet(card.dataset.net);
      };
      card.addEventListener("click", select);
      card.addEventListener("keydown", (event) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          select();
        }
      });
    }
    title.append(create("span", "mono", netName), document.createTextNode(" · "));
    title.append(create("span", "refusal-code", code));
    card.append(title);
    card.append(create("p", "refusal-reason", REFUSAL_REASONS[code] || ("未知原因（" + code + "）")));
    if (typeof record.message === "string" && record.message) {
      card.append(create("p", "refusal-detail", record.message));
    }
    const detailCodes = asArray(record.detail_codes).filter((item) => typeof item === "string");
    if (detailCodes.length > 0) {
      const translated = detailCodes.map((item) => REFUSAL_REASONS[item] || item);
      card.append(create("p", "refusal-detail", "附加判定：" + translated.join("；")));
    }
    const attempted = asArray(record.attempted_levels).filter((item) => typeof item === "string");
    if (attempted.length > 0) {
      card.append(create("p", "refusal-detail", "已尝试等级：" + attempted.join(" / ")));
    }
    host.append(card);
  });
  syncDocumentNetHighlight(boardView.highlight);
}

function svgNamespace() {
  const source = byId("svg-namespace");
  const uri = source.namespaceURI;
  if (typeof uri !== "string" || uri === "") {
    throw new Error("浏览器未提供 SVG 命名空间，无法绘制板图。");
  }
  return uri;
}

function svgElement(ns, tag, attributes) {
  const node = document.createElementNS(ns, tag);
  if (attributes) {
    Object.keys(attributes).forEach((key) => {
      node.setAttribute(key, String(attributes[key]));
    });
  }
  return node;
}

function appendSvgTitle(node, text) {
  const namespace = node.namespaceURI;
  if (typeof namespace !== "string" || namespace === "") {
    throw new Error("SVG 节点缺少命名空间，无法添加说明文字。");
  }
  const title = document.createElementNS(namespace, "title");
  title.textContent = text;
  node.append(title);
}

function collectOutlineLoops(ir) {
  const loops = [];
  asArray(ir.regions).forEach((region) => {
    const record = asObject(region);
    if (record === null || !Array.isArray(record.points)) {
      return;
    }
    const layer = typeof record.layer === "string" ? record.layer : "";
    const kind = typeof record.kind === "string" ? record.kind.toLowerCase() : "";
    const isOutline = layer === "BoardOutline" || kind.indexOf("outline") >= 0;
    if (!isOutline) {
      return;
    }
    const points = record.points.filter((point) => {
      return Array.isArray(point) && point.length >= 2
        && typeof point[0] === "number" && Number.isFinite(point[0])
        && typeof point[1] === "number" && Number.isFinite(point[1]);
    });
    if (points.length >= 3) {
      loops.push(points);
    }
  });
  return loops;
}

function computeMapBounds(ir, loops, writePlan, silkscreen) {
  let minX = Infinity;
  let minY = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;
  function extend(x, y) {
    if (!Number.isFinite(x) || !Number.isFinite(y)) {
      return;
    }
    minX = Math.min(minX, x);
    minY = Math.min(minY, y);
    maxX = Math.max(maxX, x);
    maxY = Math.max(maxY, y);
  }
  loops.forEach((loop) => {
    loop.forEach((point) => extend(point[0], point[1]));
  });
  asArray(ir.pads).forEach((pad) => {
    const record = asObject(pad);
    if (record === null) {
      return;
    }
    const x = numberOr(record.x, NaN);
    const y = numberOr(record.y, NaN);
    const width = numberOr(record.width, 10);
    const height = numberOr(record.height, 10);
    extend(x - width / 2, y - height / 2);
    extend(x + width / 2, y + height / 2);
  });
  asArray(ir.tracks).forEach((track) => {
    const record = asObject(track);
    if (record === null) {
      return;
    }
    const start = Array.isArray(record.start) ? record.start : [];
    const end = Array.isArray(record.end) ? record.end : [];
    extend(numberOr(start[0], NaN), numberOr(start[1], NaN));
    extend(numberOr(end[0], NaN), numberOr(end[1], NaN));
  });
  asArray(ir.testpoints).forEach((point) => {
    const record = asObject(point);
    if (record === null) {
      return;
    }
    extend(numberOr(record.x, NaN), numberOr(record.y, NaN));
  });
  asArray(ir.vias).forEach((via) => {
    const record = asObject(via);
    if (record === null) {
      return;
    }
    const radius = Math.max(numberOr(record.diameter, 8), numberOr(record.hole_diameter, 4)) / 2;
    const x = numberOr(record.x, NaN);
    const y = numberOr(record.y, NaN);
    extend(x - radius, y - radius);
    extend(x + radius, y + radius);
  });
  asArray(ir.pours).forEach((pour) => {
    const record = asObject(pour);
    if (record === null) {
      return;
    }
    extendBox(record.bounding_box);
  });
  asArray(ir.components).forEach((component) => {
    const record = asObject(component);
    if (record === null) {
      return;
    }
    extend(numberOr(record.x, NaN), numberOr(record.y, NaN));
  });
  function extendBox(box) {
    if (!Array.isArray(box) || box.length < 4) {
      return;
    }
    const left = numberOr(box[0], NaN);
    const top = numberOr(box[1], NaN);
    const right = numberOr(box[2], NaN);
    const bottom = numberOr(box[3], NaN);
    if (!Number.isFinite(left) || !Number.isFinite(top)
      || !Number.isFinite(right) || !Number.isFinite(bottom)) {
      return;
    }
    extend(Math.min(left, right), Math.min(top, bottom));
    extend(Math.max(left, right), Math.max(top, bottom));
  }
  if (writePlan !== null) {
    asArray(writePlan.testpoints).forEach((point) => {
      const record = asObject(point);
      if (record === null) {
        return;
      }
      extend(numberOr(record.x, NaN), numberOr(record.y, NaN));
    });
    asArray(writePlan.tracks).forEach((track) => {
      const record = asObject(track);
      if (record === null) {
        return;
      }
      const start = Array.isArray(record.start) ? record.start : [];
      const end = Array.isArray(record.end) ? record.end : [];
      extend(numberOr(start[0], NaN), numberOr(start[1], NaN));
      extend(numberOr(end[0], NaN), numberOr(end[1], NaN));
    });
  }
  asArray(silkscreen).forEach((silk) => {
    const record = asObject(silk);
    if (record === null) {
      return;
    }
    extend(numberOr(record.x, NaN), numberOr(record.y, NaN));
  });
  if (!Number.isFinite(minX) || !Number.isFinite(minY) || !Number.isFinite(maxX) || !Number.isFinite(maxY)) {
    minX = 0;
    minY = 0;
    maxX = 100;
    maxY = 100;
  }
  const span = Math.max(maxX - minX, maxY - minY, 10);
  const padding = Math.max(20, span * 0.06);
  return { minX: minX - padding, maxX: maxX + padding, minY: minY - padding, maxY: maxY + padding };
}

function canonicalLayerName(value) {
  const text = typeof value === "string" ? value.trim() : "";
  const key = text.toLowerCase().replace(/\s+/g, "");
  if (key === "1" || key === "toplayer" || key === "top" || key === "topcopper") {
    return "TopLayer";
  }
  if (key === "2" || key === "bottomlayer" || key === "bottom" || key === "bottomcopper") {
    return "BottomLayer";
  }
  if (key === "12" || key === "multilayer" || key === "multi") {
    return "MultiLayer";
  }
  if (key === "3" || key === "topsilkscreen") {
    return "TopSilkscreen";
  }
  if (key === "4" || key === "bottomsilkscreen") {
    return "BottomSilkscreen";
  }
  if (text === "") {
    return "unknown";
  }
  return text;
}

function svgGroup(ns, className) {
  const group = document.createElementNS(ns, "g");
  group.setAttribute("class", className);
  return group;
}

function registerLayerGroup(ns, svg, className, key) {
  const group = svgGroup(ns, className);
  svg.append(group);
  boardView.layerGroups.set(key, group);
  return group;
}

function tagBoardNet(node, netName, layerName, kind, x, y) {
  if (typeof netName === "string" && netName !== "") {
    node.setAttribute("data-net", netName);
  }
  if (typeof layerName === "string" && layerName !== "") {
    node.setAttribute("data-layer", layerName);
  }
  if (typeof kind === "string" && kind !== "") {
    node.setAttribute("data-kind", kind);
  }
  if (Number.isFinite(x)) {
    node.setAttribute("data-x", String(Math.round(x * 10) / 10));
  }
  if (Number.isFinite(y)) {
    node.setAttribute("data-y", String(Math.round(y * 10) / 10));
  }
}

function trackClassForLayer(layerName) {
  if (layerName === "TopLayer") {
    return "track-top";
  }
  if (layerName === "BottomLayer") {
    return "track-bottom";
  }
  return "track-other";
}

function padClassForLayer(layerName) {
  if (layerName === "TopLayer") {
    return "pad-top";
  }
  if (layerName === "BottomLayer") {
    return "pad-bottom";
  }
  if (layerName === "MultiLayer") {
    return "pad-multi";
  }
  return "pad-other";
}

function pourColorForLayer(layerName) {
  if (layerName === "TopLayer") {
    return "#e05a47";
  }
  if (layerName === "BottomLayer") {
    return "#2b8cbe";
  }
  if (layerName === "MultiLayer") {
    return "#d9a441";
  }
  return "#587d99";
}

function applyViewBox() {
  const svg = boardView.svg;
  const view = boardView.viewBox;
  if (svg === null || view === null) {
    return;
  }
  svg.setAttribute("viewBox", [view.x, view.y, view.w, view.h].join(" "));
  const base = boardView.baseViewBox;
  const zoom = base === null ? 1 : base.w / view.w;
  const refs = boardView.layerGroups.get("Refs");
  if (refs !== undefined) {
    refs.setAttribute("font-size", String(Math.max(view.w, view.h) * 0.012));
    const dense = boardView.componentCount > BOARD_REFS_DENSITY_LIMIT;
    const zoomedOut = zoom < 0.75;
    refs.classList.toggle("layer-lod-hidden", dense && zoomedOut);
  }
}

function applyLayerVisibility() {
  boardView.layerGroups.forEach((group, key) => {
    group.classList.toggle("layer-hidden", boardView.layers[key] !== true);
  });
}

function applyNetHighlight() {
  const svg = boardView.svg;
  if (svg === null) {
    return;
  }
  const focus = boardView.highlight;
  svg.querySelectorAll("[data-net]").forEach((node) => {
    const net = node.getAttribute("data-net") || "";
    node.classList.toggle("is-dimmed", focus !== "" && net !== focus);
    node.classList.toggle("is-emphasized", focus !== "" && net === focus);
  });
}

function clampZoomFactor(factor) {
  const base = boardView.baseViewBox;
  const view = boardView.viewBox;
  if (base === null || view === null) {
    return 1;
  }
  const currentZoom = base.w / view.w;
  const targetZoom = Math.min(BOARD_MAX_ZOOM, Math.max(BOARD_MIN_ZOOM, currentZoom * factor));
  const applied = targetZoom / currentZoom;
  return Number.isFinite(applied) && applied > 0 ? applied : 1;
}

function zoomAtBoardPoint(svgX, svgY, factor) {
  const view = boardView.viewBox;
  if (view === null) {
    return;
  }
  const applied = clampZoomFactor(factor);
  if (!Number.isFinite(applied) || applied === 1) {
    return;
  }
  view.x = svgX - (svgX - view.x) * applied;
  view.y = svgY - (svgY - view.y) * applied;
  view.w *= applied;
  view.h *= applied;
  applyViewBox();
}

function clientToBoardPoint(clientX, clientY) {
  const svg = boardView.svg;
  const view = boardView.viewBox;
  if (svg === null || view === null) {
    return null;
  }
  const rect = svg.getBoundingClientRect();
  if (!(rect.width > 0) || !(rect.height > 0)) {
    return null;
  }
  const scale = Math.min(rect.width / view.w, rect.height / view.h);
  if (!(scale > 0)) {
    return null;
  }
  const offsetX = (rect.width - view.w * scale) / 2;
  const offsetY = (rect.height - view.h * scale) / 2;
  return {
    x: (clientX - rect.left - offsetX) / scale + view.x,
    y: (clientY - rect.top - offsetY) / scale + view.y,
    scale
  };
}

function zoomBoardBy(factor) {
  const svg = boardView.svg;
  if (svg === null) {
    return;
  }
  const rect = svg.getBoundingClientRect();
  const point = clientToBoardPoint(rect.left + rect.width / 2, rect.top + rect.height / 2);
  if (point !== null) {
    zoomAtBoardPoint(point.x, point.y, factor);
  }
}

function fitBoardView() {
  if (boardView.baseViewBox === null) {
    return;
  }
  boardView.viewBox = Object.assign({}, boardView.baseViewBox);
  applyViewBox();
}

function panBoardByPixels(dx, dy) {
  const svg = boardView.svg;
  const view = boardView.viewBox;
  if (svg === null || view === null) {
    return;
  }
  const rect = svg.getBoundingClientRect();
  const scale = Math.min(rect.width / view.w, rect.height / view.h);
  if (!(scale > 0)) {
    return;
  }
  view.x -= dx / scale;
  view.y -= dy / scale;
  applyViewBox();
}

function updateBoardReadout(event) {
  if (boardView.svg === null) {
    return;
  }
  const target = event.target;
  const node = target !== null && typeof target.closest === "function" ? target.closest("[data-net]") : null;
  if (node === null) {
    setBoardReadout(BOARD_READOUT_HINT);
    return;
  }
  const net = node.getAttribute("data-net") || "未知网络";
  const layer = node.getAttribute("data-layer") || "";
  const kind = node.getAttribute("data-kind") || "图元";
  const x = node.getAttribute("data-x");
  const y = node.getAttribute("data-y");
  const coords = x === null || y === null ? "" : " · (" + x + ", " + y + " mil)";
  setBoardReadout("网络：" + net + (layer ? " · " + layer : "") + " · " + kind + coords);
}

function onBoardPointerDown(event) {
  if (boardView.svg === null || event.button !== 0) {
    return;
  }
  const host = byId("board-map");
  if (host !== null && typeof host.setPointerCapture === "function") {
    try {
      host.setPointerCapture(event.pointerId);
    } catch (_) {
      // Ignore synthetic or non-capturable pointer events.
    }
  }
  boardView.drag = {
    pointerId: event.pointerId,
    pointerType: event.pointerType,
    startX: event.clientX,
    startY: event.clientY,
    lastX: event.clientX,
    lastY: event.clientY,
    moved: false
  };
}

function onBoardPointerMove(event) {
  const drag = boardView.drag;
  if (drag === null) {
    updateBoardReadout(event);
    return;
  }
  if (event.pointerId !== drag.pointerId) {
    return;
  }
  if (event.pointerType === "mouse" && event.buttons === 0) {
    endBoardDrag(event);
    return;
  }
  const dx = event.clientX - drag.lastX;
  const dy = event.clientY - drag.lastY;
  drag.lastX = event.clientX;
  drag.lastY = event.clientY;
  if (!drag.moved && Math.abs(event.clientX - drag.startX) + Math.abs(event.clientY - drag.startY) > BOARD_DRAG_THRESHOLD) {
    drag.moved = true;
    byId("board-map").classList.add("is-panning");
    event.preventDefault();
  }
  if (drag.moved) {
    panBoardByPixels(dx, dy);
  }
}

function endBoardDrag(event) {
  const drag = boardView.drag;
  if (drag === null || event.pointerId !== drag.pointerId) {
    return;
  }
  boardView.drag = null;
  const host = byId("board-map");
  if (host !== null) {
    host.classList.remove("is-panning");
    if (typeof host.hasPointerCapture === "function" && typeof host.releasePointerCapture === "function") {
      try {
        if (host.hasPointerCapture(event.pointerId)) {
          host.releasePointerCapture(event.pointerId);
        }
      } catch (_) {
        // Ignore capture already released by the browser.
      }
    }
  }
  if (drag.moved) {
    boardView.suppressClick = true;
    window.setTimeout(() => {
      boardView.suppressClick = false;
    }, 0);
  }
}

function onBoardWheel(event) {
  if (boardView.svg === null) {
    return;
  }
  event.preventDefault();
  const point = clientToBoardPoint(event.clientX, event.clientY);
  if (point === null) {
    return;
  }
  const factor = event.deltaY < 0 ? 1.18 : 1 / 1.18;
  zoomAtBoardPoint(point.x, point.y, factor);
}

function onBoardClick(event) {
  if (boardView.suppressClick) {
    boardView.suppressClick = false;
    return;
  }
  if (boardView.svg === null) {
    return;
  }
  const target = event.target;
  const node = target !== null && typeof target.closest === "function" ? target.closest("[data-net]") : null;
  if (node === null) {
    clearNetFocus();
    setBoardReadout(BOARD_READOUT_HINT);
    return;
  }
  focusNet(node.getAttribute("data-net") || "");
}

function wireBoardControls() {
  const host = byId("board-map");
  host.addEventListener("wheel", onBoardWheel, { passive: false });
  host.addEventListener("pointerdown", onBoardPointerDown);
  host.addEventListener("pointermove", onBoardPointerMove);
  host.addEventListener("pointerup", endBoardDrag);
  host.addEventListener("pointercancel", endBoardDrag);
  host.addEventListener("pointerleave", () => {
    if (boardView.drag === null) {
      setBoardReadout(BOARD_READOUT_HINT);
    }
  });
  host.addEventListener("click", onBoardClick);
  host.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      clearNetFocus();
    }
  });
  byId("board-zoom-in").addEventListener("click", () => {
    zoomBoardBy(1.25);
  });
  byId("board-zoom-out").addEventListener("click", () => {
    zoomBoardBy(1 / 1.25);
  });
  byId("board-zoom-fit").addEventListener("click", () => {
    fitBoardView();
  });
  byId("net-highlight-clear").addEventListener("click", () => {
    clearNetFocus();
  });
  document.querySelectorAll("input[data-layer]").forEach((node) => {
    const key = node.dataset.layer;
    if (!BOARD_LAYER_KEYS.includes(key)) {
      return;
    }
    boardView.layers[key] = node.checked;
    node.addEventListener("change", () => {
      boardView.layers[key] = node.checked;
      applyLayerVisibility();
    });
  });
}

function renderBoardMap() {
  const host = byId("board-map");
  const caption = byId("board-caption");
  clear(host);
  boardView.svg = null;
  boardView.layerGroups = new Map();
  boardView.drag = null;
  host.classList.remove("is-panning");
  if (state.inspection === null) {
    host.append(create("p", "empty", "尚未载入板图快照。"));
    caption.textContent = "请先完成第 1 步只读体检";
    byId("board-counts").textContent = "";
    boardView.boundsKey = "";
    boardView.highlight = "";
    updateHighlightPill();
    syncDocumentNetHighlight("");
    setBoardReadout(BOARD_READOUT_HINT);
    return;
  }
  const ir = boardIr();
  if (ir === null) {
    host.append(create("p", "empty", "板图负载缺失。"));
    return;
  }
  const planRecord = asObject(state.plan);
  const planPayload = planRecord === null ? null : asObject(planRecord.board_payload);
  const dftPlan = planPayload === null ? null : asObject(planPayload.dft_plan);
  const ns = svgNamespace();
  const decisionByNet = new Map();
  const refusalNets = new Set();
  if (dftPlan !== null) {
    asArray(dftPlan.decisions).forEach((decision) => {
      const record = asObject(decision);
      if (record !== null && typeof record.net === "string") {
        decisionByNet.set(record.net, record);
      }
    });
    asArray(dftPlan.refusals).forEach((refusal) => {
      const record = asObject(refusal);
      if (record !== null && typeof record.net === "string") {
        refusalNets.add(record.net);
      }
    });
  }
  const writePlan = dftPlan === null ? null : asObject(dftPlan.write_plan);
  const fullReport = planRecord === null ? null : asObject(planRecord.plan);
  const fullWrite = fullReport === null ? null : asObject(fullReport.write_plan);
  const silkSource = fullWrite === null ? [] : asArray(fullWrite.silkscreen);
  const loops = collectOutlineLoops(ir);
  const bounds = computeMapBounds(ir, loops, writePlan, silkSource);
  const sy = (y) => -y;
  const span = Math.max(bounds.maxX - bounds.minX, bounds.maxY - bounds.minY, 10);
  const baseViewBox = {
    x: bounds.minX,
    y: sy(bounds.maxY),
    w: bounds.maxX - bounds.minX,
    h: bounds.maxY - bounds.minY
  };
  const svg = svgElement(ns, "svg", {
    viewBox: [baseViewBox.x, baseViewBox.y, baseViewBox.w, baseViewBox.h].join(" "),
    role: "img",
    preserveAspectRatio: "xMidYMid meet",
    "aria-label": "板图：" + (typeof ir.board_name === "string" ? ir.board_name : "未知")
  });
  svg.setAttribute("class", "board-svg");
  svg.append(svgElement(ns, "rect", {
    x: bounds.minX,
    y: sy(bounds.maxY),
    width: bounds.maxX - bounds.minX,
    height: bounds.maxY - bounds.minY,
    class: "board-bg"
  }));

  const gPours = registerLayerGroup(ns, svg, "layer-pours", "Pours");
  const gRegions = svgGroup(ns, "layer-regions");
  svg.append(gRegions);
  const gBottom = registerLayerGroup(ns, svg, "layer-bottom", "BottomLayer");
  const gTop = registerLayerGroup(ns, svg, "layer-top", "TopLayer");
  const gMulti = svgGroup(ns, "layer-multi");
  svg.append(gMulti);
  const gOther = svgGroup(ns, "layer-other");
  svg.append(gOther);
  const gVias = registerLayerGroup(ns, svg, "layer-vias", "Vias");
  const gOutline = svgGroup(ns, "layer-outline");
  svg.append(gOutline);
  const gMarkers = svgGroup(ns, "layer-markers");
  svg.append(gMarkers);
  const gRefs = registerLayerGroup(ns, svg, "layer-refs", "Refs");
  const gSilk = svgGroup(ns, "layer-silk");
  svg.append(gSilk);

  asArray(ir.pours).forEach((pour) => {
    const record = asObject(pour);
    if (record === null || !Array.isArray(record.bounding_box) || record.bounding_box.length < 4) {
      return;
    }
    const box = record.bounding_box;
    const left = numberOr(box[0], NaN);
    const top = numberOr(box[1], NaN);
    const right = numberOr(box[2], NaN);
    const bottom = numberOr(box[3], NaN);
    if (!Number.isFinite(left) || !Number.isFinite(top)
      || !Number.isFinite(right) || !Number.isFinite(bottom)) {
      return;
    }
    const layer = canonicalLayerName(record.layer);
    const netName = typeof record.net === "string" ? record.net : "";
    const color = pourColorForLayer(layer);
    const rect = svgElement(ns, "rect", {
      x: Math.min(left, right),
      y: sy(Math.max(top, bottom)),
      width: Math.abs(right - left),
      height: Math.abs(bottom - top),
      rx: 2,
      class: "board-pour",
      fill: color,
      stroke: color
    });
    tagBoardNet(rect, netName, layer, "覆铜区", (left + right) / 2, (top + bottom) / 2);
    appendSvgTitle(rect, "覆铜区 · " + layer + " · " + (netName || "无网络"));
    gPours.append(rect);
  });

  asArray(ir.regions).forEach((region) => {
    const record = asObject(region);
    if (record === null || !Array.isArray(record.points) || record.points.length < 3) {
      return;
    }
    const layer = typeof record.layer === "string" ? record.layer : "";
    const kind = typeof record.kind === "string" ? record.kind.toLowerCase() : "";
    if (layer === "BoardOutline" || kind.indexOf("outline") >= 0) {
      return;
    }
    const points = record.points
      .filter((point) => Array.isArray(point) && point.length >= 2)
      .map((point) => numberOr(point[0], 0) + "," + sy(numberOr(point[1], 0)))
      .join(" ");
    if (points) {
      gRegions.append(svgElement(ns, "polygon", { points, class: "board-region" }));
    }
  });

  asArray(ir.tracks).forEach((track) => {
    const record = asObject(track);
    if (record === null) {
      return;
    }
    const start = Array.isArray(record.start) ? record.start : [];
    const end = Array.isArray(record.end) ? record.end : [];
    const layer = canonicalLayerName(record.layer);
    const netName = typeof record.net === "string" ? record.net : "";
    const refused = refusalNets.has(netName);
    const group = layer === "BottomLayer" ? gBottom : (layer === "TopLayer" ? gTop : gOther);
    const line = svgElement(ns, "line", {
      x1: numberOr(start[0], 0),
      y1: sy(numberOr(start[1], 0)),
      x2: numberOr(end[0], 0),
      y2: sy(numberOr(end[1], 0)),
      "stroke-width": Math.max(1, numberOr(record.width, 2)),
      class: "board-track " + trackClassForLayer(layer) + (refused ? " track-refused" : "")
    });
    tagBoardNet(line, netName, layer, "走线", numberOr(start[0], NaN), numberOr(start[1], NaN));
    appendSvgTitle(line, "走线 " + (netName || "未命名网络"));
    group.append(line);
  });

  loops.forEach((loop) => {
    const points = loop.map((point) => point[0] + "," + sy(point[1])).join(" ");
    gOutline.append(svgElement(ns, "polygon", { points, class: "board-outline" }));
  });

  asArray(ir.pads).forEach((pad) => {
    const record = asObject(pad);
    if (record === null) {
      return;
    }
    const x = numberOr(record.x, 0);
    const y = numberOr(record.y, 0);
    const width = Math.max(2, numberOr(record.width, 10));
    const height = Math.max(2, numberOr(record.height, 10));
    const layer = canonicalLayerName(record.layer);
    const netName = typeof record.net === "string" ? record.net : "";
    const refused = refusalNets.has(netName);
    const group = layer === "BottomLayer" ? gBottom
      : (layer === "TopLayer" ? gTop : (layer === "MultiLayer" ? gMulti : gOther));
    const rect = svgElement(ns, "rect", {
      x: x - width / 2,
      y: sy(y) - height / 2,
      width,
      height,
      rx: Math.min(3, Math.min(width, height) / 4),
      class: "board-pad " + padClassForLayer(layer) + (refused ? " pad-refused" : "")
    });
    tagBoardNet(rect, netName, layer, "焊盘", x, y);
    appendSvgTitle(rect, "焊盘 " + (typeof record.number === "string" ? record.number : "")
      + " · " + (netName || "无网络"));
    group.append(rect);
  });

  asArray(ir.vias).forEach((via) => {
    const record = asObject(via);
    if (record === null) {
      return;
    }
    const x = numberOr(record.x, 0);
    const y = numberOr(record.y, 0);
    const diameter = Math.max(4, numberOr(record.diameter, span * 0.008));
    const hole = Math.max(1.5, numberOr(record.hole_diameter, diameter * 0.45));
    const netName = typeof record.net === "string" ? record.net : "";
    const ring = svgElement(ns, "circle", {
      cx: x,
      cy: sy(y),
      r: diameter / 2,
      class: "board-via-ring"
    });
    tagBoardNet(ring, netName, "MultiLayer", "过孔", x, y);
    appendSvgTitle(ring, "过孔 · " + (netName || "无网络"));
    gVias.append(ring);
    gVias.append(svgElement(ns, "circle", {
      cx: x,
      cy: sy(y),
      r: hole / 2,
      class: "board-via-drill"
    }));
  });

  const components = asArray(ir.components);
  boardView.componentCount = components.length;
  const componentSize = Math.max(span * 0.01, 5);
  let renderedRefs = 0;
  components.forEach((component) => {
    const record = asObject(component);
    if (record === null) {
      return;
    }
    const x = numberOr(record.x, NaN);
    const y = numberOr(record.y, NaN);
    if (!Number.isFinite(x) || !Number.isFinite(y) || renderedRefs >= BOARD_REFS_RENDER_LIMIT) {
      return;
    }
    const outline = svgElement(ns, "rect", {
      x: x - componentSize / 2,
      y: sy(y) - componentSize / 2,
      width: componentSize,
      height: componentSize,
      class: "board-component"
    });
    gRefs.append(outline);
    const labelText = typeof record.reference === "string" && record.reference !== ""
      ? record.reference
      : (typeof record.value === "string" ? record.value : "");
    if (labelText !== "") {
      const label = svgElement(ns, "text", {
        x,
        y: sy(y) - componentSize * 0.95,
        class: "board-ref-label"
      });
      label.textContent = labelText;
      gRefs.append(label);
    }
    renderedRefs += 1;
  });
  boardView.renderedRefs = renderedRefs;

  const testRadius = Math.max(span * 0.004, 4);
  asArray(ir.testpoints).forEach((point) => {
    const record = asObject(point);
    if (record === null) {
      return;
    }
    const netName = typeof record.net === "string" ? record.net : "";
    const x = numberOr(record.x, 0);
    const y = numberOr(record.y, 0);
    const circle = svgElement(ns, "circle", {
      cx: x,
      cy: sy(y),
      r: testRadius,
      class: "board-testpoint"
    });
    tagBoardNet(circle, netName, canonicalLayerName(record.layer), "原生 TEST 点", x, y);
    appendSvgTitle(circle, "原生测试点 · " + (netName || "未知网络"));
    gMarkers.append(circle);
  });

  if (dftPlan !== null) {
    asArray(dftPlan.decisions).forEach((decision) => {
      const record = asObject(decision);
      if (record === null) {
        return;
      }
      const level = typeof record.selected_level === "string" ? record.selected_level : "";
      if (level !== "L0" && level !== "L1") {
        return;
      }
      const candidate = asObject(record.candidate);
      if (candidate === null) {
        return;
      }
      const netName = typeof record.net === "string" ? record.net : "";
      const x = numberOr(candidate.x, 0);
      const y = numberOr(candidate.y, 0);
      const marker = svgElement(ns, "circle", {
        cx: x,
        cy: sy(y),
        r: testRadius * 1.25,
        class: "board-reuse-marker",
        stroke: LEVEL_COLORS[level]
      });
      tagBoardNet(marker, netName, canonicalLayerName(candidate.layer), level + " 复用点", x, y);
      appendSvgTitle(marker, level + " 复用 · " + netName);
      gMarkers.append(marker);
    });
  }

  if (writePlan !== null) {
    const diameter = Math.max(8, numberOr(writePlan.pad_diameter_mil, span * 0.006));
    asArray(writePlan.testpoints).forEach((point) => {
      const record = asObject(point);
      if (record === null) {
        return;
      }
      const netName = typeof record.net === "string" ? record.net : "";
      const decision = decisionByNet.get(netName);
      const level = decision !== null && decision !== undefined && typeof decision.selected_level === "string"
        ? decision.selected_level
        : "L3";
      const color = LEVEL_COLORS[level] || LEVEL_COLORS.L3;
      const x = numberOr(record.x, 0);
      const y = numberOr(record.y, 0);
      const circle = svgElement(ns, "circle", {
        cx: x,
        cy: sy(y),
        r: diameter / 2,
        class: "board-write-point",
        stroke: color
      });
      tagBoardNet(circle, netName, canonicalLayerName(record.layer), level + " 拟补测试点", x, y);
      appendSvgTitle(circle, level + " 拟补测试点 · " + netName);
      gMarkers.append(circle);
    });
    asArray(writePlan.tracks).forEach((track) => {
      const record = asObject(track);
      if (record === null) {
        return;
      }
      const start = Array.isArray(record.start) ? record.start : [];
      const end = Array.isArray(record.end) ? record.end : [];
      const netName = typeof record.net === "string" ? record.net : "";
      const decision = decisionByNet.get(netName);
      const level = decision !== null && decision !== undefined && typeof decision.selected_level === "string"
        ? decision.selected_level
        : "L4";
      const color = LEVEL_COLORS[level] || LEVEL_COLORS.L4;
      const line = svgElement(ns, "line", {
        x1: numberOr(start[0], 0),
        y1: sy(numberOr(start[1], 0)),
        x2: numberOr(end[0], 0),
        y2: sy(numberOr(end[1], 0)),
        "stroke-width": Math.max(2, numberOr(record.width, 4)),
        stroke: color,
        class: "board-write-track"
      });
      tagBoardNet(line, netName, canonicalLayerName(record.layer), level + " 拟补短支路",
        numberOr(start[0], NaN), numberOr(start[1], NaN));
      appendSvgTitle(line, level + " 拟补短支路 · " + netName);
      gMarkers.append(line);
    });
  }

  silkSource.forEach((silk) => {
    const record = asObject(silk);
    if (record === null) {
      return;
    }
    const height = Math.max(8, numberOr(record.height, 12));
    const text = typeof record.text === "string" ? record.text : "";
    const width = Math.max(24, text.length * height * 0.7);
    const x = numberOr(record.x, 0);
    const y = numberOr(record.y, 0);
    const box = svgElement(ns, "rect", {
      x: x - width / 2,
      y: sy(y) - height / 2,
      width,
      height,
      class: "board-silk"
    });
    appendSvgTitle(box, "拟补丝印 · " + text);
    gSilk.append(box);
    const label = svgElement(ns, "text", {
      x,
      y: sy(y) + height * 0.35,
      "text-anchor": "middle",
      "font-size": height * 0.8,
      class: "board-silk-text"
    });
    label.textContent = text;
    gSilk.append(label);
  });

  host.append(svg);
  boardView.svg = svg;
  boardView.bounds = bounds;
  boardView.baseViewBox = baseViewBox;
  const boundsKey = [bounds.minX, bounds.minY, bounds.maxX, bounds.maxY]
    .map((value) => String(Math.round(value * 1000) / 1000))
    .join("|");
  if (boundsKey !== boardView.boundsKey || boardView.viewBox === null) {
    boardView.viewBox = Object.assign({}, baseViewBox);
    boardView.boundsKey = boundsKey;
  }
  applyViewBox();
  applyLayerVisibility();
  applyNetHighlight();
  updateHighlightPill();
  setBoardReadout(BOARD_READOUT_HINT);

  const complete = ir.completeness === "full" ? "完整（full）" : "部分（partial）";
  const snapshot = typeof state.inspection.snapshot_id === "string" ? shortId(state.inspection.snapshot_id) : "—";
  caption.textContent = "板名 " + (typeof ir.board_name === "string" ? ir.board_name : "未知")
    + " · " + complete + " · 快照 " + snapshot;
  const plannedCount = writePlan === null ? 0 : asArray(writePlan.testpoints).length;
  const counts = [
    "焊盘 " + String(asArray(ir.pads).length),
    "走线 " + String(asArray(ir.tracks).length),
    "过孔 " + String(asArray(ir.vias).length),
    "覆铜区 " + String(asArray(ir.pours).length),
    "网络 " + String(asArray(ir.nets).length),
    "原生测试点 " + String(asArray(ir.testpoints).length),
    "拟补测试点 " + String(plannedCount),
    "拒写网络 " + String(refusalNets.size)
  ];
  if (components.length > renderedRefs) {
    counts.push("位号 " + String(renderedRefs) + "/" + String(components.length) + "（按缩放阈值精简）");
  }
  byId("board-counts").textContent = counts.join(" · ");
}

function isTerminal(status) {
  return typeof status === "string" && TERMINAL_JOB_STATUS.has(status);
}

function stopJobPolling() {
  state.jobPollGen += 1;
  if (state.jobPollTimer !== 0) {
    window.clearTimeout(state.jobPollTimer);
    state.jobPollTimer = 0;
  }
}

async function applyPlan() {
  const plan = asObject(state.plan);
  if (plan === null || typeof plan.plan_id !== "string") {
    throw new Error("请先生成 DFT 规划。");
  }
  if (state.applying) {
    throw new Error("正在提交交付任务，请等待本次提交完成。");
  }
  if (state.applyJobId !== "" && state.job !== null && !isTerminal(state.job.status)) {
    throw new Error("上一轮交付任务（job_id " + String(state.job.job_id || "") + "）尚未到达终态，禁止重复提交。");
  }
  const outputName = byId("output-name").value.trim() || "boardbringup-dft";
  const idempotencyKey = (workspaceId() || "") + ":" + plan.plan_id + ":" + outputName;
  state.applying = true;
  updateAvailability();
  state.jobEvents = [];
  state.jobSeen = new Set();
  state.jobArtifact = null;
  setStatus("已提交独立副本补点任务，等待 Fail-Closed 门禁执行…", "busy");
  try {
    const job = await api("/api/v1/dft/plans/" + encodeURIComponent(plan.plan_id) + "/apply", {
      method: "POST",
      body: {
        workspace_id: workspaceId(),
        output_name: outputName,
        idempotency_key: idempotencyKey
      }
    });
    const record = asObject(job);
    if (record === null || typeof record.job_id !== "string") {
      throw new Error("任务提交响应缺少 job_id。");
    }
    state.job = record;
    state.applyKey = idempotencyKey;
    state.applyJobId = record.job_id;
    appendJobEvents(asArray(record.events));
    renderJob(record);
    startJobPolling(record.job_id);
  } finally {
    state.applying = false;
    updateAvailability();
  }
}

function appendJobEvents(events) {
  events.forEach((event) => {
    const record = asObject(event);
    if (record === null) {
      return;
    }
    const seq = numberOr(record.seq, 0);
    if (state.jobSeen.has(seq)) {
      return;
    }
    state.jobSeen.add(seq);
    state.jobEvents.push(record);
    state.jobEvents.sort((left, right) => numberOr(left.seq, 0) - numberOr(right.seq, 0));
  });
  renderJobEvents();
}

function renderJobEvents() {
  const host = byId("job-events");
  clear(host);
  state.jobEvents.forEach((event) => {
    const stage = typeof event.stage === "string" ? event.stage : "event";
    const message = typeof event.message === "string" ? event.message : "";
    const stamp = typeof event.timestamp_utc === "string" ? event.timestamp_utc : "";
    const item = create("li", "event-item");
    item.append(create("span", "event-seq mono", "#" + String(numberOr(event.seq, 0))));
    item.append(create("span", "event-stage", "[" + stage + "]"));
    item.append(create("span", "event-message", message));
    if (stamp) {
      item.append(create("span", "event-time mono", stamp));
    }
    host.append(item);
  });
}

function maxEventSeq(events, current) {
  let highest = current;
  events.forEach((event) => {
    const record = asObject(event);
    if (record !== null) {
      highest = Math.max(highest, numberOr(record.seq, 0));
    }
  });
  return highest;
}

function startJobPolling(jobId) {
  stopJobPolling();
  const pollGen = state.jobPollGen;
  let lastSeq = 0;
  state.jobEvents.forEach((event) => {
    lastSeq = Math.max(lastSeq, numberOr(event.seq, 0));
  });
  let failures = 0;
  const schedule = (delay) => {
    if (pollGen !== state.jobPollGen) {
      return;
    }
    state.jobPollTimer = window.setTimeout(() => {
      state.jobPollTimer = 0;
      tick();
    }, delay);
  };
  const tick = async () => {
    if (pollGen !== state.jobPollGen) {
      return;
    }
    try {
      const job = await api("/api/v1/jobs/" + encodeURIComponent(jobId) + "?after=" + String(lastSeq));
      if (pollGen !== state.jobPollGen) {
        return;
      }
      const record = asObject(job);
      if (record === null) {
        throw new Error("任务状态响应格式无效。");
      }
      failures = 0;
      state.job = record;
      const events = asArray(record.events);
      appendJobEvents(events);
      lastSeq = maxEventSeq(events, lastSeq);
      renderJob(record);
      if (isTerminal(record.status)) {
        stopJobPolling();
        return;
      }
      schedule(700);
    } catch (error) {
      if (pollGen !== state.jobPollGen) {
        return;
      }
      failures += 1;
      if (failures > JOB_POLL_RETRY_LIMIT) {
        stopJobPolling();
        reportError(error, "任务轮询连续失败，已停止轮询");
        return;
      }
      setStatus("任务状态查询暂时失败，正在重试（" + String(failures) + "/"
        + String(JOB_POLL_RETRY_LIMIT) + "）：" + errorMessage(error), "warn");
      schedule(900);
    }
  };
  schedule(250);
}

function renderJob(job) {
  const host = byId("job-panel");
  host.hidden = false;
  const status = typeof job.status === "string" ? job.status : "";
  const badge = byId("job-status");
  badge.textContent = JOB_STATUS_LABELS[status] || (status || "未知");
  badge.className = "badge " + (status === "delivered" ? "badge-ok"
    : status === "failed" || status === "refused" ? "badge-danger"
      : status === "reuse_only" || status === "cancelled" ? "badge-warn" : "badge-wait");
  byId("job-id").textContent = typeof job.job_id === "string" ? "job_id " + job.job_id : "";

  const result = asObject(job.result);
  const dftResult = result === null ? null : asObject(result.dft_result);
  const verification = dftResult === null ? null : asObject(dftResult.verification);
  renderGates(verification);

  const artifact = result === null ? null : asObject(result.artifact);
  state.jobArtifact = artifact;
  byId("delivery-actions").hidden = !(status === "delivered" && artifact !== null);

  if (status === "delivered" && dftResult !== null) {
    const verificationStatus = verification !== null && verification.passed === true
      ? "5 道门禁全部通过"
      : "门禁结果异常";
    setStatus("交付完成：" + verificationStatus + "。可定位副本或建立新的回板工程。", "ok");
  } else if (status === "reuse_only") {
    setStatus("规划只需复用已有测试点，没有产生新副本。", "ok");
  } else if (status === "refused") {
    const errors = dftResult === null ? [] : asArray(dftResult.errors).filter((item) => typeof item === "string");
    setStatus("安全拒绝：" + (errors.length > 0 ? errors.join("；") : "门禁未放行。"), "warn");
  } else if (status === "failed") {
    const code = typeof job.error_code === "string" ? " [" + job.error_code + "]" : "";
    setStatus("任务失败：" + (typeof job.error === "string" ? job.error : "未知错误") + code, "error");
  } else if (status === "cancelled") {
    setStatus("任务已取消。", "warn");
  }
  if (isTerminal(status)) {
    state.applyJobId = "";
    updateAvailability();
  }
}

function renderGates(verification) {
  const host = byId("gate-grid");
  clear(host);
  const results = verification === null ? [] : asArray(verification.results);
  const byIdMap = new Map();
  results.forEach((result) => {
    const record = asObject(result);
    if (record !== null && typeof record.gate_id === "string") {
      byIdMap.set(record.gate_id, record);
    }
  });
  GATES.forEach((gate) => {
    const record = byIdMap.get(gate.id);
    const card = create("div", "gate-card");
    const status = record === undefined ? "" : String(record.status || "");
    const tone = status === "pass" ? "gate-pass" : status === "fail" ? "gate-fail" : status === "error" ? "gate-error" : "gate-missing";
    card.className = "gate-card " + tone;
    card.append(create("h4", "", gate.label));
    card.append(create("p", "gate-detail", gate.detail));
    const statusText = status === "pass" ? "通过" : status === "fail" ? "失败" : status === "error" ? "异常" : "未执行";
    card.append(create("p", "gate-status", "状态：" + statusText));
    if (record !== undefined && typeof record.message === "string" && record.message) {
      card.append(create("p", "gate-message", record.message));
    }
    host.append(card);
  });
}

async function revealDeliveredArtifact() {
  const artifact = asObject(state.jobArtifact);
  if (artifact === null || typeof artifact.artifact_id !== "string") {
    throw new Error("当前没有可定位的交付产物。");
  }
  await api("/api/v1/artifacts/" + encodeURIComponent(artifact.artifact_id) + "/reveal", {
    method: "POST",
    body: {}
  });
  setStatus("已在文件管理器中定位交付副本。", "ok");
}

async function useDeliveredArtifact() {
  const artifact = asObject(state.jobArtifact);
  if (artifact === null || typeof artifact.artifact_id !== "string") {
    throw new Error("当前没有可登记的交付副本。");
  }
  if (artifact.kind !== "dft_project") {
    throw new Error("只有交付的 DFT 工程副本才能建立回板工作台。");
  }
  setStatus("正在把交付副本登记为全新工程…", "busy");
  const grant = await api("/api/v1/projects/from-artifact", {
    method: "POST",
    body: { artifact_id: artifact.artifact_id }
  });
  await adoptProject(grant, false);
  state.stageIntent = "workbench";
  setStatus("已登记交付副本，正在重新体检并建立补点后的新快照（绝不沿用旧快照）…", "busy");
  await inspectCurrentProject();
  activateTab("step-3");
  setStatus("新快照已建立；已在第 3 步推断 Spec，可继续核对电源轨并导出回板工作台。", "ok");
}

async function executeInferSpec(gen, myOpGen, options) {
  if (state.project === null || state.inspection === null) {
    throw new Error("请先选择工程并完成只读体检。");
  }
  const settings = options || {};
  const grantId = state.project.grant_id;
  const snapshotId = state.inspection.snapshot_id;
  if (!settings.silentStatus) {
    setStatus("正在自动推断零 YAML Spec 草稿…", "busy");
  }
  let doc;
  try {
    doc = await api("/api/v1/spec-drafts", {
      method: "POST",
      body: { grant_id: grantId, snapshot_id: snapshotId }
    });
  } catch (error) {
    if (isStaleOperation(myOpGen, gen)) {
      return false;
    }
    throw error;
  }
  if (isStaleOperation(myOpGen, gen)) {
    return false;
  }
  const record = asObject(doc);
  if (record === null || typeof record.doc_id !== "string") {
    throw new Error("Spec 草稿响应缺少 doc_id。");
  }
  state.specDoc = record;
  state.specEditSeq = 0;
  state.specSyncedSeq = 0;
  byId("ack-defaults").checked = false;
  clearWorkbench();
  renderSpecDocument(record, true);
  if (!settings.silentStatus) {
    setStatus("Spec 草稿已生成；请逐行核对电源轨与参考地后确认。", "ok");
  }
  return true;
}

async function inferSpec() {
  if (state.project === null || state.inspection === null) {
    throw new Error("请先选择工程并完成只读体检。");
  }
  state.opGen += 1;
  const myOpGen = state.opGen;
  const gen = currentGeneration();
  await executeInferSpec(gen, myOpGen, { silentStatus: false });
}

function renderSpecDocument(doc, rebuildTable) {
  const record = asObject(doc);
  if (record === null) {
    return;
  }
  const badge = byId("spec-status");
  const status = typeof record.status === "string" ? record.status : "draft";
  badge.textContent = SPEC_STATUS_LABELS[status] || status;
  badge.className = "badge " + (status === "confirmed" ? "badge-ok" : status === "stale" ? "badge-danger" : "badge-warn");
  const revision = numberOr(record.revision, 0);
  const contentHash = typeof record.content_hash === "string" ? record.content_hash : "";
  byId("spec-meta").textContent = "revision " + String(revision)
    + " · 快照 " + shortId(typeof record.snapshot_id === "string" ? record.snapshot_id : "")
    + " · 内容哈希 " + shortId(contentHash);
  renderUnresolved(record);
  if (rebuildTable) {
    renderRailsTable(record);
    byId("rails-wrap").hidden = false;
  }
  updateAvailability();
}

function renderUnresolved(doc) {
  const host = byId("unresolved-box");
  clear(host);
  const items = asArray(doc.unresolved_items);
  if (items.length === 0) {
    host.hidden = true;
    return;
  }
  host.append(create("h3", "", "待处理项"));
  const list = create("ul", "unresolved-list");
  items.forEach((item) => {
    const record = asObject(item);
    if (record === null) {
      return;
    }
    const blocking = record.blocking === true;
    const prefix = blocking ? "阻塞" : "提示";
    const reason = typeof record.reason === "string" ? record.reason : "未说明原因";
    const path = typeof record.field_path === "string" ? record.field_path : "";
    const entry = create("li", blocking ? "unresolved-blocking" : "unresolved-hint");
    entry.append(create("span", "unresolved-tag", "[" + prefix + "]"));
    entry.append(create("span", "", reason));
    if (path) {
      entry.append(create("span", "unresolved-path mono", path));
    }
    list.append(entry);
  });
  host.append(list);
  host.hidden = false;
}

function fieldIn(row, selector) {
  const node = row.querySelector(selector);
  if (node === null) {
    throw new Error("电源轨表格结构异常，请重新推断 Spec。");
  }
  return node;
}

function renderRailsTable(doc) {
  const body = byId("rails-body");
  clear(body);
  state.railBaseline = new Map();
  const spec = asObject(doc.spec);
  const rails = spec === null ? [] : asArray(spec.rails);
  const grounds = spec === null ? [] : asArray(spec.ground_nets).filter((item) => typeof item === "string");
  const coverage = new Map();
  asArray(doc.coverage).forEach((entry) => {
    const record = asObject(entry);
    if (record !== null && typeof record.net_name === "string") {
      coverage.set(record.net_name, record);
    }
  });
  rails.forEach((rail, index) => {
    const record = asObject(rail);
    if (record === null || typeof record.net_name !== "string") {
      return;
    }
    state.railBaseline.set(record.net_name, record);
    const row = create("tr");
    row.dataset.railIndex = String(index);
    row.dataset.netName = record.net_name;
    row.append(create("td", "mono", record.net_name));

    const roleCell = create("td");
    const roleSelect = create("select");
    roleSelect.dataset.field = "role";
    RAIL_ROLE_ORDER.forEach((role) => {
      const option = create("option", "", RAIL_ROLE_LABELS[role] || role);
      option.value = role;
      roleSelect.append(option);
    });
    const role = typeof record.role === "string" ? record.role : "power";
    if (!RAIL_ROLE_ORDER.includes(role)) {
      const extra = create("option", "", role);
      extra.value = role;
      roleSelect.append(extra);
    }
    roleSelect.value = role;
    roleCell.append(roleSelect);
    row.append(roleCell);

    const voltageCell = create("td");
    const voltageInput = document.createElement("input");
    voltageInput.type = "number";
    voltageInput.step = "0.01";
    voltageInput.min = "0";
    voltageInput.dataset.field = "voltage";
    voltageInput.value = typeof record.nominal_voltage_v === "number" ? String(record.nominal_voltage_v) : "";
    voltageCell.append(voltageInput);
    row.append(voltageCell);

    const toleranceCell = create("td");
    const toleranceInput = document.createElement("input");
    toleranceInput.type = "number";
    toleranceInput.step = "0.1";
    toleranceInput.min = "0";
    toleranceInput.dataset.field = "tolerance";
    toleranceInput.value = String(numberOr(record.tolerance_pct, 5));
    toleranceCell.append(toleranceInput);
    row.append(toleranceCell);

    const resistanceCell = create("td");
    const resistanceInput = document.createElement("input");
    resistanceInput.type = "number";
    resistanceInput.step = "1";
    resistanceInput.min = "0.1";
    resistanceInput.dataset.field = "resistance";
    resistanceInput.value = String(numberOr(record.min_gnd_resistance_ohm, 50));
    resistanceCell.append(resistanceInput);
    row.append(resistanceCell);

    const groundCell = create("td");
    const groundSelect = create("select");
    groundSelect.dataset.field = "ground";
    const emptyGround = create("option", "", "（未选择）");
    emptyGround.value = "";
    groundSelect.append(emptyGround);
    grounds.forEach((ground) => {
      const option = create("option", "", ground);
      option.value = ground;
      groundSelect.append(option);
    });
    const ground = typeof record.ground_net === "string" ? record.ground_net : "";
    if (ground && !grounds.includes(ground)) {
      const extra = create("option", "", ground);
      extra.value = ground;
      groundSelect.append(extra);
    }
    groundSelect.value = ground;
    groundCell.append(groundSelect);
    row.append(groundCell);

    const entry = coverage.get(record.net_name);
    const included = entry === undefined || entry.included !== false;
    const includedCell = create("td");
    const includedInput = document.createElement("input");
    includedInput.type = "checkbox";
    includedInput.dataset.field = "included";
    includedInput.checked = included;
    includedCell.append(includedInput);
    row.append(includedCell);

    const reasonCell = create("td");
    const reasonInput = document.createElement("input");
    reasonInput.type = "text";
    reasonInput.placeholder = "排除时必须填写原因";
    reasonInput.dataset.field = "exclusion";
    reasonInput.value = entry !== undefined && typeof entry.exclusion_reason === "string" ? entry.exclusion_reason : "";
    reasonInput.disabled = included;
    reasonCell.append(reasonInput);
    row.append(reasonCell);

    includedInput.addEventListener("change", () => {
      reasonInput.disabled = includedInput.checked;
      scheduleSpecSync();
    });
    [roleSelect, groundSelect].forEach((node) => node.addEventListener("change", scheduleSpecSync));
    [voltageInput, toleranceInput, resistanceInput, reasonInput].forEach((node) => {
      node.addEventListener("input", scheduleSpecSync);
    });

    body.append(row);
  });
}

function readNumberField(input, label, allowEmpty) {
  const raw = input.value.trim();
  if (raw === "") {
    if (allowEmpty) {
      return null;
    }
    throw new Error(label + "不能为空。");
  }
  const value = Number(raw);
  if (!Number.isFinite(value)) {
    throw new Error(label + "必须是有限数值。");
  }
  return value;
}

function collectSpecPayload() {
  const doc = asObject(state.specDoc);
  if (doc === null) {
    throw new Error("尚未推断 Spec 草稿。");
  }
  const sourceSpec = asObject(doc.spec);
  if (sourceSpec === null || !Array.isArray(sourceSpec.rails)) {
    throw new Error("Spec 草稿缺少电源轨定义。");
  }
  const rows = Array.from(byId("rails-body").querySelectorAll("tr"));
  if (rows.length === 0) {
    throw new Error("电源轨表格为空，请重新推断 Spec。");
  }
  const coverage = [];
  const covered = new Set();
  const rails = [];
  rows.forEach((row) => {
    const netName = typeof row.dataset.netName === "string" ? row.dataset.netName : "";
    if (netName === "") {
      throw new Error("电源轨表格结构异常，请重新推断 Spec。");
    }
    const baseline = state.railBaseline.get(netName);
    if (baseline === undefined) {
      throw new Error("电源轨 " + netName + " 缺少原始定义，请重新推断 Spec。");
    }
    const role = fieldIn(row, "select[data-field=role]").value;
    const voltage = readNumberField(fieldIn(row, "input[data-field=voltage]"), "标称电压", true);
    const tolerance = readNumberField(fieldIn(row, "input[data-field=tolerance]"), "容差", false);
    const resistance = readNumberField(fieldIn(row, "input[data-field=resistance]"), "断电最小阻值", false);
    const ground = fieldIn(row, "select[data-field=ground]").value;
    const included = fieldIn(row, "input[data-field=included]").checked;
    const reasonInput = fieldIn(row, "input[data-field=exclusion]");
    if (tolerance < 0) {
      throw new Error("容差不能为负数。");
    }
    if (resistance <= 0) {
      throw new Error("断电最小阻值必须大于 0Ω。");
    }
    const reason = included ? "" : reasonInput.value.trim();
    if (!included && reason === "") {
      throw new Error("网络 " + netName + " 被排除时必须填写排除原因。");
    }
    coverage.push({ net_name: netName, included, exclusion_reason: reason });
    covered.add(netName);
    if (!included) {
      return;
    }
    rails.push(Object.assign({}, baseline, {
      role,
      nominal_voltage_v: voltage,
      tolerance_pct: tolerance,
      min_gnd_resistance_ohm: resistance,
      ground_net: ground === "" ? null : ground
    }));
  });
  asArray(doc.coverage).forEach((entry) => {
    const record = asObject(entry);
    if (record === null || typeof record.net_name !== "string" || covered.has(record.net_name)) {
      return;
    }
    coverage.push({
      net_name: record.net_name,
      included: record.included !== false,
      exclusion_reason: typeof record.exclusion_reason === "string" ? record.exclusion_reason : ""
    });
  });
  return { spec: Object.assign({}, sourceSpec, { rails }), coverage };
}

function rememberRailBaseline(doc) {
  const spec = asObject(doc.spec);
  if (spec === null) {
    return;
  }
  asArray(spec.rails).forEach((rail) => {
    const record = asObject(rail);
    if (record !== null && typeof record.net_name === "string") {
      state.railBaseline.set(record.net_name, record);
    }
  });
}

function isSpecDirty() {
  return state.specEditSeq > state.specSyncedSeq;
}

function armSpecSync() {
  if (state.specDoc === null) {
    return;
  }
  if (state.specDebounce !== 0) {
    window.clearTimeout(state.specDebounce);
  }
  state.specDebounce = window.setTimeout(() => {
    state.specDebounce = 0;
    syncSpec();
  }, 350);
}

function scheduleSpecSync() {
  if (state.specDoc === null) {
    return;
  }
  state.specEditSeq += 1;
  clearWorkbench();
  armSpecSync();
}

async function performSpecSync() {
  const doc = asObject(state.specDoc);
  if (doc === null) {
    return;
  }
  const gen = currentGeneration();
  const seq = state.specEditSeq;
  const payload = collectSpecPayload();
  const updated = await api("/api/v1/spec-drafts/" + encodeURIComponent(doc.doc_id), {
    method: "PATCH",
    body: {
      expected_revision: doc.revision,
      spec: payload.spec,
      coverage: payload.coverage
    }
  });
  if (gen !== currentGeneration()) {
    return;
  }
  const record = asObject(updated);
  if (record === null) {
    throw new Error("Spec 同步响应格式无效。");
  }
  state.specDoc = record;
  state.specSyncedSeq = Math.max(state.specSyncedSeq, seq);
  clearWorkbench();
  if (seq !== state.specEditSeq) {
    // Keep active user edits intact and schedule a follow-up sync instead of overwriting the DOM.
    state.syncPending = true;
    return;
  }
  rememberRailBaseline(record);
  renderSpecDocument(record, false);
}

async function runSpecSync() {
  if (state.specDoc === null) {
    return;
  }
  const promise = performSpecSync();
  state.syncInFlight = true;
  state.syncPromise = promise;
  try {
    await promise;
  } finally {
    state.syncInFlight = false;
    state.syncPromise = null;
  }
}

async function syncSpec() {
  if (state.specDoc === null) {
    return;
  }
  if (state.syncInFlight) {
    state.syncPending = true;
    return;
  }
  const gen = currentGeneration();
  try {
    await runSpecSync();
    const synced = asObject(state.specDoc);
    if (gen === currentGeneration() && synced !== null) {
      setStatus("Spec 已实时同步到后端（revision " + String(numberOr(synced.revision, 0)) + "）。", "ok");
    }
  } catch (error) {
    if (gen === currentGeneration()) {
      reportError(error, "Spec 同步失败");
    }
  } finally {
    if (state.syncPending) {
      state.syncPending = false;
      window.setTimeout(armSpecSync, 60);
    }
  }
}

function waitForTimer() {
  return new Promise((resolve) => {
    window.setTimeout(resolve, 20);
  });
}

async function flushSpecSync() {
  if (state.specDoc === null) {
    return;
  }
  if (state.specDebounce !== 0) {
    window.clearTimeout(state.specDebounce);
    state.specDebounce = 0;
  }
  while (state.syncInFlight) {
    const inFlight = state.syncPromise;
    if (inFlight === null) {
      await waitForTimer();
    } else {
      await inFlight;
    }
  }
  while (state.syncPending) {
    state.syncPending = false;
    await runSpecSync();
  }
  if (isSpecDirty()) {
    await runSpecSync();
  }
  if (isSpecDirty()) {
    throw new Error("Spec 仍有未同步的修改，请检查电源轨输入后重试。");
  }
}

async function confirmSpec() {
  if (asObject(state.specDoc) === null) {
    throw new Error("尚未推断 Spec 草稿。");
  }
  if (!byId("ack-defaults").checked) {
    throw new Error("请先勾选：我已核对所有电源轨、参考地及默认 50Ω 断电安全参考值。");
  }
  await flushSpecSync();
  const doc = asObject(state.specDoc);
  if (doc === null) {
    throw new Error("Spec 草稿已失效，请重新推断后再确认。");
  }
  const gen = currentGeneration();
  const lockControls = Array.from(document.querySelectorAll("#rails-body input, #rails-body select, #ack-defaults"));
  const priorDisabled = lockControls.map((control) => Boolean(control.disabled));
  lockControls.forEach((control) => {
    control.disabled = true;
  });
  let confirmed = null;
  try {
    setStatus("正在提交 Spec 确认…", "busy");
    confirmed = await api("/api/v1/spec-drafts/" + encodeURIComponent(doc.doc_id) + "/confirm", {
      method: "POST",
      body: {
        expected_revision: doc.revision,
        expected_snapshot_id: doc.snapshot_id,
        acknowledge_defaults: true
      }
    });
  } finally {
    if (gen === currentGeneration()) {
      lockControls.forEach((control, index) => {
        if (control.isConnected) {
          control.disabled = priorDisabled[index];
        }
      });
    }
  }
  if (gen !== currentGeneration()) {
    return;
  }
  const record = asObject(confirmed);
  if (record === null) {
    throw new Error("Spec 确认响应格式无效。");
  }
  state.specDoc = record;
  clearWorkbench();
  renderSpecDocument(record, false);
  setStatus("Spec 已确认生效；导出的工作台可解锁上电检查。", "ok");
}

function resetSpec() {
  state.specDoc = null;
  state.railBaseline = new Map();
  state.syncPending = false;
  state.specEditSeq = 0;
  state.specSyncedSeq = 0;
  if (state.specDebounce !== 0) {
    window.clearTimeout(state.specDebounce);
    state.specDebounce = 0;
  }
  byId("spec-status").textContent = "未生成";
  byId("spec-status").className = "badge badge-idle";
  byId("spec-meta").textContent = "";
  byId("unresolved-box").hidden = true;
  byId("unresolved-box").replaceChildren();
  byId("rails-wrap").hidden = true;
  byId("rails-body").replaceChildren();
  byId("ack-defaults").checked = false;
  clearWorkbench();
  updateAvailability();
}

function clearWorkbench() {
  state.workbench = null;
  if (state.previewUrl) {
    URL.revokeObjectURL(state.previewUrl);
    state.previewUrl = "";
  }
  byId("workbench-result").hidden = true;
  byId("workbench-note").textContent = "";
  byId("workbench-frame-host").replaceChildren();
  byId("workbench-frame-host").hidden = true;
}

async function exportWorkbench() {
  if (state.project === null || state.inspection === null) {
    throw new Error("请先选择工程并完成只读体检。");
  }
  await flushSpecSync();
  const gen = currentGeneration();
  const doc = asObject(state.specDoc);
  const plan = asObject(state.plan);
  const grantId = state.project.grant_id;
  const snapshotId = state.inspection.snapshot_id;
  setStatus("正在导出离线 HTML 工作台…", "busy");
  const artifact = await api("/api/v1/workbenches", {
    method: "POST",
    body: {
      grant_id: grantId,
      snapshot_id: snapshotId,
      workspace_id: workspaceId(),
      output_name: "boardbringup-workbench",
      doc_id: doc === null ? null : doc.doc_id,
      plan_id: plan === null ? null : plan.plan_id
    }
  });
  if (gen !== currentGeneration()) {
    return;
  }
  const record = asObject(artifact);
  if (record === null || typeof record.artifact_id !== "string") {
    throw new Error("工作台导出响应缺少 artifact_id。");
  }
  state.workbench = record;
  if (state.previewUrl) {
    URL.revokeObjectURL(state.previewUrl);
    state.previewUrl = "";
  }
  byId("workbench-frame-host").replaceChildren();
  byId("workbench-frame-host").hidden = true;
  const confirmed = doc !== null && doc.status === "confirmed";
  byId("workbench-note").textContent = confirmed
    ? "Spec 已确认：工作台可解锁上电检查。"
    : "当前为断电检查模式，无法解锁上电（Spec 未确认或已修改待重确认）。";
  byId("workbench-result").hidden = false;
  setStatus("离线工作台已导出：" + (typeof record.path === "string" ? record.path : record.artifact_id), "ok");
}

async function fetchWorkbenchHtml() {
  const artifact = asObject(state.workbench);
  if (artifact === null || typeof artifact.artifact_id !== "string") {
    throw new Error("尚未导出离线工作台。");
  }
  const response = await fetch("/api/v1/artifacts/" + encodeURIComponent(artifact.artifact_id) + "/preview", {
    headers: { "X-Studio-Token": state.token }
  });
  const text = await response.text();
  if (!response.ok) {
    throw new Error("读取离线工作台失败（HTTP " + response.status + "）。");
  }
  const contentType = (response.headers.get("Content-Type") || "").toLowerCase();
  if (contentType.indexOf("text/html") < 0) {
    throw new Error("预览响应不是 HTML。");
  }
  return text;
}

async function revealWorkbench() {
  const artifact = asObject(state.workbench);
  if (artifact === null || typeof artifact.artifact_id !== "string") {
    throw new Error("尚未导出离线工作台。");
  }
  await api("/api/v1/artifacts/" + encodeURIComponent(artifact.artifact_id) + "/reveal", {
    method: "POST",
    body: {}
  });
  setStatus("已在文件管理器中定位离线 HTML 工作台。", "ok");
}

async function previewWorkbench() {
  const artifact = asObject(state.workbench);
  if (artifact === null || typeof artifact.artifact_id !== "string") {
    throw new Error("尚未导出离线工作台。");
  }
  const ticketResponse = await api("/api/v1/artifacts/" + encodeURIComponent(artifact.artifact_id) + "/preview-ticket", {
    method: "POST",
    body: {}
  });
  const record = asObject(ticketResponse);
  if (record === null || typeof record.preview_url !== "string" || !record.preview_url.startsWith("/preview/")) {
    throw new Error("预览凭据响应格式无效。");
  }
  if (state.previewUrl) {
    URL.revokeObjectURL(state.previewUrl);
    state.previewUrl = "";
  }
  const host = byId("workbench-frame-host");
  clear(host);
  const frame = document.createElement("iframe");
  frame.setAttribute("sandbox", "allow-scripts");
  frame.setAttribute("referrerpolicy", "no-referrer");
  frame.setAttribute("title", "离线工作台隔离预览");
  frame.src = record.preview_url;
  host.append(frame);
  host.hidden = false;
  setStatus("已在隔离沙箱中预览离线工作台；令牌不会进入 iframe 地址。", "ok");
}

async function downloadWorkbench() {
  const html = await fetchWorkbenchHtml();
  const artifact = asObject(state.workbench);
  const path = artifact === null || typeof artifact.path !== "string" ? "" : artifact.path;
  const parts = path.split(/[\\/]/);
  const fallback = parts.length > 0 && parts[parts.length - 1] ? parts[parts.length - 1] : "boardbringup-workbench.html";
  const url = URL.createObjectURL(new Blob([html], { type: "text/html;charset=utf-8" }));
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = fallback;
  anchor.rel = "noopener";
  document.body.append(anchor);
  anchor.click();
  anchor.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1500);
  setStatus("已开始下载离线 HTML 工作台。", "ok");
}

async function shutdownStudio() {
  const accepted = window.confirm("确认安全退出 BoardBringup Studio 本地服务？");
  if (!accepted) {
    return;
  }
  stopJobPolling();
  await api("/api/v1/server/shutdown", { method: "POST", body: {} });
  setStatus("本地服务已安全停止，可以关闭此页面。", "ok");
  document.body.classList.add("is-shutdown");
}

function updateAvailability() {
  const busy = state.busyOp !== "";
  const hasProject = state.project !== null;
  const hasInspection = state.inspection !== null;
  const recentSelect = byId("recent-projects");
  const hasRecent = Array.from(recentSelect.options).some((option) => option.value !== "");
  const doc = asObject(state.specDoc);
  const canConfirm = doc !== null && doc.status !== "confirmed" && byId("ack-defaults").checked;
  const plan = asObject(state.plan);
  const optionsDirty = state.plan !== null && state.planOptionsSig !== ""
    && currentPlanOptionsSignature() !== state.planOptionsSig;
  let applyReady = false;
  if (hasInspection && plan !== null) {
    const ir = boardIr();
    const report = asObject(plan.plan);
    const write = report === null ? null : asObject(report.write_plan);
    const points = write === null ? 0 : asArray(write.testpoints).length;
    const approval = asObject(plan.approval);
    const full = ir !== null && ir.completeness === "full";
    applyReady = !optionsDirty && full && points > 0 && approval !== null;
  }
  const jobBusy = state.applyJobId !== "" && state.job !== null && !isTerminal(state.job.status);
  const availability = new Map([
    ["refresh-eda-sessions", false],
    ["pick-dir", false],
    ["pick-file", false],
    ["open-recent", !hasRecent],
    ["inspect-project", !hasProject],
    ["plan-generate", !(hasProject && hasInspection)],
    ["preset-all-default", !(hasProject && hasInspection)],
    ["preset-power-test", !(hasProject && hasInspection)],
    ["plan-apply", !applyReady || state.applying || jobBusy],
    ["spec-infer", !hasInspection],
    ["workbench-export", !hasInspection]
  ]);
  availability.forEach((disabled, id) => {
    byId(id).disabled = busy || disabled;
  });
  byId("spec-confirm").disabled = !canConfirm;
  document.querySelectorAll("#sample-buttons button").forEach((node) => {
    node.disabled = busy || node.dataset.permanentDisabled === "1";
  });
  document.querySelectorAll("#eda-sessions-list button").forEach((node) => {
    node.disabled = busy || node.dataset.permanentDisabled === "1";
  });
  document.querySelectorAll('input[name="mode"]').forEach((node) => {
    node.disabled = busy;
  });
  updateApplyHint(applyReady);
}

function updateApplyHint(applyReady) {
  const hint = byId("apply-hint");
  if (state.inspection === null) {
    hint.textContent = "请先在步骤 1 完成只读体检，再生成 DFT 规划。";
    return;
  }
  if (state.plan === null) {
    hint.textContent = "请先生成 DFT 规划；交付只针对当前 plan_id 所绑定的快照。";
    return;
  }
  const jobBusy = state.applyJobId !== "" && state.job !== null && !isTerminal(state.job.status);
  if (jobBusy) {
    hint.textContent = "已提交交付任务（job_id " + String(state.job.job_id || "")
      + "），任务到达终态前禁止重复提交同一任务。";
    return;
  }
  if (state.plan !== null && currentPlanOptionsSignature() !== state.planOptionsSig) {
    hint.textContent = "规划选项已修改，请点击「生成 / 刷新 DFT 规划」更新规划后再交付。";
    return;
  }
  if (applyReady) {
    hint.textContent = "条件满足：当前为完整（full）快照，将创建独立副本，并依次执行 5 道 Fail-Closed 门禁。";
    return;
  }
  const ir = boardIr();
  if (ir === null) {
    hint.textContent = "无法读取当前快照板图（IR），请重新在步骤 1 完成只读体检。";
    return;
  }
  if (ir.completeness !== "full") {
    hint.textContent = "当前快照为部分（partial）：只读分析与复用可用，禁止写入；请切换到「在线」模式（或保持「自动」）重新体检，取得完整（full）快照。";
    return;
  }
  const approval = asObject(asObject(state.plan).approval);
  if (approval === null) {
    hint.textContent = "当前规划缺少批准记录（approval），请重新生成规划。";
    return;
  }
  hint.textContent = "当前规划没有需要写入的图元（仅复用或全部被拒），无需交付副本。";
}

function runAction(button, task, busyLabel) {
  button.addEventListener("click", async () => {
    if (button.disabled) {
      return;
    }
    const originalLabel = busyLabel ? button.textContent : "";
    button.disabled = true;
    if (busyLabel) {
      button.textContent = busyLabel;
      button.classList.add("is-busy");
    }
    try {
      await task();
    } catch (error) {
      reportError(error);
    } finally {
      if (busyLabel) {
        button.textContent = originalLabel;
        button.classList.remove("is-busy");
      }
      button.disabled = false;
      updateAvailability();
    }
  });
}

function wire() {
  runAction(byId("inspect-project"), inspectCurrentProject, "体检与规划中（约10秒）…");
  runAction(byId("plan-generate"), generatePlan, "规划中…");
  runAction(byId("plan-apply"), applyPlan, "交付中…");
  runAction(byId("spec-infer"), inferSpec, "推断中…");
  runAction(byId("spec-confirm"), confirmSpec, "确认中…");
  runAction(byId("workbench-export"), exportWorkbench, "导出中…");
  runAction(byId("workbench-reveal"), revealWorkbench, "定位中…");
  runAction(byId("workbench-preview"), previewWorkbench, "预览中…");
  runAction(byId("workbench-download"), downloadWorkbench, "下载中…");
  runAction(byId("artifact-reveal"), revealDeliveredArtifact, "定位中…");
  runAction(byId("artifact-new-project"), useDeliveredArtifact, "加载与体检中…");
  runAction(byId("workspace-change"), changeWorkspace, "切换中…");
  runAction(byId("refresh-eda-sessions"), refreshEdaSessionsFromButton, "检测中…");
  runAction(byId("shutdown"), shutdownStudio, "退出中…");

  runAction(byId("pick-dir"), () => pickProject("directory"), "导入与体检中…");
  runAction(byId("pick-file"), () => pickProject("file"), "导入与体检中…");
  runAction(byId("open-recent"), async () => {
    const select = byId("recent-projects");
    const grantId = select.value;
    const environment = asObject(state.environment);
    const projects = environment === null ? [] : asArray(environment.projects);
    const match = projects.find((item) => {
      const record = asObject(item);
      return record !== null && record.grant_id === grantId;
    });
    if (match === undefined) {
      throw new Error("请选择一个最近工程。");
    }
    await adoptProject(match, true);
  }, "加载与体检中…");

  wireTabs();
  wireBoardControls();

  runAction(byId("preset-all-default"), async () => {
    Array.from(byId("net-filter").options).forEach((option) => {
      option.selected = false;
    });
    document.querySelectorAll('#level-fieldset input[type="checkbox"]').forEach((checkbox) => {
      checkbox.checked = true;
    });
    byId("prefer-reuse").checked = true;
    updateAvailability();
    await generatePlan();
  }, "正在按全部默认策略规划…");

  runAction(byId("preset-power-test"), async () => {
    const powerNames = new Set(powerNetNames());
    Array.from(byId("net-filter").options).forEach((option) => {
      option.selected = powerNames.size > 0 && powerNames.has(option.value);
    });
    document.querySelectorAll('#level-fieldset input[type="checkbox"]').forEach((checkbox) => {
      checkbox.checked = checkbox.value !== "L1";
    });
    byId("prefer-reuse").checked = false;
    updateAvailability();
    await generatePlan();
    if (powerNames.size === 0) {
      setStatus("未在当前板卡识别出常见电源网络，已按全网络关闭复用生成建议。", "warn");
    }
  }, "正在按电源轨推荐策略规划…");

  document.querySelectorAll("[data-decision-filter]").forEach((node) => {
    node.addEventListener("click", () => {
      state.decisionFilter = node.dataset.decisionFilter || "all";
      applyDecisionFilter();
    });
  });
  byId("decision-search").addEventListener("input", (event) => {
    state.decisionQuery = event.target.value || "";
    applyDecisionFilter();
  });

  document.querySelectorAll('input[name="mode"]').forEach((radio) => {
    radio.addEventListener("change", updateAvailability);
  });
  document.querySelectorAll('#level-fieldset input[type="checkbox"]').forEach((checkbox) => {
    checkbox.addEventListener("change", updateAvailability);
  });
  byId("net-filter").addEventListener("change", updateAvailability);
  byId("prefer-reuse").addEventListener("change", updateAvailability);
  byId("ack-defaults").addEventListener("change", updateAvailability);
}

wire();
bootstrap().catch((error) => {
  reportError(error, "工作台初始化失败");
});
