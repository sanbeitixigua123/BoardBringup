var edaEsbuildExportName = (function () {
  "use strict";

  var VERSION = "2.0.0";
  var PANEL_ID = "boardbringup-panel-v2";
  var GUIDE_ID = "boardbringup-guide-v2";
  var RPC_CHANNEL = "boardbringup_rpc_v2";
  var REQ_TOPIC = "boardbringup_req_v2";
  var RES_TOPIC = "boardbringup_res_v2";
  var TAB_TOPIC = "boardbringup_switch_tab";

  var DEFAULT_CFG = {
    pad_diameter_mil: 40.0,
    track_width_mil: 10.0,
    clearance_mil: 15.0,
    min_exposed_pad_size_mil: 30.0,
    stub_lengths_mil: [65.0, 95.0, 125.0],
    pad_anchor_stub_lengths_mil: [80.0, 110.0, 140.0],
    silk_distances_mil: [85.0, 105.0, 130.0],
    silk_box_half_w_mil: 55.0,
    silk_box_half_h_mil: 35.0,
    silk_height_mil: 40.0,
    grid_mil: 0.1,
    grid_eps_mil: 0.11,
    require_silkscreen: true
  };

  var AXES = [[0, 1], [1, 0], [0, -1], [-1, 0]];
  var LAYER_NAMES = {
    1: "TopLayer",
    2: "BottomLayer",
    3: "TopSilkscreen",
    4: "BottomSilkscreen",
    11: "BoardOutline",
    12: "MultiLayer",
    14: "Mechanical14"
  };
  var LAYER_IDS = {
    TopLayer: 1,
    BottomLayer: 2,
    TopSilkscreen: 3,
    BottomSilkscreen: 4,
    BoardOutline: 11,
    MultiLayer: 12,
    Mechanical14: 14
  };
  var REASON_ZH = {
    PARTIAL_SNAPSHOT: "板子信息还不完整，目前只能使用已有焊盘，不能新增测点",
    UNROUTED_NET_HAS_RATLINES: "这条线还有没连好的飞线，请先在 PCB 中布通后再加测点",
    BOARD_OUTLINE_UNAVAILABLE: "没找到闭合的板框（BoardOutline），为防止测点画到板子外面已跳过",
    OUTLINE_OR_CLEARANCE_COLLISION: "这条线离板子边缘太近，加测点会贴边或越界",
    POUR_COLLISION: "这条线周围铺满了铜皮，为避免破坏覆铜和报设计规则错误（DRC），已自动跳过",
    KEEPOUT_OR_FILL_COLLISION: "周围有禁布区或实心填充，不能在这里放测点",
    FOREIGN_COPPER_COLLISION: "周围元件和走线太挤，留不出安全的万用表表笔间距",
    SILKSCREEN_COLLISION: "测点旁边没空位印文字编号（TPx），已自动跳过",
    NO_ANCHOR_AVAILABLE: "板子正面没找到这条线的铜皮或焊盘，无法引出测点",
    NO_SAFE_SITE: "试完所有方向都太挤了，没找到安全空位",
    STRATEGY_DISABLED_OR_NOT_ALLOWED: "当前方案里没有开启这类加点方式"
  };

  var rpcRegistered = false;
  var cachedBoard = null;
  var cachedPlan = null;
  var lastApplyRecord = null;
  var pendingInitialTab = "dft";

  function compareStr(a, b) {
    return a < b ? -1 : (a > b ? 1 : 0);
  }

  function isFiniteNum(v) {
    return typeof v === "number" && Number.isFinite(v);
  }

  function numOrNull(v) {
    return isFiniteNum(v) ? v : null;
  }

  function positiveNumOrNull(v) {
    if (v === undefined || v === null || v === "") return null;
    var n = Number(v);
    return (typeof n === "number" && Number.isFinite(n) && n > 0) ? n : null;
  }

  function textOrNull(v) {
    if (v === undefined || v === null) return null;
    var s = String(v).trim();
    return s ? s : null;
  }

  function snapGrid(x, y, grid) {
    var g = grid || 0.1;
    var sx = Math.round(Math.round(x / g) * g * 1e6) / 1e6;
    var sy = Math.round(Math.round(y / g) * g * 1e6) / 1e6;
    return [sx === 0 ? 0 : sx, sy === 0 ? 0 : sy];
  }

  function canonLayer(value) {
    if (typeof value === "number" && Number.isInteger(value)) {
      return LAYER_NAMES[value] || ("Layer_" + value);
    }
    if (typeof value === "string" && value.length > 0) {
      if (Object.prototype.hasOwnProperty.call(LAYER_NAMES, value)) return LAYER_NAMES[value];
      return value;
    }
    return "UnknownLayer";
  }

  function layerToId(value) {
    if (typeof value === "number" && Number.isInteger(value) && value > 0) return value;
    if (typeof value === "string") {
      if (Object.prototype.hasOwnProperty.call(LAYER_IDS, value)) return LAYER_IDS[value];
      var m = /^(?:Layer_)?([0-9]+)$/.exec(value);
      if (m) return Number(m[1]);
      var inn = /^InnerLayer([0-9]+)$/.exec(value);
      if (inn) return Number(inn[1]) + 14;
    }
    throw new Error("未知图层: " + String(value));
  }

  function isCopperLayer(layer) {
    var name = canonLayer(layer).toLowerCase().replace(/[\s_-]/g, "");
    if (name === "toplayer" || name === "bottomlayer" || name === "multilayer" || name.indexOf("inner") === 0) {
      return true;
    }
    var m = /^layer(\d+)$/.exec(name);
    return m !== null && Number(m[1]) >= 15 && Number(m[1]) <= 44;
  }

  function expandBox(box, margin) {
    return [box[0] - margin, box[1] - margin, box[2] + margin, box[3] + margin];
  }

  function centeredBox(x, y, hw, hh) {
    var h = hh === undefined ? hw : hh;
    return [x - hw, y - h, x + hw, y + h];
  }

  function segmentBox(a, b, margin) {
    return expandBox([Math.min(a[0], b[0]), Math.min(a[1], b[1]), Math.max(a[0], b[0]), Math.max(a[1], b[1])], margin);
  }

  function boxesOverlap(a, b) {
    return a[0] <= b[2] && a[2] >= b[0] && a[1] <= b[3] && a[3] >= b[1];
  }

  function nearPt(a, b, eps) {
    return Math.hypot(a[0] - b[0], a[1] - b[1]) <= eps;
  }

  function cross2(a, b, c) {
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]);
  }

  function segsIntersect(a, b, c, d) {
    if (!boxesOverlap(segmentBox(a, b, 0), segmentBox(c, d, 0))) return false;
    return cross2(a, b, c) * cross2(a, b, d) <= 0 && cross2(c, d, a) * cross2(c, d, b) <= 0;
  }

  function ptFrom(v) {
    if (Array.isArray(v) && v.length === 2 && isFiniteNum(v[0]) && isFiniteNum(v[1])) return [v[0], v[1]];
    if (v && typeof v === "object") {
      var x = numOrNull(v.x !== undefined ? v.x : v.X);
      var y = numOrNull(v.y !== undefined ? v.y : v.Y);
      if (x !== null && y !== null) return [x, y];
    }
    return null;
  }

  function sampleArc(start, end, angleDeg) {
    if (!angleDeg) return [start, end];
    if (Math.abs(angleDeg) >= 360 || Math.hypot(end[0] - start[0], end[1] - start[1]) === 0) return [];
    var sweep = angleDeg * Math.PI / 180;
    var dx = end[0] - start[0];
    var dy = end[1] - start[1];
    var factor = 1 / (2 * Math.tan(sweep / 2));
    var cx = (start[0] + end[0]) / 2 - dy * factor;
    var cy = (start[1] + end[1]) / 2 + dx * factor;
    var radius = Math.hypot(start[0] - cx, start[1] - cy);
    var initial = Math.atan2(start[1] - cy, start[0] - cx);
    var pts = [start];
    for (var i = 1; i < 16; i += 1) {
      var ang = initial + sweep * i / 16;
      pts.push([cx + radius * Math.cos(ang), cy + radius * Math.sin(ang)]);
    }
    pts.push(end);
    return pts;
  }

  function parsePaths(value) {
    if (!value) return [];
    if (!Array.isArray(value) && typeof value === "object") {
      var keys = ["Polygon", "Polyline", "Points", "Vertices", "Path", "source"];
      for (var k = 0; k < keys.length; k += 1) {
        if (value[keys[k]] !== undefined) return parsePaths(value[keys[k]]);
      }
      return [];
    }
    if (!Array.isArray(value) || value.length === 0) return [];
    if (typeof value[0] === "string" && value[0].toUpperCase() === "R") {
      var rx = numOrNull(value[1]);
      var ry = numOrNull(value[2]);
      var rw = numOrNull(value[3]);
      var rh = numOrNull(value[4]);
      if (rx === null || ry === null || rw === null || rh === null || rw <= 0 || rh <= 0) return [];
      if (value.length > 5 && numOrNull(value[5]) !== 0) return [];
      return [[[rx, ry], [rx + rw, ry], [rx + rw, ry - rh], [rx, ry - rh], [rx, ry]]];
    }
    var allPts = true;
    var ptsOnly = [];
    for (var i = 0; i < value.length; i += 1) {
      var p = ptFrom(value[i]);
      if (!p) { allPts = false; break; }
      ptsOnly.push(p);
    }
    if (allPts) return [ptsOnly];

    var allNested = true;
    for (var j = 0; j < value.length; j += 1) {
      if (!value[j] || typeof value[j] !== "object") { allNested = false; break; }
    }
    if (allNested) {
      var nestedOut = [];
      for (var n = 0; n < value.length; n += 1) {
        var sub = parsePaths(value[n]);
        if (!sub.length) return [];
        for (var s = 0; s < sub.length; s += 1) nestedOut.push(sub[s]);
      }
      return nestedOut;
    }

    var result = [];
    var current = [];
    var idx = 0;
    while (idx < value.length) {
      var item = value[idx];
      var vp = ptFrom(item);
      if (vp) {
        current.push(vp);
        idx += 1;
        continue;
      }
      if (isFiniteNum(item) && idx + 1 < value.length && isFiniteNum(value[idx + 1])) {
        current.push([item, value[idx + 1]]);
        idx += 2;
        continue;
      }
      if (typeof item !== "string") return [];
      var cmd = item.toUpperCase();
      if (cmd === "Z") {
        if (!current.length) return [];
        var first = current[0];
        var last = current[current.length - 1];
        if (first[0] !== last[0] || first[1] !== last[1]) current.push([first[0], first[1]]);
        result.push(current);
        current = [];
        idx += 1;
        continue;
      }
      if ((cmd === "M" || cmd === "L") && idx + 1 < value.length) {
        var mp = ptFrom(value[idx + 1]);
        if (mp) {
          if (cmd === "M") {
            if (current.length) result.push(current);
            current = [mp];
          } else {
            if (!current.length) return [];
            current.push(mp);
          }
          idx += 2;
          continue;
        }
      }
      var count = cmd === "ARC" ? 3 : 2;
      if ((cmd !== "M" && cmd !== "L" && cmd !== "ARC") || idx + count >= value.length) return [];
      var v1 = numOrNull(value[idx + 1]);
      var v2 = numOrNull(value[idx + 2]);
      var v3 = count === 3 ? numOrNull(value[idx + 3]) : 0;
      if (v1 === null || v2 === null || v3 === null) return [];
      if (cmd === "M") {
        if (current.length) result.push(current);
        current = [[v1, v2]];
      } else if (cmd === "L") {
        if (!current.length) return [];
        current.push([v1, v2]);
      } else {
        if (!current.length) return [];
        var arcPts = sampleArc(current[current.length - 1], [v2, v3], v1);
        if (!arcPts.length) return [];
        for (var a = 1; a < arcPts.length; a += 1) current.push(arcPts[a]);
      }
      idx += count + 1;
    }
    if (current.length) result.push(current);
    return result;
  }

  function recordEndpoint(rec, name) {
    if (!rec || typeof rec !== "object") return null;
    var cap = name.charAt(0).toUpperCase() + name.slice(1);
    var p = ptFrom(rec[name] !== undefined ? rec[name] : rec[cap]);
    if (p) return p;
    var x = numOrNull(rec[cap + "X"]);
    var y = numOrNull(rec[cap + "Y"]);
    return (x !== null && y !== null) ? [x, y] : null;
  }

  function recordPaths(record) {
    var state = (record && typeof record.state === "object" && record.state) ? record.state : {};
    if (record.kind === "polyline") return parsePaths(Object.keys(state).length ? state : record);
    var start = recordEndpoint(record, "start") || recordEndpoint(state, "start");
    var end = recordEndpoint(record, "end") || recordEndpoint(state, "end");
    if (!start || !end) return [];
    if (record.kind === "arc") {
      var rawAng = state.ArcAngle !== undefined ? state.ArcAngle : record.ArcAngle;
      var ang = numOrNull(rawAng);
      if (rawAng !== undefined && rawAng !== null && ang === null) return [];
      var arc = sampleArc(start, end, ang);
      return arc.length ? [arc] : [];
    }
    return record.kind === "line" ? [[start, end]] : [];
  }

  function boundsOfPoints(pts) {
    if (!pts || !pts.length) return null;
    var x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
    for (var i = 0; i < pts.length; i += 1) {
      if (pts[i][0] < x0) x0 = pts[i][0];
      if (pts[i][1] < y0) y0 = pts[i][1];
      if (pts[i][0] > x1) x1 = pts[i][0];
      if (pts[i][1] > y1) y1 = pts[i][1];
    }
    return [x0, y0, x1, y1];
  }

  function extractBoardOutline(board, gridEps) {
    var eps = gridEps || 0.11;
    var paths = [];
    var opaques = Array.isArray(board && board.opaque_records) ? board.opaque_records : [];
    for (var i = 0; i < opaques.length; i += 1) {
      var rec = opaques[i];
      if (!rec || canonLayer(rec.layer) !== "BoardOutline") continue;
      if (rec.kind !== "line" && rec.kind !== "polyline" && rec.kind !== "arc") continue;
      var parsed = recordPaths(rec);
      if (!parsed.length) return [];
      for (var p = 0; p < parsed.length; p += 1) {
        if (parsed[p].length < 2) return [];
        paths.push(parsed[p]);
      }
    }
    var loops = [];
    while (paths.length) {
      var cur = paths.shift().slice();
      while (!nearPt(cur[0], cur[cur.length - 1], eps)) {
        var tail = cur[cur.length - 1];
        var matches = [];
        for (var j = 0; j < paths.length; j += 1) {
          var cand = paths[j];
          if (nearPt(tail, cand[0], eps)) matches.push({ idx: j, rev: false });
          if (nearPt(tail, cand[cand.length - 1], eps)) matches.push({ idx: j, rev: true });
        }
        if (matches.length !== 1) return [];
        var pick = matches[0];
        var next = paths.splice(pick.idx, 1)[0];
        if (pick.rev) next = next.slice().reverse();
        for (var t = 1; t < next.length; t += 1) cur.push(next[t]);
      }
      cur[cur.length - 1] = cur[0];
      if (cur.length < 4) return [];
      var area = 0;
      for (var e = 0; e < cur.length - 1; e += 1) {
        area += cur[e][0] * cur[e + 1][1] - cur[e + 1][0] * cur[e][1];
      }
      if (Math.abs(area) <= eps * eps) return [];
      loops.push(cur);
    }
    var segs = [];
    for (var li = 0; li < loops.length; li += 1) {
      for (var ei = 0; ei < loops[li].length - 1; ei += 1) {
        segs.push({ li: li, ei: ei, a: loops[li][ei], b: loops[li][ei + 1] });
      }
    }
    for (var s1 = 0; s1 < segs.length; s1 += 1) {
      for (var s2 = s1 + 1; s2 < segs.length; s2 += 1) {
        var u = segs[s1];
        var v = segs[s2];
        if (u.li === v.li && (v.ei === u.ei + 1 || (u.ei === 0 && v.ei === loops[u.li].length - 2))) continue;
        if (segsIntersect(u.a, u.b, v.a, v.b)) return [];
      }
    }
    return loops;
  }

  function pointInsideLoops(pt, loops) {
    var x = pt[0], y = pt[1], inside = false;
    for (var i = 0; i < loops.length; i += 1) {
      var loop = loops[i];
      for (var j = 0; j < loop.length - 1; j += 1) {
        var a = loop[j], b = loop[j + 1];
        if ((a[1] > y) !== (b[1] > y) && x < a[0] + (y - a[1]) * (b[0] - a[0]) / (b[1] - a[1])) {
          inside = !inside;
        }
      }
    }
    return inside;
  }

  function boxInsideBoard(box, loops, eps) {
    if (!loops || !loops.length) return false;
    for (var i = 0; i < loops.length; i += 1) {
      var loop = loops[i];
      for (var j = 0; j < loop.length - 1; j += 1) {
        if (boxesOverlap(box, segmentBox(loop[j], loop[j + 1], eps))) return false;
      }
    }
    var cy = (box[1] + box[3]) / 2;
    return pointInsideLoops([(box[0] + box[2]) / 2, cy], loops) && pointInsideLoops([box[0], cy], loops);
  }

  function padBounds(pad, polyBounds) {
    var hole = (pad.hole_diameter || 0) / 2;
    if (String(pad.shape || "").toUpperCase() === "POLYGON" || !pad.width || !pad.height) {
      if (!polyBounds) return null;
      if (hole === 0) return polyBounds;
      return [
        Math.min(polyBounds[0], pad.x - hole),
        Math.min(polyBounds[1], pad.y - hole),
        Math.max(polyBounds[2], pad.x + hole),
        Math.max(polyBounds[3], pad.y + hole)
      ];
    }
    var ang = ((pad.rotation || 0) * Math.PI) / 180;
    var hx = Math.max(hole, (Math.abs(Math.cos(ang)) * pad.width + Math.abs(Math.sin(ang)) * pad.height) / 2);
    var hy = Math.max(hole, (Math.abs(Math.sin(ang)) * pad.width + Math.abs(Math.cos(ang)) * pad.height) / 2);
    return centeredBox(pad.x, pad.y, hx, hy);
  }

  function silkTextBounds(rec) {
    var x = numOrNull(rec.x), y = numOrNull(rec.y), fs = numOrNull(rec.font_size);
    if (x === null || y === null || fs === null || fs <= 0 || typeof rec.text !== "string") return null;
    var margin = Math.max(5.0, fs * 0.25);
    var w = Math.max(1, rec.text.length) * fs * 0.8 + margin;
    var h = Math.max(1, rec.text.split("\n").length) * fs + margin;
    var rot = numOrNull(rec.rotation);
    if (rot === null) return centeredBox(x, y, Math.hypot(w, h));
    var ang = ((rot % 360) * Math.PI) / 180;
    var c = Math.abs(Math.cos(ang)), s = Math.abs(Math.sin(ang));
    return centeredBox(x, y, w * c + h * s, w * s + h * c);
  }

  function opaqueBounds(rec) {
    var state = (rec && typeof rec.state === "object" && rec.state) ? rec.state : {};
    var sources = [rec, state];
    var keys = ["bounding_box", "BoundingBox", "Bounds"];
    for (var s = 0; s < sources.length; s += 1) {
      for (var k = 0; k < keys.length; k += 1) {
        var b = sources[s][keys[k]];
        if (Array.isArray(b) && b.length === 4 && b.every(isFiniteNum) && b[0] <= b[2] && b[1] <= b[3]) {
          return [b[0], b[1], b[2], b[3]];
        }
      }
    }
    var paths = recordPaths(rec);
    var flat = [];
    for (var i = 0; i < paths.length; i += 1) {
      for (var j = 0; j < paths[i].length; j += 1) flat.push(paths[i][j]);
    }
    var box = boundsOfPoints(flat);
    if (!box) return null;
    var w = numOrNull(rec.width !== undefined ? rec.width : (state.LineWidth !== undefined ? state.LineWidth : state.Width));
    return expandBox(box, w !== null ? w / 2 : 5.0);
  }

  function buildGeometryIndex(board, customCfg) {
    var cfg = Object.assign({}, DEFAULT_CFG, customCfg || {});
    var loops = extractBoardOutline(board, cfg.grid_eps_mil);
    var obstacles = [];
    var reservedTpCount = 0;
    var polyMap = Object.create(null);
    var opaques = Array.isArray(board.opaque_records) ? board.opaque_records : [];
    for (var oi = 0; oi < opaques.length; oi += 1) {
      var orec = opaques[oi];
      if (orec && orec.kind === "pad_polygon" && typeof orec.id === "string") {
        polyMap[orec.id] = Object.prototype.hasOwnProperty.call(polyMap, orec.id) ? null : orec;
      }
    }
    function addObs(id, kind, layer, box) {
      obstacles.push({ id: id, kind: kind, layer: canonLayer(layer), box: box });
    }
    var pads = (board.pads || []).slice().sort(function (a, b) { return compareStr(a.id, b.id); });
    for (var pi = 0; pi < pads.length; pi += 1) {
      var pad = pads[pi];
      var pRec = polyMap["pad-polygon:" + pad.id];
      var pBox = null;
      if (pRec && pRec.unavailable !== true) {
        if (Array.isArray(pRec.bounding_box) && pRec.bounding_box.length === 4) pBox = pRec.bounding_box;
        else if (Array.isArray(pRec.vertices)) pBox = boundsOfPoints(pRec.vertices.map(ptFrom).filter(Boolean));
      }
      addObs(pad.id, "pad", pad.layer, padBounds(pad, pBox));
    }
    var tracks = (board.tracks || []).slice().sort(function (a, b) { return compareStr(a.id, b.id); });
    for (var ti = 0; ti < tracks.length; ti += 1) {
      var trk = tracks[ti];
      addObs(trk.id, "track", trk.layer, segmentBox(trk.start, trk.end, (trk.width || 0) / 2));
    }
    var vias = (board.vias || []).slice().sort(function (a, b) { return compareStr(a.id, b.id); });
    for (var vi = 0; vi < vias.length; vi += 1) {
      var via = vias[vi];
      addObs(via.id, "via", "MultiLayer", centeredBox(via.x, via.y, Math.max(via.diameter || 0, via.hole_diameter || 0) / 2));
    }
    var pours = (board.pours || []).slice().sort(function (a, b) { return compareStr(a.id, b.id); });
    for (var pri = 0; pri < pours.length; pri += 1) {
      var pour = pours[pri];
      var pbx = pour.bounding_box || boundsOfPoints(pour.points);
      addObs(pour.id, "pour", pour.layer, pbx ? expandBox(pbx, Math.max(pour.clearance || 0, 5.0)) : null);
    }
    var poured = (board.poured_regions || []).slice().sort(function (a, b) { return compareStr(a.id, b.id); });
    for (var pdi = 0; pdi < poured.length; pdi += 1) {
      var pd = poured[pdi];
      var pdbx = pd.bounding_box || boundsOfPoints(pd.points);
      addObs(pd.id, "poured_region", pd.layer, pdbx ? expandBox(pdbx, 5.0) : null);
    }
    var fills = (board.fills || []).slice().sort(function (a, b) { return compareStr(a.id, b.id); });
    for (var fi = 0; fi < fills.length; fi += 1) {
      addObs(fills[fi].id, "fill", fills[fi].layer, fills[fi].bounding_box || boundsOfPoints(fills[fi].points));
    }
    var regions = (board.regions || []).slice().sort(function (a, b) { return compareStr(a.id, b.id); });
    for (var ri = 0; ri < regions.length; ri += 1) {
      addObs(regions[ri].id, "region", regions[ri].layer || "MultiLayer", regions[ri].bounding_box || boundsOfPoints(regions[ri].points));
    }
    for (var qi = 0; qi < opaques.length; qi += 1) {
      var q = opaques[qi];
      if (!q || (typeof q.layer !== "string" && typeof q.layer !== "number")) continue;
      var ql = canonLayer(q.layer);
      var qid = q.id !== undefined ? String(q.id) : ("opaque:" + qi);
      var isSilk = ql === "TopSilkscreen" || ql === "BottomSilkscreen";
      if (isSilk && q.kind === "string") {
        addObs(qid, "silkscreen", ql, silkTextBounds(q));
      } else if ((isCopperLayer(ql) || isSilk) && (q.kind === "line" || q.kind === "arc" || q.kind === "polyline")) {
        addObs(qid, isCopperLayer(ql) ? "opaque_copper" : "silkscreen", ql, opaqueBounds(q));
      }
    }

    function relevant(obs, layer) {
      if (layer === "TopSilkscreen" || layer === "BottomSilkscreen") {
        if (obs.kind === "pour" || obs.kind === "poured_region" || obs.kind === "track" || obs.kind === "opaque_copper") return false;
        if (obs.kind === "silkscreen") return obs.layer === layer;
        if (obs.kind === "pad" || obs.kind === "via") return obs.layer === "TopLayer" || obs.layer === "BottomLayer" || obs.layer === "MultiLayer";
        var copper = layer === "TopSilkscreen" ? "TopLayer" : "BottomLayer";
        return obs.layer === layer || obs.layer === copper || obs.layer === "MultiLayer";
      }
      if (!isCopperLayer(layer) || obs.kind === "silkscreen") return false;
      return obs.layer === layer || obs.layer === "MultiLayer" || (layer === "MultiLayer" && isCopperLayer(obs.layer));
    }

    function makeIndex(obsList, resCount) {
      return {
        config: cfg,
        loops: loops,
        getReservedCount: function () { return resCount; },
        fork: function () { return makeIndex(obsList.slice(), resCount); },
        checkBox: function (box, layer, allowedSet) {
          var targetLayer = canonLayer(layer);
          if (!loops.length) return { clear: false, reasons: ["BOARD_OUTLINE_UNAVAILABLE"] };
          if (!boxInsideBoard(box, loops, cfg.grid_eps_mil)) return { clear: false, reasons: ["OUTLINE_OR_CLEARANCE_COLLISION"] };
          var reasonSet = Object.create(null);
          for (var i = 0; i < obsList.length; i += 1) {
            var obs = obsList[i];
            if (!relevant(obs, targetLayer)) continue;
            if (obs.kind === "pad" && !obs.box) {
              reasonSet.KEEPOUT_OR_FILL_COLLISION = true;
              continue;
            }
            if (allowedSet && allowedSet[obs.id]) continue;
            if (obs.box && !boxesOverlap(box, obs.box)) continue;
            if (obs.kind === "pour" || obs.kind === "poured_region") reasonSet.POUR_COLLISION = true;
            else if (obs.kind === "fill" || obs.kind === "region" || obs.kind === "opaque_copper") reasonSet.KEEPOUT_OR_FILL_COLLISION = true;
            else reasonSet.FOREIGN_COPPER_COLLISION = true;
          }
          var list = Object.keys(reasonSet).sort();
          return { clear: list.length === 0, reasons: list };
        },
        checkSegmentBox: function (start, end, layer, width, allowedSet) {
          var w = width || cfg.track_width_mil;
          return this.checkBox(segmentBox(start, end, w / 2 + cfg.clearance_mil), layer, allowedSet);
        },
        reservePad: function (pad) {
          obsList.push({ id: pad.id, kind: "pad", layer: canonLayer(pad.layer), box: padBounds(pad, null) });
          if (String(pad.pad_type || "").toUpperCase() === "TEST") resCount += 1;
        },
        reserveTrack: function (trk) {
          obsList.push({ id: trk.id, kind: "track", layer: canonLayer(trk.layer), box: segmentBox(trk.start, trk.end, (trk.width || cfg.track_width_mil) / 2) });
        },
        reserveSilkscreen: function (id, box, layer) {
          obsList.push({ id: id, kind: "silkscreen", layer: canonLayer(layer || "TopSilkscreen"), box: box });
        }
      };
    }

    return makeIndex(obstacles, reservedTpCount);
  }

  var REGULATOR_VALUE_RE = /(?:LDO|DCDC|DC-DC|BUCK|BOOST|REGULATOR|1117|AMS1117|LM1117|ME6206|ME6211|ME6214|ME6217|XC6206|HE9073|RT9013|RT9193|HT7333|HT7533|AP2112|TP4056|TP4057|TC4056|LGS4056|ETA6003|ETA9740|IP5306|TPS54\d*|TPS62\d*|TPS63\d*|TPS7\d*|MP1584|MP2315|MP2359|MP1482|LM2596|LM2576|LM78\d+|LM79\d+|7805|7812|SY80\d+|SY81\d+|SY82\d+|SY83\d+|ETA34\d+|MT3608|MT2492|XL1509|XL4015|XL6009|SGM2019|SGM2036|LP5907|MIC5219|MCP1700|MCP1825|PW5100|PW2162|TLV755|TLV1117|SPX3819|BL8530|JW50\d+|RY83\d+)/i;
  var MCU_NON_REG_RE = /(?:STM32|ESP32|ESP8266|RP2040|CH32|GD32|NRF52|ATMEGA|ATTINY|PIC\d|MSP430|SAMD|LPC\d|FPGA|CPLD|MCU|CH340|CP210|FT232|FT2232|PL2303|W5500|LAN8720|MPU6050|BMP280|BME280|SHT3\d|SHT4\d|INA219|ADS1115|OLED|FLASH|W25Q|EEPROM|24C\d|SDCARD|MAX485|MAX3232)/i;
  var CONNECTOR_VALUE_RE = /(?:USB|TYPE[-_ ]?C|TYPEC|MICRO[-_ ]?USB|MINI[-_ ]?USB|USBC|DC[-_ ]?(?:JACK|IN|POWER)|DC005|PJ-?002|XT30|XT60|BARREL|PH2\.0|XH2\.54|JST[-_ ]?(?:PH|XH|SH|GH)|BATT?[-_ ]?CONN|电源插座)/i;
  var DIODE_VALUE_RE = /(?:DIODE|SCHOTTKY|ZENER|LED|1N4148|1N400\d|1N5819|SS14|SS24|SS34|SS54|B5819|BAT54|SMBJ|SMAJ|PESD|USBLC6|WS2812|SK6812|SK6805|APA102|MBR\d|B340|S1M|AO340\d|SI230\d)/i;
  var POLAR_CAP_RE = /(?:TANT|TANTALUM|ELECTRO|ELEC|ALUM|CAP[-_ ]?POL|CPOL|CAPAE|ECAP|CAP-TH_BD|CASE[-_ ]?[ABCD]|RADIAL|POLAR|D\d+(?:\.\d+)?X\d+|电解|钽)/i;
  var FINE_PITCH_RE = /(?:QFN|LQFP|TQFP|BGA|TSSOP|MSOP|DFN|WSON|ESP32|STM32|RP2040|CH32|GD32|NRF52)/i;
  var IC_PACKAGE_RE = /(?:^|[^A-Z0-9])(?:SOIC|SOP|SSOP|TSSOP|MSOP|QFN|LQFP|TQFP|BGA|SOT|DFN|WSON|DIP|TO-\d+|QFP)\d*(?:$|[^A-Z])/i;
  var NON_POWER_SIGNAL_RE = /^(?:SDA\d*|SCL\d*|TXD?\d*|RXD?\d*|UART\d*|USART\d*|SPI\d*|QSPI\d*|I2C\d*|I2S\d*|MOSI\d*|MISO\d*|S?CLK\d*|MCLK\d*|BCLK\d*|LRCLK\d*|SWD\d*|SWDIO\d*|SWCLK\d*|JTAG\d*|TMS\d*|TCK\d*|TDI\d*|TDO\d*|PWM\d*|TIM\d*|CH\d+|GPIO\d*|P[A-K]\d+|IO\d+|ADC\d*|DAC\d*|AIN\d*|AOUT\d*|INT\d*|IRQ\d*|RST\d*|RESET\d*|NRST\d*|EN\d*|ENABLE\d*|CE\d*|CS\d*|NSS\d*|KEY\d*|BTN\d*|CAN\d*|LIN\d*|ETH\d*|RMII\d*|MII\d*|FB\d*|COMP\d*|BOOT\d*|CC[12]|SBU[12]|DP\d*|DM\d*|D[+-]|DETECT\d*|SENSE\d*|DET\d*|STAT\d*|CHG\d*|PG\d*|PGOOD\d*)$/;
  var SIGNAL_SUFFIX_RE = /^(?:DETECT\d*|DET\d*|SENSE\d*|EN\d*|ENABLE\d*|PG\d*|PGOOD\d*|FAULT\d*|ALERT\d*|STAT\d*|TXD?\d*|RXD?\d*|SDA\d*|SCL\d*|SCK\d*|SCLK\d*|MISO\d*|MOSI\d*|CLK\d*|PWM\d*|SWDIO\d*|SWCLK\d*|IRQ\d*|INT\d*|RST\d*|RESET\d*|DP\d*|DM\d*|D[+-]|CC[12]|SBU[12])$/;

  function compareRefNatural(a, b) {
    var sa = String(a || "");
    var sb = String(b || "");
    var ma = /^([A-Za-z_]+)(\d+)(.*)$/.exec(sa);
    var mb = /^([A-Za-z_]+)(\d+)(.*)$/.exec(sb);
    if (ma && mb && ma[1].toUpperCase() === mb[1].toUpperCase()) {
      var diff = Number(ma[2]) - Number(mb[2]);
      if (diff !== 0) return diff;
      return compareStr(ma[3], mb[3]);
    }
    return compareStr(sa, sb);
  }

  function hasNegativeVoltage(name) {
    var upper = String(name || "").toUpperCase().trim();
    if (!upper) return false;
    return /(?:^|[^A-Z0-9.])-\s*\d+(?:\.\d+)?V?\d*|(?:^|[^A-Z0-9])(?:VEE|VSS|AVSS|DVSS|VNEG|NEG|V)-\s*\d+(?:\.\d+)?V?\d*|(?:^|[^A-Z0-9])(?:VEE|VNEG|NEG)_\d+(?:\.\d+)?V\d*\b|(?:^|[_-])N\d+(?:\.\d+)?V\d*\b/.test(upper);
  }

  function parseNominalVoltage(part) {
    var s = String(part || "").toUpperCase().trim().replace(/^\+/, "");
    var m1 = /^(\d+)V(\d+)$/.exec(s);
    if (m1) {
      var v1 = Number(m1[1] + "." + m1[2]);
      return (v1 > 0 && v1 <= 60) ? v1 : null;
    }
    var m2 = /^(\d+(?:\.\d+)?)V$/.exec(s);
    if (m2) {
      var v2 = Number(m2[1]);
      return (v2 > 0 && v2 <= 60) ? v2 : null;
    }
    var m3 = /^V(\d+)_(\d+)$/.exec(s);
    if (m3) {
      var v3 = Number(m3[1] + "." + m3[2]);
      return (v3 > 0 && v3 <= 60) ? v3 : null;
    }
    return null;
  }

  function extractRailVoltage(name) {
    if (hasNegativeVoltage(name)) return null;
    var upper = String(name || "").toUpperCase().trim();
    var vUnder = /(?:^|[^A-Z0-9])V(\d+)_(\d+)(?:$|[^A-Z0-9])/.exec(upper);
    if (vUnder) {
      var vu = parseNominalVoltage("V" + vUnder[1] + "_" + vUnder[2]);
      if (vu !== null) return vu;
    }
    var parts = upper.split(/[^A-Z0-9.+]+/).filter(Boolean);
    var extra = upper.match(/(?:\d+(?:\.\d+)?V\d*|\d+\.\d+V)/g) || [];
    var all = parts.concat(extra);
    for (var i = 0; i < all.length; i += 1) {
      var v = parseNominalVoltage(all[i]);
      if (v !== null) return v;
    }
    var compact = /^(?:VIN|VOUT|VBUS|VBAT|USB|SYS|VCC|VDD|PWR|DC|P|V)(\d+(?:\.\d+)?V\d*)$/.exec(upper);
    if (compact) return parseNominalVoltage(compact[1]);
    var vPrefix = /^V(\d+(?:\.\d+)?)(?:$|[_-](?:IN|OUT|F|BUS|SYS|PWR|MAIN|ISO|RAW|BAT|DC|REG)$)/.exec(upper);
    if (vPrefix) {
      var vp = Number(vPrefix[1]);
      if (vp > 0 && vp <= 60) return vp;
    }
    return null;
  }

  function isGroundName(name) {
    var u = String(name || "").toUpperCase().trim();
    if (!u || hasNegativeVoltage(u)) return false;
    return /^(?:[A-Z]?GND\d*|GND[A-Z0-9]?|GND[_-](?:POWER|PWR|SYS|ANA|ANALOG|DIG|DIGITAL|USB|BAT|BATT|REF|CHASSIS|EARTH|ISO|MAIN|IN|OUT|A|D|P|S|\d+)|(?:POWER|PWR|SYS|ANA|ANALOG|DIG|DIGITAL|USB|BAT|BATT|REF|CHASSIS|EARTH|ISO|MAIN|COM)[_-]GND\d*|EARTH|GROUND|0V|VSS|AVSS|DVSS)$/.test(u);
  }

  function looksLikeSignalNet(name) {
    var upper = String(name || "").toUpperCase().trim();
    if (!upper) return false;
    if (/^USB[_-]?(?:D[PM+-]|CC[12]|SBU[12]|ID|DET|DETECT)\b/.test(upper)) return true;
    var segs = upper.split(/[^A-Z0-9+]+/).filter(Boolean);
    if (!segs.length) return false;
    if (segs.length >= 2 && SIGNAL_SUFFIX_RE.test(segs[segs.length - 1])) return true;
    if (/^(?:VIN|VOUT|VCC|VDD|AVDD|DVDD|VBUS|VBAT|BAT|VSYS|SYS|VISO|PWR|POWER|LDO|BUCK|BOOST|DCDC|VREF|VCORE|VDDIO|VDDA|VDDD|VCCA|VCCB|V\d+|\+?\d+(?:\.\d+)?V\d*)$/.test(segs[0])) {
      return false;
    }
    if (segs.length >= 2 && /^\d+(?:\.\d+)?V\d*$/.test(segs[segs.length - 1]) &&
        /^(?:ETH|PHY|CORE|IO|ANA|DIG|PLL|RF|SRAM|DDR|USB|MEM|AUDIO|CAM|DISP|LCD|OLED)$/.test(segs[0])) {
      return false;
    }
    return NON_POWER_SIGNAL_RE.test(segs[0]);
  }

  function inferNetRole(name) {
    if (isGroundName(name)) return "ground";
    if (looksLikeSignalNet(name)) return "other";
    var upper = String(name || "").toUpperCase().trim();
    var norm = upper.replace(/[^A-Z0-9]/g, "");
    if (/^(?:VIN|VBUS|VBAT|BATT|BATIN|POWERIN|PWRIN|V5IN|5VIN|IN5V|5VUSB|V5USB|DCIN|USB5V|USBVBUS|USBPWR|USBIN|TYPEC5V|EXT5V|ADAPTER|V\d+IN)/.test(norm) ||
        /^BAT\+?$/.test(upper) || /^V[_-]?(?:IN|BUS|BAT)\b/.test(upper)) {
      return "input";
    }
    if (/^(?:VOUT|VCC|VDD|AVDD|DVDD|VSYS|VISO|SYS3V3|SYS5V|SYS1V8|SYS12V|PWR3V3|PWR5V|LDO|BUCK|BOOST|DCDC|VREF|VCORE|VDDIO|VDDA|VDDD|VCCA|VCCB|V3V3|V5V|V5V0|V1V8|V1V2|V2V5|V12V|P3V3|P5V|P5V0|P1V8|P12V)/.test(norm) ||
        /^SYS$/.test(upper) || extractRailVoltage(name) !== null || hasNegativeVoltage(name)) {
      return "output";
    }
    return "other";
  }

  function collectComponentMetas(board, rails) {
    var comps = Array.isArray(board && board.components) ? board.components : [];
    var pads = Array.isArray(board && board.pads) ? board.pads : [];
    var padById = Object.create(null);
    var padsByCompId = Object.create(null);
    for (var pi = 0; pi < pads.length; pi += 1) {
      var p = pads[pi];
      if (!p || !p.id) continue;
      padById[p.id] = p;
      if (p.component_id) {
        if (!padsByCompId[p.component_id]) padsByCompId[p.component_id] = [];
        padsByCompId[p.component_id].push(p.id);
      }
    }
    var railMap = Object.create(null);
    (Array.isArray(rails) ? rails : []).forEach(function (r) {
      if (r && r.net_name) railMap[r.net_name] = r;
    });

    var metas = [];
    for (var ci = 0; ci < comps.length; ci += 1) {
      var comp = comps[ci];
      if (!comp) continue;
      var cid = String(comp.id || comp.reference || ("comp-" + ci));
      var ref = String(comp.reference || cid).trim();
      var val = String(comp.value || "").trim();
      var fp = String(comp.footprint || "").trim();
      var idSet = Object.create(null);
      var rawIds = (Array.isArray(comp.pad_ids) ? comp.pad_ids : []).concat(padsByCompId[cid] || []);
      for (var ri = 0; ri < rawIds.length; ri += 1) {
        if (rawIds[ri]) idSet[String(rawIds[ri])] = true;
      }
      var padIds = Object.keys(idSet).sort(compareStr);
      var sx = 0, sy = 0, pCount = 0;
      var netSet = Object.create(null);
      for (var k = 0; k < padIds.length; k += 1) {
        var pd = padById[padIds[k]];
        if (!pd) continue;
        if (isFiniteNum(pd.x) && isFiniteNum(pd.y)) {
          sx += pd.x;
          sy += pd.y;
          pCount += 1;
        }
        if (pd.net) netSet[pd.net] = true;
      }
      var compNets = Object.keys(netSet).sort(compareStr);
      var powerRails = compNets.filter(function (n) { return !!railMap[n]; });
      var center = pCount > 0 ? snapGrid(sx / pCount, sy / pCount, 0.1) : [null, null];
      var refUpper = ref.toUpperCase();
      var desc = (val + " " + fp).toUpperCase();
      var hasDistinctRailPair = false;
      if (powerRails.length >= 2) {
        for (var a = 0; a < powerRails.length && !hasDistinctRailPair; a += 1) {
          for (var b = a + 1; b < powerRails.length && !hasDistinctRailPair; b += 1) {
            var ra = railMap[powerRails[a]];
            var rb = railMap[powerRails[b]];
            if (ra.role !== rb.role) {
              hasDistinctRailPair = true;
            } else if (isFiniteNum(ra.nominal_voltage_v) && isFiniteNum(rb.nominal_voltage_v) &&
                Math.abs(ra.nominal_voltage_v - rb.nominal_voltage_v) >= 0.3) {
              hasDistinctRailPair = true;
            }
          }
        }
      }
      var isReg = REGULATOR_VALUE_RE.test(desc) ||
        (/^(?:U|VR|REG)\d+/.test(refUpper) && !MCU_NON_REG_RE.test(desc) &&
         padIds.length > 0 && padIds.length <= 12 && hasDistinctRailPair);
      var touchesInputRail = powerRails.some(function (n) { return railMap[n] && railMap[n].role === "input"; });
      metas.push({
        component_id: cid,
        ref: ref,
        refUpper: refUpper,
        value: val,
        footprint: fp,
        desc: desc,
        pad_ids: padIds,
        x: center[0],
        y: center[1],
        nets: compNets,
        power_rails: powerRails,
        is_regulator: isReg,
        touches_input_rail: touchesInputRail
      });
    }
    return metas;
  }

  function classifyWatchlistComponent(meta) {
    var refUpper = meta.refUpper;
    var desc = meta.desc;
    if (meta.is_regulator) {
      return {
        category: "regulator",
        category_label: "稳压芯片",
        risk: "high",
        order: 0,
        tip: "稳压芯片方向极易焊反或引脚连锡！核对 1 脚圆点/缺口/大散热焊盘朝向与板子丝印一致；焊完先用放大镜查相邻脚有无锡桥，再测输入与输出对地阻值。"
      };
    }
    if (/^(?:D|LED|TVS|ESD|VD|DZ|CR)\d+$/.test(refUpper) || refUpper === "LED" || DIODE_VALUE_RE.test(desc)) {
      var isLed = /(?:LED|WS2812|SK6812|SK6805|APA102)/i.test(refUpper + " " + desc);
      var isMos = /^Q\d+/.test(refUpper) || /(?:AO340\d|SI230\d|MOSFET)/i.test(desc);
      return {
        category: "diode_led",
        category_label: isMos ? "防反/开关 MOS 管" : "二极管 / LED",
        risk: "high",
        order: 2,
        tip: isMos
          ? "MOS 管（如 SOT-23 封装）3 个脚功能各不相同，焊反或错位会导致供电直通或不出电！核对 1 脚朝向与丝印缺口一致，焊完查相邻脚无连锡。"
          : (isLed
            ? "LED 有正负极，焊反不会亮甚至损坏！认准贴片 LED 背面绿色箭头/T字标记或本体缺角（通常指向负极 K），与板子丝印竖杠/缺口对齐。"
            : "二极管/保护器件有方向，焊反会导致不通电或电源直接短路！认准本体一端白色/银色横杠（负极 K），必须对准 PCB 丝印的竖杠或三角形尖端。")
      };
    }
    var looksLikeIc = /^(?:U|IC)\d+/.test(refUpper) || MCU_NON_REG_RE.test(desc) || IC_PACKAGE_RE.test(meta.footprint || "");
    if (!looksLikeIc && (CONNECTOR_VALUE_RE.test(desc) ||
        (/^(?:J|CN|P|USB|CON)\d*/.test(refUpper) &&
         (/(?:USB|TYPE|DC|PWR|POWER|BAT|JACK|PH2\.0|XH2\.54)/i.test(desc) || meta.touches_input_rail)))) {
      var isUsb = /(?:USB|TYPE[-_ ]?C|TYPEC|USBC)/i.test(desc) || /^USB/i.test(refUpper);
      return {
        category: "connector",
        category_label: "USB / 供电接口",
        risk: "high",
        order: 1,
        tip: isUsb
          ? "USB/Type-C 引脚非常密，是复刻板短路重灾区！建议涂助焊剂拖焊，焊完用手机微距放大检查 VBUS 与 GND 脚之间有没有连锡，外壳固定脚也要吃满锡。"
          : "供电接口请核对正负极防反插方向，大焊盘需充分加热让焊锡浸润，焊完先断电测输入电源对地阻值再插电。"
      };
    }
    if (/^(?:EC|CE|CT|CP)\d+/.test(refUpper) ||
        (/^C\d+/.test(refUpper) && POLAR_CAP_RE.test(desc))) {
      return {
        category: "capacitor",
        category_label: "极性电容",
        risk: "high",
        order: 3,
        tip: "极性电容焊反通电会冒烟甚至鼓包炸裂！注意区分：钽电容有横杠的一端是【正极 +】，铝电解电容有黑色/色带阴影的一端是【负极 -】，请核对板子丝印的 + 号！"
      };
    }
    var isIcComp = /^(?:U|IC)\d+/.test(refUpper) ||
      (!/^(?:J|CN|P|CON|SW|KEY|BTN|HDR|CONN)\d*/.test(refUpper) && IC_PACKAGE_RE.test(meta.footprint || "") && meta.pad_ids.length >= 8);
    if (isIcComp) {
      var finePitch = FINE_PITCH_RE.test(desc) || meta.pad_ids.length >= 16;
      return {
        category: "ic",
        category_label: "主控 / 芯片",
        risk: finePitch ? "high" : "medium",
        order: 4,
        tip: finePitch
          ? "主控/密脚芯片，焊前务必对齐 1 脚圆点/斜角与 PCB 丝印！建议先点焊对角两脚固定，涂助焊剂拖焊，最后逐脚检查有无虚焊或连锡。"
          : "集成芯片有方向要求！焊前请核对本体 1 脚圆点或半圆缺口与板子丝印完全一致，焊反通电容易烧毁芯片。"
      };
    }
    return null;
  }

  function buildSolderingWatchlist(board, spec) {
    var rails = spec && Array.isArray(spec.rails) ? spec.rails : null;
    if (!rails) {
      rails = [];
      var nets = Array.isArray(board && board.nets) ? board.nets : [];
      for (var i = 0; i < nets.length; i += 1) {
        var r = inferNetRole(nets[i].name);
        if (r === "input" || r === "output") {
          rails.push({ net_name: nets[i].name, role: r, nominal_voltage_v: extractRailVoltage(nets[i].name) });
        }
      }
    }
    var metas = collectComponentMetas(board, rails);
    var items = [];
    for (var mi = 0; mi < metas.length; mi += 1) {
      var meta = metas[mi];
      var cls = classifyWatchlistComponent(meta);
      if (!cls) continue;
      items.push({
        component_id: meta.component_id,
        ref: meta.ref,
        value: meta.value,
        footprint: meta.footprint,
        category: cls.category,
        category_label: cls.category_label,
        risk: cls.risk,
        tip: cls.tip,
        pad_ids: meta.pad_ids,
        x: meta.x,
        y: meta.y,
        nets: meta.nets,
        _order: cls.order
      });
    }
    items.sort(function (a, b) {
      if (a._order !== b._order) return a._order - b._order;
      return compareRefNatural(a.ref, b.ref);
    });
    return items.map(function (it) {
      return {
        component_id: it.component_id,
        ref: it.ref,
        value: it.value,
        footprint: it.footprint,
        category: it.category,
        category_label: it.category_label,
        risk: it.risk,
        tip: it.tip,
        pad_ids: it.pad_ids,
        x: it.x,
        y: it.y,
        nets: it.nets
      };
    });
  }

  var MCU_CORE_RE = /(?:ESP32|ESP8266|STM32|RP2040|RP2350|CH32|GD32|NRF52|NRF53|ATMEGA|ATTINY|SAMD\d|LPC\d|MSP430|PIC\d|FPGA|CPLD|MCU|WROOM|WROVER)/i;
  var CHARGER_RE = /(?:TP4056|TP4057|TC4056|LGS4056|BQ24\d|BQ25\d|ETA6003|ETA9740|IP5306|MCP73831|CN3791|CHARG)/i;
  var USB_UART_RE = /(?:CH340|CH341|CH343|CP210|FT232|FT2232|PL2303|USBLC6)/i;
  var ETH_MOD_RE = /(?:W5500|W5100|LAN8720|ENC28J60|DP83848|KSZ8081|RJ45|J1B1211)/i;
  var RS485_CAN_RE = /(?:ADM2587|MAX485|SP3485|SP485|SN65HVD|SIT3088|TJA1050|TJA1051|MCP2551|MCP2515|SM712|RS485|CAN)/i;
  var SENSOR_MOD_RE = /(?:SHT3\d|SHT4\d|BME280|BMP280|AHT20|DHT\d|MPU6050|ICM20\d|LSM6|BMI\d|INA219|INA226|ADS1115|BH1750|VL53|DS18B20|OLED|SSD1306|SH1106|SENSOR|温湿度|传感器)/i;

  function buildBringupPlan(board, spec) {
    var rails = (spec && Array.isArray(spec.rails)) ? spec.rails : [];
    var grounds = (spec && Array.isArray(spec.grounds)) ? spec.grounds : [];
    var metas = collectComponentMetas(board, rails);
    var allNetNames = (board && Array.isArray(board.nets) ? board.nets : []).map(function (n) { return n.name; });
    var railSet = Object.create(null);
    var gndSet = Object.create(null);
    rails.forEach(function (r) { railSet[r.net_name] = r; });
    grounds.forEach(function (g) { gndSet[g] = true; });

    function isPassiveOrSupport(m) {
      return /^(?:R|C|L|FB|F|D|Q|Y|X|SW|KEY|BTN|LED|PWR|CHG|TP)\d*/.test(m.refUpper) ||
        /^(?:BOOT|EN|RST|RESET)$/.test(m.refUpper);
    }

    function metaNetsNonGnd(m) {
      return (m.nets || []).filter(function (n) { return !gndSet[n]; });
    }

    // 1. 识别核心器件归属：电源（输入/稳压） / 充放电 / MCU 核心 / 烧录串口 / 各功能外围模块
    var assigned = Object.create(null); // component_id -> bucketId
    var buckets = {
      power: { refs: [], pad_ids: [], metas: [], nets: Object.create(null) },
      mcu: { refs: [], pad_ids: [], metas: [], nets: Object.create(null) },
      mod_charger: { title: "锂电池充放电与供电切换模块", icon: "🔋", refs: [], pad_ids: [], metas: [], nets: Object.create(null), checks: [] },
      mod_usb_uart: { title: "USB 转串口 / 烧录通信模块", icon: "🔌", refs: [], pad_ids: [], metas: [], nets: Object.create(null), checks: [] },
      mod_i2c_sensor: { title: "I2C / 传感器子模块", icon: "🌡️", refs: [], pad_ids: [], metas: [], nets: Object.create(null), checks: [] },
      mod_eth: { title: "以太网通信模块", icon: "🌐", refs: [], pad_ids: [], metas: [], nets: Object.create(null), checks: [] },
      mod_bus: { title: "RS485 / CAN 工业总线模块", icon: "📡", refs: [], pad_ids: [], metas: [], nets: Object.create(null), checks: [] },
      mod_ui: { title: "指示灯 / 交互显示与接口模块", icon: "💡", refs: [], pad_ids: [], metas: [], nets: Object.create(null), checks: [] },
      mod_other: { title: "其他扩展功能模块", icon: "🧩", refs: [], pad_ids: [], metas: [], nets: Object.create(null), checks: [] }
    };

    function addToBucket(bKey, m) {
      if (!m || !m.component_id || assigned[m.component_id]) return;
      assigned[m.component_id] = bKey;
      var b = buckets[bKey];
      b.refs.push(m.ref);
      b.metas.push(m);
      for (var i = 0; i < m.pad_ids.length; i += 1) b.pad_ids.push(m.pad_ids[i]);
      metaNetsNonGnd(m).forEach(function (n) { b.nets[n] = true; });
    }

    // 第一轮：先归类有明确功能的核心芯片与接口
    for (var i = 0; i < metas.length; i += 1) {
      var m = metas[i];
      var desc = m.desc;
      var nStr = m.nets.join(" ");
      var hasPowerOnlyNet = m.nets.length > 0 && m.nets.every(function (n) {
        return !!railSet[n] || !!gndSet[n] || /^(?:SW|FB|BST|BOOT_BUCK|COMP|VREF|SS|PG|EN_BUCK)/i.test(n);
      });

      if (CHARGER_RE.test(desc) || (/^(?:J|CN|P)\d*/.test(m.refUpper) && m.nets.some(function (n) { return /^(?:BAT|VBAT|BATT)\+?$/i.test(n); }))) {
        addToBucket("mod_charger", m);
      } else if (m.is_regulator ||
          (/^(?:D|TVS|ESD|F)\d*/.test(m.refUpper) && hasPowerOnlyNet) ||
          (/^(?:USBC|USB|DC|PWR|POWER|J|CN)\d*/.test(m.refUpper) && (CONNECTOR_VALUE_RE.test(desc) || m.touches_input_rail) && !ETH_MOD_RE.test(desc) && !/\bJTAG\b/i.test(nStr))) {
        addToBucket("power", m);
      } else if (MCU_CORE_RE.test(desc)) {
        addToBucket("mcu", m);
      } else if (USB_UART_RE.test(desc)) {
        addToBucket("mod_usb_uart", m);
      } else if (ETH_MOD_RE.test(desc) || /\bETH_(?:TX|RX|RD|TD|CS|RST|1V2)/i.test(nStr)) {
        addToBucket("mod_eth", m);
      } else if (RS485_CAN_RE.test(desc) || /\b(?:RS485|CAN_[HL]|GND_ISO|VISO)\b/i.test(nStr)) {
        addToBucket("mod_bus", m);
      } else if (SENSOR_MOD_RE.test(desc) || (/^(?:U|IC)\d+/.test(m.refUpper) && /\b(?:SCL|SDA)\b/i.test(nStr))) {
        addToBucket("mod_i2c_sensor", m);
      } else if (/^(?:BOOT|EN|RST|RESET)$/i.test(m.refUpper) || (/^(?:SW|KEY|BTN)\d*/.test(m.refUpper) && /\b(?:BOOT|IO0|EN|RST|RESET|NRST)\b/i.test(nStr))) {
        addToBucket("mcu", m);
      } else if (/^(?:Y|X|XTAL)\d+/.test(m.refUpper)) {
        addToBucket("mcu", m);
      } else if (/^(?:CHG)$/i.test(m.refUpper) || (/\b(?:CHRG|STDBY|BAT|VBAT)\b/i.test(nStr) && /^(?:Q|LED|D)\d*/.test(m.refUpper))) {
        addToBucket("mod_charger", m);
      } else if (/^(?:PWR|LED)\d*/.test(m.refUpper) || /LED/i.test(m.footprint) || /ENCODER|PHOTO|STRIP/i.test(m.refUpper + " " + nStr)) {
        addToBucket("mod_ui", m);
      } else if (!isPassiveOrSupport(m)) {
        if (/^(?:J|CN|P)\d*/.test(m.refUpper) && /\b(?:JTAG|SWD|SWDIO|SWCLK|UART|TXD?|RXD?)\b/i.test(nStr)) {
          addToBucket("mcu", m);
        } else {
          addToBucket("mod_other", m);
        }
      }
    }

    // 第二轮：将配套的电阻/电容/电感/二极管按共享特征网络（非全局电源/地）自动吸附到对应模块，实现“焊这一块时整批配套件一起亮出”
    var bucketOrder = ["power", "mod_charger", "mod_eth", "mod_bus", "mod_usb_uart", "mod_i2c_sensor", "mcu", "mod_ui", "mod_other"];
    for (var pi = 0; pi < metas.length; pi += 1) {
      var pm = metas[pi];
      if (assigned[pm.component_id]) continue;
      var sigNets = metaNetsNonGnd(pm).filter(function (n) { return !railSet[n]; });
      var matchedBucket = null;
      if (sigNets.length) {
        for (var bi = 0; bi < bucketOrder.length && !matchedBucket; bi += 1) {
          var bk = bucketOrder[bi];
          var bNets = buckets[bk].nets;
          for (var si = 0; si < sigNets.length; si += 1) {
            if (bNets[sigNets[si]]) { matchedBucket = bk; break; }
          }
        }
      }
      if (!matchedBucket) {
        // 纯挂在电源和地之间的滤波/退耦电容、保险丝、电感归入电源阶段
        var touchesRail = pm.power_rails.length > 0;
        if (touchesRail && /^(?:C|EC|CE|L|FB|F|D|Q)\d*/.test(pm.refUpper)) {
          matchedBucket = "power";
        } else if (touchesRail && /^(?:R)\d*/.test(pm.refUpper) && pm.nets.some(function (n) { return /^(?:CC[12]|FB|SW|BOOT_BUCK|PROG|EN)/i.test(n); })) {
          matchedBucket = "power";
        }
      }
      if (matchedBucket) addToBucket(matchedBucket, pm);
    }

    // 整理排序去重工具
    function uniqSorted(arr) {
      var m = Object.create(null);
      var out = [];
      for (var k = 0; k < arr.length; k += 1) {
        if (arr[k] && !m[arr[k]]) { m[arr[k]] = true; out.push(arr[k]); }
      }
      return out.sort(compareRefNatural);
    }
    function uniqIds(arr) {
      var m = Object.create(null);
      var out = [];
      for (var k = 0; k < arr.length; k += 1) {
        if (arr[k] && !m[arr[k]]) { m[arr[k]] = true; out.push(arr[k]); }
      }
      return out;
    }

    // 收集关键信号测点帮助（例如 EN / SCL / SDA / UART / SW_BUCK）
    function findNetsMatching(re) {
      return allNetNames.filter(function (n) { return re.test(n); }).slice(0, 4);
    }
    function probeSummary(netName) {
      var pr = pickProbeForNet(board, netName);
      return { net_name: netName, label: pr.label, pad_ids: pr.pad_ids, x: pr.x, y: pr.y };
    }

    var steps = [];
    // Step 0: 空板体检（焊前检查）
    steps.push({
      step_id: "stage_bare_pcb",
      phase_index: 0,
      phase_tag: "阶段 0 · 焊前空板体检",
      title: "拿到空板先测 30 秒，排除板厂微短路再动烙铁",
      gate_type: "manual",
      requires_power: false,
      component_refs: [],
      pad_ids: [],
      rail_names: rails.map(function (r) { return r.net_name; }),
      solder_order_tip: "在还没焊任何元件前，用万用表蜂鸣档/电阻档测一遍主电源和地线，确认空板本身无短路，并核对丝印方向标记。",
      test_checks: [
        { id: "bare_visual", label: "肉眼检查空板：焊盘无连桥/翘铜，芯片第 1 脚圆点、二极管竖杠、电容 + 号丝印清晰" },
        { id: "bare_short", label: "空板断电测主电源与地线之间电阻：必须为 OL（无穷大 / 不响），排除了板子本身瑕疵再开焊" },
        { id: "bare_tools", label: "准备好恒温烙铁/助焊剂、可调电源（先限流 100–200mA）或带过流保护的 USB 线，电源保持关闭" }
      ],
      probe_hints: [],
      fail_tip: "若空板阶段电源和地就导通（接近 0Ω），说明 PCB 制板或铺铜桥接有瑕疵，切勿继续焊接元件！"
    });

    // Step 1: DC-DC / LDO 电源系统（核心门禁）
    var pwrRefs = uniqSorted(buckets.power.refs);
    var pwrRailNames = rails.map(function (r) { return r.net_name; });
    var hasBuck = allNetNames.some(function (n) { return /(?:SW_?BUCK|FB_?BUCK|BOOT_?BUCK|\bSW\b)/i.test(n); }) ||
      buckets.power.metas.some(function (m) { return /(?:BUCK|LMR|TPS54|TPS62|MP1584|MP23|SY80|SY81|LM2596|XL4015|XL1509|DCDC|DC-DC)/i.test(m.desc); });
    var pwrChecks = [
      { id: "pwr_solder", label: "只焊输入接口（USB/DC座）、保护二极管/保险丝、DC-DC/LDO 稳压芯片及配套电感/滤波电容（先不焊 MCU 和传感器！）" },
      { id: "pwr_cold_short", label: "【断电测短路】拔掉电源，测所有电源轨对地阻值均通过安全红线（>50Ω 或显示 OL），下方断电安全锁变绿" },
      { id: "pwr_hot_volt", label: "【限流上电查电压】限流 100–200mA 上电（轻摸稳压芯片无发烫），测得各路供电（如 5V / 3.3V）均在正常误差内" }
    ];
    if (hasBuck) {
      pwrChecks.push({ id: "pwr_buck_extra", label: "【DC-DC 专项】重点确认功率电感未虚焊、自举电容（BOOT）与反馈分压电阻（FB）阻值无焊错，空载电流应平稳且芯片不烫手" });
    }
    steps.push({
      step_id: "stage_power",
      phase_index: 1,
      phase_tag: "阶段 1 · DC-DC / LDO 电源系统",
      title: hasBuck ? "先焊并验证 DC-DC 降压与稳压电源（不通过绝不焊主控！）" : "先焊并验证供电接口与 LDO 稳压电源（不通过绝不焊主控！）",
      gate_type: "power_verified",
      requires_power: true,
      component_refs: pwrRefs,
      pad_ids: uniqIds(buckets.power.pad_ids),
      rail_names: pwrRailNames,
      solder_order_tip: "焊接原则：先矮后高、先贴片阻容再焊稳压芯片，最后焊 USB/DC 大接口。电源未测出稳定电压前，严禁焊接昂贵的主控芯片！",
      test_checks: pwrChecks,
      probe_hints: pwrRailNames.slice(0, 4).map(probeSummary),
      fail_tip: "若上电触发限流或无输出：立即断电！优先查稳压芯片方向/连锡、输入防反二极管极性、反馈电阻阻值与滤波电容是否焊反。"
    });

    // Step 2: MCU 最小系统与烧录（若板卡检测到 MCU / 下载口）
    var mcuRefs = uniqSorted(buckets.mcu.refs);
    var usbUartRefs = uniqSorted(buckets.mod_usb_uart.refs);
    var enNets = findNetsMatching(/^(?:EN|NRST|RST|RESET|MCU_RST)$/i);
    var bootNets = findNetsMatching(/^(?:BOOT\d*|IO0|GPIO0)$/i);
    var debugNets = findNetsMatching(/^(?:SWDIO|SWCLK|JTAG_TCK|JTAG_TMS|UART0?_TX|UART0?_RX|UART_TXD|UART_RXD|USB_DP|USB_DN)$/i);
    var mcuCombinedRefs = uniqSorted(mcuRefs.concat(usbUartRefs));
    var mcuCombinedPads = uniqIds(buckets.mcu.pad_ids.concat(buckets.mod_usb_uart.pad_ids));
    if (mcuCombinedRefs.length > 0) {
      var mcuProbeNets = enNets.concat(bootNets).concat(debugNets).slice(0, 4);
      var mcuChecks = [
        { id: "mcu_solder", label: "确认阶段 1 电源全部正常后，再焊主控芯片" + (mcuRefs.length ? ("（" + mcuRefs.slice(0, 5).join("、") + "）") : "") + (usbUartRefs.length ? ("、USB 转串口/保护芯片（" + usbUartRefs.slice(0, 3).join("、") + "）") : "") + "及晶振/复位/BOOT 按键" },
        { id: "mcu_res_recheck", label: "【增量防短路复测】焊完 MCU 先别插电！复测 3.3V 对地阻值仍 >50Ω（排除主控细脚连锡把 3.3V 拉短路）" },
        { id: "mcu_en_boot", label: "【上电查最小系统】限流上电：3.3V 电压不跌落、芯片微温不烫手" + (enNets.length ? ("；测复位/使能脚 " + enNets.join("/") + " 应为高电平（≈3.3V）") : "") + (bootNets.length ? ("；" + bootNets.join("/") + " 默认高电平、按住按键变低") : "") },
        { id: "mcu_flash", label: "【联机与点灯验证】插 USB 或接调试器（" + (debugNets.length ? debugNets.slice(0, 3).join("/") : "串口/SWD") + "）：电脑能识别端口/芯片 ID，成功烧录最小测试固件（点灯或串口打印）" }
      ];
      steps.push({
        step_id: "stage_mcu",
        phase_index: 2,
        phase_tag: "阶段 2 · MCU 最小系统与烧录",
        title: "焊接主控芯片与下载电路，确认能正常上电并烧录固件",
        gate_type: "manual_after_power",
        requires_power: true,
        component_refs: mcuCombinedRefs,
        pad_ids: mcuCombinedPads,
        rail_names: rails.filter(function (r) { return /3V3|3\.3|1V8|VDD|VCC/i.test(r.net_name); }).map(function (r) { return r.net_name; }),
        solder_order_tip: "密脚 QFN/LQFP 或模组芯片先对齐 1 脚圆点/天线方向，点焊对角固定后再拖焊；焊完必须先断电复测 3.3V 对地阻值再通电！",
        test_checks: mcuChecks,
        probe_hints: mcuProbeNets.map(probeSummary),
        fail_tip: "若焊完 MCU 后 3.3V 突然短路或掉压：100% 是刚焊的 MCU/串口芯片连锡或方向焊反，无需回头怀疑阶段 1 电源！若识别不到串口，查 USB D+/D-、CH340 供电、EN 上拉与 BOOT 引脚电平。"
      });
    }

    // Step 3+: 各功能子模块分批焊接与自检
    var moduleDefs = [
      {
        key: "mod_charger",
        buildChecks: function (b) {
          var chgNets = findNetsMatching(/^(?:BAT|VBAT|SYS|CHRG_DET|STDBY_DET|PROG)$/i);
          return [
            { id: "solder", label: "焊接电池座、充电管理芯片及防反接 MOS/指示灯（" + uniqSorted(b.refs).slice(0, 6).join("、") + "），先不要插锂电池！" },
            { id: "cold", label: "【增量复测】断电复测 BAT 与 5V/SYS 对地不短路（>50Ω）" },
            { id: "hot", label: "【空载测充电输出】仅插 USB 5V（不接电池），测 BAT 端电压约 4.1–4.2V（或充电灯按规格指示）；确认无发热后再接入锂电池复核充电电流与防反切换" }
          ].concat(chgNets.length ? [{ id: "nets", label: "重点关注测试节点：" + chgNets.join("、") }] : []);
        },
        probeRe: /^(?:BAT|VBAT|SYS|CHRG_DET|PROG)$/i,
        failTip: "若接电池发烫或无输出：立即拔电池！重点查电池座正负极顺序（PH2.0 极易红黑线反序）、AO3401/防反 MOS 方向及充电芯片散热焊盘连锡。"
      },
      {
        key: "mod_i2c_sensor",
        buildChecks: function (b) {
          var i2cNets = findNetsMatching(/^(?:SCL\d*|SDA\d*|I2C\d*_(?:SCL|SDA))$/i);
          return [
            { id: "solder", label: "焊接传感器及配套上拉电阻/退耦电容（" + uniqSorted(b.refs).slice(0, 6).join("、") + "），注意 DFN/QFN 传感器风枪温度勿过高且不可进助焊剂到感测孔" },
            { id: "cold", label: "【增量复测】断电复测 3.3V 及 " + (i2cNets.length ? i2cNets.join("/") : "SCL/SDA") + " 对地阻值正常，确认无焊锡把信号脚拉到地" },
            { id: "hot", label: "【通电静态电平 + 扫描地址】上电测 " + (i2cNets.length ? i2cNets.join("、") : "SCL/SDA") + " 空闲电压应被上拉至 ≈3.3V；MCU 跑 I2C Scanner 能稳定扫到器件地址并读出合理数据" }
          ];
        },
        probeRe: /^(?:SCL\d*|SDA\d*|I2C\d*_(?:SCL|SDA))$/i,
        failTip: "若 I2C 扫不到地址：先测 SCL/SDA 空闲是否为 3.3V（若为 0V 查上拉电阻漏焊或传感器引脚连锡接地；若为 3.3V 仍无响应查传感器虚焊或地址脚配置）。"
      },
      {
        key: "mod_eth",
        buildChecks: function (b) {
          var ethNets = findNetsMatching(/^(?:ETH_1V2|3V3A|ETH_RST|ETH_CS|ETH_INT)$/i);
          return [
            { id: "solder", label: "焊接以太网控制器、晶振及 RJ45 网口（" + uniqSorted(b.refs).slice(0, 6).join("、") + "）" },
            { id: "cold", label: "【增量复测】断电复测 3.3V / 3V3A" + (allNetNames.indexOf("ETH_1V2") >= 0 ? " / ETH_1V2" : "") + " 对地阻值无短路" },
            { id: "hot", label: "【供电与链路验证】上电测以太网内部稳压（如 ETH_1V2 ≈ 1.2V、3V3A ≈ 3.3V），插网线观察 RJ45 Link/Act 灯亮起，MCU 能通过 SPI 读到芯片版本号" }
          ].concat(ethNets.length ? [{ id: "nets", label: "重点关注测试节点：" + ethNets.join("、") }] : []);
        },
        probeRe: /^(?:ETH_1V2|3V3A|ETH_RST|ETH_CS)$/i,
        failTip: "若读不到 W5500/PHY 版本或网口不亮：先查 25MHz 晶振与内部 1.2V 稳压电容（TOCAP/ETH_1V2），再查 SPI 片选与复位脚电平。"
      },
      {
        key: "mod_bus",
        buildChecks: function (b) {
          var busNets = findNetsMatching(/^(?:VISO|GND_ISO|RS485_A|RS485_B|RS485_DE|CAN_H|CAN_L)$/i);
          return [
            { id: "solder", label: "焊接 RS485/CAN 收发器、TVS 保护管及端子（" + uniqSorted(b.refs).slice(0, 6).join("、") + "）" },
            { id: "cold", label: "【隔离与总线防短路】断电测隔离电源 VISO 对隔离地 GND_ISO 不短路，且主地 GND 与隔离地 GND_ISO 保持电气隔离（OL）" },
            { id: "hot", label: "【通电静态与回环测试】上电测 VISO 电压正常，测总线空闲差分电压（A-B 符合偏置预期），接上位机/USB 转 485 完成收发回环验证" }
          ].concat(busNets.length ? [{ id: "nets", label: "重点关注测试节点：" + busNets.join("、") }] : []);
        },
        probeRe: /^(?:VISO|RS485_A|RS485_B|RS485_DE|CAN_H|CAN_L)$/i,
        failTip: "若收发乱码或不通：核对 A/B 线序、DE/RE 方向控制脚电平与终端匹配电阻，隔离型芯片重点确认隔离侧电源 VISO 已建立。"
      },
      {
        key: "mod_ui",
        buildChecks: function (b) {
          return [
            { id: "solder", label: "焊接状态 LED、限流电阻、按键/编码器等交互件（" + uniqSorted(b.refs).slice(0, 8).join("、") + "），核对 LED 极性" },
            { id: "cold", label: "【增量复测】用万用表二极管档轻点 LED 两端可微亮验证方向无反；复测主电源对地无新增短路" },
            { id: "hot", label: "【功能联动验证】上电确认电源指示灯亮起，运行固件逐个测试状态灯、按键与编码器响应" }
          ];
        },
        probeRe: /^(?:LED_|LEDA_|KEY|BTN|ENCODER)/i,
        failTip: "LED 不亮九成是正负极焊反或限流电阻虚焊；若按按键无反应，用万用表通断档测按键按下时引脚是否导通。"
      },
      {
        key: "mod_other",
        buildChecks: function (b) {
          return [
            { id: "solder", label: "焊接该扩展模块器件（" + uniqSorted(b.refs).slice(0, 8).join("、") + "）" },
            { id: "cold", label: "【增量复测】焊完先断电复测主电源对地阻值仍 >50Ω，确认未引入短路" },
            { id: "hot", label: "【通电功能验证】限流上电复核主电源电压不跌落、器件不发烫，再运行对应驱动测试功能" }
          ];
        },
        probeRe: /^$/,
        failTip: "每焊完一个扩展模块立刻断电复测电源对地阻值，一旦异常只需检查本模块刚焊的几颗器件，避免整板返工！"
      }
    ];

    var modIdx = 0;
    for (var md = 0; md < moduleDefs.length; md += 1) {
      var def = moduleDefs[md];
      var b = buckets[def.key];
      if (!b || !b.refs.length) continue;
      // 若 USB 转串口已并入 MCU 阶段，不再单独重复列一张空卡
      if (def.key === "mod_usb_uart" && mcuCombinedRefs.length > 0) continue;
      modIdx += 1;
      var pNets = def.probeRe ? findNetsMatching(def.probeRe).slice(0, 3) : [];
      steps.push({
        step_id: "stage_" + def.key,
        phase_index: 3,
        module_index: modIdx,
        phase_tag: "阶段 3." + modIdx + " · 功能模块测试",
        title: b.icon + " " + b.title,
        gate_type: "manual_after_power",
        requires_power: true,
        component_refs: uniqSorted(b.refs),
        pad_ids: uniqIds(b.pad_ids),
        rail_names: Object.keys(b.nets).filter(function (n) { return !!railSet[n]; }),
        solder_order_tip: "分模块焊接铁律：每次只焊当前这 1 个模块 → 断电复测电源阻值 → 限流上电验证本模块功能 → 通过后再焊下一个模块！",
        test_checks: def.buildChecks(b),
        probe_hints: pNets.map(probeSummary),
        fail_tip: def.failTip
      });
    }

    // Step 4: 整板联合烤机与收尾
    steps.push({
      step_id: "stage_final_soak",
      phase_index: 4,
      phase_tag: "阶段 4 · 整板联合验证与收尾",
      title: "全部模块就位后复查整机电流、温升与长稳运行",
      gate_type: "manual_after_power",
      requires_power: true,
      component_refs: [],
      pad_ids: [],
      rail_names: pwrRailNames,
      solder_order_tip: "全部模块分别通过后，合体跑全功能固件，把隐藏的电源功率不足或热耦合问题在桌面阶段提前暴露。",
      test_checks: [
        { id: "soak_wash", label: "用洗板水/酒精清理残留助焊剂（特别是密脚芯片、晶振、高阻传感器周围），吹干后再上电" },
        { id: "soak_current", label: "观察整机满载电流与各路电压：电源无明显跌落，稳压芯片/电感/主控手摸温热不烫手（持续运行 5–10 分钟）" },
        { id: "soak_all", label: "同时运行通信、传感器、指示灯等全部功能，确认无互相干扰或偶发重启，导出本检查单留档" }
      ],
      probe_hints: [],
      fail_tip: "若单个模块都正常、合体后重启或掉压：通常是输入电源电流裕量不足、LDO 过热保护或大电流负载启动冲击导致，重点查总电流与输出退耦电容。"
    });

    return {
      total_steps: steps.length,
      module_count: modIdx,
      steps: steps
    };
  }

  function inferBringupSpec(board) {
    var nets = Array.isArray(board && board.nets) ? board.nets : [];
    var grounds = [];
    var groundMap = Object.create(null);
    for (var i = 0; i < nets.length; i += 1) {
      if (isGroundName(nets[i].name) && !groundMap[nets[i].name]) {
        groundMap[nets[i].name] = true;
        grounds.push(nets[i].name);
      }
    }
    var defaultGnd = grounds.length === 1 ? grounds[0] : null;
    var rails = [];
    var unresolved = [];
    for (var j = 0; j < nets.length; j += 1) {
      var nName = nets[j].name;
      if (groundMap[nName]) continue;
      var role = inferNetRole(nName);
      if (role !== "input" && role !== "output") continue;
      var voltage = extractRailVoltage(nName);
      rails.push({
        net_name: nName,
        role: role,
        nominal_voltage_v: voltage,
        tolerance_pct: 5.0,
        min_gnd_resistance_ohm: 50.0,
        ground_net: defaultGnd,
        included: true
      });
      if (voltage === null) {
        var vReason = hasNegativeVoltage(nName)
          ? ("检测到可能的负电源网络 " + nName + "，请人工核对电压")
          : (/^VBUS\b/i.test(nName)
            ? ("检测到 USB 供电线 " + nName + "，普通 USB 一般为 5V（若用 PD 快充请按实际填写）")
            : (/^(?:VBAT|BATT?)\b/i.test(nName)
              ? ("检测到电池供电线 " + nName + "，单节锂电池常见 3.7–4.2V，请按实际电池电压填写")
              : ("无法从网络名 " + nName + " 推断标称电压，请手动填写")));
        unresolved.push({
          field: nName + ".nominal_voltage_v",
          blocking: false,
          reason: vReason
        });
      }
      if (grounds.length > 1) {
        unresolved.push({
          field: nName + ".ground_net",
          blocking: true,
          reason: "存在多个地网络，请为 " + nName + " 显式选择参考地"
        });
      }
    }
    var watchlist = buildSolderingWatchlist(board, { rails: rails, grounds: grounds });
    var inputRefs = [];
    var regRefs = [];
    var ctrlRefs = [];
    for (var wi = 0; wi < watchlist.length; wi += 1) {
      var item = watchlist[wi];
      if (item.category === "connector") inputRefs.push(item.ref);
      else if (item.category === "regulator") regRefs.push(item.ref);
      else if (item.category === "ic") ctrlRefs.push(item.ref);
    }
    var stages = [
      {
        stage_id: "power_input",
        label: "阶段 1 · 输入接口与保护",
        net_names: rails.filter(function (r) { return r.role === "input"; }).map(function (r) { return r.net_name; }),
        component_refs: inputRefs
      },
      {
        stage_id: "regulators",
        label: "阶段 2 · 稳压器件与电源轨",
        net_names: rails.filter(function (r) { return r.role === "output"; }).map(function (r) { return r.net_name; }),
        component_refs: regRefs
      },
      {
        stage_id: "control_feedback",
        label: "阶段 3 · 外围与控制电路",
        net_names: [],
        component_refs: ctrlRefs
      }
    ];
    var specObj = {
      board_name: (board && board.board_name) || "PCB",
      pcb_uuid: (board && board.pcb_uuid) || "",
      grounds: grounds,
      rails: rails,
      stages: stages,
      soldering_watchlist: watchlist,
      unresolved: unresolved,
      default_resistance_note: "断电最小对地阻值默认 50Ω 参考值，请按板卡实际情况核对后再确认。"
    };
    specObj.bringup_plan = buildBringupPlan(board, specObj);
    return specObj;
  }

  function trackAnchors(board, netName, cfg) {
    var anchors = [];
    var tracks = (board.tracks || []).slice().sort(function (a, b) { return compareStr(a.id, b.id); });
    for (var i = 0; i < tracks.length; i += 1) {
      var trk = tracks[i];
      if (trk.net !== netName || canonLayer(trk.layer) !== "TopLayer") continue;
      var dx = trk.end[0] - trk.start[0];
      var dy = trk.end[1] - trk.start[1];
      var len = Math.hypot(dx, dy);
      if (len === 0) continue;
      var perp = [-dy / len, dx / len];
      var dirs = [perp, [-perp[0], -perp[1]]].concat(AXES);
      var rawPts = [
        trk.start,
        trk.end,
        [(trk.start[0] + trk.end[0]) / 2, (trk.start[1] + trk.end[1]) / 2]
      ];
      var seen = Object.create(null);
      for (var p = 0; p < rawPts.length; p += 1) {
        var sp = snapGrid(rawPts[p][0], rawPts[p][1], cfg.grid_mil);
        var key = sp[0] + "," + sp[1];
        if (seen[key]) continue;
        seen[key] = true;
        var t = ((sp[0] - trk.start[0]) * dx + (sp[1] - trk.start[1]) * dy) / (len * len);
        t = Math.max(0, Math.min(1, t));
        var dist = Math.hypot(sp[0] - trk.start[0] - t * dx, sp[1] - trk.start[1] - t * dy);
        if (dist <= (trk.width || cfg.track_width_mil) / 2 + 0.01) {
          anchors.push({ object_id: trk.id, collection: "tracks", pos: sp, dirs: dirs, owner_id: null });
        }
      }
    }
    return anchors;
  }

  function findSilkscreen(index, x, y, labelIndex) {
    var cfg = index.config;
    for (var d = 0; d < cfg.silk_distances_mil.length; d += 1) {
      var dist = cfg.silk_distances_mil[d];
      for (var a = 0; a < AXES.length; a += 1) {
        var pos = snapGrid(x + AXES[a][0] * dist, y + AXES[a][1] * dist, cfg.grid_mil);
        var box = centeredBox(pos[0], pos[1], cfg.silk_box_half_w_mil, cfg.silk_box_half_h_mil);
        if (index.checkBox(box, "TopSilkscreen").clear) {
          return { text: "TP" + labelIndex, layer: "TopSilkscreen", x: pos[0], y: pos[1], height: cfg.silk_height_mil };
        }
      }
    }
    return null;
  }

  function primaryReason(codes) {
    var order = [
      "PARTIAL_SNAPSHOT",
      "UNROUTED_NET_HAS_RATLINES",
      "BOARD_OUTLINE_UNAVAILABLE",
      "POUR_COLLISION",
      "KEEPOUT_OR_FILL_COLLISION",
      "FOREIGN_COPPER_COLLISION",
      "OUTLINE_OR_CLEARANCE_COLLISION",
      "SILKSCREEN_COLLISION",
      "NO_ANCHOR_AVAILABLE",
      "NO_SAFE_SITE",
      "STRATEGY_DISABLED_OR_NOT_ALLOWED"
    ];
    for (var i = 0; i < order.length; i += 1) {
      if (codes.indexOf(order[i]) >= 0) return order[i];
    }
    return codes[0] || "NO_SAFE_SITE";
  }

  function fnv1aHex(str, seed) {
    var h = (seed >>> 0) || 2166136261;
    for (var i = 0; i < str.length; i += 1) {
      h ^= str.charCodeAt(i);
      h = Math.imul(h, 16777619) >>> 0;
    }
    return ("00000000" + h.toString(16)).slice(-8);
  }

  function computeBoardFingerprint(board) {
    if (!board || typeof board !== "object") return "";
    function numKey(v) {
      return isFiniteNum(v) ? (Math.round(v * 1000) / 1000) : 0;
    }
    function boxKey(b) {
      return Array.isArray(b) && b.length === 4 ? b.map(numKey).join(",") : "";
    }
    function ptsKey(pts) {
      if (!Array.isArray(pts) || !pts.length) return "";
      return pts.map(function (pt) {
        var p = ptFrom(pt);
        return p ? (numKey(p[0]) + "," + numKey(p[1])) : "";
      }).filter(Boolean).join(";");
    }
    var parts = ["pcb:" + String(board.pcb_uuid || "")];
    var pads = (board.pads || []).slice().sort(function (a, b) { return compareStr(a.id, b.id); });
    for (var pi = 0; pi < pads.length; pi += 1) {
      var p = pads[pi];
      parts.push("P:" + p.id + "|" + (p.number || "") + "|" + (p.net || "") + "|" + (p.component_id || "") + "|" +
        canonLayer(p.layer) + "|" + numKey(p.x) + "," + numKey(p.y) + "|" +
        numKey(p.width) + "x" + numKey(p.height) + "|r" + numKey(p.rotation) +
        "|h" + numKey(p.hole_diameter) + "|" + String(p.shape || "") + "|" +
        (p.pad_type || "") + "|e" + (p.exposed ? 1 : 0));
    }
    var tracks = (board.tracks || []).slice().sort(function (a, b) { return compareStr(a.id, b.id); });
    for (var ti = 0; ti < tracks.length; ti += 1) {
      var t = tracks[ti];
      parts.push("T:" + t.id + "|" + (t.net || "") + "|" + canonLayer(t.layer) + "|" +
        numKey(t.start && t.start[0]) + "," + numKey(t.start && t.start[1]) + "-" +
        numKey(t.end && t.end[0]) + "," + numKey(t.end && t.end[1]) + "|" + numKey(t.width));
    }
    var vias = (board.vias || []).slice().sort(function (a, b) { return compareStr(a.id, b.id); });
    for (var vi = 0; vi < vias.length; vi += 1) {
      var v = vias[vi];
      parts.push("V:" + v.id + "|" + (v.net || "") + "|" + numKey(v.x) + "," + numKey(v.y) + "|" +
        numKey(v.diameter) + "|h" + numKey(v.hole_diameter));
    }
    var pours = (board.pours || []).slice().sort(function (a, b) { return compareStr(a.id, b.id); });
    for (var pri = 0; pri < pours.length; pri += 1) {
      var pr = pours[pri];
      parts.push("PR:" + pr.id + "|" + (pr.net || "") + "|" + canonLayer(pr.layer) + "|c" + numKey(pr.clearance) +
        "|" + boxKey(pr.bounding_box) + "|" + ptsKey(pr.points));
    }
    var poured = (board.poured_regions || []).slice().sort(function (a, b) { return compareStr(a.id, b.id); });
    for (var pdi = 0; pdi < poured.length; pdi += 1) {
      var pd = poured[pdi];
      parts.push("PD:" + pd.id + "|" + (pd.pour_id || "") + "|" + (pd.net || "") + "|" + canonLayer(pd.layer) +
        "|" + boxKey(pd.bounding_box) + "|" + ptsKey(pd.points));
    }
    var fills = (board.fills || []).slice().sort(function (a, b) { return compareStr(a.id, b.id); });
    for (var fi = 0; fi < fills.length; fi += 1) {
      var fl = fills[fi];
      var flClr = (fl.clearance === null || fl.clearance === undefined) ? "null" : numKey(fl.clearance);
      parts.push("F:" + fl.id + "|" + (fl.net || "") + "|" + canonLayer(fl.layer) + "|c" + flClr + "|" +
        boxKey(fl.bounding_box) + "|" + ptsKey(fl.points));
    }
    var regions = (board.regions || []).slice().sort(function (a, b) { return compareStr(a.id, b.id); });
    for (var ri = 0; ri < regions.length; ri += 1) {
      var rg = regions[ri];
      var rgClr = (rg.clearance === null || rg.clearance === undefined) ? "null" : numKey(rg.clearance);
      parts.push("R:" + rg.id + "|" + (rg.net || "") + "|" + canonLayer(rg.layer) + "|c" + rgClr + "|" +
        boxKey(rg.bounding_box) + "|" + ptsKey(rg.points));
    }
    var rats = (board.ratlines || []).map(function (r) { return String(r && r.net || ""); }).sort(compareStr);
    parts.push("RL:" + rats.join(","));
    var opaques = (board.opaque_records || []).filter(function (q) {
      if (!q) return false;
      if (q.kind === "pad_polygon") return true;
      var ql = canonLayer(q.layer);
      return ql === "BoardOutline" || ql === "TopSilkscreen" || ql === "BottomSilkscreen" || isCopperLayer(ql);
    }).map(function (q) {
      var ql = canonLayer(q.layer);
      if (q.kind === "pad_polygon") {
        return String(q.id || "") + "|pad_polygon|" + ql + "|" + (q.unavailable ? "u1" : "u0") +
          "|" + boxKey(q.bounding_box) + "|" + ptsKey(q.vertices);
      }
      if (q.kind === "string") {
        var stW = (q.width === null || q.width === undefined) ? "null" : numKey(q.width);
        return String(q.id || "") + "|string|" + ql + "|" + numKey(q.x) + "," + numKey(q.y) +
          "|fs" + numKey(q.font_size) + "|w" + stW + "|r" + numKey(q.rotation) + "|" + String(q.text || "");
      }
      var paths = recordPaths(q);
      var pathTxt = paths.map(ptsKey).join("/");
      return String(q.id || "") + "|" + String(q.kind || "") + "|" + ql + "|w" + numKey(q.width) +
        "|a" + numKey(q.ArcAngle) + "|" + boxKey(opaqueBounds(q)) + "|" + pathTxt;
    }).sort(compareStr);
    parts.push("OQ:" + opaques.join(";"));
    var canonical = parts.join("\n");
    return fnv1aHex(canonical, 2166136261) + fnv1aHex(canonical, 33554467) + "-" + parts.length;
  }

  function planDft(board, options) {
    var opts = options || {};
    var allowLevels = Array.isArray(opts.allowLevels) && opts.allowLevels.length ? opts.allowLevels : ["L0", "L1", "L3", "L4"];
    var allowMap = Object.create(null);
    for (var ai = 0; ai < allowLevels.length; ai += 1) allowMap[allowLevels[ai]] = true;
    var preferReuse = opts.preferReuse !== false;
    var cfg = Object.assign({}, DEFAULT_CFG, opts.config || {});
    var index = buildGeometryIndex(board, cfg);
    var allNetNames = (board.nets || []).map(function (n) { return n.name; }).sort(compareStr);

    var targetNets = allNetNames;
    if (Array.isArray(opts.nets) && opts.nets.length) {
      var wanted = Object.create(null);
      for (var wi = 0; wi < opts.nets.length; wi += 1) wanted[opts.nets[wi]] = true;
      targetNets = allNetNames.filter(function (n) { return !!wanted[n]; });
    } else if (opts.onlyPowerRails) {
      var inferred = inferBringupSpec(board);
      var railSet = Object.create(null);
      inferred.rails.forEach(function (r) { railSet[r.net_name] = true; });
      inferred.grounds.forEach(function (g) { railSet[g] = true; });
      targetNets = allNetNames.filter(function (n) { return !!railSet[n]; });
    }

    var ratlineNetMap = Object.create(null);
    (board.ratlines || []).forEach(function (r) { if (r && r.net) ratlineNetMap[r.net] = true; });

    var levelOrder = preferReuse ? ["L0", "L1", "L3", "L4"] : ["L3", "L4", "L0", "L1"];
    var decisions = [];
    var refusals = [];
    var plannedTps = [];
    var plannedTracks = [];
    var plannedSilk = [];
    var seq = 0;

    for (var ni = 0; ni < targetNets.length; ni += 1) {
      var netName = targetNets[ni];
      var chosen = null;
      var detailSet = Object.create(null);

      for (var li = 0; li < levelOrder.length && !chosen; li += 1) {
        var lvl = levelOrder[li];
        if (!allowMap[lvl]) continue;

        if (lvl === "L0") {
          var tps = (board.testpoints || []).filter(function (tp) { return tp.net === netName; })
            .sort(function (a, b) { return compareStr(a.id, b.id); });
          if (tps.length) {
            chosen = {
              net_name: netName,
              level: "L0",
              action: "reuse_l0",
              layer: tps[0].layer,
              x: tps[0].x,
              y: tps[0].y,
              target_ids: [tps[0].pad_id],
              write_item: null,
              zh_summary: "复用已有原生 TEST 测试点 (" + tps[0].x.toFixed(1) + ", " + tps[0].y.toFixed(1) + " mil)"
            };
          } else {
            detailSet.NO_ANCHOR_AVAILABLE = true;
          }
        } else if (lvl === "L1") {
          var exposedPads = (board.pads || []).filter(function (p) {
            return p.net === netName && String(p.pad_type || "").toUpperCase() !== "TEST" &&
              p.exposed === true && ((p.hole_diameter || 0) > 0 || Math.max(p.width || 0, p.height || 0) >= cfg.min_exposed_pad_size_mil);
          }).sort(function (a, b) {
            var ha = (a.hole_diameter || 0) > 0 ? 1 : 0;
            var hb = (b.hole_diameter || 0) > 0 ? 1 : 0;
            if (ha !== hb) return hb - ha;
            var areaDiff = (b.width * b.height) - (a.width * a.height);
            return areaDiff !== 0 ? areaDiff : compareStr(a.id, b.id);
          });
          if (exposedPads.length) {
            var ep = exposedPads[0];
            chosen = {
              net_name: netName,
              level: "L1",
              action: "reuse_l1",
              layer: ep.layer,
              x: ep.x,
              y: ep.y,
              target_ids: [ep.id],
              write_item: null,
              zh_summary: "复用裸露可达焊盘 #" + (ep.number || ep.id) + " (" + ep.x.toFixed(1) + ", " + ep.y.toFixed(1) + " mil)"
            };
          } else {
            detailSet.NO_ANCHOR_AVAILABLE = true;
          }
        } else if (lvl === "L3" || lvl === "L4") {
          if (board.completeness && board.completeness !== "full") {
            detailSet.PARTIAL_SNAPSHOT = true;
            continue;
          }
          if (ratlineNetMap[netName]) {
            detailSet.UNROUTED_NET_HAS_RATLINES = true;
            continue;
          }
          if (!index.loops.length) {
            detailSet.BOARD_OUTLINE_UNAVAILABLE = true;
            continue;
          }
          var tAnchors = trackAnchors(board, netName, cfg);
          if (lvl === "L3") {
            if (!tAnchors.length) {
              detailSet.NO_ANCHOR_AVAILABLE = true;
              continue;
            }
            for (var tai = 0; tai < tAnchors.length; tai += 1) {
              var ta = tAnchors[tai];
              var allowObj = Object.create(null);
              allowObj[ta.object_id] = true;
              var box = centeredBox(ta.pos[0], ta.pos[1], cfg.pad_diameter_mil / 2 + cfg.clearance_mil);
              var chk = index.checkBox(box, "TopLayer", allowObj);
              chk.reasons.forEach(function (r) { detailSet[r] = true; });
              if (!chk.clear) continue;
              seq += 1;
              var tpItem = {
                id: "plan-tp-" + seq,
                net: netName,
                layer: "TopLayer",
                x: ta.pos[0],
                y: ta.pos[1],
                pad_diameter_mil: cfg.pad_diameter_mil
              };
              index.reservePad({
                id: tpItem.id, net: netName, layer: "TopLayer", x: tpItem.x, y: tpItem.y,
                width: cfg.pad_diameter_mil, height: cfg.pad_diameter_mil, shape: "ROUND", pad_type: "TEST"
              });
              plannedTps.push(tpItem);
              chosen = {
                net_name: netName,
                level: "L3",
                action: "add_l3",
                layer: "TopLayer",
                x: tpItem.x,
                y: tpItem.y,
                target_ids: [ta.object_id],
                write_item: { testpoint: tpItem, track: null, silkscreen: null },
                zh_summary: "拟在顶层走线上补 1 个原生 SMD TEST (" + tpItem.x.toFixed(1) + ", " + tpItem.y.toFixed(1) + " mil)"
              };
              break;
            }
            if (!chosen) detailSet.NO_SAFE_SITE = true;
          } else {
            var pAnchors = (board.pads || []).filter(function (p) {
              var pl = canonLayer(p.layer);
              return p.net === netName && (pl === "TopLayer" || pl === "MultiLayer");
            }).sort(function (a, b) { return compareStr(a.id, b.id); }).map(function (p) {
              return { object_id: p.id, collection: "pads", pos: [p.x, p.y], dirs: AXES, owner_id: p.component_id || null };
            });
            var allAnchors = tAnchors.concat(pAnchors);
            if (!allAnchors.length) {
              detailSet.NO_ANCHOR_AVAILABLE = true;
              continue;
            }
            for (var ai4 = 0; ai4 < allAnchors.length && !chosen; ai4 += 1) {
              var anc = allAnchors[ai4];
              var lengths = anc.collection === "pads" ? cfg.pad_anchor_stub_lengths_mil : cfg.stub_lengths_mil;
              for (var lni = 0; lni < lengths.length && !chosen; lni += 1) {
                var stubLen = lengths[lni];
                for (var di = 0; di < anc.dirs.length && !chosen; di += 1) {
                  var endPt = snapGrid(anc.pos[0] + anc.dirs[di][0] * stubLen, anc.pos[1] + anc.dirs[di][1] * stubLen, cfg.grid_mil);
                  var padChk = index.checkBox(centeredBox(endPt[0], endPt[1], cfg.pad_diameter_mil / 2 + cfg.clearance_mil), "TopLayer");
                  var allow4 = Object.create(null);
                  allow4[anc.object_id] = true;
                  if (anc.owner_id) allow4[anc.owner_id] = true;
                  var trkChk = index.checkSegmentBox(anc.pos, endPt, "TopLayer", cfg.track_width_mil, allow4);
                  padChk.reasons.forEach(function (r) { detailSet[r] = true; });
                  trkChk.reasons.forEach(function (r) { detailSet[r] = true; });
                  if (!padChk.clear || !trkChk.clear) continue;

                  var forkIdx = index.fork();
                  var tmpId = "plan-tp-" + (seq + 1);
                  forkIdx.reservePad({
                    id: tmpId, net: netName, layer: "TopLayer", x: endPt[0], y: endPt[1],
                    width: cfg.pad_diameter_mil, height: cfg.pad_diameter_mil, shape: "ROUND", pad_type: "TEST"
                  });
                  forkIdx.reserveTrack({ id: tmpId + "-stub", net: netName, layer: "TopLayer", start: anc.pos, end: endPt, width: cfg.track_width_mil });

                  var silk = null;
                  if (cfg.require_silkscreen) {
                    var labelNo = (board.testpoints ? board.testpoints.length : 0) + index.getReservedCount() + 1;
                    silk = findSilkscreen(forkIdx, endPt[0], endPt[1], labelNo);
                    if (!silk) {
                      detailSet.SILKSCREEN_COLLISION = true;
                      continue;
                    }
                  }
                  seq += 1;
                  var tp4 = { id: "plan-tp-" + seq, net: netName, layer: "TopLayer", x: endPt[0], y: endPt[1], pad_diameter_mil: cfg.pad_diameter_mil };
                  var trk4 = { id: tp4.id + "-stub", net: netName, layer: "TopLayer", start: anc.pos, end: endPt, width: cfg.track_width_mil };
                  index.reservePad({
                    id: tp4.id, net: netName, layer: "TopLayer", x: tp4.x, y: tp4.y,
                    width: cfg.pad_diameter_mil, height: cfg.pad_diameter_mil, shape: "ROUND", pad_type: "TEST"
                  });
                  index.reserveTrack(trk4);
                  if (silk) {
                    silk.id = tp4.id + "-silk";
                    index.reserveSilkscreen(silk.id, centeredBox(silk.x, silk.y, cfg.silk_box_half_w_mil, cfg.silk_box_half_h_mil), "TopSilkscreen");
                    plannedSilk.push(silk);
                  }
                  plannedTps.push(tp4);
                  plannedTracks.push(trk4);
                  chosen = {
                    net_name: netName,
                    level: "L4",
                    action: "add_l4",
                    layer: "TopLayer",
                    x: tp4.x,
                    y: tp4.y,
                    target_ids: [anc.object_id],
                    write_item: { testpoint: tp4, track: trk4, silkscreen: silk },
                    zh_summary: "拟引出短支路补原生 TEST" + (silk ? (" + 丝印 " + silk.text) : "") + " (" + tp4.x.toFixed(1) + ", " + tp4.y.toFixed(1) + " mil)"
                  };
                }
              }
            }
            if (!chosen) detailSet.NO_SAFE_SITE = true;
          }
        }
      }

      if (chosen) {
        decisions.push(chosen);
      } else {
        var details = Object.keys(detailSet).sort();
        if (!details.length) details = ["STRATEGY_DISABLED_OR_NOT_ALLOWED"];
        var mainCode = primaryReason(details);
        refusals.push({
          net_name: netName,
          reason_code: mainCode,
          detail_codes: details,
          zh_reason: REASON_ZH[mainCode] || ("安全拒写：" + mainCode)
        });
      }
    }

    var reuseCount = decisions.filter(function (d) { return d.action === "reuse_l0" || d.action === "reuse_l1"; }).length;
    var writeCount = decisions.length - reuseCount;
    var boardUuid = board.pcb_uuid || "";
    var snapshotFp = computeBoardFingerprint(board);
    return {
      board_name: board.board_name || "PCB",
      pcb_uuid: boardUuid,
      snapshot_fingerprint: snapshotFp,
      summary: {
        total_nets: targetNets.length,
        reuse_count: reuseCount,
        write_count: writeCount,
        refused_count: refusals.length
      },
      decisions: decisions,
      refusals: refusals,
      write_plan: {
        pcb_uuid: boardUuid,
        snapshot_fingerprint: snapshotFp,
        pad_diameter_mil: cfg.pad_diameter_mil,
        testpoints: plannedTps,
        tracks: plannedTracks,
        silkscreen: plannedSilk
      }
    };
  }

  function convertToBaseUnit(value, unit, kind) {
    if (!isFiniteNum(value)) return null;
    var u = String(unit || "").trim();
    if (kind === "resistance") {
      if (value < 0) return null;
      if (u === "ohm" || u === "Ω" || u === "ohms" || u === "") return value;
      if (u === "kohm" || u === "kΩ" || u === "kOhm") return value * 1000;
      if (u === "Mohm" || u === "MΩ" || u === "MOhm") return value * 1000000;
      return null;
    }
    if (kind === "voltage") {
      if (u === "V" || u === "v" || u === "") return value;
      if (u === "mV" || u === "mv") return value * 0.001;
      return null;
    }
    return null;
  }

  function pickProbeForNet(board, netName) {
    var compById = Object.create(null);
    (board && board.components ? board.components : []).forEach(function (c) { compById[c.id] = c; });
    function padDesc(p, prefix) {
      var comp = p.component_id ? compById[p.component_id] : null;
      var ref = comp && comp.reference ? (comp.reference + " 第" + (p.number || "?") + "脚") : ("焊盘 #" + (p.number || p.id));
      return prefix + "（" + ref + "）";
    }
    var tps = (board && board.testpoints ? board.testpoints : []).filter(function (tp) { return tp.net === netName; });
    if (tps.length) return { pad_ids: [tps[0].pad_id], x: tps[0].x, y: tps[0].y, label: "专用测试焊盘" };
    function rankPad(p) {
      var hasComp = p.component_id && compById[p.component_id] && compById[p.component_id].reference ? 1 : 0;
      var area = (isFiniteNum(p.width) ? p.width : 0) * (isFiniteNum(p.height) ? p.height : 0);
      var isThroughHole = p.hole_diameter && p.hole_diameter > 0 ? 1 : 0;
      var ref = hasComp ? String(compById[p.component_id].reference || "").toUpperCase() : "";
      var preferRef = /^(?:J|P|CN|USB|C|R|D|F|TP|H)\d*/.test(ref) ? 1 : 0;
      return hasComp * 100000 + preferRef * 20000 + isThroughHole * 5000 + Math.min(area, 15000);
    }
    var pads = (board && board.pads ? board.pads : []).filter(function (p) { return p.net === netName && p.exposed === true; });
    if (pads.length) {
      pads.sort(function (a, b) { return rankPad(b) - rankPad(a) || compareStr(a.id, b.id); });
      return { pad_ids: [pads[0].id], x: pads[0].x, y: pads[0].y, label: padDesc(pads[0], "好戳的裸露焊盘") };
    }
    var anyPads = (board && board.pads ? board.pads : []).filter(function (p) { return p.net === netName; });
    if (anyPads.length) {
      anyPads.sort(function (a, b) { return rankPad(b) - rankPad(a) || compareStr(a.id, b.id); });
      return { pad_ids: [anyPads[0].id], x: anyPads[0].x, y: anyPads[0].y, label: padDesc(anyPads[0], "焊盘") };
    }
    return { pad_ids: [], x: null, y: null, label: "网络 " + netName };
  }

  function isUpstreamRailPair(upRail, downRail, isBoost) {
    if (!upRail || !downRail || upRail.net_name === downRail.net_name) return false;
    if (upRail.role === "input" && downRail.role === "output") return true;
    if (upRail.role === "output" && downRail.role === "input") return false;
    var uv = positiveNumOrNull(upRail.nominal_voltage_v);
    var dv = positiveNumOrNull(downRail.nominal_voltage_v);
    if (uv !== null && dv !== null) {
      return isBoost ? (uv < dv - 0.2) : (uv > dv + 0.2);
    }
    return false;
  }

  function buildPowerTopology(board, rails, grounds) {
    var metas = collectComponentMetas(board, rails);
    var railMap = Object.create(null);
    var gndSet = Object.create(null);
    var directComps = Object.create(null);
    var upstreamMap = Object.create(null);
    (Array.isArray(grounds) ? grounds : []).forEach(function (g) { gndSet[g] = true; });
    rails.forEach(function (r) {
      railMap[r.net_name] = r;
      directComps[r.net_name] = [];
      upstreamMap[r.net_name] = [];
    });

    var inductors = [];
    for (var mi = 0; mi < metas.length; mi += 1) {
      var m = metas[mi];
      var cls = classifyWatchlistComponent(m);
      m._cls = cls;
      if (/^(?:L|FB)\d+/.test(m.refUpper)) inductors.push(m);
      for (var ri = 0; ri < m.power_rails.length; ri += 1) {
        var rName = m.power_rails[ri];
        if (cls || /^(?:F|FB|L|Q)\d+/.test(m.refUpper)) {
          directComps[rName].push({
            component_id: m.component_id,
            ref: m.ref,
            value: m.value,
            footprint: m.footprint,
            category: cls ? cls.category : "series",
            role: m.is_regulator ? "regulator" : (cls ? cls.category : "series"),
            pad_ids: m.pad_ids,
            x: m.x,
            y: m.y,
            _order: cls ? cls.order : 5
          });
        }
      }
    }
    Object.keys(directComps).forEach(function (rn) {
      directComps[rn].sort(function (a, b) {
        return a._order !== b._order ? a._order - b._order : compareRefNatural(a.ref, b.ref);
      });
    });

    function addLink(downNet, upNet, comp, kind) {
      var list = upstreamMap[downNet];
      if (!list) return;
      for (var i = 0; i < list.length; i += 1) {
        if (list[i].upstream_net === upNet && list[i].ref === comp.ref) return;
      }
      list.push({
        upstream_net: upNet,
        kind: kind,
        ref: comp.ref,
        value: comp.value,
        footprint: comp.footprint,
        pad_ids: comp.pad_ids,
        x: comp.x,
        y: comp.y
      });
    }

    for (var ci = 0; ci < metas.length; ci += 1) {
      var mc = metas[ci];
      var isSeries = /^(?:D|F|FB|L|Q)\d+/.test(mc.refUpper);
      if (!mc.is_regulator && !isSeries) continue;
      var isBoost = /BOOST|MT3608|XL6009|SX1308/i.test(mc.desc);
      var kind = mc.is_regulator ? "regulator" : "series";
      if (mc.power_rails.length >= 2) {
        for (var a = 0; a < mc.power_rails.length; a += 1) {
          for (var b = 0; b < mc.power_rails.length; b += 1) {
            if (a === b) continue;
            var upN = mc.power_rails[a];
            var dnN = mc.power_rails[b];
            if (isUpstreamRailPair(railMap[upN], railMap[dnN], isBoost)) {
              addLink(dnN, upN, mc, kind);
            }
          }
        }
      }
      // 1-hop DC-DC inductor bridge: Regulator(upRail -> SW) + Inductor(SW -> downRail)
      if (mc.is_regulator && mc.power_rails.length >= 1) {
        var midNets = mc.nets.filter(function (n) { return !railMap[n] && !gndSet[n] && !isGroundName(n); });
        for (var mni = 0; mni < midNets.length; mni += 1) {
          var mid = midNets[mni];
          for (var li = 0; li < inductors.length; li += 1) {
            var ind = inductors[li];
            if (ind.nets.indexOf(mid) < 0) continue;
            for (var ir = 0; ir < ind.power_rails.length; ir += 1) {
              var outN = ind.power_rails[ir];
              for (var ur = 0; ur < mc.power_rails.length; ur += 1) {
                var inN = mc.power_rails[ur];
                if (isUpstreamRailPair(railMap[inN], railMap[outN], isBoost)) {
                  addLink(outN, inN, mc, "regulator");
                }
              }
            }
          }
        }
      }
    }

    Object.keys(upstreamMap).forEach(function (dn) {
      upstreamMap[dn].sort(function (a, b) {
        if (a.kind !== b.kind) return a.kind === "regulator" ? -1 : 1;
        var nc = compareStr(a.upstream_net, b.upstream_net);
        return nc !== 0 ? nc : compareRefNatural(a.ref, b.ref);
      });
    });
    return { directComps: directComps, upstreamMap: upstreamMap };
  }

  function formatCompLabel(c) {
    return c.value ? (c.ref + "（" + c.value + "）") : c.ref;
  }

  function buildFixHints(rail, status, measuredOhm, measuredV, nominalV, diagCtx) {
    var ctx = diagCtx || {};
    var linkedRegs = Array.isArray(ctx.linkedRegs) ? ctx.linkedRegs : [];
    var directComps = Array.isArray(ctx.directComps) ? ctx.directComps : [];
    var regNames = linkedRegs.map(formatCompLabel).join("、");
    var firstRegRef = linkedRegs.length ? linkedRegs[0].ref : "";

    if (status === "confirmed") {
      var shortTargets = directComps.slice(0, 5).map(formatCompLabel).join("、");
      return [
        "千万别通电！电源线 " + rail.net_name + " 和地线之间可能连锡短路了。",
        shortTargets
          ? ("用放大镜重点检查连在 " + rail.net_name + " 上的元件：" + shortTargets + "，看芯片/接口相邻引脚间有没有锡珠连在一起。")
          : "用放大镜重点检查：电源接口、芯片相邻引脚之间有没有锡珠连在一起。",
        "检查极性元件（贴片二极管、钽电容/电解电容、稳压芯片）有没有焊反方向。",
        "排查并重新处理焊点后，再测一次阻值，超过阈值再通电。"
      ];
    }
    if (status === "suspect") {
      if (isFiniteNum(measuredV) && measuredV < 0) {
        var gndRef = rail.ground_net || "GND";
        return [
          "读到负电压（实测 " + measuredV.toFixed(2) + " V）大概率是红黑表笔接反了！请把红表笔戳 " + rail.net_name + "、黑表笔按住 " + gndRef + " 再测一次。",
          "如果确认表笔没接反仍显示负压，请立即断电！检查输入电源线/电池正负极有没有接反，或极性元件是否焊反。"
        ];
      }
      if (rail.role === "input") {
        var inComps = directComps.filter(function (c) {
          return c.category === "connector" || c.category === "diode_led" || c.category === "series";
        }).slice(0, 4).map(formatCompLabel).join("、");
        return [
          "输入电源 " + rail.net_name + " 电压不正常（实测 " + measuredV.toFixed(2) + " V）：先查 USB/DC 供电线有没有插牢、电源本身输出是否正常" +
            (inComps ? ("，并重点检查输入口/保护器件 " + inComps + " 有没有焊反、虚焊或连锡。") : "。"),
          "检查输入口的保险丝、防反接二极管或开关有没有焊反/虚焊。",
          "如果供电时可调电源电流飙升，立即断电检查后级芯片是否发烫。"
        ];
      }
      if (ctx.upstreamStatus === "fault" && ctx.faultyUpstreams && ctx.faultyUpstreams.length) {
        var badUp = ctx.faultyUpstreams.join("、");
        return [
          "先别急着拆 " + rail.net_name + " 的元件！它的上游供电 " + badUp + " 本身就不正常，请先修好上游电源后再复测 " + rail.net_name + "。",
          regNames
            ? ("等上游 " + badUp + " 恢复正常后，若 " + rail.net_name + " 仍偏低或为 0，再重点检查稳压芯片 " + regNames + " 是否焊反、虚焊或连锡。")
            : ("等上游 " + badUp + " 恢复正常后再复测 " + rail.net_name + "，若仍异常再查稳压芯片与反馈电阻。")
        ];
      }
      var okUp = ctx.okUpstreams && ctx.okUpstreams.length ? ctx.okUpstreams.join("、") : "";
      var upPrefix = okUp
        ? ("上游输入 " + okUp + " 正常，但 ")
        : (ctx.inputHealthy ? "前面输入电压正常，但 " : "");
      if (measuredV < (nominalV || 1) * 0.5) {
        return [
          regNames
            ? (upPrefix + rail.net_name + " 几乎没电压（实测 " + measuredV.toFixed(2) + " V）：重点检查连到这路电源的稳压芯片 " + regNames + "，确认方向有没有焊反、引脚有没有虚焊或相邻脚连锡！")
            : (upPrefix + rail.net_name + " 几乎没电压（实测 " + measuredV.toFixed(2) + " V）：重点查负责输出这路电的稳压芯片（LDO/DC-DC）方向有没有焊反、引脚有没有虚焊或连锡。"),
          (firstRegRef ? ("核对 " + firstRegRef + " 旁边的使能脚（EN）或分压反馈电阻，检查对应贴片电阻有没有漏焊或阻值焊错。") : "如果有使能脚（EN）或分压反馈电阻，检查对应贴片电阻有没有漏焊或阻值焊错。"),
          "检查这路电源旁边的电感、二极管或电容是否虚焊。"
        ];
      }
      return [
        regNames
          ? (rail.net_name + " 电压偏离正常范围（实测 " + measuredV.toFixed(2) + " V，正常约 " + (nominalV ? nominalV + " V" : "标称值") + "）：先核对稳压芯片 " + regNames + " 型号/版本是否贴错，以及旁边反馈分压电阻阻值有没有焊错。")
          : (rail.net_name + " 电压偏离正常范围（实测 " + measuredV.toFixed(2) + " V，正常约 " + (nominalV ? nominalV + " V" : "标称值") + "）：先核对 DC-DC/LDO 旁边的反馈分压电阻阻值有没有贴错。"),
        "如果电压明显偏低且" + (firstRegRef ? (" " + firstRegRef + " 或后级") : "") + "芯片发烫，立即断电，检查后级负载元件是否焊反。"
      ];
    }
    if (status === "ruled_out") {
      return ["这路电源电压完全正常，可以放心继续检查下一路或开始烧录程序。"];
    }
    return ["按上方引导先用万用表测一下这路电源。"];
  }

  function evaluateBringup(board, spec, observations, completedStages) {
    var rails = (spec && Array.isArray(spec.rails) ? spec.rails : []).filter(function (r) { return r.included !== false; });
    var obsList = Array.isArray(observations) ? observations : [];
    var latestRes = Object.create(null);
    var latestVolt = Object.create(null);
    for (var i = 0; i < obsList.length; i += 1) {
      var o = obsList[i];
      if (!o || !o.net_name) continue;
      if (o.value === undefined || o.value === null || o.value === "") continue;
      var base = convertToBaseUnit(Number(o.value), o.unit, o.kind);
      if (base === null) continue;
      if (o.kind === "resistance") {
        if (base < 0) continue;
        latestRes[o.net_name] = { ohm: base, raw: o, isOl: !!o.is_ol };
      } else if (o.kind === "voltage") {
        latestVolt[o.net_name] = { v: base, raw: o };
      }
    }

    var missingRes = [];
    var failedRes = [];
    var missingGround = [];
    var multiGround = Array.isArray(spec && spec.grounds) && spec.grounds.length > 1;
    var statusByNet = Object.create(null);
    var baseEval = [];

    for (var r = 0; r < rails.length; r += 1) {
      var rail = rails[r];
      var minOhm = positiveNumOrNull(rail.min_gnd_resistance_ohm) || 50.0;
      if (multiGround && !rail.ground_net) missingGround.push(rail.net_name);
      var resEntry = latestRes[rail.net_name];
      var voltEntry = latestVolt[rail.net_name];
      var status = "candidate";
      var note = "还没测断电电阻，请先用万用表电阻档排查短路";
      if (multiGround && !rail.ground_net) {
        note = "板子有多个地线，请先在下方选好这路电源对应的黑表笔地线";
      } else if (!resEntry) {
        missingRes.push(rail.net_name);
      } else if (resEntry.ohm < minOhm) {
        failedRes.push(rail.net_name + "（实测 " + resEntry.ohm.toFixed(1) + " Ω，低于安全线 " + minOhm + " Ω）");
        status = "confirmed";
        note = "疑似短路！实测仅 " + resEntry.ohm.toFixed(1) + " Ω，严禁通电！";
      } else {
        note = resEntry.isOl ? "万用表显示 OL/未短路（已通过断电安全检查）" : ("没短路（实测 " + resEntry.ohm.toFixed(1) + " Ω，通过断电检查）");
      }
      var nom = positiveNumOrNull(rail.nominal_voltage_v);
      var tol = positiveNumOrNull(rail.tolerance_pct) || 5.0;
      if (status !== "confirmed" && !(multiGround && !rail.ground_net) && voltEntry) {
        if (voltEntry.v < 0) {
          status = "suspect";
          note = "测到负电压！实测 " + voltEntry.v.toFixed(2) + " V，大概率是红黑表笔接反了（或电源正负极反接）";
        } else if (nom !== null && nom > 0) {
          var low = nom * (1 - tol / 100);
          var high = nom * (1 + tol / 100);
          if (voltEntry.v >= low && voltEntry.v <= high) {
            status = "ruled_out";
            note = "电压正常！实测 " + voltEntry.v.toFixed(2) + " V（正常范围 " + low.toFixed(2) + "–" + high.toFixed(2) + " V）";
          } else {
            status = "suspect";
            note = "电压异常！实测 " + voltEntry.v.toFixed(2) + " V（正常应为 " + low.toFixed(2) + "–" + high.toFixed(2) + " V）";
          }
        } else {
          note = "已测电压 " + voltEntry.v.toFixed(2) + " V（正常电压待确认，填好后可自动判断好坏）";
        }
      }
      statusByNet[rail.net_name] = status;
      baseEval.push({ rail: rail, resEntry: resEntry, voltEntry: voltEntry, status: status, note: note, nom: nom, tol: tol });
    }

    var inputHealthy = rails.some(function (ir) { return ir.role === "input" && statusByNet[ir.net_name] === "ruled_out"; });
    var topo = buildPowerTopology(board, rails, spec && spec.grounds);
    var faultDomains = [];

    for (var fi = 0; fi < baseEval.length; fi += 1) {
      var item = baseEval[fi];
      var fRail = item.rail;
      var links = topo.upstreamMap[fRail.net_name] || [];
      var direct = topo.directComps[fRail.net_name] || [];

      var upSet = Object.create(null);
      for (var li = 0; li < links.length; li += 1) upSet[links[li].upstream_net] = true;
      var upstreamNets = Object.keys(upSet).sort(compareStr);
      var effectiveUps = upstreamNets.length
        ? upstreamNets
        : (fRail.role === "output" ? rails.filter(function (x) { return x.role === "input"; }).map(function (x) { return x.net_name; }) : []);

      var faultyUpstreams = [];
      var okUpstreams = [];
      for (var ui = 0; ui < effectiveUps.length; ui += 1) {
        var uNet = effectiveUps[ui];
        var uSt = statusByNet[uNet];
        if (uSt === "confirmed" || uSt === "suspect") faultyUpstreams.push(uNet);
        else if (uSt === "ruled_out") okUpstreams.push(uNet);
      }
      var upstreamStatus = "none";
      if (effectiveUps.length) {
        if (faultyUpstreams.length) upstreamStatus = "fault";
        else if (okUpstreams.length) upstreamStatus = "ok";
        else upstreamStatus = "unmeasured";
      }

      var regSeen = Object.create(null);
      var linkedRegs = [];
      for (var ri2 = 0; ri2 < links.length; ri2 += 1) {
        if (links[ri2].kind === "regulator" && !regSeen[links[ri2].ref]) {
          regSeen[links[ri2].ref] = true;
          linkedRegs.push({
            ref: links[ri2].ref,
            value: links[ri2].value,
            footprint: links[ri2].footprint,
            upstream_net: links[ri2].upstream_net,
            pad_ids: links[ri2].pad_ids,
            x: links[ri2].x,
            y: links[ri2].y
          });
        }
      }
      for (var di = 0; di < direct.length; di += 1) {
        if (direct[di].role === "regulator" && !regSeen[direct[di].ref]) {
          regSeen[direct[di].ref] = true;
          linkedRegs.push({
            ref: direct[di].ref,
            value: direct[di].value,
            footprint: direct[di].footprint,
            upstream_net: effectiveUps[0] || null,
            pad_ids: direct[di].pad_ids,
            x: direct[di].x,
            y: direct[di].y
          });
        }
      }

      var susSeen = Object.create(null);
      var suspectComponents = [];
      function pushSuspect(c, roleName) {
        if (!c || !c.ref || susSeen[c.ref]) return;
        susSeen[c.ref] = true;
        suspectComponents.push({
          ref: c.ref,
          value: c.value || "",
          footprint: c.footprint || "",
          category: c.category || (roleName === "regulator" ? "regulator" : "ic"),
          role: roleName || c.role || c.category || "component",
          pad_ids: Array.isArray(c.pad_ids) ? c.pad_ids : [],
          x: isFiniteNum(c.x) ? c.x : null,
          y: isFiniteNum(c.y) ? c.y : null
        });
      }
      if (item.status === "confirmed") {
        direct.forEach(function (c) { pushSuspect(c, c.role); });
      } else if (item.status === "suspect") {
        if (fRail.role === "input") {
          direct.filter(function (c) { return c.category === "connector" || c.category === "diode_led" || c.category === "series"; })
            .forEach(function (c) { pushSuspect(c, c.role); });
          linkedRegs.forEach(function (c) { pushSuspect(c, "regulator"); });
        } else {
          linkedRegs.forEach(function (c) { pushSuspect(c, "regulator"); });
          direct.forEach(function (c) { pushSuspect(c, c.role); });
        }
      } else {
        linkedRegs.forEach(function (c) { pushSuspect(c, "regulator"); });
      }

      var probe = pickProbeForNet(board, fRail.net_name);
      var resolvedGnd = fRail.ground_net || (multiGround ? "未指定" : ((spec.grounds && spec.grounds[0]) || "GND"));
      var gndProbe = resolvedGnd && resolvedGnd !== "未指定" ? pickProbeForNet(board, resolvedGnd) : { pad_ids: [], x: null, y: null, label: "地线" };
      faultDomains.push({
        domain_id: "rail:" + fRail.net_name,
        net_name: fRail.net_name,
        role: fRail.role,
        ground_net: resolvedGnd,
        status: item.status,
        note: item.note,
        upstream_nets: upstreamNets,
        upstream_status: upstreamStatus,
        linked_regulators: linkedRegs,
        suspect_components: suspectComponents,
        fix_hints: buildFixHints(
          fRail, item.status,
          item.resEntry ? item.resEntry.ohm : null,
          item.voltEntry ? item.voltEntry.v : null,
          item.nom,
          {
            inputHealthy: inputHealthy,
            upstreamStatus: upstreamStatus,
            faultyUpstreams: faultyUpstreams,
            okUpstreams: okUpstreams,
            linkedRegs: linkedRegs,
            directComps: direct
          }
        ),
        measured_ohm: item.resEntry ? item.resEntry.ohm : null,
        measured_is_ol: !!(item.resEntry && item.resEntry.isOl),
        measured_v: item.voltEntry ? item.voltEntry.v : null,
        nominal_voltage_v: item.nom,
        needs_voltage_confirm: item.nom === null,
        tolerance_pct: item.tol,
        probe_pad_ids: probe.pad_ids,
        probe_x: probe.x,
        probe_y: probe.y,
        probe_label: probe.label,
        ground_pad_ids: gndProbe.pad_ids,
        ground_x: gndProbe.x,
        ground_y: gndProbe.y,
        ground_label: gndProbe.label
      });
    }

    var safeToEnergize = rails.length > 0 && missingGround.length === 0 && missingRes.length === 0 && failedRes.length === 0;
    var gateReason = "太好了！全部电源线都没短路，现在可以插电测电压了";
    if (!rails.length) gateReason = "还没选好要检查的电源线：请在下方“手动添加电源线”里把板子的供电线加进来";
    else if (missingGround.length) gateReason = "请先选好黑表笔要接的地线 → " + missingGround.join("、");
    else if (failedRes.length) gateReason = "危险！先别插电！检测到疑似短路：" + failedRes.join("、");
    else if (missingRes.length) gateReason = "先别插电！请先在断电状态用万用表电阻档排查这几路是否短路 → " + missingRes.join("、");

    var recommended = null;
    var sortedRails = rails.slice().sort(function (a, b) {
      var ra = a.role === "input" ? 0 : 1;
      var rb = b.role === "input" ? 0 : 1;
      return ra !== rb ? ra - rb : compareStr(a.net_name, b.net_name);
    });
    if (missingGround.length) {
      recommended = null;
    } else if (!safeToEnergize) {
      for (var m = 0; m < sortedRails.length; m += 1) {
        var mr = sortedRails[m];
        var gnd = mr.ground_net || (spec.grounds && spec.grounds[0]) || "GND";
        var mrMinOhm = positiveNumOrNull(mr.min_gnd_resistance_ohm) || 50.0;
        if (!latestRes[mr.net_name] || latestRes[mr.net_name].ohm < mrMinOhm) {
          var pr = pickProbeForNet(board, mr.net_name);
          var gpr = pickProbeForNet(board, gnd);
          recommended = {
            kind: "resistance",
            requires_power: false,
            net_name: mr.net_name,
            ground_net: gnd,
            unit: "ohm",
            meter_mode: "断电状态 · 万用表拧到「电阻档 Ω」或「蜂鸣通断档」",
            label: "测 " + mr.net_name + " 和 " + gnd + " 之间有没有短路",
            reason: "拔掉电源线！红表笔戳 " + mr.net_name + "（" + pr.label + "），黑表笔戳 " + gnd + "（" + gpr.label + "）。没响/显示 OL 或大于 " + mrMinOhm + "Ω 就安全。",
            probe_pad_ids: pr.pad_ids,
            probe_x: pr.x,
            probe_y: pr.y,
            probe_label: pr.label,
            ground_pad_ids: gpr.pad_ids,
            ground_x: gpr.x,
            ground_y: gpr.y,
            ground_label: gpr.label
          };
          break;
        }
      }
    } else {
      for (var v = 0; v < sortedRails.length; v += 1) {
        var vr = sortedRails[v];
        if (!latestVolt[vr.net_name]) {
          var vg = vr.ground_net || (spec.grounds && spec.grounds[0]) || "GND";
          var pv = pickProbeForNet(board, vr.net_name);
          var gpv = pickProbeForNet(board, vg);
          var expStr = vr.nominal_voltage_v ? ("（正常约 " + vr.nominal_voltage_v + " V）") : "";
          recommended = {
            kind: "voltage",
            requires_power: true,
            net_name: vr.net_name,
            ground_net: vg,
            unit: "V",
            meter_mode: "插上电 · 万用表拧到「直流电压档 DCV 20V」",
            label: "测 " + vr.net_name + " 的对地电压" + expStr,
            reason: "黑表笔按住 " + vg + "（" + gpv.label + "），红表笔轻戳 " + vr.net_name + "（" + pv.label + "），把屏幕上的电压填进下面。",
            probe_pad_ids: pv.pad_ids,
            probe_x: pv.x,
            probe_y: pv.y,
            probe_label: pv.label,
            ground_pad_ids: gpv.pad_ids,
            ground_x: gpv.x,
            ground_y: gpv.y,
            ground_label: gpv.label
          };
          break;
        }
      }
    }

    var powerRailsAllVerified = faultDomains.length > 0 && safeToEnergize &&
      faultDomains.every(function (d) {
        return d.status === "ruled_out" || (d.nominal_voltage_v === null && d.measured_v !== null && d.measured_v > 0 && d.status !== "suspect" && d.status !== "confirmed");
      });
    var powerAnyFault = faultDomains.some(function (d) { return d.status === "confirmed" || d.status === "suspect"; });
    var powerStageStatus = powerAnyFault
      ? "blocked_fault"
      : (powerRailsAllVerified ? "passed" : (safeToEnergize ? "ready_for_voltage" : "blocked_short_check"));

    return {
      board_name: (spec && spec.board_name) || (board && board.board_name) || "PCB",
      power_safe_to_energize: safeToEnergize,
      power_stage_verified: powerRailsAllVerified,
      power_stage_status: powerStageStatus,
      safety_gate_reason: gateReason,
      completed_stages: Array.isArray(completedStages) ? completedStages : [],
      fault_domains: faultDomains,
      recommended: recommended,
      observation_count: obsList.length
    };
  }

  function escHtml(s) {
    return String(s === undefined || s === null ? "" : s)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  }

  function buildOfflineWorkbenchHtml(board, spec, state) {
    var title = escHtml((board && board.board_name) || "BoardBringup");
    var statusZh = { candidate: "待测量", ruled_out: "正常", suspect: "异常需排查", confirmed: "疑似短路(禁通电)" };
    var rows = (state && state.fault_domains ? state.fault_domains : []).map(function (d) {
      var resTxt = d.measured_is_ol ? "OL (未短路)" : (d.measured_ohm !== null ? (d.measured_ohm.toFixed(1) + " Ω") : "—");
      var hints = Array.isArray(d.fix_hints) && d.fix_hints.length ? ("<br><small>" + escHtml(d.fix_hints.join(" ")) + "</small>") : "";
      return "<tr><td>" + escHtml(d.net_name) + "</td><td>" + escHtml(d.ground_net) +
        "</td><td>" + escHtml(resTxt) +
        "</td><td>" + (d.measured_v !== null ? escHtml(d.measured_v.toFixed(2) + " V") : "—") +
        "</td><td><strong>" + escHtml(statusZh[d.status] || d.status) + "</strong></td><td>" + escHtml(d.note) + hints + "</td></tr>";
    }).join("");
    var watch = (spec && Array.isArray(spec.soldering_watchlist) ? spec.soldering_watchlist : buildSolderingWatchlist(board, spec));
    var planObj = (spec && spec.bringup_plan) ? spec.bringup_plan : buildBringupPlan(board, spec);
    var planHtml = "";
    if (planObj && Array.isArray(planObj.steps) && planObj.steps.length) {
      var pRows = planObj.steps.map(function (st) {
        var refs = st.component_refs && st.component_refs.length ? st.component_refs.join("、") : "（全板通用检查）";
        var checks = (st.test_checks || []).map(function (c) { return "□ " + escHtml(c.label); }).join("<br>");
        return "<tr><td><strong>" + escHtml(st.phase_tag) + "</strong><br>" + escHtml(st.title) +
          "</td><td>" + escHtml(refs) +
          "</td><td>" + checks + "<br><small>翻车先查：" + escHtml(st.fail_tip || "") + "</small></td></tr>";
      }).join("");
      planHtml = "<h2>分阶段模块化焊接与测试清单（空板 → 电源 → MCU → 各子模块 → 整机）</h2>" +
        "<table><thead><tr><th>阶段 / 模块</th><th>本批先焊器件</th><th>断电 / 通电验收项</th></tr></thead>" +
        "<tbody>" + pRows + "</tbody></table>";
    }
    var watchHtml = "";
    if (watch.length) {
      var wRows = watch.map(function (w) {
        return "<tr><td><strong>" + escHtml(w.ref) + "</strong></td><td>" + escHtml(w.category_label || w.category) +
          "</td><td>" + escHtml(w.value || "—") + "</td><td>" + escHtml(w.footprint || "—") +
          "</td><td>" + escHtml(w.tip) + "</td></tr>";
      }).join("");
      watchHtml = "<h2>焊接防呆清单（易焊反 / 易连锡元件）</h2>" +
        "<table><thead><tr><th>位号</th><th>类别</th><th>型号 / 参数</th><th>封装</th><th>防呆提醒</th></tr></thead>" +
        "<tbody>" + wRows + "</tbody></table>";
    }
    return "<!doctype html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">" +
      "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; style-src 'unsafe-inline'; img-src data:; connect-src 'none'; base-uri 'none'; form-action 'none'\">" +
      "<title>BoardBringup 焊接通电检查单 · " + title + "</title>" +
      "<style>body{font:14px/1.6 system-ui,\"Microsoft YaHei\",sans-serif;margin:24px;background:#f4f7fa;color:#142b3d}" +
      "h1{margin:0 0 8px}h2{margin:20px 0 8px;font-size:16px}table{border-collapse:collapse;width:100%;background:#fff;margin-top:12px}" +
      "th,td{border:1px solid #cbd6e2;padding:8px 10px;text-align:left;vertical-align:top}th{background:#e7eff6}" +
      ".gate{padding:10px 14px;border-radius:8px;margin:12px 0;font-weight:600;background:" +
      (state && state.power_safe_to_energize ? "#dcfce7;color:#14532d" : "#fef3c7;color:#78350f") +
      "}</style></head><body>" +
      "<h1>BoardBringup 焊接与首次通电检查单 · " + title + "</h1>" +
      "<p>导出自嘉立创 EDA 新手助手（断网可用，方便带去焊接台边测边勾）。</p>" +
      "<div class=\"gate\">" + escHtml((state && state.safety_gate_reason) || "") + "</div>" +
      "<table><thead><tr><th>电源线</th><th>黑表笔地线</th><th>断电阻值</th><th>通电电压</th><th>状态</th><th>结果与修板建议</th></tr></thead>" +
      "<tbody>" + rows + "</tbody></table>" + planHtml + watchHtml + "</body></html>";
  }

  /* ==================== 嘉立创 EDA 原生文档读写与事务宿主 ==================== */

  function safeId(primitive) {
    var v = primitive && typeof primitive.getState_PrimitiveId === "function" ? primitive.getState_PrimitiveId() : null;
    if (v === undefined || v === null || String(v) === "") throw new Error("图元缺少 PrimitiveId");
    return String(v);
  }

  function polyPointsFromSource(source) {
    var paths = parsePaths(source);
    var out = [];
    for (var i = 0; i < paths.length; i += 1) {
      for (var j = 0; j < paths[i].length; j += 1) out.push(paths[i][j]);
    }
    return out;
  }

  function pinHull(pads) {
    if (pads.length < 3) return [];
    var sorted = pads.slice().sort(function (a, b) { return a.x - b.x || a.y - b.y; });
    function half(list) {
      var h = [];
      for (var i = 0; i < list.length; i += 1) {
        while (h.length >= 2 && cross2([h[h.length - 2].x, h[h.length - 2].y], [h[h.length - 1].x, h[h.length - 1].y], [list[i].x, list[i].y]) <= 0) {
          h.pop();
        }
        h.push(list[i]);
      }
      return h.slice(0, -1);
    }
    return half(sorted).concat(half(sorted.slice().reverse()));
  }

  async function readAllRatlines(netFilter) {
    var items = [];
    var cursor;
    var seen = Object.create(null);
    var completed = false;
    for (var pageIdx = 0; pageIdx < 100; pageIdx += 1) {
      var params = {};
      if (cursor !== undefined) params.cursor = cursor;
      if (netFilter) params.net = netFilter;
      var page = await eda.pcb_Document.getRatlines(params);
      if (!page || typeof page !== "object") {
        throw new Error("飞线分页返回非对象，拒绝按零飞线放行");
      }
      var batch = Array.isArray(page.items) ? page.items : (Array.isArray(page.ratlines) ? page.ratlines : null);
      if (!batch) {
        throw new Error("飞线分页缺少列表字段，拒绝放行");
      }
      for (var i = 0; i < batch.length; i += 1) {
        var r = batch[i];
        var rn = textOrNull(r && (r.net !== undefined ? r.net : r.netName));
        if (rn && (!netFilter || rn === netFilter)) items.push({ net: rn });
      }
      if (!page.hasMore) {
        completed = true;
        break;
      }
      if (!page.nextCursor || seen[page.nextCursor]) throw new Error("飞线分页游标停滞或循环");
      seen[page.nextCursor] = true;
      cursor = page.nextCursor;
    }
    if (!completed) throw new Error("飞线分页超过上限仍未读全，Fail-Closed 拦截");
    return items;
  }

  async function getActivePcbContext() {
    var project = null;
    try { project = await eda.dmt_Project.getCurrentProjectInfo(); } catch (_) {}
    var pcbs = [];
    try {
      var list = await eda.dmt_Pcb.getAllPcbsInfo();
      if (Array.isArray(list)) pcbs = list;
    } catch (_) {}
    var current = null;
    try { current = await eda.dmt_SelectControl.getCurrentDocumentInfo(); } catch (_) {}
    var curUuid = current ? (current.uuid || current.documentUuid || null) : null;
    var activePcb = pcbs.find(function (p) { return p && p.uuid === curUuid; }) || null;
    return {
      projectName: project ? (project.friendlyName || project.name || "未命名工程") : "未打开工程",
      projectUuid: project ? (project.uuid || null) : null,
      pcbs: pcbs.map(function (p) { return { uuid: String(p.uuid), name: String(p.name) }; }),
      activePcb: activePcb ? { uuid: String(activePcb.uuid), name: String(activePcb.name) } : null
    };
  }

  function sleepMs(ms) {
    return new Promise(function (resolve) { setTimeout(resolve, ms); });
  }

  async function openPcbDocument(uuid) {
    if (!uuid) throw new Error("缺少 PCB UUID");
    var tabId = await eda.dmt_EditorControl.openDocument(uuid);
    if (tabId) await eda.dmt_EditorControl.activateDocument(tabId);
    var ctx = await getActivePcbContext();
    for (var attempt = 0; attempt < 40; attempt += 1) {
      if (ctx.activePcb && ctx.activePcb.uuid === uuid) return ctx;
      await sleepMs(200);
      ctx = await getActivePcbContext();
    }
    return ctx;
  }

  async function readCurrentPcb() {
    var ctx = await getActivePcbContext();
    if (!ctx.activePcb) {
      return {
        needOpenPcb: true,
        projectName: ctx.projectName,
        pcbs: ctx.pcbs,
        message: ctx.pcbs.length
          ? "当前不在 PCB 标签页。请先切到 PCB 画布，或点下方按钮直接打开本工程的 PCB。"
          : "当前工程暂无 PCB 文档，请先在嘉立创 EDA 中打开一个包含 PCB 的工程。"
      };
    }

    var results = await Promise.all([
      eda.pcb_PrimitivePad.getAll(),
      eda.pcb_PrimitiveComponent.getAll(),
      eda.pcb_PrimitiveLine.getAll(),
      eda.pcb_PrimitiveVia.getAll(),
      eda.pcb_PrimitivePour.getAll(),
      eda.pcb_PrimitivePoured.getAll(),
      eda.pcb_PrimitiveFill.getAll(),
      eda.pcb_PrimitiveRegion.getAll(),
      eda.pcb_Net.getAllNetsName(),
      eda.pcb_PrimitiveArc.getAll(),
      eda.pcb_PrimitivePolyline.getAll(),
      eda.pcb_PrimitiveString.getAll()
    ]);

    var standalone = Array.isArray(results[0]) ? results[0] : [];
    var nativeComps = Array.isArray(results[1]) ? results[1] : [];
    var nativeLines = Array.isArray(results[2]) ? results[2] : [];
    var nativeVias = Array.isArray(results[3]) ? results[3] : [];
    var nativePours = Array.isArray(results[4]) ? results[4] : [];
    var nativePoured = Array.isArray(results[5]) ? results[5] : [];
    var nativeFills = Array.isArray(results[6]) ? results[6] : [];
    var nativeRegions = Array.isArray(results[7]) ? results[7] : [];
    var nativeNets = Array.isArray(results[8]) ? results[8] : [];
    var nativeArcs = Array.isArray(results[9]) ? results[9] : [];
    var nativePolys = Array.isArray(results[10]) ? results[10] : [];
    var nativeStrings = Array.isArray(results[11]) ? results[11] : [];

    var warnings = [];
    var opaqueRecords = [];
    var allPadMap = new Map();
    var padOwner = new Map();
    for (var si = 0; si < standalone.length; si += 1) {
      allPadMap.set(safeId(standalone[si]), standalone[si]);
    }
    var components = [];
    for (var ci = 0; ci < nativeComps.length; ci += 1) {
      var comp = nativeComps[ci];
      var cid = safeId(comp);
      var pinIds = [];
      try {
        var pins = typeof comp.getAllPins === "function" ? await comp.getAllPins() : [];
        if (Array.isArray(pins)) {
          for (var pni = 0; pni < pins.length; pni += 1) {
            var pid = safeId(pins[pni]);
            allPadMap.set(pid, pins[pni]);
            padOwner.set(pid, cid);
            pinIds.push(pid);
          }
        }
      } catch (e) {
        warnings.push("元件引脚读取告警: " + String(e && e.message || e));
      }
      var fp = comp.getState_Footprint ? comp.getState_Footprint() : null;
      var otherProps = (comp.getState_OtherProperty && comp.getState_OtherProperty()) || {};
      var rawName = textOrNull(comp.getState_Name ? comp.getState_Name() : null) || "";
      var mfgId = textOrNull(comp.getState_ManufacturerId ? comp.getState_ManufacturerId() : null) || "";
      var lcscName = textOrNull(otherProps["LCSC Part Name"]) || "";
      var otherVal = textOrNull(otherProps["Value"]) || "";
      var otherFp = textOrNull(otherProps["Footprint"]) || "";
      var isFormula = /^=\s*\{[^}]+\}\s*$/.test(rawName);
      var resolvedValue = (!isFormula && rawName) ? rawName : (mfgId || otherVal || lcscName || "");
      if (resolvedValue && lcscName && resolvedValue.toUpperCase().indexOf(lcscName.toUpperCase()) < 0 &&
          lcscName.length <= 24 && !/^=\s*\{/.test(lcscName) && resolvedValue !== lcscName) {
        resolvedValue = resolvedValue + " (" + lcscName + ")";
      }
      var resolvedFp = textOrNull(fp && typeof fp === "object" ? fp.name : fp) || otherFp || "";
      components.push({
        id: cid,
        reference: textOrNull(comp.getState_Designator ? comp.getState_Designator() : null) || cid,
        value: resolvedValue,
        footprint: resolvedFp,
        pad_ids: pinIds
      });
    }

    var pads = [];
    allPadMap.forEach(function (pad, id) {
      var shape = pad.getState_Pad ? pad.getState_Pad() : [];
      var isPoly = String(shape && shape[0]).toUpperCase() === "POLYGON";
      var pType = pad.getState_PadType ? pad.getState_PadType() : null;
      var hole = pad.getState_Hole ? pad.getState_Hole() : null;
      var holeDia = 0;
      if (Array.isArray(hole) && isFiniteNum(hole[1])) holeDia = hole[1];
      else if (isFiniteNum(hole)) holeDia = hole;
      var rec = {
        id: id,
        component_id: padOwner.get(id) || null,
        number: textOrNull(pad.getState_PadNumber ? pad.getState_PadNumber() : null),
        net: textOrNull(pad.getState_Net ? pad.getState_Net() : null),
        layer: canonLayer(pad.getState_Layer()),
        x: Number(pad.getState_X()),
        y: Number(pad.getState_Y()),
        width: isPoly ? 0 : Number((shape && shape[1]) || 0),
        height: isPoly ? 0 : Number((shape && shape[2]) || 0),
        hole_diameter: holeDia,
        rotation: Number((pad.getState_Rotation && pad.getState_Rotation()) || 0),
        shape: String((shape && shape[0]) || "ELLIPSE"),
        pad_type: pType === 1 ? "TEST" : String(pType !== null ? pType : "NORMAL"),
        exposed: false
      };
      if (isPoly) {
        var pts = polyPointsFromSource(shape && shape[1]);
        opaqueRecords.push({
          id: "pad-polygon:" + id,
          kind: "pad_polygon",
          pad_id: id,
          layer: rec.layer,
          vertices: pts,
          bounding_box: boundsOfPoints(pts)
        });
      }
      pads.push(rec);
    });

    var padById = new Map(pads.map(function (p) { return [p.id, p]; }));
    var concealed = new Set();
    var coveredRe = /(?:^|[^a-z])(?:[a-z]*bga|[a-z]*lga|[a-z]*wlcsp|flip[- ]?chip)(?![a-z])/i;
    for (var ck = 0; ck < components.length; ck += 1) {
      var owned = components[ck].pad_ids.map(function (id) { return padById.get(id); }).filter(Boolean);
      var hull = pinHull(owned);
      var isCov = coveredRe.test(components[ck].footprint + " " + components[ck].value);
      for (var op = 0; op < owned.length; op += 1) {
        var enclosed = hull.length >= 3 && hull.every(function (st, idx) {
          var nx = hull[(idx + 1) % hull.length];
          return cross2([st.x, st.y], [nx.x, nx.y], [owned[op].x, owned[op].y]) > 0;
        });
        if (isCov || enclosed) concealed.add(owned[op].id);
      }
    }
    for (var ep = 0; ep < pads.length; ep += 1) {
      var pr = pads[ep];
      var np = allPadMap.get(pr.id);
      var exp = np && np.getState_SolderMaskAndPasteMaskExpansion ? np.getState_SolderMaskAndPasteMaskExpansion() : null;
      var openMask = false;
      if (pr.layer === "TopLayer") openMask = exp && isFiniteNum(exp.topSolderMask) && exp.topSolderMask >= 0;
      else if (pr.layer === "BottomLayer") openMask = exp && isFiniteNum(exp.bottomSolderMask) && exp.bottomSolderMask >= 0;
      else if (pr.layer === "MultiLayer" && pr.hole_diameter > 0) {
        openMask = exp && isFiniteNum(exp.topSolderMask) && exp.topSolderMask >= 0 && isFiniteNum(exp.bottomSolderMask) && exp.bottomSolderMask >= 0;
      }
      pr.exposed = !concealed.has(pr.id) && !!openMask;
    }

    var tracks = [];
    for (var li = 0; li < nativeLines.length; li += 1) {
      var ln = nativeLines[li];
      var lid = safeId(ln);
      var ll = canonLayer(ln.getState_Layer());
      var lnet = textOrNull(ln.getState_Net ? ln.getState_Net() : null);
      var st = [Number(ln.getState_StartX()), Number(ln.getState_StartY())];
      var en = [Number(ln.getState_EndX()), Number(ln.getState_EndY())];
      var lw = Number((ln.getState_LineWidth && ln.getState_LineWidth()) || 10);
      if (isCopperLayer(ll) && lnet) {
        tracks.push({ id: lid, net: lnet, layer: ll, start: st, end: en, width: lw });
      } else {
        opaqueRecords.push({ id: "line:" + lid, kind: "line", layer: ll, start: st, end: en, width: lw });
      }
    }

    for (var ai = 0; ai < nativeArcs.length; ai += 1) {
      var ar = nativeArcs[ai];
      opaqueRecords.push({
        id: "arc:" + safeId(ar),
        kind: "arc",
        layer: canonLayer(ar.getState_Layer()),
        start: [Number(ar.getState_StartX()), Number(ar.getState_StartY())],
        end: [Number(ar.getState_EndX()), Number(ar.getState_EndY())],
        ArcAngle: ar.getState_ArcAngle ? ar.getState_ArcAngle() : 0,
        width: Number((ar.getState_LineWidth && ar.getState_LineWidth()) || 5)
      });
    }
    for (var pli = 0; pli < nativePolys.length; pli += 1) {
      var pl = nativePolys[pli];
      var polyObj = pl.getState_Polygon ? pl.getState_Polygon() : null;
      var src = polyObj && typeof polyObj.getSource === "function" ? polyObj.getSource() : polyObj;
      opaqueRecords.push({
        id: "polyline:" + safeId(pl),
        kind: "polyline",
        layer: canonLayer(pl.getState_Layer()),
        state: { Polygon: src },
        width: Number((pl.getState_LineWidth && pl.getState_LineWidth()) || 5)
      });
    }
    for (var sti = 0; sti < nativeStrings.length; sti += 1) {
      var stObj = nativeStrings[sti];
      var stWidth = stObj.getState_LineWidth ? numOrNull(stObj.getState_LineWidth()) : (stObj.getState_Width ? numOrNull(stObj.getState_Width()) : null);
      opaqueRecords.push({
        id: "string:" + safeId(stObj),
        kind: "string",
        layer: canonLayer(stObj.getState_Layer()),
        x: Number(stObj.getState_X()),
        y: Number(stObj.getState_Y()),
        font_size: Number((stObj.getState_FontSize && stObj.getState_FontSize()) || 40),
        width: stWidth,
        rotation: Number((stObj.getState_Rotation && stObj.getState_Rotation()) || 0),
        text: String((stObj.getState_Text && stObj.getState_Text()) || "")
      });
    }

    var vias = nativeVias.map(function (v) {
      return {
        id: safeId(v),
        net: textOrNull(v.getState_Net ? v.getState_Net() : null),
        x: Number(v.getState_X()),
        y: Number(v.getState_Y()),
        diameter: Number((v.getState_Diameter && v.getState_Diameter()) || 24),
        hole_diameter: Number((v.getState_HoleDiameter && v.getState_HoleDiameter()) || 12)
      };
    });

    function readPolyShape(prim) {
      var id = safeId(prim);
      var poly = (prim.getState_Polygon && prim.getState_Polygon()) || (prim.getState_ComplexPolygon && prim.getState_ComplexPolygon());
      var src = poly && typeof poly.getSource === "function" ? poly.getSource() : poly;
      var pts = polyPointsFromSource(src);
      return { id: id, points: pts, bounding_box: boundsOfPoints(pts) };
    }

    var pours = nativePours.map(function (p) {
      var sh = readPolyShape(p);
      return {
        id: sh.id,
        net: textOrNull(p.getState_Net ? p.getState_Net() : null),
        layer: canonLayer(p.getState_Layer()),
        clearance: p.getState_Clearance ? numOrNull(p.getState_Clearance()) : null,
        points: sh.points,
        bounding_box: sh.bounding_box
      };
    });
    var pourById = new Map(pours.map(function (p) { return [p.id, p]; }));
    var pouredRegions = [];
    for (var pdi = 0; pdi < nativePoured.length; pdi += 1) {
      var pd = nativePoured[pdi];
      var pid = safeId(pd);
      var parentId = textOrNull(pd.getState_PourPrimitiveId ? pd.getState_PourPrimitiveId() : null) || pid;
      var parent = pourById.get(parentId);
      if (!parent) continue;
      var pFills = pd.getState_PourFills ? pd.getState_PourFills() : [];
      var pts = [];
      if (Array.isArray(pFills)) {
        for (var pf = 0; pf < pFills.length; pf += 1) {
          if (pFills[pf] && pFills[pf].fill !== false) {
            var fsrc = pFills[pf].path && typeof pFills[pf].path.getSource === "function" ? pFills[pf].path.getSource() : pFills[pf].path;
            pts = pts.concat(polyPointsFromSource(fsrc));
          }
        }
      }
      var bx = boundsOfPoints(pts) || parent.bounding_box;
      pouredRegions.push({ id: pid, pour_id: parentId, net: parent.net, layer: parent.layer, points: pts, bounding_box: bx });
    }
    var fills = nativeFills.map(function (f) {
      var sh = readPolyShape(f);
      return {
        id: sh.id,
        net: textOrNull(f.getState_Net ? f.getState_Net() : null),
        layer: canonLayer(f.getState_Layer()),
        clearance: f.getState_Clearance ? numOrNull(f.getState_Clearance()) : null,
        points: sh.points,
        bounding_box: sh.bounding_box
      };
    });
    var regions = nativeRegions.map(function (r) {
      var sh = readPolyShape(r);
      var rl = r.getState_Layer ? r.getState_Layer() : null;
      return {
        id: sh.id,
        net: textOrNull(r.getState_Net ? r.getState_Net() : null),
        layer: rl !== null && rl !== undefined ? canonLayer(rl) : "MultiLayer",
        clearance: r.getState_Clearance ? numOrNull(r.getState_Clearance()) : null,
        points: sh.points,
        bounding_box: sh.bounding_box
      };
    });

    var netPadMap = new Map();
    for (var ni = 0; ni < nativeNets.length; ni += 1) {
      if (typeof nativeNets[ni] === "string" && nativeNets[ni].trim()) netPadMap.set(nativeNets[ni], []);
    }
    for (var pi2 = 0; pi2 < pads.length; pi2 += 1) {
      if (pads[pi2].net) {
        if (!netPadMap.has(pads[pi2].net)) netPadMap.set(pads[pi2].net, []);
        netPadMap.get(pads[pi2].net).push(pads[pi2].id);
      }
    }
    var nets = [];
    netPadMap.forEach(function (pids, name) { nets.push({ name: name, pad_ids: pids.sort(compareStr) }); });
    nets.sort(function (a, b) { return compareStr(a.name, b.name); });

    var testpoints = pads.filter(function (p) { return p.pad_type === "TEST" && p.net !== null; }).map(function (p) {
      return { id: "tp:" + p.id, pad_id: p.id, net: p.net, layer: p.layer, x: p.x, y: p.y, pad_type: "TEST" };
    });
    var ratlines = await readAllRatlines(null);

    cachedBoard = {
      needOpenPcb: false,
      project_name: ctx.projectName,
      board_name: ctx.activePcb.name,
      pcb_uuid: ctx.activePcb.uuid,
      completeness: "full",
      unit: "mil",
      components: components,
      nets: nets,
      pads: pads,
      tracks: tracks,
      vias: vias,
      pours: pours,
      poured_regions: pouredRegions,
      fills: fills,
      regions: regions,
      ratlines: ratlines,
      testpoints: testpoints,
      opaque_records: opaqueRecords,
      warnings: warnings
    };
    return cachedBoard;
  }

  async function locateOnCanvas(args) {
    var ids = Array.isArray(args && args.primitiveIds) ? args.primitiveIds.filter(Boolean) : [];
    if (!ids.length && args && (args.componentId || args.componentRef) && cachedBoard) {
      var targetComp = (cachedBoard.components || []).find(function (c) {
        return (args.componentId && c.id === args.componentId) || (args.componentRef && c.reference === args.componentRef);
      });
      if (targetComp) {
        ids = Array.isArray(targetComp.pad_ids) && targetComp.pad_ids.length ? targetComp.pad_ids.slice(0, 80) : [targetComp.id];
      }
    }
    if (!ids.length && args && args.netName && cachedBoard) {
      var target = String(args.netName);
      var collected = [];
      (cachedBoard.pads || []).forEach(function (p) { if (p.net === target) collected.push(p.id); });
      (cachedBoard.tracks || []).forEach(function (t) { if (t.net === target) collected.push(t.id); });
      ids = collected.slice(0, 80);
    }
    var zoomed = false;
    if (ids.length) {
      try { await eda.pcb_SelectControl.clearSelected(); } catch (_) {}
      await eda.pcb_SelectControl.doSelectPrimitives(ids);
      try {
        await eda.dmt_EditorControl.zoomToSelectedPrimitives();
        zoomed = true;
      } catch (_) {}
    }
    if (!zoomed && args && isFiniteNum(args.x) && isFiniteNum(args.y)) {
      await eda.pcb_Document.navigateToCoordinates(args.x, args.y);
      zoomed = true;
    }
    var coordTxt = (args && isFiniteNum(args.x) && isFiniteNum(args.y))
      ? (" (" + args.x.toFixed(1) + ", " + args.y.toFixed(1) + " mil)")
      : "";
    var msg = args && args.label
      ? ("已定位 " + String(args.label) + coordTxt)
      : (args && args.componentRef
        ? ("已定位元件 " + String(args.componentRef) + coordTxt)
        : (args && args.netName
          ? ("已定位网络 " + String(args.netName) + coordTxt)
          : "已在 PCB 画布中定位目标图元"));
    try { await eda.sys_Message.showToastMessage(msg); } catch (_) {}
    return { ok: true, selectedCount: ids.length, zoomed: zoomed, message: msg };
  }

  function drcMultiset(drc) {
    if (!drc || (drc.state !== "passed" && drc.state !== "failed") || drc.failedItems !== 0 ||
        !Array.isArray(drc.violations) || drc.violations.length !== drc.totalCount ||
        (drc.state === "passed" && drc.totalCount > 0) || (drc.state === "failed" && drc.totalCount === 0)) {
      return null;
    }
    var counts = Object.create(null);
    for (var i = 0; i < drc.violations.length; i += 1) {
      var v = drc.violations[i] || {};
      var key = [
        String(v.ruleId || v.rule || v.type || ""),
        String(v.severity || ""),
        String(v.net || v.netName || ""),
        String(v.primitiveId || v.objectId || ""),
        String(v.message || v.description || "")
      ].join("|");
      counts[key] = (counts[key] || 0) + 1;
    }
    return counts;
  }

  function countNewDrc(baseMap, afterMap) {
    var added = 0;
    var keys = Object.keys(afterMap);
    for (var i = 0; i < keys.length; i += 1) {
      var diff = afterMap[keys[i]] - (baseMap[keys[i]] || 0);
      if (diff > 0) added += diff;
    }
    return added;
  }

  function parseCsvRows(csvText) {
    var text = String(csvText || "").replace(/^\uFEFF/, "");
    var rows = [];
    var row = [];
    var field = "";
    var inQuotes = false;
    for (var i = 0; i < text.length; i += 1) {
      var ch = text.charAt(i);
      if (inQuotes) {
        if (ch === "\"") {
          if (i + 1 < text.length && text.charAt(i + 1) === "\"") {
            field += "\"";
            i += 1;
          } else {
            inQuotes = false;
          }
        } else {
          field += ch;
        }
      } else if (ch === "\"") {
        inQuotes = true;
      } else if (ch === ",") {
        row.push(field.trim());
        field = "";
      } else if (ch === "\r" || ch === "\n") {
        if (ch === "\r" && i + 1 < text.length && text.charAt(i + 1) === "\n") i += 1;
        row.push(field.trim());
        if (row.some(function (c) { return c.length > 0; })) rows.push(row);
        row = [];
        field = "";
      } else {
        field += ch;
      }
    }
    if (field.length > 0 || row.length > 0) {
      row.push(field.trim());
      if (row.some(function (c) { return c.length > 0; })) rows.push(row);
    }
    return rows;
  }

  function parseCsvTestpoints(csvText) {
    var parsed = parseCsvRows(csvText);
    if (parsed.length < 2) return { hasNumberCol: false, hasNetCol: false, rows: [] };
    var headers = parsed[0].map(function (h) { return h.trim().toLowerCase(); });
    var idxNum = headers.findIndex(function (h) { return h === "number" || h === "name" || h === "pad"; });
    var idxNet = headers.findIndex(function (h) { return h === "net"; });
    var idxX = headers.findIndex(function (h) { return h === "center x" || h === "centerx" || h === "x"; });
    var idxY = headers.findIndex(function (h) { return h === "center y" || h === "centery" || h === "y"; });
    var rows = [];
    for (var i = 1; i < parsed.length; i += 1) {
      var cols = parsed[i];
      rows.push({
        number: idxNum >= 0 && cols[idxNum] !== undefined ? cols[idxNum] : "",
        net: idxNet >= 0 && cols[idxNet] !== undefined ? cols[idxNet] : "",
        x: idxX >= 0 && cols[idxX] !== undefined ? parseFloat(cols[idxX]) : NaN,
        y: idxY >= 0 && cols[idxY] !== undefined ? parseFloat(cols[idxY]) : NaN
      });
    }
    return { hasNumberCol: idxNum >= 0, hasNetCol: idxNet >= 0, rows: rows };
  }

  async function inspectPrimitivesPresence(createdPads, createdTracks, createdSilk) {
    var present = [];
    var missing = [];
    var errors = [];
    for (var i = 0; i < createdSilk.length; i += 1) {
      var sKey = "丝印:" + createdSilk[i].id;
      try {
        var gs = await eda.pcb_PrimitiveString.get(createdSilk[i].id);
        if (gs) present.push(sKey);
        else missing.push(sKey);
      } catch (_) {
        errors.push("丝印核验失败:" + createdSilk[i].id);
      }
    }
    for (var j = 0; j < createdTracks.length; j += 1) {
      var tKey = "支路:" + createdTracks[j].id;
      try {
        var gt = await eda.pcb_PrimitiveLine.get(createdTracks[j].id);
        if (gt) present.push(tKey);
        else missing.push(tKey);
      } catch (_) {
        errors.push("支路核验失败:" + createdTracks[j].id);
      }
    }
    for (var k = 0; k < createdPads.length; k += 1) {
      var pKey = "焊盘:" + createdPads[k].id;
      try {
        var gp = await eda.pcb_PrimitivePad.get(createdPads[k].id);
        if (gp) present.push(pKey);
        else missing.push(pKey);
      } catch (_) {
        errors.push("焊盘核验失败:" + createdPads[k].id);
      }
    }
    return { present: present, missing: missing, errors: errors };
  }

  async function verifyPrimitivesRemoved(createdPads, createdTracks, createdSilk) {
    var state = await inspectPrimitivesPresence(createdPads, createdTracks, createdSilk);
    return state.present.concat(state.errors);
  }

  async function deleteCreatedPrimitives(createdPads, createdTracks, createdSilk) {
    var deleteErrors = [];
    for (var i = 0; i < createdSilk.length; i += 1) {
      try {
        var gs = await eda.pcb_PrimitiveString.get(createdSilk[i].id);
        if (gs) {
          var ds = await eda.pcb_PrimitiveString.delete(createdSilk[i].id);
          if (ds === false) deleteErrors.push("丝印:" + createdSilk[i].id);
        }
      } catch (_) { deleteErrors.push("丝印:" + createdSilk[i].id); }
    }
    for (var j = 0; j < createdTracks.length; j += 1) {
      try {
        var gt = await eda.pcb_PrimitiveLine.get(createdTracks[j].id);
        if (gt) {
          var dt = await eda.pcb_PrimitiveLine.delete(createdTracks[j].id);
          if (dt === false) deleteErrors.push("支路:" + createdTracks[j].id);
        }
      } catch (_) { deleteErrors.push("支路:" + createdTracks[j].id); }
    }
    for (var k = 0; k < createdPads.length; k += 1) {
      try {
        var gp = await eda.pcb_PrimitivePad.get(createdPads[k].id);
        if (gp) {
          var dp = await eda.pcb_PrimitivePad.delete(createdPads[k].id);
          if (dp === false) deleteErrors.push("焊盘:" + createdPads[k].id);
        }
      } catch (_) { deleteErrors.push("焊盘:" + createdPads[k].id); }
    }
    var residuals = await verifyPrimitivesRemoved(createdPads, createdTracks, createdSilk);
    var combined = Array.from(new Set(deleteErrors.concat(residuals)));
    return { ok: combined.length === 0, failures: combined };
  }

  async function applyDftInPlace(args) {
    var wp = (args && args.writePlan) || (cachedPlan && cachedPlan.write_plan);
    if (!wp || !Array.isArray(wp.testpoints) || wp.testpoints.length === 0) {
      return { ok: false, committed: false, canUndo: !!lastApplyRecord, message: "当前规划无需新增图元（全为复用或拒写），无需写入。" };
    }
    var reqPcbUuid = wp.pcb_uuid || (args && args.pcbUuid) || "";
    var reqSnapshotFp = wp.snapshot_fingerprint || (args && args.snapshotFingerprint) || "";
    if (!reqPcbUuid || !reqSnapshotFp) {
      return { ok: false, committed: false, stalePlan: true, canUndo: !!lastApplyRecord, message: "写入计划缺少板卡标识或快照指纹，请先点击「重新检查当前板子」后再写入。" };
    }
    if ((args && args.pcbUuid && wp.pcb_uuid && args.pcbUuid !== wp.pcb_uuid) ||
        (args && args.snapshotFingerprint && wp.snapshot_fingerprint && args.snapshotFingerprint !== wp.snapshot_fingerprint)) {
      return { ok: false, committed: false, stalePlan: true, canUndo: !!lastApplyRecord, message: "写入请求中的板卡标识或快照指纹不一致，已安全拦截，请重新检查当前板子。" };
    }
    var freshBoard = await readCurrentPcb();
    if (freshBoard.needOpenPcb) {
      return { ok: false, committed: false, canUndo: !!lastApplyRecord, message: freshBoard.message || "当前未打开目标 PCB，已拦截写入。" };
    }
    var freshFp = computeBoardFingerprint(freshBoard);
    if (freshBoard.pcb_uuid !== reqPcbUuid || freshFp !== reqSnapshotFp) {
      return {
        ok: false,
        committed: false,
        stalePlan: true,
        canUndo: !!lastApplyRecord,
        message: "检测到当前板卡已切换或画布内容已改动（规划快照已过期），为保证安全已拦截本次写入。请点击「重新检查当前板子」重新规划后再写入。"
      };
    }

    var padDia = isFiniteNum(wp.pad_diameter_mil) ? wp.pad_diameter_mil : DEFAULT_CFG.pad_diameter_mil;
    var targetNets = Array.from(new Set(wp.testpoints.map(function (t) { return t.net; })));

    var baseDrcRaw = await eda.pcb_Drc.checkDetailed({ includeGroups: true });
    var baseDrc = drcMultiset(baseDrcRaw);
    if (!baseDrc) {
      return { ok: false, committed: false, canUndo: !!lastApplyRecord, message: "基线原生 DRC 未能完整执行（Fail-Closed 已拦截，画布未改动）。" };
    }

    var existingPads = (await eda.pcb_PrimitivePad.getAll()) || [];
    var usedNumbers = new Set(existingPads.map(function (p) { return textOrNull(p.getState_PadNumber ? p.getState_PadNumber() : null); }));
    var nextNum = 900001;
    function allocPadNum() {
      while (usedNumbers.has(String(nextNum))) nextNum += 1;
      var s = String(nextNum);
      usedNumbers.add(s);
      nextNum += 1;
      return s;
    }

    var grp = null;
    try {
      grp = await eda.pcb_Document.beginCommandGroup("BoardBringup DFT 补点");
    } catch (beginErr) {
      return {
        ok: false,
        committed: false,
        canUndo: !!lastApplyRecord,
        message: "无法建立原生写入命令组（" + String(beginErr && beginErr.message || beginErr) + "），Fail-Closed 已拦截，画布未改动。"
      };
    }
    var groupId = grp && typeof grp.groupId === "string" && grp.groupId.trim() ? grp.groupId : null;
    if (!groupId) {
      return {
        ok: false,
        committed: false,
        canUndo: !!lastApplyRecord,
        message: "无法建立原生写入命令组（未返回有效 groupId），Fail-Closed 已拦截，画布未改动。"
      };
    }
    var createdPads = [];
    var createdTracks = [];
    var createdSilk = [];
    var gates = [];

    async function rollbackAll() {
      var rolled = false;
      if (groupId) {
        try { rolled = (await eda.pcb_Document.rollbackCommandGroup(groupId)) === true; } catch (_) { rolled = false; }
      }
      if (rolled) {
        var afterGroupResiduals = await verifyPrimitivesRemoved(createdPads, createdTracks, createdSilk);
        if (afterGroupResiduals.length === 0) return { ok: true, failures: [] };
      }
      return await deleteCreatedPrimitives(createdPads, createdTracks, createdSilk);
    }

    try {
      for (var ti = 0; ti < wp.testpoints.length; ti += 1) {
        var tp = wp.testpoints[ti];
        var pNum = allocPadNum();
        var pad = await eda.pcb_PrimitivePad.create(
          layerToId(tp.layer || "TopLayer"), pNum, tp.x, tp.y, 0,
          ["ELLIPSE", padDia, padDia], tp.net, null, 0, 0, 0, false, 1
        );
        if (!pad) throw new Error("创建原生 TEST 焊盘失败: " + tp.net);
        createdPads.push({ id: safeId(pad), number: pNum, net: tp.net, x: tp.x, y: tp.y, layer: canonLayer(tp.layer || "TopLayer") });
      }
      var tracks = Array.isArray(wp.tracks) ? wp.tracks : [];
      for (var li = 0; li < tracks.length; li += 1) {
        var tr = tracks[li];
        var tw = tr.width || 10;
        var ln = await eda.pcb_PrimitiveLine.create(
          tr.net, layerToId(tr.layer || "TopLayer"),
          tr.start[0], tr.start[1], tr.end[0], tr.end[1], tw, false
        );
        if (!ln) throw new Error("创建 L4 短支路失败: " + tr.net);
        createdTracks.push({ id: safeId(ln), net: tr.net, layer: canonLayer(tr.layer || "TopLayer"), start: tr.start, end: tr.end, width: tw });
      }
      var silks = Array.isArray(wp.silkscreen) ? wp.silkscreen : [];
      for (var si = 0; si < silks.length; si += 1) {
        var sk = silks[si];
        var sh = sk.height || 40;
        var st = await eda.pcb_PrimitiveString.create(
          layerToId(sk.layer || "TopSilkscreen"), sk.x, sk.y, sk.text, "",
          sh, 6, 5, 0, false, 0, false, false
        );
        if (!st) throw new Error("创建丝印文字失败: " + sk.text);
        createdSilk.push({ id: safeId(st), text: sk.text, layer: canonLayer(sk.layer || "TopSilkscreen"), x: sk.x, y: sk.y, height: sh });
      }

      // 门禁 1：原地回读核对（焊盘编号/类型/网络/层/坐标/尺寸 + 支路 + 丝印逐项校验）
      var rbOk = true;
      var rbErrors = [];
      for (var rpi = 0; rpi < createdPads.length; rpi += 1) {
        var cp = createdPads[rpi];
        var gp = await eda.pcb_PrimitivePad.get(cp.id);
        var gpShape = gp && gp.getState_Pad ? gp.getState_Pad() : null;
        var gpNum = gp && gp.getState_PadNumber ? textOrNull(gp.getState_PadNumber()) : null;
        if (!gp || gp.getState_PadType() !== 1 || gpNum !== cp.number || textOrNull(gp.getState_Net()) !== cp.net ||
            canonLayer(gp.getState_Layer()) !== cp.layer ||
            !nearPt([Number(gp.getState_X()), Number(gp.getState_Y())], [cp.x, cp.y], 0.11) ||
            !Array.isArray(gpShape) || Math.abs(Number(gpShape[1]) - padDia) > 0.11 || Math.abs(Number(gpShape[2]) - padDia) > 0.11) {
          rbOk = false;
          rbErrors.push("焊盘回读不匹配: " + cp.net + " (#" + cp.number + ")");
        }
      }
      for (var rti = 0; rti < createdTracks.length; rti += 1) {
        var ct = createdTracks[rti];
        var gt = await eda.pcb_PrimitiveLine.get(ct.id);
        if (!gt) {
          rbOk = false;
          rbErrors.push("支路回读缺失: " + ct.net);
        } else {
          var gs = [Number(gt.getState_StartX()), Number(gt.getState_StartY())];
          var ge = [Number(gt.getState_EndX()), Number(gt.getState_EndY())];
          var epMatch = (nearPt(gs, ct.start, 0.11) && nearPt(ge, ct.end, 0.11)) ||
            (nearPt(gs, ct.end, 0.11) && nearPt(ge, ct.start, 0.11));
          if (textOrNull(gt.getState_Net()) !== ct.net || canonLayer(gt.getState_Layer()) !== ct.layer ||
              Math.abs(Number(gt.getState_LineWidth()) - ct.width) > 0.11 || !epMatch) {
            rbOk = false;
            rbErrors.push("支路回读属性不匹配: " + ct.net);
          }
        }
      }
      for (var rsi = 0; rsi < createdSilk.length; rsi += 1) {
        var cs = createdSilk[rsi];
        var gstr = await eda.pcb_PrimitiveString.get(cs.id);
        if (!gstr || textOrNull(gstr.getState_Text()) !== cs.text ||
            canonLayer(gstr.getState_Layer()) !== cs.layer ||
            !nearPt([Number(gstr.getState_X()), Number(gstr.getState_Y())], [cs.x, cs.y], 0.11) ||
            Math.abs(Number(gstr.getState_FontSize()) - cs.height) > 0.11) {
          rbOk = false;
          rbErrors.push("丝印回读不匹配: " + cs.text);
        }
      }
      gates.push({
        id: "created_readback",
        title: "图元回读核验",
        status: rbOk ? "pass" : "fail",
        detail: rbOk ? ("已逐项回读确认 " + createdPads.length + " 个 TEST 焊盘、" + createdTracks.length + " 条支路、" + createdSilk.length + " 处丝印") : rbErrors.join("；")
      });

      // 门禁 2：目标网络 0 飞线
      var remainRat = 0;
      for (var ni = 0; ni < targetNets.length; ni += 1) {
        var rlist = await readAllRatlines(targetNets[ni]);
        remainRat += rlist.length;
      }
      gates.push({
        id: "ratline_zero",
        title: "目标网络 0 飞线",
        status: remainRat === 0 ? "pass" : "fail",
        detail: remainRat === 0 ? ("受影响 " + targetNets.length + " 个网络均为 0 飞线") : ("检测到 " + remainRat + " 条残留飞线")
      });

      // 门禁 3：完整原生 DRC 0 新增违例
      var afterDrcRaw = await eda.pcb_Drc.checkDetailed({ includeGroups: true });
      var afterDrc = drcMultiset(afterDrcRaw);
      var newViol = afterDrc ? countNewDrc(baseDrc, afterDrc) : -1;
      gates.push({
        id: "detailed_drc",
        title: "原生 DRC 零新增违例",
        status: (afterDrc && newViol === 0) ? "pass" : "fail",
        detail: !afterDrc ? "原生 DRC 返回不完整态（INCOMPLETE_RESULT）" : (newViol === 0 ? "原生 DRC 完整通过，0 新增违例" : ("新增 " + newViol + " 条 DRC 违例"))
      });

      // 门禁 4：测试点 CSV 导出核验（要求编号列全表全局唯一精确匹配且网络一致）
      var tpOk = true;
      var tpDetail = "";
      try {
        var file = await eda.pcb_ManufactureData.getTestPointFile("boardbringup-testpoints", "csv");
        var csv = typeof file === "string" ? file : (file && typeof file.text === "function" ? await file.text() : "");
        var parsedCsv = parseCsvTestpoints(csv);
        if (!parsedCsv.hasNumberCol || !parsedCsv.hasNetCol) {
          tpOk = false;
          tpDetail = "测试点 CSV 缺少 Number 或 Net 表头列，拒绝假通过";
        } else {
          var matched = 0;
          var csvErrors = [];
          for (var cpi = 0; cpi < createdPads.length; cpi += 1) {
            var item = createdPads[cpi];
            var byNumber = parsedCsv.rows.filter(function (row) {
              return row.number === item.number;
            });
            if (byNumber.length === 1 && byNumber[0].net === item.net) {
              matched += 1;
            } else {
              csvErrors.push("#" + item.number + " 匹配行数=" + byNumber.length);
            }
          }
          tpOk = matched === createdPads.length;
          tpDetail = tpOk
            ? ("测试点 CSV 已按焊盘编号全局唯一匹配全部 " + matched + " 个新增点位")
            : ("CSV 全局唯一匹配仅 " + matched + "/" + createdPads.length + " 个（" + csvErrors.join("，") + "）");
        }
      } catch (e) {
        tpOk = false;
        tpDetail = "测试点导出异常: " + String(e && e.message || e);
      }
      gates.push({
        id: "testpoint_export",
        title: "测试点 CSV 导出核验",
        status: tpOk ? "pass" : "fail",
        detail: tpDetail
      });

      var allPass = gates.every(function (g) { return g.status === "pass"; });
      if (!allPass) {
        var rbRes = await rollbackAll();
        return {
          ok: false,
          committed: false,
          rolledBack: rbRes.ok,
          rollbackFailures: rbRes.failures,
          gates: gates,
          message: rbRes.ok
            ? "有门禁未通过，已自动回滚本次写入，画布恢复原状。"
            : ("有门禁未通过且自动回滚存在残留（" + rbRes.failures.join("、") + "），请立即在 EDA 中按 Ctrl+Z 并核查画布！")
        };
      }

      var committed = false;
      try {
        committed = (await eda.pcb_Document.commitCommandGroup(groupId)) === true;
      } catch (_) { committed = false; }
      if (!committed) {
        var rbCommit = await rollbackAll();
        return {
          ok: false,
          committed: false,
          rolledBack: rbCommit.ok,
          canUndo: !!lastApplyRecord,
          rollbackFailures: rbCommit.failures,
          gates: gates,
          message: rbCommit.ok
            ? "原生命令组提交未返回成功，已安全回滚本次写入。"
            : ("原生命令组提交失败且回滚不完整（" + rbCommit.failures.join("、") + "），请按 Ctrl+Z 核查画布！")
        };
      }
      var newIds = createdPads.map(function (p) { return p.id; })
        .concat(createdTracks.map(function (t) { return t.id; }))
        .concat(createdSilk.map(function (s) { return s.id; }));
      var postBoard = null;
      try { postBoard = await readCurrentPcb(); } catch (_) { postBoard = null; }
      var afterFp = postBoard && !postBoard.needOpenPcb ? computeBoardFingerprint(postBoard) : "";
      lastApplyRecord = {
        groupId: groupId,
        pcbUuid: freshBoard.pcb_uuid,
        afterFingerprint: afterFp,
        createdIds: newIds,
        createdPads: createdPads,
        createdTracks: createdTracks,
        createdSilk: createdSilk
      };
      try {
        await eda.pcb_SelectControl.clearSelected();
        await eda.pcb_SelectControl.doSelectPrimitives(newIds);
        await eda.dmt_EditorControl.zoomToSelectedPrimitives();
      } catch (_) {}
      return {
        ok: true,
        committed: true,
        rolledBack: false,
        canUndo: true,
        gates: gates,
        createdPads: createdPads,
        createdIds: newIds,
        message: "4 道门禁全部通过！已写入 " + createdPads.length + " 个原生 TEST 测试点并高亮定位（未强制覆写原文件，可随时 Ctrl+Z 撤销或按 Ctrl+S 保存）。"
      };
    } catch (err) {
      var rbErr = await rollbackAll();
      return {
        ok: false,
        committed: false,
        rolledBack: rbErr.ok,
        canUndo: !!lastApplyRecord,
        rollbackFailures: rbErr.failures,
        gates: gates,
        message: rbErr.ok
          ? ("写入异常已自动回滚：" + String(err && err.message || err))
          : ("写入异常且回滚存在残留（" + rbErr.failures.join("、") + "），请按 Ctrl+Z 核查画布！原错误：" + String(err && err.message || err))
      };
    }
  }

  async function handleRpc(req) {
    var action = req && req.action ? String(req.action) : "ping";
    var data = (req && req.data) || {};
    if (action === "ping") return { ok: true, version: VERSION, initialTab: pendingInitialTab };
    if (action === "getContext") {
      var ctx = await getActivePcbContext();
      if (lastApplyRecord && lastApplyRecord.pcbUuid && (!ctx.activePcb || ctx.activePcb.uuid !== lastApplyRecord.pcbUuid)) {
        lastApplyRecord = null;
      }
      var tab = pendingInitialTab;
      try {
        var stored = await eda.sys_Storage.getExtensionUserConfig("initialTab");
        if (stored === "dft" || stored === "bringup") tab = stored;
      } catch (_) {}
      return Object.assign({ ok: true, version: VERSION, initialTab: tab, canUndo: !!lastApplyRecord }, ctx);
    }
    if (action === "openPcbDocument") {
      var after = await openPcbDocument(data.uuid);
      return Object.assign({ ok: true }, after);
    }
    if (action === "scanBoard") {
      var board = await readCurrentPcb();
      if (board.needOpenPcb) return Object.assign({ ok: false }, board);
      if (lastApplyRecord && lastApplyRecord.pcbUuid && lastApplyRecord.pcbUuid !== board.pcb_uuid) {
        lastApplyRecord = null;
      }
      var plan = planDft(board, data.planOptions || {});
      cachedPlan = plan;
      var spec = inferBringupSpec(board);
      var bringup = evaluateBringup(board, spec, [], []);
      return {
        ok: true,
        canUndo: !!lastApplyRecord,
        boardSummary: {
          project_name: board.project_name,
          board_name: board.board_name,
          pcb_uuid: board.pcb_uuid,
          net_count: board.nets.length,
          pad_count: board.pads.length,
          track_count: board.tracks.length,
          via_count: board.vias.length,
          pour_count: board.pours.length,
          testpoint_count: board.testpoints.length,
          ratline_count: board.ratlines.length,
          outline_loops: extractBoardOutline(board).length,
          warnings: board.warnings
        },
        nets: board.nets.map(function (n) { return n.name; }),
        plan: plan,
        spec: spec,
        soldering_watchlist: spec.soldering_watchlist || [],
        bringup: bringup
      };
    }
    if (action === "planDft") {
      if (!cachedBoard) cachedBoard = await readCurrentPcb();
      if (cachedBoard.needOpenPcb) return Object.assign({ ok: false }, cachedBoard);
      cachedPlan = planDft(cachedBoard, data.planOptions || {});
      return { ok: true, plan: cachedPlan };
    }
    if (action === "locate") {
      return await locateOnCanvas(data);
    }
    if (action === "applyDft") {
      var applyRes = await applyDftInPlace(data);
      if (applyRes && applyRes.canUndo === undefined) applyRes.canUndo = !!lastApplyRecord;
      return applyRes;
    }
    if (action === "undoLastApply") {
      if (!lastApplyRecord) {
        return {
          ok: false,
          canUndo: false,
          committed: false,
          message: "本次还没有通过助手新增过测点，为避免误撤您自己的 PCB 编辑已拦截（普通画布撤销请直接按 Ctrl+Z）。"
        };
      }
      var curBoard = await readCurrentPcb();
      if (curBoard.needOpenPcb || (lastApplyRecord.pcbUuid && curBoard.pcb_uuid !== lastApplyRecord.pcbUuid)) {
        lastApplyRecord = null;
        return {
          ok: false,
          canUndo: false,
          committed: false,
          message: "当前已切换到其他 PCB 文档，为防止误撤已取消撤销操作。"
        };
      }
      var rec = lastApplyRecord;
      var beforePresence = await inspectPrimitivesPresence(
        rec.createdPads || [],
        rec.createdTracks || [],
        rec.createdSilk || []
      );
      if (beforePresence.present.length === 0 && beforePresence.errors.length === 0) {
        if (rec.pendingUncommittedUndo) {
          var retryCommitted = false;
          if (rec.lastUndoGroupId) {
            try {
              retryCommitted = (await eda.pcb_Document.commitCommandGroup(rec.lastUndoGroupId)) === true;
            } catch (_) { retryCommitted = false; }
          }
          var afterRetry = await inspectPrimitivesPresence(
            rec.createdPads || [],
            rec.createdTracks || [],
            rec.createdSilk || []
          );
          if (retryCommitted && afterRetry.present.length === 0 && afterRetry.errors.length === 0) {
            lastApplyRecord = null;
            return {
              ok: true,
              canUndo: false,
              committed: true,
              remainingFailures: [],
              message: "已完成上次未提交的撤销命令组提交并回读确认画布已清空。"
            };
          }
          return {
            ok: false,
            canUndo: true,
            committed: false,
            remainingFailures: afterRetry.present.concat(afterRetry.errors),
            message: "上次撤销命令组仍未确认提交，已保留撤销记录支持继续重试，也可在 EDA 中按 Ctrl+Z 核查画布。"
          };
        }
        lastApplyRecord = null;
        return {
          ok: false,
          canUndo: false,
          committed: false,
          message: "上次通过助手新增的测点已不在画布中（可能已被手动删除或 Ctrl+Z 撤销）。"
        };
      }
      if (beforePresence.errors.length > 0) {
        return {
          ok: false,
          canUndo: true,
          committed: false,
          rolledBack: false,
          remainingFailures: beforePresence.errors,
          message: "撤销前图元回读失败（" + beforePresence.errors.join("、") + "），为保护画布安全已取消本次撤销，请稍后重试或按 Ctrl+Z。"
        };
      }
      var expectedKeys = beforePresence.present.slice();
      // 严禁调用全局命令组撤销，统一在独立命令组内按插件记录的精确图元 ID 删除并逐项回读核验
      var uGrp = null;
      try {
        uGrp = await eda.pcb_Document.beginCommandGroup("BoardBringup 精确撤销上次补点");
      } catch (grpErr) {
        return {
          ok: false,
          canUndo: true,
          committed: false,
          message: "无法开启原生撤销命令组（" + String(grpErr && grpErr.message || grpErr) + "），为保护画布安全已取消本次撤销（画布未改动），请稍后重试或按 Ctrl+Z。"
        };
      }
      if (!uGrp || typeof uGrp.groupId !== "string" || !uGrp.groupId.trim()) {
        return {
          ok: false,
          canUndo: true,
          committed: false,
          message: "原生撤销命令组未返回有效 groupId，为保护画布安全已拦截本次撤销（画布未改动），请按 Ctrl+Z。"
        };
      }
      var uGroupId = uGrp.groupId;
      var delRes = await deleteCreatedPrimitives(
        rec.createdPads || [], rec.createdTracks || [], rec.createdSilk || []
      );
      var committedUndo = false;
      if (delRes.ok) {
        try {
          committedUndo = (await eda.pcb_Document.commitCommandGroup(uGroupId)) === true;
        } catch (_) { committedUndo = false; }
      }
      var undoOk = delRes.ok && committedUndo;
      if (!undoOk) {
        var rbOk = false;
        try {
          rbOk = (await eda.pcb_Document.rollbackCommandGroup(uGroupId)) === true;
        } catch (_) { rbOk = false; }
        var afterRb = await inspectPrimitivesPresence(
          rec.createdPads || [], rec.createdTracks || [], rec.createdSilk || []
        );
        var allExpectedRestored = rbOk &&
          afterRb.errors.length === 0 &&
          expectedKeys.length > 0 &&
          expectedKeys.every(function (k) { return afterRb.present.indexOf(k) >= 0; });
        if (allExpectedRestored) {
          rec.pendingUncommittedUndo = false;
          rec.lastUndoGroupId = null;
        } else {
          rec.pendingUncommittedUndo = true;
          rec.lastUndoGroupId = uGroupId;
        }
        var combinedFailures = Array.from(new Set(delRes.failures.concat(afterRb.errors)));
        return {
          ok: false,
          canUndo: true,
          committed: false,
          rolledBack: allExpectedRestored,
          remainingFailures: combinedFailures,
          message: !delRes.ok
            ? ("精确撤销存在残留（" + combinedFailures.join("、") + "），" + (allExpectedRestored ? "已回滚本次撤销尝试并" : "") + "保留撤销记录支持重试，也可在 EDA 中按 Ctrl+Z 核查画布。")
            : (allExpectedRestored
              ? "撤销命令组提交未返回确认，已完整回滚恢复并保留撤销记录，请重试撤销。"
              : "撤销命令组提交未确认且回滚未能完整验证恢复，已保留撤销记录支持继续重试。")
        };
      }
      lastApplyRecord = null;
      return {
        ok: true,
        canUndo: false,
        committed: true,
        remainingFailures: [],
        message: "已按图元 ID 精确清除上次助手新增的测点并回读确认清空（未触碰您的其他画布编辑）。"
      };
    }
    if (action === "savePcb") {
      var saved = await eda.pcb_Document.save();
      return { ok: saved === true, saved: saved === true, message: saved === true ? "当前 PCB 文档已保存。" : "保存未返回确认，请在 EDA 中按 Ctrl+S 保存。" };
    }
    if (action === "inferSpec") {
      if (!cachedBoard) cachedBoard = await readCurrentPcb();
      if (cachedBoard.needOpenPcb) return Object.assign({ ok: false }, cachedBoard);
      var sp = inferBringupSpec(cachedBoard);
      return { ok: true, spec: sp, soldering_watchlist: sp.soldering_watchlist || [], bringup: evaluateBringup(cachedBoard, sp, [], []) };
    }
    if (action === "evaluateBringup") {
      if (!cachedBoard) cachedBoard = await readCurrentPcb();
      if (cachedBoard.needOpenPcb) return Object.assign({ ok: false }, cachedBoard);
      return { ok: true, bringup: evaluateBringup(cachedBoard, data.spec, data.observations || [], data.completedStages || []) };
    }
    if (action === "exportOfflineHtml") {
      var html = buildOfflineWorkbenchHtml(cachedBoard || { board_name: "PCB" }, data.spec || {}, data.bringup || {});
      var filename = String((data.filename || ((cachedBoard && cachedBoard.board_name) || "boardbringup")) + "_bringup.html").replace(/[\\/:*?"<>|]/g, "_");
      try {
        if (eda.sys_FileSystem && typeof eda.sys_FileSystem.saveFile === "function") {
          await eda.sys_FileSystem.saveFile(new Blob([html], { type: "text/html;charset=utf-8" }), filename);
          return { ok: true, savedDirectly: true, filename: filename, message: "离线排障工作台已导出：" + filename };
        }
      } catch (_) {}
      return { ok: true, savedDirectly: false, fallbackDownload: true, filename: filename, html: html };
    }
    if (action === "openExternalStudio") {
      var okExt = await launchExternalStudio(data.mode || "open");
      return { ok: okExt };
    }
    return { ok: false, message: "未知操作: " + action };
  }

  function ensureRpc() {
    if (rpcRegistered || typeof eda === "undefined" || !eda.sys_MessageBus) return;
    rpcRegistered = true;
    try {
      if (typeof eda.sys_MessageBus.rpcService === "function") {
        eda.sys_MessageBus.rpcService(RPC_CHANNEL, async function (req) {
          try {
            return await handleRpc(req);
          } catch (err) {
            return { ok: false, message: String(err && err.message || err) };
          }
        });
      }
    } catch (_) {}
    try {
      if (typeof eda.sys_MessageBus.subscribe === "function") {
        eda.sys_MessageBus.subscribe(REQ_TOPIC, async function (msg) {
          if (!msg || !msg.reqId) return;
          var res;
          try { res = await handleRpc(msg); } catch (err) { res = { ok: false, message: String(err && err.message || err) }; }
          try { eda.sys_MessageBus.publish(RES_TOPIC, { reqId: msg.reqId, res: res }); } catch (_) {}
        });
      }
    } catch (_) {}
  }

  async function openEmbeddedPanel(initialTab) {
    ensureRpc();
    pendingInitialTab = initialTab === "bringup" ? "bringup" : "dft";
    try {
      if (eda.sys_Storage && typeof eda.sys_Storage.setExtensionUserConfig === "function") {
        await eda.sys_Storage.setExtensionUserConfig("initialTab", pendingInitialTab);
      }
    } catch (_) {}
    try {
      var exists = typeof eda.sys_IFrame.isIFrameAlreadyExist === "function"
        ? await eda.sys_IFrame.isIFrameAlreadyExist(PANEL_ID)
        : false;
      if (exists && typeof eda.sys_IFrame.showIFrame === "function") {
        try { eda.sys_MessageBus.publish(TAB_TOPIC, { tab: pendingInitialTab }); } catch (_) {}
        await eda.sys_IFrame.showIFrame(PANEL_ID);
        return true;
      }
    } catch (_) {}
    try {
      await eda.sys_IFrame.openIFrame("/iframe/panel.html", 860, 600, PANEL_ID, {
        title: "BoardBringup · 新手焊接与通电助手",
        maximizeButton: true,
        minimizeButton: true,
        minimizeStyle: "collapsed",
        grayscaleMask: false
      });
      return true;
    } catch (_) {
      try {
        await eda.sys_IFrame.openIFrame("/iframe/panel.html", 860, 600);
        return true;
      } catch (err) {
        try {
          await eda.sys_Message.showToastMessage("打开内置面板失败：" + String(err && err.message || err));
        } catch (_) {}
        return false;
      }
    }
  }

  function cleanProject(value) {
    if (typeof value !== "string") return null;
    var name = value.replace(/[\p{Cc}\p{Cf}]/gu, "").replace(/[\/\\]/g, "").replace(/\.\./g, "").trim();
    name = Array.from(name).slice(0, 120).join("");
    return name || null;
  }

  function cleanUuid(value) {
    return typeof value === "string" && /^[A-Za-z0-9_-]{1,64}$/.test(value) ? value : null;
  }

  async function launchExternalStudio(action) {
    try {
      var project = null;
      var uuid = null;
      try {
        var info = await eda.dmt_Project.getCurrentProjectInfo();
        if (info && typeof info === "object") {
          project = cleanProject(info.friendlyName) || cleanProject(info.name);
          uuid = cleanUuid(info.uuid);
        }
      } catch (_) {}
      var uri = "boardbringup://launch?v=1&action=" + action;
      if (project) uri += "&project=" + encodeURIComponent(project);
      if (uuid) uri += "&uuid=" + encodeURIComponent(uuid);
      var opened = await eda.sys_Window.open(uri, "_blank");
      if (opened === false) throw new Error("Protocol launch rejected");
      await eda.sys_Message.showToastMessage("已请求打开外部独立副本 Studio；未安装 Python 时请直接使用内置面板。");
      return true;
    } catch (_) {
      await eda.sys_Message.showToastMessage("未检测到外部 Studio，已打开使用指引（日常推荐直接使用内置面板）。");
      return openGuide();
    }
  }

  function activate() {
    ensureRpc();
    return true;
  }

  function openPanel() { return openEmbeddedPanel("dft"); }
  function openDft() { return openEmbeddedPanel("dft"); }
  function openWorkbench() { return openEmbeddedPanel("bringup"); }

  async function openGuide() {
    try {
      await eda.sys_IFrame.openIFrame("/iframe/guide.html", 720, 560, GUIDE_ID, {
        title: "BoardBringup · 30 秒新手教程",
        maximizeButton: true,
        minimizeButton: true,
        minimizeStyle: "collapsed",
        grayscaleMask: false
      });
      return true;
    } catch (_) {
      try {
        await eda.sys_IFrame.openIFrame("/iframe/guide.html", 720, 560);
        return true;
      } catch (__) {
        try {
          await eda.sys_Message.showToastMessage("无法打开指引页面，请直接点击 BoardBringup -> 打开内置面板。");
        } catch (___) {}
        return false;
      }
    }
  }

  function openStudio() { return launchExternalStudio("open"); }

  function about() {
    return eda.sys_Message.showToastMessage("BoardBringup " + VERSION + " · 嘉立创 EDA 原生内嵌 DFT 与回板排障面板 · MIT");
  }

  var _engine = {
    DEFAULT_CFG: DEFAULT_CFG,
    REASON_ZH: REASON_ZH,
    extractBoardOutline: extractBoardOutline,
    buildGeometryIndex: buildGeometryIndex,
    computeBoardFingerprint: computeBoardFingerprint,
    parseCsvTestpoints: parseCsvTestpoints,
    planDft: planDft,
    inferBringupSpec: inferBringupSpec,
    buildBringupPlan: buildBringupPlan,
    buildSolderingWatchlist: buildSolderingWatchlist,
    buildPowerTopology: buildPowerTopology,
    evaluateBringup: evaluateBringup,
    buildOfflineWorkbenchHtml: buildOfflineWorkbenchHtml,
    hasNegativeVoltage: hasNegativeVoltage,
    extractRailVoltage: extractRailVoltage,
    isGroundName: isGroundName,
    inferNetRole: inferNetRole
  };

  return {
    activate: activate,
    openPanel: openPanel,
    openDft: openDft,
    openWorkbench: openWorkbench,
    openGuide: openGuide,
    openStudio: openStudio,
    about: about,
    _engine: _engine
  };
})();
