/* Official invoke code-file body. No caller-supplied executable code is used. */
return (async () => {
    const args = __CLI__.args ?? {};
    const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
    const compare = (a, b) => a < b ? -1 : a > b ? 1 : 0;
    const warnings = [];
    const opaqueRecords = [];
    const number = (value, label) => {
        if (typeof value !== "number" || !Number.isFinite(value)) {
            throw new Error(`${label}: expected a finite number`);
        }
        return value;
    };
    const size = (value, label) => {
        const result = number(value, label);
        if (result < 0) throw new Error(`${label}: negative dimension`);
        return result;
    };
    const identity = primitive => {
        const value = primitive.getState_PrimitiveId();
        if (value === undefined || value === null || String(value).length === 0) {
            throw new Error("Primitive has no identity");
        }
        return String(value);
    };
    const textOrNull = value => value === undefined || value === null ||
        String(value).trim() === "" ? null : String(value);
    const layerName = value => {
        const names = {1: "TopLayer", 2: "BottomLayer", 3: "TopSilkscreen",
            4: "BottomSilkscreen", 11: "BoardOutline", 12: "MultiLayer",
            14: "Mechanical14"};
        if (typeof value === "string" && value.length > 0) return value;
        if (typeof value === "number" && Number.isInteger(value)) {
            return names[value] ?? `Layer_${value}`;
        }
        throw new Error(`Invalid layer: ${String(value)}`);
    };
    const isCopperLayer = value => {
        if (typeof value === "number") {
            return Number.isInteger(value) && (value === 1 || value === 2 || (value >= 15 && value <= 44));
        }
        if (typeof value !== "string") return false;
        const name = value.trim().toLowerCase().replace(/[\s_-]/g, "");
        if (/^\d+$/.test(name)) return isCopperLayer(Number(name));
        if (["toplayer", "bottomlayer", "top", "bottom"].includes(name)) return true;
        if (/^innerlayer\d+$/.test(name)) return true;
        const numbered = /^layer(\d+)$/.exec(name);
        return numbered !== null && isCopperLayer(Number(numbered[1]));
    };
    // Only serializable native state enters snapshot evidence; retain polygon sources.
    const stableValue = (value, label, ancestors = new Set()) => {
        if (value === null || typeof value === "string" || typeof value === "boolean") return value;
        if (typeof value === "number") return number(value, label);
        if (!value || typeof value !== "object") throw new Error(`${label}: unsupported native state`);
        if (ancestors.has(value)) throw new Error(`${label}: cyclic native state`);
        ancestors.add(value);
        let result;
        if (typeof value.getSource === "function") {
            result = stableValue(value.getSource(), `${label} source`, ancestors);
        } else if (Array.isArray(value)) {
            result = value.map((item, index) => stableValue(item, `${label}[${index}]`, ancestors));
        } else {
            const prototype = Object.getPrototypeOf(value);
            if (prototype !== Object.prototype && prototype !== null) {
                throw new Error(`${label}: native state has no serializable source`);
            }
            result = Object.fromEntries(Object.keys(value).sort(compare)
                .map(key => [key, stableValue(value[key], `${label}.${key}`, ancestors)]));
        }
        ancestors.delete(value);
        return result;
    };
    const primitiveState = primitive => {
        const id = identity(primitive);
        const getters = new Set();
        for (let object = primitive; object !== null; object = Object.getPrototypeOf(object)) {
            for (const key of Object.getOwnPropertyNames(object)) {
                if (key.startsWith("getState_") && typeof primitive[key] === "function") getters.add(key);
            }
        }
        const state = {};
        for (const key of [...getters].sort(compare)) {
            const value = primitive[key]();
            if (value !== undefined) state[key.slice("getState_".length)] = stableValue(value, `${id} ${key}`);
        }
        return state;
    };
    const point = (value, label) => {
        if (Array.isArray(value)) {
            if (value.length !== 2) throw new Error(`${label}: invalid coordinate`);
            return [number(value[0], label), number(value[1], label)];
        }
        if (value && typeof value === "object") {
            return [number(value.x, label), number(value.y, label)];
        }
        throw new Error(`${label}: invalid coordinate`);
    };
    const ratline = (item, index) => {
        const start = point(item.start ?? [item.startX, item.startY], "ratline start");
        const end = point(item.end ?? [item.endX, item.endY], "ratline end");
        const net = textOrNull(item.net ?? item.netName);
        if (net === null) throw new Error("Ratline has no network name");
        const objectIds = item.object_ids ?? item.objectIds ?? [];
        if (!Array.isArray(objectIds)) throw new Error("Invalid ratline object IDs");
        return {id: String(item.id ?? item.primitiveId ?? `ratline:${index}:${net}:${start}:${end}`),
            net, start, end, object_ids: objectIds.map(String)};
    };
    const ratlinePage = async cursor => {
        const page = await eda.pcb_Document.getRatlines({cursor, limit: 100});
        if (!page || typeof page.hasMore !== "boolean") {
            throw new Error("Ratline API returned an incomplete page");
        }
        const items = page.ratlines ?? page.items;
        if (!Array.isArray(items)) throw new Error("Ratline page has no items array");
        const next = page.nextCursor ?? page.cursor ?? null;
        if (page.hasMore && (next === null || String(next) === String(cursor))) {
            throw new Error("Ratline pagination did not advance");
        }
        return {items, hasMore: page.hasMore,
            nextCursor: page.hasMore ? String(next) : null};
    };

    let project;
    let pcbs;
    for (let attempt = 0; attempt < 24; attempt += 1) {
        project = await eda.dmt_Project.getCurrentProjectInfo();
        pcbs = await eda.dmt_Pcb.getAllPcbsInfo();
        if (project && Array.isArray(pcbs) && pcbs.length > 0) break;
        await sleep(250);
    }
    if (!project || !Array.isArray(pcbs) || pcbs.length === 0) {
        throw new Error("Project/PCB information was not ready after 24 polls");
    }
    pcbs.sort((a, b) => compare(String(a.name), String(b.name)) ||
        compare(String(a.uuid), String(b.uuid)));
    let current = await eda.dmt_SelectControl.getCurrentDocumentInfo();
    const currentUuid = info => info?.uuid ?? info?.documentUuid;
    const selected = args.pcbUuid
        ? pcbs.find(pcb => pcb.uuid === args.pcbUuid)
        : args.pcbName ? pcbs.find(pcb => pcb.name === args.pcbName)
            : pcbs.find(pcb => pcb.uuid === currentUuid(current)) ?? pcbs[0];
    if (!selected) throw new Error("Requested PCB was not found in the staged project");
    if (args.pcbUuid && args.pcbName && selected.name !== args.pcbName) {
        throw new Error("PCB UUID and name selectors refer to different boards");
    }
    if (currentUuid(current) !== selected.uuid) {
        const tabId = await eda.dmt_EditorControl.openDocument(selected.uuid);
        await eda.dmt_EditorControl.activateDocument(tabId);
        for (let attempt = 0; attempt < 24; attempt += 1) {
            current = await eda.dmt_SelectControl.getCurrentDocumentInfo();
            if (currentUuid(current) === selected.uuid) break;
            await sleep(250);
        }
    }
    if (currentUuid(current) !== selected.uuid) throw new Error("PCB activation timed out");

    const operation = args.operation ?? "read_board";
    if (operation === "save") return await eda.pcb_Document.save();
    if (operation === "detailed_drc") {
        return args.profile?.ruleIds?.length > 0
            ? await eda.pcb_Drc.checkDetailed(args.profile)
            : await eda.pcb_Drc.checkDetailed();
    }
    if (operation === "export_testpoints") {
        const file = await eda.pcb_ManufactureData.getTestPointFile("boardbringup-testpoints", "csv");
        if (typeof file === "string") return {csv: file};
        if (file && typeof file.text === "function") return {csv: await file.text()};
        throw new Error("Testpoint export did not return CSV text or a readable File");
    }
    if (operation === "ratline_page") {
        const page = await ratlinePage(args.cursor ?? undefined);
        return {ratlines: page.items.map((item, index) => ratline(item, `${args.cursor ?? "first"}:${index}`))
            .filter(item => item.net === args.net),
            next_cursor: page.nextCursor, complete: !page.hasMore};
    }
    if (operation !== "read_board") throw new Error(`Unsupported bridge operation: ${operation}`);

    const [standalone, nativeComponents, lines, nativeVias, nativePours,
        nativePoured, nativeFills, nativeRegions, nativeNets, nativeArcs, nativePolylines] = await Promise.all([
        eda.pcb_PrimitivePad.getAll(), eda.pcb_PrimitiveComponent.getAll(),
        eda.pcb_PrimitiveLine.getAll(), eda.pcb_PrimitiveVia.getAll(),
        eda.pcb_PrimitivePour.getAll(), eda.pcb_PrimitivePoured.getAll(),
        eda.pcb_PrimitiveFill.getAll(), eda.pcb_PrimitiveRegion.getAll(),
        eda.pcb_Net.getAllNetsName(), eda.pcb_PrimitiveArc.getAll(), eda.pcb_PrimitivePolyline.getAll()
    ]);
    for (const collection of [standalone, nativeComponents, lines, nativeVias,
        nativePours, nativePoured, nativeFills, nativeRegions, nativeNets, nativeArcs, nativePolylines]) {
        if (!Array.isArray(collection)) throw new Error("Primitive/net API returned no array");
    }
    const pins = await Promise.all(nativeComponents.map(component => component.getAllPins()));
    const padOwner = new Map();
    const allPads = new Map(standalone.map(pad => [identity(pad), pad]));
    const components = nativeComponents.map((component, index) => {
        const id = identity(component);
        if (!Array.isArray(pins[index])) throw new Error(`${id}: component pins unavailable`);
        const padIds = pins[index].map(pad => {
            const padId = identity(pad);
            if (padOwner.has(padId) && padOwner.get(padId) !== id) {
                throw new Error(`${padId}: conflicting component ownership`);
            }
            padOwner.set(padId, id);
            allPads.set(padId, pad);
            return padId;
        });
        const x = component.getState_X?.();
        const y = component.getState_Y?.();
        const layer = component.getState_Layer?.();
        const fpObj = component.getState_Footprint?.();
        const otherProps = component.getState_OtherProperty?.();
        if (fpObj !== null && typeof fpObj === "object") {
            // Keep stable identity only; libraryUuid is synthesized for each staged copy.
            const footprint = Object.fromEntries(["uuid", "name"]
                .filter(key => fpObj[key] !== undefined).map(key => [key, fpObj[key]]));
            opaqueRecords.push({id: `component-footprint:${id}`, footprint: stableValue(footprint, `${id} footprint`)});
        }
        if (otherProps !== undefined && otherProps !== null) {
            if (typeof otherProps !== "object" || Array.isArray(otherProps)) {
                throw new Error(`${id}: component other properties must be an object`);
            }
            opaqueRecords.push({id: `component-properties:${id}`,
                properties: stableValue(otherProps, `${id} properties`)});
        }
        const name = textOrNull(component.getState_Name?.());
        const literalName = name !== null && !/=\{[^}]*\}/.test(name) ? name : null;
        return {id, reference: String(component.getState_Designator?.() ??
            component.getState_Name?.() ?? id),
            value: String(otherProps?.Value ?? otherProps?.["LCSC Part Name"] ?? literalName ?? ""),
            footprint: textOrNull(fpObj?.name ?? fpObj?.uuid ?? fpObj),
            x: x == null ? null : number(x, `${id} x`),
            y: y == null ? null : number(y, `${id} y`),
            rotation: number(component.getState_Rotation?.() ?? 0, `${id} rotation`),
            layer: layer == null ? null : layerName(layer), pad_ids: padIds.sort(compare)};
    });
    const holeDiameter = (hole, label) => {
        if (hole == null) return 0;
        return size(Array.isArray(hole) ? hole[1] : hole, label);
    };
    const pads = [...allPads.values()].map(pad => {
        const id = identity(pad);
        const shape = pad.getState_Pad?.();
        const polygon = String(shape?.[0]).toUpperCase() === "POLYGON";
        const padType = pad.getState_PadType?.();
        return {id, component_id: padOwner.get(id) ?? null,
            number: textOrNull(pad.getState_PadNumber?.()), net: textOrNull(pad.getState_Net?.()),
            layer: layerName(pad.getState_Layer()),
            x: number(pad.getState_X(), `${id} x`), y: number(pad.getState_Y(), `${id} y`),
            width: polygon ? 0 : size(shape?.[1] ?? 0, `${id} width`),
            height: polygon ? 0 : size(shape?.[2] ?? 0, `${id} height`),
            hole_diameter: holeDiameter(pad.getState_Hole?.(), `${id} hole`),
            rotation: number(pad.getState_Rotation?.() ?? 0, `${id} rotation`),
            shape: String(shape?.[0] ?? "unknown"),
            pad_type: padType === 1 ? "TEST" : String(padType ?? "unknown")};
    });
    const testpoints = pads.filter(pad => pad.pad_type === "TEST" && pad.net !== null)
        .map(pad => ({id: `tp:${pad.id}`, pad_id: pad.id, net: pad.net,
            layer: pad.layer, x: pad.x, y: pad.y, pad_type: "TEST"}));
    for (const pad of pads.filter(pad => pad.pad_type === "TEST" && pad.net === null)) {
        warnings.push(`${pad.id}: unconnected TEST pad omitted from testpoint list`);
    }
    const tracks = [];
    for (const line of lines) {
        const id = identity(line);
        const rawLayer = line.getState_Layer();
        const record = {id, net: textOrNull(line.getState_Net?.()), layer: layerName(rawLayer),
            start: [number(line.getState_StartX(), `${id} start x`),
                number(line.getState_StartY(), `${id} start y`)],
            end: [number(line.getState_EndX(), `${id} end x`),
                number(line.getState_EndY(), `${id} end y`)],
            width: size(line.getState_LineWidth(), `${id} width`)};
        if (isCopperLayer(rawLayer)) tracks.push(record);
        else opaqueRecords.push({...record, id: `line:${id}`, kind: "line"});
    }
    for (const arc of nativeArcs) {
        const id = identity(arc);
        const rawLayer = arc.getState_Layer();
        opaqueRecords.push({id: `arc:${id}`, kind: "arc", layer: layerName(rawLayer),
            net: textOrNull(arc.getState_Net?.()),
            start: [number(arc.getState_StartX(), `${id} start x`), number(arc.getState_StartY(), `${id} start y`)],
            end: [number(arc.getState_EndX(), `${id} end x`), number(arc.getState_EndY(), `${id} end y`)],
            state: primitiveState(arc)});
        if (isCopperLayer(rawLayer)) {
            warnings.push(`${id}: curved copper arc extents are tracked in opaque_records; curved geometry requires later support`);
        }
    }
    for (const polyline of nativePolylines) {
        const id = identity(polyline);
        const rawLayer = polyline.getState_Layer();
        const state = primitiveState(polyline);
        if (!["Polygon", "Polyline", "Points", "Vertices", "Path"].some(key => state[key] !== undefined)) {
            throw new Error(`${id}: polyline geometry unavailable from native state`);
        }
        opaqueRecords.push({id: `polyline:${id}`, kind: "polyline", layer: layerName(rawLayer),
            net: textOrNull(polyline.getState_Net?.()), state});
        if (isCopperLayer(rawLayer)) {
            warnings.push(`${id}: copper polyline geometry is tracked in opaque_records; segment routing requires later support`);
        }
    }
    const vias = nativeVias.map(via => {
        const id = identity(via);
        const layers = via.getState_Layers?.();
        const from = via.getState_StartLayer?.();
        const to = via.getState_EndLayer?.();
        const singleLayer = via.getState_Layer?.();
        if (layers != null && !Array.isArray(layers)) throw new Error(`${id}: invalid via layers`);
        const mappedLayers = layers ? layers.map(layerName) : from != null && to != null
            ? [layerName(from), layerName(to)] : singleLayer != null ? [layerName(singleLayer)] : [];
        if (mappedLayers.length === 0) warnings.push(`${id}: native via layer information unavailable`);
        return {id, net: textOrNull(via.getState_Net?.()),
            x: number(via.getState_X(), `${id} x`), y: number(via.getState_Y(), `${id} y`),
            diameter: size(via.getState_Diameter(), `${id} diameter`),
            hole_diameter: holeDiameter(via.getState_HoleDiameter?.(), `${id} hole`),
            layers: mappedLayers};
    });

    // Retain source commands as evidence; arcs are never discretized by the native API.
    const polygonPoints = (source, id) => {
        if (!Array.isArray(source)) throw new Error(`${id}: polygon source is not an array`);
        if (typeof source[0] === "string" && source[0].toUpperCase() === "R") {
            if (source.length < 5) throw new Error(`${id}: rectangle source is incomplete`);
            const [x, y, width, height] = source.slice(1, 5).map(value => number(value, id));
            const corners = [[x, y], [x + width, y], [x + width, y - height], [x, y - height]];
            const rotation = number(source[5] ?? 0, `${id} rectangle rotation`);
            if (rotation === 0) return corners;
            const angle = rotation * Math.PI / 180;
            // The native pivot convention is not verified. Enclose both pivots and signs.
            const envelope = [...corners];
            for (const [cx, cy] of [[x, y], [x + width / 2, y - height / 2]]) {
                for (const radians of [angle, -angle]) {
                    const cosine = Math.cos(radians);
                    const sine = Math.sin(radians);
                    for (const [px, py] of corners) {
                        envelope.push([cx + (px - cx) * cosine - (py - cy) * sine,
                            cy + (px - cx) * sine + (py - cy) * cosine]);
                    }
                }
            }
            const [minX, minY, maxX, maxY] = boundingBox(envelope);
            warnings.push(`${id}: rotated rectangle bounds use conservative envelope`);
            return [[minX, minY], [maxX, minY], [maxX, maxY], [minX, maxY]];
        }
        const points = [];
        let index = 0;
        while (index < source.length) {
            const value = source[index];
            const command = typeof value === "string" ? value.toUpperCase() : null;
            if (Array.isArray(value)) {
                points.push(...polygonPoints(value, id));
                index += 1;
            } else if (command === "ARC") {
                number(source[index + 1], `${id} arc angle`);
                points.push(point(source.slice(index + 2, index + 4), `${id} arc endpoint`));
                warnings.push(`${id}: arc bounds use source vertices; curved extents require later geometry support`);
                index += 4;
            } else if (command === "L" || command === "M") {
                const vertex = source[index + 1];
                if (Array.isArray(vertex)) {
                    points.push(point(vertex, `${id} ${command} vertex`));
                    index += 2;
                } else {
                    points.push(point(source.slice(index + 1, index + 3), `${id} ${command} vertex`));
                    index += 3;
                }
            } else if (command === "Z") {
                index += 1;
            } else if (typeof value === "number") {
                points.push(point(source.slice(index, index + 2), `${id} polygon vertex`));
                index += 2;
            } else {
                throw new Error(`${id}: unsupported polygon command ${String(value)}`);
            }
        }
        return points;
    };
    const boundingBox = points => {
        if (points.length === 0) return null;
        let minX = points[0][0];
        let minY = points[0][1];
        let maxX = minX;
        let maxY = minY;
        for (const [x, y] of points) {
            minX = Math.min(minX, x);
            minY = Math.min(minY, y);
            maxX = Math.max(maxX, x);
            maxY = Math.max(maxY, y);
        }
        return [minX, minY, maxX, maxY];
    };
    const geometry = primitive => {
        const id = identity(primitive);
        const polygon = primitive.getState_Polygon?.() ?? primitive.getState_ComplexPolygon?.();
        let source;
        if (typeof polygon?.getSource === "function") {
            source = polygon.getSource();
        } else if (Array.isArray(polygon)) {
            source = polygon;
        } else {
            throw new Error(`${id}: polygon source unavailable`);
        }
        const points = polygonPoints(source, id);
        if (points.length < 3) throw new Error(`${id}: polygon has fewer than three vertices`);
        opaqueRecords.push({id: `polygon-source:${id}`, source});
        return {id, points, bounding_box: boundingBox(points)};
    };
    const copperGeometry = (primitive, fallback = {}) => {
        const shape = geometry(primitive);
        const net = textOrNull(primitive.getState_Net?.() ?? fallback.net ?? null);
        const rawLayer = primitive.getState_Layer?.() ?? fallback.layer ?? null;
        const layer = rawLayer === null ? null : layerName(rawLayer);
        if (layer === null) {
            throw new Error(`${shape.id}: copper layer unavailable from primitive or parent pour`);
        }
        return {...shape, net, layer};
    };
    const pours = nativePours.map(primitive => {
        const clearance = primitive.getState_Clearance?.();
        return {...copperGeometry(primitive),
            clearance: clearance == null ? null : size(clearance, "pour clearance")};
    });
    const poursById = new Map(pours.map(pour => [pour.id, pour]));
    const pouredRegions = nativePoured.map(primitive => {
        const id = identity(primitive);
        const pour_id = textOrNull(primitive.getState_PourPrimitiveId?.() ?? id);
        const parentPour = poursById.get(pour_id);
        if (!parentPour) {
            throw new Error(`${id}: parent pour ${String(pour_id)} unavailable; copper layer cannot be inherited`);
        }
        const pourFills = primitive.getState_PourFills?.() ?? [];
        if (!Array.isArray(pourFills)) throw new Error(`${id}: pour fills must be an array`);
        let points = [];
        const holes = [];
        let solidPathCount = 0;
        const fillSources = pourFills.map((item, index) => {
            const label = `${id} fill ${index}`;
            if (!item || typeof item !== "object" || Array.isArray(item)) {
                throw new Error(`${label}: pour fill must be an object`);
            }
            const source = item.path?.getSource?.() ?? item.path ?? null;
            const vertices = source === null ? [] : polygonPoints(source, label);
            if (source === null) warnings.push(`${label}: path source unavailable`);
            if (item.fill === false) {
                if (vertices.length < 3) {
                    warnings.push(`${label}: hole has fewer than three vertices; source retained in opaque records`);
                } else {
                    holes.push(vertices);
                }
            } else {
                if (vertices.length > 0) solidPathCount += 1;
                for (const vertex of vertices) points.push(vertex);
            }
            // Replace native path objects with their serializable source, retaining fill metadata.
            return {...item, path: source};
        });
        opaqueRecords.push({id: `pour-fills:${id}`, pour_id, pourFills: fillSources});
        if (solidPathCount > 1) {
            warnings.push(`${id}: solid fill paths flattened for bounds; sub-paths retained in opaque records`);
        }
        let bounding_box = boundingBox(points);
        if (points.length < 3) {
            points = parentPour.points ?? [];
            bounding_box = parentPour.bounding_box ?? boundingBox(points);
            warnings.push(`${id}: fewer than three solid fill vertices; using parent pour geometry`);
            if (points.length < 3 && bounding_box === null) {
                warnings.push(`${id}: parent pour geometry unavailable`);
            }
        }
        return {id, pour_id, net: parentPour.net, layer: parentPour.layer,
            points, bounding_box, holes};
    });
    const fills = nativeFills.map(primitive => copperGeometry(primitive));
    const regions = nativeRegions.map(primitive => {
        const layer = primitive.getState_Layer?.();
        const rule = primitive.getState_RuleType?.() ?? primitive.getState_RegionType?.();
        return {...geometry(primitive), layer: layer == null ? null : layerName(layer),
            kind: Array.isArray(rule) ? rule.join(",") : String(rule ?? "unknown")};
    });
    const netPads = new Map();
    for (const name of nativeNets) {
        if (typeof name !== "string" || name.trim() === "") throw new Error("Invalid native net name");
        netPads.set(name, []);
    }
    for (const pad of pads) {
        if (pad.net !== null) {
            if (!netPads.has(pad.net)) netPads.set(pad.net, []);
            netPads.get(pad.net).push(pad.id);
        }
    }
    const nets = [...netPads].sort(([a], [b]) => compare(a, b))
        .map(([name, padIds]) => ({name, pad_ids: padIds.sort(compare)}));
    const ratlines = [];
    let cursor;
    const seenCursors = new Set();
    while (true) {
        const page = await ratlinePage(cursor);
        ratlines.push(...page.items.map((item, index) => ratline(item, ratlines.length + index)));
        if (!page.hasMore) break;
        if (seenCursors.has(page.nextCursor)) throw new Error("Ratline pagination cycle");
        seenCursors.add(page.nextCursor);
        cursor = page.nextCursor;
    }
    return {board_name: String(selected.name), pcb_uuid: String(selected.uuid),
        source_kind: "online_cli", completeness: "full", unit: "mil",
        components, nets, pads, tracks, vias, pours, poured_regions: pouredRegions,
        fills, regions, ratlines, testpoints,
        opaque_records: opaqueRecords.sort((a, b) => compare(a.id, b.id)),
        warnings: [...new Set(warnings)].sort(compare), captured_at: new Date().toISOString()};
})();
