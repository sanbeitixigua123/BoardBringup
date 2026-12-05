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
    const layerId = value => {
        const names = {TopLayer: 1, BottomLayer: 2, TopSilkscreen: 3,
            BottomSilkscreen: 4, BoardOutline: 11, MultiLayer: 12, Mechanical14: 14};
        if (typeof value === "string" && Object.hasOwn(names, value)) return names[value];
        let result;
        if (typeof value === "number") result = value;
        else if (typeof value === "string") {
            const numbered = /^(?:Layer_)?([0-9]+)$/.exec(value);
            const inner = /^InnerLayer([0-9]+)$/.exec(value);
            if (numbered) result = Number(numbered[1]);
            else if (inner && Number(inner[1]) >= 1 && Number(inner[1]) <= 30) {
                result = Number(inner[1]) + 14;
            }
        }
        if (Number.isSafeInteger(result) && result > 0) return result;
        throw new Error(`Unknown layer: ${String(value)}`);
    };
    const canonicalLayer = value => layerName(layerId(value));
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
    const ratlinePage = async (cursor, net) => {
        const page = await eda.pcb_Document.getRatlines({net, cursor, limit: 100});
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

    const objectRecord = (value, label, allowedKeys) => {
        if (value === null || typeof value !== "object" || Array.isArray(value) ||
                ![Object.prototype, null].includes(Object.getPrototypeOf(value))) {
            throw new Error(`${label}: expected a plain object`);
        }
        for (const key of Object.keys(value)) {
            if (!allowedKeys.includes(key)) throw new Error(`${label}: unexpected field ${key}`);
        }
        return value;
    };
    const requiredText = (value, label) => {
        if (typeof value !== "string" || value.trim() === "") {
            throw new Error(`${label}: expected a nonempty string`);
        }
        return value;
    };
    const positive = (value, label) => {
        const result = number(value, label);
        if (result <= 0) throw new Error(`${label}: expected a positive dimension`);
        return result;
    };
    const validatePrimitives = (value, label, receipt = false) => {
        const rootKeys = receipt
            ? ["plan_id", "snapshot_id", "created_ids", "testpoints", "tracks", "silkscreen", "evidence_ids"]
            : ["plan_id", "snapshot_id", "nets", "testpoints", "tracks", "silkscreen", "evidence_ids"];
        const root = objectRecord(value, label, [...rootKeys, "pad_diameter_mil"]);
        const wireDiameter = Object.hasOwn(root, "pad_diameter_mil")
            ? positive(root.pad_diameter_mil, `${label}.pad_diameter_mil`) : undefined;
        const argDiameter = Object.hasOwn(args, "padDiameterMil")
            ? positive(args.padDiameterMil, "padDiameterMil") : undefined;
        if (wireDiameter !== undefined && argDiameter !== undefined && wireDiameter !== argDiameter) {
            throw new Error(`${label}: pad diameter disagrees with padDiameterMil`);
        }
        // Older requests omitted both fields and used the 40 mil default.
        const padDiameterMil = argDiameter ?? wireDiameter ?? 40.0;
        for (const key of ["testpoints", "tracks", "silkscreen"]) {
            if (!Array.isArray(root[key])) throw new Error(`${label}.${key}: expected an array`);
        }
        for (const key of ["plan_id", "snapshot_id"]) {
            if (root[key] !== undefined) requiredText(root[key], `${label}.${key}`);
        }
        for (const key of ["created_ids", "evidence_ids"]) {
            if (root[key] !== undefined) {
                if (!Array.isArray(root[key])) throw new Error(`${label}.${key}: expected an array`);
                root[key].forEach(item => requiredText(item, `${label}.${key} item`));
            }
        }
        const testpoints = root.testpoints.map((item, index) => {
            const name = `${label}.testpoints[${index}]`;
            const tp = objectRecord(item, name, ["id", "pad_id", "net", "layer", "x", "y", "pad_type"]);
            requiredText(tp.id, `${name}.id`);
            requiredText(tp.pad_id, `${name}.pad_id`);
            requiredText(tp.net, `${name}.net`);
            if (tp.pad_type !== "TEST") throw new Error(`${name}: pad_type must be TEST`);
            return {...tp, layer: canonicalLayer(tp.layer),
                x: number(tp.x, `${name}.x`), y: number(tp.y, `${name}.y`)};
        });
        const tracks = root.tracks.map((item, index) => {
            const name = `${label}.tracks[${index}]`;
            const trk = objectRecord(item, name, ["id", "net", "layer", "start", "end", "width"]);
            requiredText(trk.id, `${name}.id`);
            requiredText(trk.net, `${name}.net`);
            if (!Array.isArray(trk.start) || !Array.isArray(trk.end)) {
                throw new Error(`${name}: endpoints must be coordinate arrays`);
            }
            return {...trk, layer: canonicalLayer(trk.layer), start: point(trk.start, `${name}.start`),
                end: point(trk.end, `${name}.end`), width: positive(trk.width, `${name}.width`)};
        });
        const silkscreen = root.silkscreen.map((item, index) => {
            const name = `${label}.silkscreen[${index}]`;
            const silk = objectRecord(item, name, ["id", "text", "layer", "x", "y", "height"]);
            requiredText(silk.id, `${name}.id`);
            requiredText(silk.text, `${name}.text`);
            return {...silk, layer: canonicalLayer(silk.layer), x: number(silk.x, `${name}.x`),
                y: number(silk.y, `${name}.y`), height: positive(silk.height, `${name}.height`)};
        });
        const nets = root.nets ?? [];
        if (!Array.isArray(nets)) throw new Error(`${label}.nets: expected an array`);
        for (const net of nets) {
            objectRecord(net, `${label}.net`, ["snapshot_id", "name", "id"]);
            requiredText(net.name, `${label}.net.name`);
            requiredText(net.snapshot_id, `${label}.net.snapshot_id`);
            if (root.snapshot_id !== undefined && net.snapshot_id !== root.snapshot_id) {
                throw new Error(`${label}: network reference belongs to a different snapshot`);
            }
            if (net.id !== undefined && net.id !== null) requiredText(net.id, `${label}.net.id`);
        }
        if (testpoints.length + tracks.length + silkscreen.length === 0) {
            throw new Error(`${label}: must contain at least one primitive`);
        }
        return {testpoints, tracks, silkscreen, nets, padDiameterMil};
    };
    const allNativePads = async () => {
        const [standalone, components] = await Promise.all([
            eda.pcb_PrimitivePad.getAll(), eda.pcb_PrimitiveComponent.getAll()
        ]);
        if (!Array.isArray(standalone) || !Array.isArray(components)) {
            throw new Error("Native pads/components API returned no array");
        }
        const pins = await Promise.all(components.map(component => component.getAllPins()));
        const pads = new Map(standalone.map(pad => [identity(pad), pad]));
        for (const collection of pins) {
            if (!Array.isArray(collection)) throw new Error("Component pins API returned no array");
            for (const pad of collection) pads.set(identity(pad), pad);
        }
        return [...pads.values()];
    };
    const padRecord = pad => {
        const id = identity(pad);
        if (pad.getState_PadType() !== 1 || pad.getState_Hole() !== null) {
            throw new Error(`${id}: expected a native SMD TEST pad with a null hole`);
        }
        const shape = pad.getState_Pad();
        if (!Array.isArray(shape)) throw new Error(`${id}: pad shape unavailable`);
        const record = {id, component_id: null, number: textOrNull(pad.getState_PadNumber()),
            net: requiredText(pad.getState_Net(), `${id} net`), layer: canonicalLayer(pad.getState_Layer()),
            x: number(pad.getState_X(), `${id} x`), y: number(pad.getState_Y(), `${id} y`),
            width: size(shape[1], `${id} width`), height: size(shape[2], `${id} height`),
            hole_diameter: 0, rotation: number(pad.getState_Rotation(), `${id} rotation`),
            shape: requiredText(shape[0], `${id} shape`), pad_type: "TEST"};
        return record;
    };
    const testpointRecord = pad => ({id: `tp:${pad.id}`, pad_id: pad.id, net: pad.net,
        layer: pad.layer, x: pad.x, y: pad.y, pad_type: "TEST"});
    const trackRecord = line => {
        const id = identity(line);
        return {id, net: requiredText(line.getState_Net(), `${id} net`),
            layer: canonicalLayer(line.getState_Layer()),
            start: [number(line.getState_StartX(), `${id} start x`), number(line.getState_StartY(), `${id} start y`)],
            end: [number(line.getState_EndX(), `${id} end x`), number(line.getState_EndY(), `${id} end y`)],
            width: positive(line.getState_LineWidth(), `${id} width`)};
    };
    const silkscreenRecord = string => {
        const id = identity(string);
        return {id, text: requiredText(string.getState_Text(), `${id} text`),
            layer: canonicalLayer(string.getState_Layer()),
            x: number(string.getState_X(), `${id} x`), y: number(string.getState_Y(), `${id} y`),
            height: positive(string.getState_FontSize(), `${id} height`)};
    };
    const nearPoint = (first, second) => Math.hypot(first[0] - second[0], first[1] - second[1]) <= 0.11;
    const verifyPad = (actual, expected, padDiameterMil) => {
        if (actual.net !== expected.net || actual.layer !== expected.layer ||
                !nearPoint([actual.x, actual.y], [expected.x, expected.y])) {
            throw new Error(`${actual.id}: native TEST pad does not match requested net/layer/position`);
        }
        if (Math.abs(actual.width - padDiameterMil) > 0.11 || Math.abs(actual.height - padDiameterMil) > 0.11) {
            throw new Error(`${actual.id}: native TEST pad dimensions ${actual.width} x ${actual.height} mil do not match ${padDiameterMil} mil`);
        }
    };
    const verifyTrack = (actual, expected) => {
        const endpoints = (nearPoint(actual.start, expected.start) && nearPoint(actual.end, expected.end)) ||
            (nearPoint(actual.start, expected.end) && nearPoint(actual.end, expected.start));
        if (actual.net !== expected.net || actual.layer !== expected.layer ||
                Math.abs(actual.width - expected.width) > 0.11 || !endpoints) {
            throw new Error(`${actual.id}: native track does not match requested net/layer/endpoints/width`);
        }
    };
    const verifySilkscreen = (actual, expected) => {
        if (actual.text !== expected.text || actual.layer !== expected.layer ||
                !nearPoint([actual.x, actual.y], [expected.x, expected.y]) ||
                Math.abs(actual.height - expected.height) > 0.11) {
            throw new Error(`${actual.id}: native silkscreen does not match requested text/layer/position/height`);
        }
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
        try {
            return await eda.pcb_Drc.checkDetailed({includeGroups: true,
                ...(args.profile?.ruleIds?.length ? {ruleIds: args.profile.ruleIds} : {})});
        } catch (err) {
            const message = String(err?.message ?? err);
            if (err?.code === "INCOMPLETE_RESULT" || message.includes("INCOMPLETE_RESULT")) {
                return {state: "incomplete", code: "INCOMPLETE_RESULT", failedItems: 0,
                    totalCount: 0, violations: [], errors: [message]};
            }
            throw err;
        }
    }
    if (operation === "export_testpoints") {
        const file = await eda.pcb_ManufactureData.getTestPointFile("boardbringup-testpoints", "csv");
        const csv = typeof file === "string" ? file : file && typeof file.text === "function"
            ? await file.text() : null;
        if (typeof csv !== "string") {
            throw new Error("Testpoint export did not return CSV text or a readable File");
        }
        const pad_canvas_positions = Object.create(null);
        for (const pad of await allNativePads()) {
            if (pad.getState_PadType() !== 1) continue;
            const id = identity(pad);
            const x = number(pad.getState_X(), `${id} x`);
            const y = number(pad.getState_Y(), `${id} y`);
            const converted = await eda.pcb_Document.convertDataOriginToCanvasOrigin(x, y);
            if (!converted || typeof converted !== "object") {
                throw new Error(`${id}: canvas origin conversion returned no point`);
            }
            pad_canvas_positions[id] = [number(converted.x, `${id} canvas x`),
                number(converted.y, `${id} canvas y`)];
        }
        return {csv, pad_canvas_positions};
    }
    if (operation === "ratline_page") {
        const page = await ratlinePage(args.cursor ?? undefined, args.net ?? undefined);
        return {ratlines: page.items.map((item, index) => ratline(item, `${args.cursor ?? "first"}:${index}`))
            .filter(item => args.net == null || item.net === args.net),
            next_cursor: page.nextCursor, complete: !page.hasMore};
    }
    if (operation === "apply_write_plan") {
        // Validate the entire data-only plan before creating the first primitive.
        const plan = validatePrimitives(args.plan, "plan");
        const d = plan.padDiameterMil;
        const [nativeNets, nativePads] = await Promise.all([
            eda.pcb_Net.getAllNetsName(), allNativePads()
        ]);
        if (!Array.isArray(nativeNets)) throw new Error("Native net API returned no array");
        const nets = new Set(nativeNets.map(net => requiredText(net, "native net")));
        for (const target of [...plan.testpoints, ...plan.tracks, ...plan.nets.map(net => ({net: net.name}))]) {
            if (!nets.has(target.net)) throw new Error(`Target network does not exist: ${target.net}`);
        }
        const usedNumbers = new Set(nativePads.map(pad => textOrNull(pad.getState_PadNumber())));
        let nextNumber = 900001;
        const nextPadNumber = () => {
            while (usedNumbers.has(String(nextNumber))) nextNumber += 1;
            if (!Number.isSafeInteger(nextNumber)) throw new Error("Numeric pad numbers exhausted");
            const value = String(nextNumber);
            usedNumbers.add(value);
            nextNumber += 1;
            return value;
        };
        const usedIds = new Set(nativePads.map(identity));
        const created_ids = [];
        const register = (created, readback) => {
            if (!created || !readback) throw new Error("Created native primitive cannot be read back");
            const id = identity(created);
            if (identity(readback) !== id || usedIds.has(id)) {
                throw new Error(`${id}: native creation returned a mismatched or colliding identity`);
            }
            usedIds.add(id);
            created_ids.push(id);
        };
        const pads = [];
        const testpoints = [];
        const tracks = [];
        const silkscreen = [];
        for (const tp of plan.testpoints) {
            const lid = layerId(tp.layer);
            const created = await eda.pcb_PrimitivePad.create(lid, nextPadNumber(), tp.x, tp.y,
                0, ["ELLIPSE", d, d], tp.net, null, 0, 0, 0, false, 1);
            if (!created) throw new Error("Native TEST pad creation returned no primitive");
            const actual = await eda.pcb_PrimitivePad.get(created.getState_PrimitiveId());
            if (!actual) throw new Error(`${identity(created)}: created TEST pad is missing`);
            const record = padRecord(actual);
            verifyPad(record, tp, d);
            register(created, actual);
            pads.push(record);
            testpoints.push(testpointRecord(record));
        }
        for (const trk of plan.tracks) {
            const lid = layerId(trk.layer);
            const created = await eda.pcb_PrimitiveLine.create(trk.net, lid, trk.start[0], trk.start[1],
                trk.end[0], trk.end[1], trk.width, false);
            if (!created) throw new Error("Native track creation returned no primitive");
            const actual = await eda.pcb_PrimitiveLine.get(created.getState_PrimitiveId());
            if (!actual) throw new Error(`${identity(created)}: created track is missing`);
            const record = trackRecord(actual);
            verifyTrack(record, trk);
            register(created, actual);
            tracks.push(record);
        }
        for (const silk of plan.silkscreen) {
            const lid = layerId(silk.layer);
            const created = await eda.pcb_PrimitiveString.create(lid, silk.x, silk.y, silk.text, "",
                silk.height, 6, 5, 0, false, 0, false, false);
            if (!created) throw new Error("Native silkscreen creation returned no primitive");
            const actual = await eda.pcb_PrimitiveString.get(created.getState_PrimitiveId());
            if (!actual) throw new Error(`${identity(created)}: created silkscreen is missing`);
            const record = silkscreenRecord(actual);
            verifySilkscreen(record, silk);
            register(created, actual);
            silkscreen.push(record);
        }
        return {created_ids, pads, testpoints, tracks, silkscreen};
    }
    if (operation === "readback_receipt") {
        const receipt = validatePrimitives(args.receipt, "receipt", true);
        const pads = [];
        const testpoints = [];
        const tracks = [];
        const silkscreen = [];
        const missing_ids = [];
        const errors = [];
        for (const tp of receipt.testpoints) {
            try {
                const actual = await eda.pcb_PrimitivePad.get(tp.pad_id);
                if (!actual) { missing_ids.push(tp.pad_id); continue; }
                const record = padRecord(actual);
                if (record.id !== tp.pad_id || tp.id !== `tp:${record.id}`) {
                    throw new Error(`${tp.pad_id}: TEST pad identity does not match receipt`);
                }
                verifyPad(record, tp, receipt.padDiameterMil);
                pads.push(record);
                testpoints.push(testpointRecord(record));
            } catch (err) {
                errors.push(`${tp.pad_id}: ${String(err?.message ?? err)}`);
            }
        }
        for (const trk of receipt.tracks) {
            try {
                const actual = await eda.pcb_PrimitiveLine.get(trk.id);
                if (!actual) { missing_ids.push(trk.id); continue; }
                const record = trackRecord(actual);
                if (record.id !== trk.id) throw new Error(`${trk.id}: track identity does not match receipt`);
                verifyTrack(record, trk);
                tracks.push(record);
            } catch (err) {
                errors.push(`${trk.id}: ${String(err?.message ?? err)}`);
            }
        }
        for (const silk of receipt.silkscreen) {
            try {
                const actual = await eda.pcb_PrimitiveString.get(silk.id);
                if (!actual) { missing_ids.push(silk.id); continue; }
                const record = silkscreenRecord(actual);
                if (record.id !== silk.id) throw new Error(`${silk.id}: silkscreen identity does not match receipt`);
                verifySilkscreen(record, silk);
                silkscreen.push(record);
            } catch (err) {
                errors.push(`${silk.id}: ${String(err?.message ?? err)}`);
            }
        }
        return {pads, testpoints, tracks, silkscreen, missing_ids, errors,
            complete: missing_ids.length === 0 && errors.length === 0};
    }
    if (operation !== "read_board") throw new Error(`Unsupported bridge operation: ${operation}`);

    const [standalone, nativeComponents, lines, nativeVias, nativePours,
        nativePoured, nativeFills, nativeRegions, nativeNets, nativeArcs, nativePolylines, nativeStrings] = await Promise.all([
        eda.pcb_PrimitivePad.getAll(), eda.pcb_PrimitiveComponent.getAll(),
        eda.pcb_PrimitiveLine.getAll(), eda.pcb_PrimitiveVia.getAll(),
        eda.pcb_PrimitivePour.getAll(), eda.pcb_PrimitivePoured.getAll(),
        eda.pcb_PrimitiveFill.getAll(), eda.pcb_PrimitiveRegion.getAll(),
        eda.pcb_Net.getAllNetsName(), eda.pcb_PrimitiveArc.getAll(), eda.pcb_PrimitivePolyline.getAll(),
        eda.pcb_PrimitiveString.getAll()
    ]);
    for (const collection of [standalone, nativeComponents, lines, nativeVias,
        nativePours, nativePoured, nativeFills, nativeRegions, nativeNets, nativeArcs, nativePolylines,
        nativeStrings]) {
        if (!Array.isArray(collection)) throw new Error("Primitive/net API returned no array");
    }
    for (const string of nativeStrings) {
        const layer = canonicalLayer(string.getState_Layer());
        if (layer !== "TopSilkscreen" && layer !== "BottomSilkscreen") continue;
        const id = `string:${identity(string)}`;
        const rawX = string.getState_X();
        const rawY = string.getState_Y();
        const rawText = string.getState_Text();
        const rawSize = string.getState_FontSize();
        const rawRotation = string.getState_Rotation?.();
        const record = {id, kind: "string", layer,
            x: Number.isFinite(rawX) ? rawX : null, y: Number.isFinite(rawY) ? rawY : null,
            text: typeof rawText === "string" ? rawText : null,
            font_size: Number.isFinite(rawSize) && rawSize > 0 ? rawSize : null,
            rotation: Number.isFinite(rawRotation) ? rawRotation : null};
        if ([record.x, record.y, record.text, record.font_size].includes(null)) {
            warnings.push(`${id}: native text geometry unavailable`);
        }
        opaqueRecords.push(record);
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
    const padPolygonRecord = (pad, polygon) => {
        const record = {id: `pad-polygon:${pad.id}`, kind: "pad_polygon", pad_id: pad.id, layer: pad.layer};
        // Native getState_Pad returns the board-space path in mil. The editor
        // has already applied component placement and pad rotation to it.
        const source = polygon?.getSource?.() ?? polygon;
        const checkSegments = path => {
            for (const item of path) {
                if (Array.isArray(item)) checkSegments(item);
                else if (typeof item === "string" && ["ARC", "CARC", "C"].includes(item.toUpperCase())) {
                    throw new Error("curved polygon pad segment cannot be bounded from vertices");
                }
            }
        };
        try {
            if (!Array.isArray(source)) throw new Error("native polygon source unavailable");
            if (source[0] === "CIRCLE" && source.length === 4) {
                const x = number(source[1], "circle x");
                const y = number(source[2], "circle y");
                const radius = positive(source[3], "circle radius");
                const bounds = [x - radius, y - radius, x + radius, y + radius];
                if (!bounds.every(Number.isFinite)) throw new Error("circle bounds are not finite");
                return {...record, bounding_box: bounds};
            }
            checkSegments(source);
            const vertices = polygonPoints(source, record.id);
            const bounds = boundingBox(vertices);
            if (vertices.length < 3 || !bounds || !bounds.every(Number.isFinite) ||
                    bounds[0] >= bounds[2] || bounds[1] >= bounds[3]) {
                throw new Error("native polygon has no finite two-dimensional bounds");
            }
            return {...record, vertices, bounding_box: bounds};
        } catch (error) {
            warnings.push(`${record.id}: ${String(error?.message ?? error)}`);
            return {...record, unavailable: true};
        }
    };
    const cross = (a, b, c) => (b.x - a.x) * (c.y - a.y) - (b.y - a.y) * (c.x - a.x);
    const pinHull = pads => {
        if (pads.length < 3) return [];
        const sorted = [...pads].sort((a, b) => a.x - b.x || a.y - b.y);
        const half = points => {
            const hull = [];
            for (const point of points) {
                while (hull.length >= 2 && cross(hull[hull.length - 2], hull[hull.length - 1], point) <= 0) {
                    hull.pop();
                }
                hull.push(point);
            }
            return hull.slice(0, -1);
        };
        return [...half(sorted), ...half(sorted.reverse())];
    };
    const padHasOpenMask = (pad, record) => {
        const expansion = pad.getState_SolderMaskAndPasteMaskExpansion?.();
        const open = value => Number.isFinite(value) && value >= 0;
        // Negative expansion reduces the usable area. Missing mask evidence
        // cannot certify the nominal probe area checked by L1.
        if (record.layer === "TopLayer") return open(expansion?.topSolderMask);
        if (record.layer === "BottomLayer") return open(expansion?.bottomSolderMask);
        // MultiLayer is selectable from either side, so both faces must be open.
        return record.layer === "MultiLayer" && record.hole_diameter > 0 &&
            open(expansion?.topSolderMask) && open(expansion?.bottomSolderMask);
    };
    const pads = [...allPads.values()].map(pad => {
        const id = identity(pad);
        const shape = pad.getState_Pad?.();
        const polygon = String(shape?.[0]).toUpperCase() === "POLYGON";
        const padType = pad.getState_PadType?.();
        const record = {id, component_id: padOwner.get(id) ?? null,
            number: textOrNull(pad.getState_PadNumber?.()), net: textOrNull(pad.getState_Net?.()),
            layer: layerName(pad.getState_Layer()),
            x: number(pad.getState_X(), `${id} x`), y: number(pad.getState_Y(), `${id} y`),
            width: polygon ? 0 : size(shape?.[1] ?? 0, `${id} width`),
            height: polygon ? 0 : size(shape?.[2] ?? 0, `${id} height`),
            hole_diameter: holeDiameter(pad.getState_Hole?.(), `${id} hole`),
            rotation: number(pad.getState_Rotation?.() ?? 0, `${id} rotation`),
            shape: String(shape?.[0] ?? "unknown"),
            pad_type: padType === 1 ? "TEST" : String(padType ?? "unknown"), exposed: false};
        if (polygon) opaqueRecords.push(padPolygonRecord(record, shape[1]));
        return record;
    });
    const padsById = new Map(pads.map(pad => [pad.id, pad]));
    const concealed = new Set();
    const packageWithCoveredPins = /(?:^|[^a-z])(?:[a-z]*bga|[a-z]*lga|[a-z]*wlcsp|flip[- ]?chip)(?![a-z])/i;
    for (const component of components) {
        const ownedPads = component.pad_ids.map(id => padsById.get(id));
        const hull = pinHull(ownedPads);
        const covered = packageWithCoveredPins.test(`${component.footprint ?? ""} ${component.value}`);
        for (const pad of ownedPads) {
            // Perimeter leads remain eligible. Interior pins and area-array
            // contacts can sit under the component body, even with open mask.
            const enclosed = hull.length >= 3 && hull.every((start, index) =>
                cross(start, hull[(index + 1) % hull.length], pad) > 0);
            if (covered || enclosed) concealed.add(pad.id);
        }
    }
    for (const record of pads) {
        const pad = allPads.get(record.id);
        record.exposed = !concealed.has(record.id) && padHasOpenMask(pad, record);
    }
    const testpoints = pads.filter(pad => pad.pad_type === "TEST" && pad.net !== null)
        .map(pad => ({id: `tp:${pad.id}`, pad_id: pad.id, net: pad.net,
            layer: pad.layer, x: pad.x, y: pad.y, pad_type: "TEST"}));
    for (const pad of pads.filter(pad => pad.pad_type === "TEST" && pad.net === null)) {
        warnings.push(`${pad.id}: unconnected TEST pad omitted from testpoint list`);
    }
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
