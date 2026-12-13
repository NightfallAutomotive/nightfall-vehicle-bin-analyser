// File graph: the whole file drawn as one line of 16-bit values, like the 2D
// view in WinOLS, so maps show up as repeating shapes. The areas the tune
// changed are marked in red; click the overview or step through the changes
// to see a close-up of the original and modified values.
//
// Drawn in the browser from the files already chosen on the page: nothing
// extra is uploaded. The changed areas come from the server's comparison.

window.fileGraph = (() => {
    const $ = id => document.getElementById(id);
    const panel = $("file-graph-panel");
    const overview = $("fg-overview");
    const detail = $("fg-detail");
    const note = $("fg-note");
    const orderNote = $("fg-order-note");
    const loHi = $("fg-lohi");
    const hiLo = $("fg-hilo");
    const prev = $("fg-prev");
    const next = $("fg-next");
    const position = $("fg-position");
    const readout = $("fg-readout");
    const zoomOut = $("fg-zoom-out");
    const zoomIn = $("fg-zoom-in");
    const spanLabel = $("fg-span");
    const legendOri = $("fg-legend-ori");
    const legendMod = $("fg-legend-mod");
    const jumps = $("fg-jumps");

    const COMPARE_NOTE = note.textContent;
    const READOUT_HINT = readout.textContent;
    const MIN_SPAN = 32;          // fewest values the close-up shows
    const CLOSE_UP_SPAN = 256;    // starting close-up around a change

    // lines: [{ bytes, colour, name }], regions: [{ offset, length, w0, w1 }] (w = word index)
    let state = null;
    let run = 0;
    let frame = 0;
    const envelopes = new Map();

    const hex = n => "0x" + n.toString(16).toUpperCase();
    const clamp = (n, lo, hi) => Math.max(lo, Math.min(hi, n));
    const plural = (n, word) => `${n.toLocaleString()} ${word}${n === 1 ? "" : "s"}`;

    function value(bytes, i) {
        const o = 2 * i;
        if (!bytes || i < 0 || o + 1 >= bytes.length) return null;
        return state.big ? (bytes[o] << 8) | bytes[o + 1] : bytes[o] | (bytes[o + 1] << 8);
    }

    // Lowest and highest value in each pixel column, for when there are more
    // values than pixels. Kept, so pointing at the graph doesn't redo the work.
    function envelope(line, from, count, cols) {
        const key = `${line.name}|${from}|${count}|${cols}|${state.big}`;
        if (envelopes.has(key)) return envelopes.get(key);

        const min = new Int32Array(cols).fill(65536);
        const max = new Int32Array(cols).fill(-1);
        const bytes = line.bytes;
        const big = state.big;
        const n = Math.min(count, Math.floor(bytes.length / 2) - from);
        for (let k = 0; k < n; k++) {
            const o = 2 * (from + k);
            const v = big ? (bytes[o] << 8) | bytes[o + 1] : bytes[o] | (bytes[o + 1] << 8);
            const c = Math.floor((k * cols) / count);
            if (v < min[c]) min[c] = v;
            if (v > max[c]) max[c] = v;
        }

        if (envelopes.size > 12) envelopes.clear();
        const result = { min, max };
        envelopes.set(key, result);
        return result;
    }

    function colours() {
        const css = getComputedStyle(document.documentElement);
        const get = name => css.getPropertyValue(name).trim();
        return {
            ori: get("--series-ori") || get("--blue"), mod: get("--series-mod") || get("--green"), red: get("--red"), cyan: get("--cyan"),
            border: get("--border"), dim: get("--dim"), muted: get("--muted"),
            font: get("--font") || "system-ui, sans-serif",
        };
    }

    // Sizes the canvas to its box at the screen's pixel density; drawing is in device pixels
    function prepare(canvas) {
        const dpr = window.devicePixelRatio || 1;
        const w = Math.round(canvas.clientWidth * dpr);
        const h = Math.round(canvas.clientHeight * dpr);
        if (!w || !h) return null;
        if (canvas.width !== w || canvas.height !== h) {
            canvas.width = w;
            canvas.height = h;
        }
        const ctx = canvas.getContext("2d");
        ctx.setTransform(1, 0, 0, 1, 0, 0);
        ctx.clearRect(0, 0, w, h);
        return { ctx, w, h, dpr };
    }

    // ---------- Overview: the whole file ----------

    function drawOverview(col) {
        const c = prepare(overview);
        if (!c) return;
        const { ctx, w, h, dpr } = c;
        const total = state.total;
        const strip = 4 * dpr;
        const top = strip + 4 * dpr;
        const height = h - top - 4 * dpr;

        // Changed areas: a faint band and a solid tick on top, at least a
        // pixel or two wide so a single changed byte still shows
        ctx.fillStyle = col.red;
        for (const r of state.regions) {
            const x = Math.floor((r.w0 / total) * w);
            const width = Math.max(2 * dpr, ((r.w1 - r.w0) / total) * w);
            ctx.globalAlpha = 0.2;
            ctx.fillRect(x, strip, width, h - strip);
            ctx.globalAlpha = 1;
            ctx.fillRect(x, 0, width, strip);
        }

        for (const line of state.lines) {
            const { min, max } = envelope(line, 0, total, w);
            ctx.fillStyle = col[line.colour];
            for (let x = 0; x < w; x++) {
                if (max[x] < 0) continue;
                const y0 = top + (1 - max[x] / 65535) * height;
                const y1 = top + (1 - min[x] / 65535) * height;
                ctx.fillRect(x, y0, 1, Math.max(dpr, y1 - y0));
            }
        }

        // Where the close-up is
        const x0 = (state.start / total) * w;
        const x1 = ((state.start + state.span) / total) * w;
        const boxW = Math.max(3 * dpr, x1 - x0);
        const boxX = clamp(x0 + (x1 - x0) / 2 - boxW / 2, 0, w - boxW);
        ctx.fillStyle = col.cyan;
        ctx.globalAlpha = 0.14;
        ctx.fillRect(boxX, 0, boxW, h);
        ctx.globalAlpha = 1;
        ctx.strokeStyle = col.cyan;
        ctx.lineWidth = 1.5 * dpr;
        ctx.strokeRect(boxX + 0.75 * dpr, 0.75 * dpr, boxW - 1.5 * dpr, h - 1.5 * dpr);
    }

    // ---------- Close-up ----------

    function detailBox(w, h, dpr) {
        const left = 58 * dpr, right = 12 * dpr, top = 12 * dpr, bottom = 26 * dpr;
        return { left, top, width: w - left - right, height: h - top - bottom };
    }

    function drawDetail(col) {
        const c = prepare(detail);
        if (!c) return;
        const { ctx, w, h, dpr } = c;
        const box = detailBox(w, h, dpr);
        const { start, span } = state;
        const cols = Math.max(1, Math.round(box.width));
        const squash = span > cols;   // more values than pixels: draw each column's range

        // Fit the height to what's on screen, across every line
        let lo = Infinity, hi = -Infinity;
        const envs = state.lines.map(line => {
            if (squash) {
                const env = envelope(line, start, span, cols);
                for (let x = 0; x < cols; x++) {
                    if (env.max[x] < 0) continue;
                    lo = Math.min(lo, env.min[x]);
                    hi = Math.max(hi, env.max[x]);
                }
                return env;
            }
            for (let i = start; i < start + span; i++) {
                const v = value(line.bytes, i);
                if (v === null) continue;
                lo = Math.min(lo, v);
                hi = Math.max(hi, v);
            }
            return null;
        });
        if (!Number.isFinite(lo)) { lo = 0; hi = 65535; }
        if (hi - lo < 4) { lo -= 2; hi += 2; }
        const margin = (hi - lo) * 0.08;
        lo -= margin;
        hi += margin;

        const yOf = v => box.top + (1 - (v - lo) / (hi - lo)) * box.height;
        const xOf = i => box.left + ((i - start + 0.5) / span) * box.width;

        // Changed areas behind the lines
        ctx.fillStyle = col.red;
        ctx.globalAlpha = 0.16;
        for (const r of state.regions) {
            if (r.w1 <= start || r.w0 >= start + span) continue;
            const x0 = box.left + (clamp(r.w0, start, start + span) - start) / span * box.width;
            const x1 = box.left + (clamp(r.w1, start, start + span) - start) / span * box.width;
            ctx.fillRect(x0, box.top, Math.max(2 * dpr, x1 - x0), box.height);
        }
        ctx.globalAlpha = 1;

        // Grid with values on the left and addresses underneath
        ctx.font = `${11 * dpr}px ${col.font}`;
        ctx.lineWidth = dpr;
        ctx.textBaseline = "middle";
        ctx.textAlign = "right";
        for (let k = 0; k <= 4; k++) {
            const y = Math.round(box.top + (k / 4) * box.height) + 0.5;
            ctx.strokeStyle = col.border;
            ctx.globalAlpha = 0.6;
            ctx.beginPath();
            ctx.moveTo(box.left, y);
            ctx.lineTo(box.left + box.width, y);
            ctx.stroke();
            ctx.globalAlpha = 1;
            ctx.fillStyle = col.dim;
            ctx.fillText(Math.round(hi - (k / 4) * (hi - lo)).toLocaleString(), box.left - 8 * dpr, y);
        }
        ctx.textBaseline = "top";
        const ticks = box.width < 420 * dpr ? 2 : 4;
        for (let k = 0; k <= ticks; k++) {
            const i = Math.min(start + span - 1, Math.round(start + (k / ticks) * (span - 1)));
            ctx.textAlign = k === 0 ? "left" : k === ticks ? "right" : "center";
            const x = k === 0 ? box.left : k === ticks ? box.left + box.width : xOf(i);
            ctx.fillText(hex(i * 2), x, box.top + box.height + 8 * dpr);
        }

        // The lines: original first, so the modified file sits on top of it
        state.lines.forEach((line, n) => {
            ctx.strokeStyle = ctx.fillStyle = col[line.colour];
            const env = envs[n];
            if (env) {
                for (let x = 0; x < cols; x++) {
                    if (env.max[x] < 0) continue;
                    const y0 = yOf(env.max[x]);
                    ctx.fillRect(box.left + x, y0, 1, Math.max(dpr, yOf(env.min[x]) - y0));
                }
                return;
            }
            ctx.lineWidth = 1.5 * dpr;
            ctx.lineJoin = "round";
            ctx.beginPath();
            let drawing = false;
            for (let i = start; i < start + span; i++) {
                const v = value(line.bytes, i);
                if (v === null) { drawing = false; continue; }
                drawing ? ctx.lineTo(xOf(i), yOf(v)) : ctx.moveTo(xOf(i), yOf(v));
                drawing = true;
            }
            ctx.stroke();
            // A dot on every value once they are far enough apart to see
            if (box.width / span >= 8 * dpr) {
                for (let i = start; i < start + span; i++) {
                    const v = value(line.bytes, i);
                    if (v === null) continue;
                    ctx.beginPath();
                    ctx.arc(xOf(i), yOf(v), 2 * dpr, 0, Math.PI * 2);
                    ctx.fill();
                }
            }
        });

        // The value being pointed at
        if (state.hover !== null) {
            const x = xOf(state.hover);
            ctx.strokeStyle = col.muted;
            ctx.lineWidth = dpr;
            ctx.setLineDash([4 * dpr, 4 * dpr]);
            ctx.beginPath();
            ctx.moveTo(x, box.top);
            ctx.lineTo(x, box.top + box.height);
            ctx.stroke();
            ctx.setLineDash([]);
            for (const line of state.lines) {
                const v = value(line.bytes, state.hover);
                if (v === null) continue;
                ctx.fillStyle = col[line.colour];
                ctx.beginPath();
                ctx.arc(x, yOf(v), 4 * dpr, 0, Math.PI * 2);
                ctx.fill();
            }
        }
    }

    // ---------- Labels and buttons ----------

    function changeText(r, n) {
        const of = state.capped ? `the first ${state.regions.length.toLocaleString()}` : state.regions.length.toLocaleString();
        const name = state.names.get(n);
        return `${name ? name + " · " : ""}Change ${(n + 1).toLocaleString()} of ${of} · ${hex(r.offset)} · ${plural(r.length, "byte")}`;
    }

    function updateLabels() {
        const { regions, change, start, span, total } = state;
        if (state.label) {
            position.textContent = state.label;
        } else if (!regions.length) {
            position.textContent = state.compared ? "No changes to show" : `${hex(start * 2)} to ${hex((start + span) * 2 - 1)}`;
        } else if (change >= 0) {
            position.textContent = changeText(regions[change], change);
        } else {
            position.textContent = `${hex(start * 2)} to ${hex((start + span) * 2 - 1)}`;
        }
        prev.hidden = next.hidden = !regions.length;
        prev.disabled = !regions.length || (change >= 0 ? change === 0 : regions[0].w0 >= centre());
        next.disabled = !regions.length || (change >= 0 ? change === regions.length - 1 : regions[regions.length - 1].w0 <= centre());

        spanLabel.textContent = plural(span * 2, "byte");
        zoomIn.disabled = span <= Math.min(MIN_SPAN, total);
        zoomOut.disabled = span >= total;
        for (const button of jumps.children) {
            button.setAttribute("aria-current", String(button.dataset.index === String(state.activeJump)));
        }
        loHi.setAttribute("aria-pressed", String(!state.big));
        hiLo.setAttribute("aria-pressed", String(state.big));

        if (state.hover === null) {
            readout.textContent = READOUT_HINT;
        } else {
            const address = hex(state.hover * 2);
            const values = state.lines.map(line => value(line.bytes, state.hover));
            if (values.length === 2 && values[0] !== null && values[1] !== null) {
                readout.textContent = values[0] === values[1]
                    ? `${address}: ${values[0].toLocaleString()} (unchanged)`
                    : `${address}: ${values[0].toLocaleString()} → ${values[1].toLocaleString()}`;
            } else {
                readout.textContent = `${address}: ${values.find(v => v !== null)?.toLocaleString() ?? "—"}`;
            }
        }
    }

    function draw() {
        if (frame) return;
        frame = requestAnimationFrame(() => {
            frame = 0;
            if (!state || panel.hidden) return;
            const col = colours();
            drawOverview(col);
            drawDetail(col);
            updateLabels();
        });
    }

    // ---------- Moving around ----------

    const centre = () => state.start + state.span / 2;

    function setView(start, span) {
        // Moving anywhere drops the name of the last jump; jumpTo sets it again
        state.label = null;
        state.activeJump = null;
        state.span = clamp(Math.round(span), Math.min(MIN_SPAN, state.total), state.total);
        state.start = clamp(Math.round(start), 0, state.total - state.span);
        draw();
    }

    function centreOn(word, span = state.span) {
        setView(word - span / 2, span);
    }

    function goToChange(n) {
        const r = state.regions[n];
        if (!r) return;
        state.change = n;
        state.hover = null;
        // Big enough to see the whole change with some file either side
        let span = CLOSE_UP_SPAN;
        while (span < (r.w1 - r.w0) * 3) span *= 2;
        centreOn((r.w0 + r.w1) / 2, span);
    }

    // ---------- Jumping to what the analyser recognised ----------

    // The first change area overlapping bytes [offset, offset + length), or -1
    function regionIn(offset, length = 1) {
        const { regions } = state;
        let lo = 0, hi = regions.length;
        while (lo < hi) {   // first area ending after offset
            const mid = (lo + hi) >> 1;
            if (regions[mid].offset + regions[mid].length <= offset) lo = mid + 1;
            else hi = mid;
        }
        return lo < regions.length && regions[lo].offset < offset + length ? lo : -1;
    }

    // [{ name, stops: [{ change, offset }] }] from the analysis result
    function findTargets(result) {
        const changes = result.changes || {};
        const groups = [];
        const add = (name, many, offsets, length = 1) => {
            const stops = [];
            const seen = new Set();
            for (const offset of offsets) {
                if (!Number.isFinite(offset) || offset < 0 || offset / 2 >= state.total) continue;
                const change = regionIn(offset, length);
                // One stop per change area: a fault table is hundreds of entries in a row
                const key = change >= 0 ? `c${change}` : `o${offset}`;
                if (seen.has(key)) continue;
                seen.add(key);
                stops.push({ change, offset });
            }
            if (stops.length) groups.push({ name, many, stops: stops.sort((a, b) => a.offset - b.offset), next: 0 });
        };

        const candidate = result.candidate;
        if (["torque_limiter", "quantity_limiter"].includes(result.map_type) && candidate) {
            const offsets = candidate.copy_offsets?.length ? candidate.copy_offsets : [candidate.table_offset];
            // The whole map: its first cells are often left as they were
            const cells = (candidate.rows || 1) * (candidate.columns || 1);
            add(...(result.map_type === "quantity_limiter"
                ? ["Fuel limiter", "Fuel limiters"] : ["Torque limiter", "Torque limiters"]), offsets, 2 * cells);
        } else if (result.patterns?.limiters?.length) {
            add("Torque limiter", "Torque limiters", result.patterns.limiters.map(l => l.offset));
        }
        add("Speed limit", "Speed limits", (changes.speed_limits || []).map(s => s.offset), 2);
        if (changes.faults?.fault_checks_off) add("Fault checks", "Fault checks", changes.faults.offsets || [], 2);
        add("Switch", "Switches", (changes.switches || []).map(s => s.offset));
        return groups;
    }

    function jumpTo(index) {
        const group = state.targets[index];
        const stop = group.stops[group.next];
        const place = group.stops.length > 1 ? ` ${group.next + 1} of ${group.stops.length}` : "";
        group.next = (group.next + 1) % group.stops.length;

        if (stop.change >= 0) {
            goToChange(stop.change);
        } else {
            state.change = -1;
            state.hover = null;
            centreOn(stop.offset / 2, CLOSE_UP_SPAN);
        }
        state.activeJump = index;
        state.label = `${group.name}${place} · ${hex(stop.offset)}` +
            (stop.change >= 0 ? ` · change ${(stop.change + 1).toLocaleString()} of ${state.regions.length.toLocaleString()}` : "");
        updateJumpButton(index);
        draw();
    }

    function updateJumpButton(index) {
        const group = state.targets[index];
        const button = jumps.children[index];
        const count = group.stops.length;
        button.textContent = count > 1 ? `${group.many} (${count})` : group.name;
        button.title = count > 1 ? "Click again for the next one" : "";
    }

    function showTargets(result) {
        state.targets = findTargets(result);
        // Name the change areas, so Previous / Next say what they are too
        state.names = new Map();
        for (const group of state.targets) {
            for (const stop of group.stops) {
                if (stop.change >= 0 && !state.names.has(stop.change)) state.names.set(stop.change, group.name);
            }
        }
        jumps.replaceChildren(...state.targets.map((group, index) => {
            const button = document.createElement("button");
            button.type = "button";
            button.className = "fg-jump";
            button.dataset.index = String(index);
            button.addEventListener("click", () => jumpTo(index));
            return button;
        }));
        state.targets.forEach((_, index) => updateJumpButton(index));
        jumps.hidden = !state.targets.length;
    }

    function step(direction) {
        const { regions, change } = state;
        if (change >= 0) return goToChange(change + direction);
        const c = centre();
        const n = direction > 0
            ? regions.findIndex(r => r.w0 > c)
            : regions.findLastIndex(r => r.w0 < c);
        if (n >= 0) goToChange(n);
    }

    function pan(words) {
        state.change = -1;
        setView(state.start + words, state.span);
    }

    function zoom(factor) {
        const keep = state.change >= 0 ? (state.regions[state.change].w0 + state.regions[state.change].w1) / 2 : centre();
        centreOn(keep, state.span * factor);
    }

    prev.addEventListener("click", () => step(-1));
    next.addEventListener("click", () => step(1));
    zoomIn.addEventListener("click", () => zoom(0.5));
    zoomOut.addEventListener("click", () => zoom(2));

    function setOrder(big) {
        if (!state || state.big === big) return;
        state.big = big;
        envelopes.clear();
        draw();
    }
    loHi.addEventListener("click", () => setOrder(false));
    hiLo.addEventListener("click", () => setOrder(true));

    // Overview: click or drag to move the close-up; clicking on a mark opens that change
    function overviewWord(event) {
        const rect = overview.getBoundingClientRect();
        return clamp((event.clientX - rect.left) / rect.width, 0, 1) * state.total;
    }

    function nearestChange(event) {
        const rect = overview.getBoundingClientRect();
        const wordsPerPx = state.total / rect.width;
        const word = overviewWord(event);
        let best = -1, distance = 4 * wordsPerPx;   // within 4 pixels
        state.regions.forEach((r, n) => {
            const d = word < r.w0 ? r.w0 - word : word > r.w1 ? word - r.w1 : 0;
            if (d <= distance) { best = n; distance = d; }
        });
        return best;
    }

    let overviewDown = null;

    overview.addEventListener("pointerdown", event => {
        if (!state) return;
        overview.setPointerCapture(event.pointerId);
        overviewDown = event.clientX;
        state.hover = null;
        const n = nearestChange(event);
        if (n >= 0) return goToChange(n);
        state.change = -1;
        centreOn(overviewWord(event));
    });
    overview.addEventListener("pointermove", event => {
        if (!state || overviewDown === null || !overview.hasPointerCapture(event.pointerId)) return;
        if (Math.abs(event.clientX - overviewDown) < 4) return;   // a click, not a drag
        overviewDown = -Infinity;
        state.change = -1;
        centreOn(overviewWord(event));
    });
    const endOverview = () => { overviewDown = null; };
    overview.addEventListener("pointerup", endOverview);
    overview.addEventListener("pointercancel", endOverview);

    // Close-up: point to read a value, drag to move along
    let drag = null;

    function detailWord(event) {
        const rect = detail.getBoundingClientRect();
        const box = detailBox(rect.width, rect.height, 1);
        const f = (event.clientX - rect.left - box.left) / box.width;
        if (f < 0 || f > 1) return null;
        return clamp(state.start + Math.floor(f * state.span), state.start, state.start + state.span - 1);
    }

    detail.addEventListener("pointerdown", event => {
        if (!state) return;
        detail.setPointerCapture(event.pointerId);
        drag = { x: event.clientX, start: state.start, moved: false };
        state.hover = detailWord(event);
        draw();
    });
    detail.addEventListener("pointermove", event => {
        if (!state) return;
        if (drag && detail.hasPointerCapture(event.pointerId)) {
            const dx = event.clientX - drag.x;
            if (Math.abs(dx) > 4) drag.moved = true;
            if (drag.moved) {
                const rect = detail.getBoundingClientRect();
                const box = detailBox(rect.width, rect.height, 1);
                state.change = -1;
                state.hover = null;
                setView(drag.start - (dx / box.width) * state.span, state.span);
                return;
            }
        }
        state.hover = detailWord(event);
        draw();
    });
    const endDrag = () => { drag = null; };
    detail.addEventListener("pointerup", endDrag);
    detail.addEventListener("pointercancel", endDrag);
    detail.addEventListener("pointerleave", event => {
        if (!state || event.pointerType !== "mouse") return;
        state.hover = null;
        draw();
    });

    detail.addEventListener("keydown", event => {
        if (!state) return;
        const move = event.shiftKey ? state.span : Math.max(1, Math.round(state.span / 8));
        const keys = {
            ArrowLeft: () => pan(-move),
            ArrowRight: () => pan(move),
            "+": () => zoom(0.5),
            "=": () => zoom(0.5),
            "-": () => zoom(2),
            PageUp: () => step(-1),
            PageDown: () => step(1),
        };
        if (!keys[event.key]) return;
        event.preventDefault();
        state.hover = null;
        keys[event.key]();
    });

    // Redraw when the page changes size or between light and dark
    new ResizeObserver(() => { envelopes.clear(); draw(); }).observe(overview);
    new ResizeObserver(draw).observe(detail);
    new MutationObserver(draw).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    window.matchMedia("(prefers-color-scheme: light)").addEventListener("change", draw);

    // ---------- Showing a result ----------

    async function show(result, files) {
        const token = ++run;
        const [first, second] = await Promise.all([
            files.ori.arrayBuffer(),
            files.mod ? files.mod.arrayBuffer() : null,
        ]);
        if (token !== run) return;   // a newer analysis has started

        const compared = Boolean(files.mod) || result.comparison?.mode === "library";
        const changes = result.changes || {};
        const regions = (changes.regions || []).map(r => ({
            offset: r.offset,
            length: r.length,
            w0: Math.floor(r.offset / 2),
            w1: Math.ceil((r.offset + r.length) / 2),
        }));

        const lines = files.mod
            ? [
                { name: "ori", bytes: new Uint8Array(first), colour: "ori" },
                { name: "mod", bytes: new Uint8Array(second), colour: "mod" },
            ]
            : [{ name: "file", bytes: new Uint8Array(first), colour: "mod" }];

        const total = Math.max(...lines.map(line => Math.floor(line.bytes.length / 2)));
        if (total < 2) {
            panel.hidden = true;
            return;
        }

        // Byte order: taken from the map that was found, if there was one
        const endian = result.map_options?.[0]?.candidate?.endian;
        orderNote.textContent = endian
            ? "Set from the map found in this file."
            : "Switch if the maps look like noise.";

        legendOri.hidden = !files.mod;
        legendMod.lastChild.textContent = files.mod ? "MODIFIED" : "YOUR FILE";
        note.textContent = files.mod
            ? COMPARE_NOTE
            : compared
                ? "Your file as one line, like the 2D view in WinOLS. Maps show up as repeating shapes; the marks are where it differs from the stock original in the library. Click anywhere to look closer."
                : "Your file as one line, like the 2D view in WinOLS. Maps show up as repeating shapes. There is no original to compare it with, so nothing is marked. Click anywhere to look closer.";

        envelopes.clear();
        state = {
            lines, regions, total, compared,
            capped: (changes.changed_regions || 0) > regions.length,
            big: endian === "big",
            start: 0, span: total, change: -1, hover: null,
            targets: [], names: new Map(), label: null, activeJump: null,
        };
        panel.hidden = false;
        showTargets(result);

        // Open on the most interesting thing: the first recognised change
        if (state.targets.length) jumpTo(0);
        else if (regions.length) goToChange(0);
        else setView(0, total);
    }

    return { show };
})();
