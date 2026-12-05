// app.js: the live page: picks a scenario or your own files, runs the simulator live, and shows why.
//
// The simulator (web/live/sim.js) runs here in the browser at ×1, ×10 or ×100, and the allocator is the
// C code of allocator/core compiled to WebAssembly (decision D59). While it runs you can add a passenger
// by tapping a floor, break an elevator by tapping it, and tap any person to see why they got their
// elevator. Any classmate's config.json (and requests.csv) in the class format can be dropped in.
// Open web/live/index.html through a web server (GitHub Pages, or `python -m http.server` in web/).

import { World, DEFAULT_WEIGHT_KG, Leg } from "./sim.js?v=1c9f8d1";
import { parseConfig, parseRequests, importConfig, importRequests, ContractError } from "./contract.js?v=1c9f8d1";
import { WasmAllocator } from "./allocator.js?v=1c9f8d1";
import { Scene } from "./scene.js?v=1c9f8d1";
import { TEXTS } from "./texts.js?v=1c9f8d1";
import { makeTraffic } from "./traffic.js?v=1c9f8d1";
import { Board, canUseSerial, DEFAULT_BAUD, BOARD_TCP_PORT, UNPLUGGED } from "./board.js?v=1c9f8d1";
import { Music, STYLES } from "./music.js?v=1c9f8d1";
import { startEmergency, endEmergency } from "./emergency.js?v=1c9f8d1";
import { startFire, updateFires } from "./fire.js?v=1c9f8d1";
import { startShabbat, stopShabbat, updateShabbat, shabbatOf } from "./shabbat.js?v=1c9f8d1";

// ---------------------------------------------------------------------------
// CONSTANTS
// ---------------------------------------------------------------------------

const METHODS = ["least_added_time_parking", "least_added_time", "nearest_elevator"];  // the methods, best first
const SPEEDS = [1, 10, 100];            // the teacher's three speeds (ASSIGNMENT: ×1, ×10, ×100)
const MAX_FRAME_S = 0.25;               // a frame never moves the clock more than this many real seconds
const FEED_MAX = 40;                    // lines kept in the "what's happening" list
const BIN_S = 30;                       // one bar of the timeline covers this many seconds
const START_SCENARIO = "office_morning"; // the page opens on the morning rush in the office tower
const THEME_WORDS = [                   // a building's name or notes can name its theme
    ["school", ["school", "בית ספר", "בית-ספר", "class"]],
    ["hospital", ["hospital", "בית חולים", "clinic", "מרפאה"]],
    ["hotel", ["hotel", "מלון"]],
    ["house", ["residential", "apartment", "מגורים", "house", "בית"]],
];
const TYPE_THEME = { office: "office", residential: "house", hotel: "hotel", hospital: "hospital", mixed: "office" };

// ---------------------------------------------------------------------------
// STATE
// ---------------------------------------------------------------------------

const $ = (id) => document.getElementById(id);
const state = {
    lang: readSaved("lang", "he"),
    effects: readSaved("effects", "on") === "on",   // outside effects: fire, emergency, Shabbat, patience bars (D71)
    speed: 10,
    playing: false,
    index: [],              // the scenario list of scenarios/index.json
    current: null,          // { name, title, theme, config, requests, weightKg, outOfService }
    method: METHODS[0],
    world: null,
    scene: null,
    allocator: null,
    spare: null,            // a second allocator for the comparison, so the live run is not disturbed
    lastFrame: 0,
    feed: [],
    picked: null,
    error: null,
};

// ---------------------------------------------------------------------------
// PUBLIC: start
// ---------------------------------------------------------------------------

boot();
window.ex3 = state;     // for the browser checks (tools); the page does not read it

/** Loads the allocator and the scenario list, then opens the first scenario. */
async function boot()
{
    const bytes = await (await fetch("allocator.wasm?v=1c9f8d1")).arrayBuffer();
    state.allocator = await WasmAllocator.load(bytes);
    state.spare = await WasmAllocator.load(bytes);
    state.index = await (await fetch("scenarios/index.json?v=1c9f8d1")).json();
    wireControls();
    applyLanguage();
    const wanted = new URLSearchParams(location.search).get("s") ?? START_SCENARIO;
    const first = state.index.find((s) => s.name === wanted) ?? state.index[0];
    await openScenario(first.name);
    requestAnimationFrame(frame);
}

// ---------------------------------------------------------------------------
// HELPERS: scenarios and runs
// ---------------------------------------------------------------------------

/** Fetches one built-in scenario and starts it. name: its file name without .json. */
async function openScenario(name)
{
    const s = await (await fetch(`scenarios/${name}.json`)).json();
    const config = parseConfig(s.config);
    state.current = {
        name: s.name,
        title: s.title,
        theme: s.theme ?? themeOf(config),
        config,
        requests: s.requests.map(([requestId, timeS, src, dst]) => ({ requestId, timeS, src, dst })),
        weightKg: s.weight_kg ?? DEFAULT_WEIGHT_KG,
        outOfService: s.out_of_service ?? [],
    };
    $("scenario").value = name;
    startRun();
}

/** Starts the current scenario from time 0 with the chosen method. */
function startRun()
{
    const c = state.current;
    state.ended = false;
    state.feed = [];
    state.picked = null;
    state.allocator.log = [];       // every line sent and received, for the run log (teacher: a simulator needs a log)
    try
    {
        state.world = new World(c.config, c.requests, state.allocator, {
            weightKg: c.weightKg,
            outOfService: c.outOfService,
            method: state.method,
            explain: true,
            onEvent: onWorldEvent,
        });
        state.world.start();
    }
    catch (error)
    {
        showToast(`${t().error}: ${error.message}`);
        state.playing = false;
        return;
    }
    state.pickSrc = null;          // a new scene starts with no destination choice open
    state.scene = new Scene($("stage"), c.config, c.theme, c.requests, {
        onPick: pickTrip,
        onFloor: askNewPassenger,
        onElevator: askService,
        onSos: askEmergency,
        effects: () => state.effects,
        aspect: stageAspect(),
    });
    state.timelineBins = binRequests(c.requests);
    renderFeed();
    renderWhy();
    state.playing = true;
    renderControls();
    scrollToLobby();
}

/** Returns the stage's width divided by its height. */
function stageAspect()
{
    const r = $("stageWrap").getBoundingClientRect();
    if (window.innerWidth <= 640)
    {
        return 0;
    }
    if (window.innerWidth <= 1100 || r.height < 50)
    {
        return 0.8;
    }
    return r.width / r.height;
}

/** Returns the theme of a building from its metadata, name or notes. */
function themeOf(config)
{
    const words = `${config.name} ${config.notes}`.toLowerCase();
    for (const [theme, list] of THEME_WORDS)
    {
        if (list.some((w) => words.includes(w)))
        {
            return theme;
        }
    }
    return TYPE_THEME[config.type] ?? "office";
}

/** Returns the small picture of a theme. */
function themeIcon(theme)
{
    return { office: "🏢", school: "🏫", hospital: "🏥", house: "🏠", hotel: "🏨" }[theme] ?? "🏢";
}

/** Moves the clock and draws, once per screen frame. now: the frame time, ms. */
function frame(now)
{
    const real = state.lastFrame ? Math.min((now - state.lastFrame) / 1000, MAX_FRAME_S) : 0;
    state.lastFrame = now;
    const w = state.world;
    if (w && state.playing)
    {
        try
        {
            w.advanceTo(w.timeS + real * state.speed);
            updateFires(w);
            updateShabbat(w);
        }
        catch (error)
        {
            state.playing = false;
            showToast(`${t().error}: ${error.message}`);
            renderControls();
        }
        if (w.finished() && state.playing && !stillBusy(w))
        {
            state.playing = false;
            state.ended = true;
            renderControls();
            showToast(t().done, true);
        }
    }
    if (w && state.scene)
    {
        state.scene.draw(w, w.timeS);
        renderNumbers();
        drawTimeline();
    }
    requestAnimationFrame(frame);
}

/**
 * Checks whether the run must go on after its last passenger, so it never ends in the middle of something:
 * a fire or its crew, the truck, a mechanic or a passenger still walking, a Shabbat elevator between floors.
 * w: the run.
 */
function stillBusy(w)
{
    if ((w.fires?.size ?? 0) > 0 || (w.fireTrails?.size ?? 0) > 0 || state.scene?.busy)
    {
        return true;
    }
    for (const id of w.shabbat?.keys() ?? [])
    {
        const pos = shabbatOf(w, id, w.timeS)?.pos;
        if (pos && Math.abs(pos.floor - Math.round(pos.floor)) > 1e-6)
        {
            return true;
        }
    }
    return false;
}

/** Takes one event of the world: the lights, the feed, the "why" of the newest passenger. */
function onWorldEvent(kind, data)
{
    const T = t();
    const w = state.world;
    if (state.scene && data.trip)
    {
        state.scene.noteEvent(kind, data.trip);
    }
    if (kind === "BOARDED")
    {
        data.trip.boardStart = w ? w.timeS : data.time;
    }
    else if (kind === "EXITED")
    {
        data.trip.exitStart = w ? w.timeS : data.time;
        if (data.trip.emergency === true && w)
        {
            endEmergency(w, data.trip);
        }
    }
    else if (kind === "emergency")
    {
        addFeed("🚑", "feedSos", [data.trip.requestId, data.id, data.trip.src, data.trip.dst], true);
        pickTrip(data.trip);
    }
    else if (kind === "assign")
    {
        const p = data.trip;
        addFeed(p.elevatorId, "feedAssign", [p.requestId, p.elevatorId, p.src, p.dst], p.live);
        if (p.live || state.picked === null)
        {
            state.picked = p.live ? p : state.picked;
            if (p.live)
            {
                pickTrip(p);
            }
        }
    }
    else if (kind === "PICKUP")
    {
        addFeed(data.elevatorId, "feedPick", [data.elevatorId, data.trip.src]);
    }
    else if (kind === "DROPOFF")
    {
        addFeed(data.elevatorId, "feedDrop", [data.elevatorId, data.trip.dst]);
    }
    else if (kind === "left")
    {
        addFeed(data.trip.elevatorId, { broken: "feedMoved", evacuated: "feedEvacuated" }[data.why] ?? "feedLeft", [data.trip.firstId, data.trip.elevatorId]);
        if (state.picked && state.picked.firstId === data.trip.firstId)
        {
            state.picked = data.again;
        }
    }
    else if (kind === "park")
    {
        addFeed(data.id, "feedPark", [data.id, data.floor]);
    }
    else if (kind === "service")
    {
        addFeed(data.id, data.inService ? "feedBack" : "feedOut", [data.id]);
    }
    else if (kind === "fire")
    {
        const icon = { pending: "🔥", burning: "🔥", rescue: "🚒", fixing: "🔧", done: "✅" }[data.phase];
        addFeed(icon, "feedFire", [data.id, data.phase], true);
    }
    else if (kind === "shabbat")
    {
        addFeed("🕯", "feedShabbat", [data.id, data.phase], true);
    }
}

/**
 * Adds one line to the feed. tag: the elevator. key: the text's name in texts.js (null: args[0] as is).
 * args: what the text needs. strong: show it in colour. The text is made when drawn, in the language then.
 */
function addFeed(tag, key, args, strong = false)
{
    const w = state.world;
    state.feed.unshift({ time: w ? w.timeS : 0, tag, key, args, strong });
    if (state.feed.length > FEED_MAX)
    {
        state.feed.length = FEED_MAX;
    }
    state.feedDirty = true;
}

// ---------------------------------------------------------------------------
// HELPERS: live actions
// ---------------------------------------------------------------------------

/** Shows the "why" of one person. trip: the passenger. */
function pickTrip(trip)
{
    state.picked = trip;
    if (state.scene)
    {
        state.scene.select(trip);
    }
    renderWhy();
}

/** Asks where a new passenger from a floor goes, then adds them now. floor: where they wait. */
/** Asks where a stretcher from this floor goes, then reserves an elevator for it (hospital only, D63). floor: the floor. */
function askEmergency(floor)
{
    const T = t();
    const pop = $("pop");
    const c = state.current.config;
    const targets = c.floors.filter((f) => f !== floor && c.elevators.some((e) => e.floorSet.has(floor) && e.floorSet.has(f)));
    pop.innerHTML = `<h4>${T.sosTo(floor)}</h4><div class="floors">${targets.map((f) => `<button type="button" data-f="${f}">${f}</button>`).join("")}</div><button class="act" type="button" data-x>${T.cancel}</button>`;
    pop.querySelectorAll("[data-f]").forEach((b) => b.addEventListener("click", () =>
    {
        hidePop();
        try
        {
            startEmergency(state.world, floor, parseInt(b.dataset.f, 10));
            state.playing = true;
            renderControls();
        }
        catch (error)
        {
            showToast(error.message === "at least one elevator must stay in service" ? T.lastOne : error.message);
        }
    }));
    pop.querySelector("[data-x]").addEventListener("click", hidePop);
    showPop();
}

function askNewPassenger(floor)
{
    const scene = state.scene;
    if (state.pickSrc === floor)
    {
        cancelPick();       // a second tap on the same "+" changes nothing
        return;
    }
    const c = state.current.config;
    const targets = c.floors.filter((f) => f !== floor && c.elevators.some((e) => e.floorSet.has(floor) && e.floorSet.has(f)));
    state.pickSrc = floor;
    hidePop();
    showToast(t().pickDest(floor), true);
    scene.pickDestination(floor, targets, (dst) =>
    {
        cancelPick();
        try
        {
            state.world.addRequest(floor, dst);
            if (!state.world.finished())
            {
                state.ended = false;
                state.playing = true;
                renderControls();
            }
        }
        catch (error)
        {
            showToast(error.message);
        }
    });
}

/** Ends a destination choice without adding anyone. */
function cancelPick()
{
    state.pickSrc = null;
    state.scene?.endPick();
}

/** Opens the ESP32 settings: connect by cable, set the Wi-Fi, ask what it is, check it (D64). */
function openBoard()
{
    const T = t();
    const dlg = $("dlg");
    state.board = state.board ?? new Board();
    const b = state.board;
    const bauds = [9600, 57600, 115200, 230400, 460800, 921600];
    const baud = Number(readSaved("boardBaud", DEFAULT_BAUD));   // a new key: the old one may hold 115200 (D77)
    dlg.innerHTML = `
      <h2>📟 ${T.boardTitle}</h2>
      <p>${T.boardText}</p>
      ${canUseSerial() ? "" : `<p class="err">${T.noSerial}</p>`}
      <div class="row">
        <label>${T.baud}<select id="bBaud">${bauds.map((v) => `<option ${v === baud ? "selected" : ""}>${v}</option>`).join("")}</select></label>
        <button type="button" class="file" id="bConnect">${b.connected() ? T.disconnect : T.connect}</button>
        <button type="button" class="file" id="bBt" ${b.connected() ? "hidden" : ""}>📶 ${T.connectBt}</button>
        <span id="bState">${b.connected() ? "🟢 " + T.connected : "⚪ " + T.notConnected}</span>
      </div>
      <div class="row">
        <label>${T.wifiName}<input type="text" id="bName" value="${escapeHtml(readSaved("wifiName", ""))}" autocomplete="off" class="file"></label>
        <label>${T.wifiPass}<input type="password" id="bPass" autocomplete="off" class="file"></label>
        <button type="button" class="file" id="bWifi">${T.sendWifi}</button>
      </div>
      <div class="row">
        <button type="button" class="file" id="bInfo">${T.boardInfo}</button>
        <button type="button" class="file" id="bCheck">${T.checkBoard}</button>
      </div>
      <div id="bOut" class="link" style="white-space:pre-wrap;min-height:44px"></div>
      <div class="buttons"><button type="button" class="primary" id="bClose">${T.close}</button></div>`;
    const out = (text) => { $("bOut").textContent = text; };
    // not connected yet: the click that asked for it opens the cable first, instead of an error (D80)
    const need = async () =>
    {
        if (!b.connected())
        {
            out(T.pickPort);
            await b.connect(Number($("bBaud").value));
            showState();
        }
    };
    const showState = () =>
    {
        $("bConnect").textContent = b.connected() ? T.disconnect : T.connect;
        $("bBt").hidden = b.connected();
        $("bState").textContent = b.connected() ? "🟢 " + T.connected : "⚪ " + T.notConnected;
    };
    b.onLost = () =>
    {
        if ($("bState"))
        {
            showState();
            out(T.unplugged);
        }
    };
    const guard = (fn) => async () =>
    {
        try
        {
            await fn();
        }
        catch (error)
        {
            out(error.message === UNPLUGGED ? T.unplugged : `${T.error}: ${error.message}`);
            showState();
        }
    };
    const enabled = canUseSerial();
    for (const id of ["bConnect", "bBt", "bWifi", "bInfo", "bCheck"])
    {
        $(id).disabled = !enabled;
    }
    $("bConnect").addEventListener("click", guard(async () =>
    {
        if (b.connected())
        {
            await b.close();
        }
        else
        {
            const v = Number($("bBaud").value);
            save("boardBaud", v);
            await b.connect(v);
        }
        showState();
    }));
    $("bBt").addEventListener("click", guard(async () =>
    {
        out(T.btHow);
        await b.connect(DEFAULT_BAUD, true);
        out("");
        showState();
    }));
    $("bWifi").addEventListener("click", guard(async () =>
    {
        await need();
        const name = $("bName").value.trim();
        save("wifiName", name);
        out("...");
        const r = await b.setWifi(name, $("bPass").value);
        $("bPass").value = "";
        out(r.connected ? T.wifiOk(r.ip, r.port ?? BOARD_TCP_PORT) + `python -m sim run --scenario ${state.current.name} --allocator tcp://${r.ip}:${r.port ?? BOARD_TCP_PORT}` : T.wifiNo);
    }));
    $("bInfo").addEventListener("click", guard(async () =>
    {
        await need();
        const r = await b.info();
        out(`chip ${r.chip} · free heap ${r.free_heap} B · min free stack ${r.min_free_stack} B · lines ${r.lines}`);
    }));
    $("bCheck").addEventListener("click", guard(async () =>
    {
        await need();
        const c = state.current;
        state.spare.log = [];
        const w = new World(c.config, c.requests, state.spare, { weightKg: c.weightKg, outOfService: c.outOfService, method: state.method, explain: true });
        w.start();
        w.advanceTo(Infinity);
        const log = state.spare.log;
        state.spare.log = null;
        const r = await b.check(log, (d, n) => out(T.checking(d, n)));
        if (r.equal === r.lines)
        {
            out(T.checkOk(r.lines, r.worstMs.toFixed(0), r.meanMs.toFixed(1)));
        }
        else
        {
            const f = r.firstDifference;
            out(`${T.checkBad(r.equal, r.lines)}\n→ ${f.sent.slice(0, 160)}\npage:  ${f.want.slice(0, 200)}\nboard: ${f.got.slice(0, 200)}`);
        }
    }));
    $("bClose").addEventListener("click", () => dlg.close());
    dlg.showModal();
}

/**
 * Shows why an elevator cannot leave service now, in the page's words (D80). id: the elevator.
 * error: what the simulation threw.
 */
function serviceRefused(id, error)
{
    const T = t();
    const only = /^only:(-?\d+):(-?\d+)$/.exec(error.message);
    if (only)
    {
        showToast(T.onlyOne(id, only[1], only[2]));
    }
    else
    {
        showToast(error.message === "at least one elevator must stay in service" ? T.lastOne : error.message);
    }
}

/** Asks whether to break an elevator or bring it back. id: the elevator. */
function askService(id)
{
    const T = t();
    const pop = $("pop");
    const out = state.world.outOfService.has(id);
    const burning = state.world.fires?.has(id) === true;
    const shabbat = state.world.shabbat?.get(id);
    const fireBtn = !out && state.effects ? `<button class="act" type="button" data-fire>🔥 ${T.fireBtn}</button>` : "";
    const shabbatBtn = !out && state.effects ? `<button class="act" type="button" data-shabbat>🕯 ${T.shabbatOn}</button>` : "";
    if (burning)
    {
        pop.innerHTML = `<h4>${T.elevatorTitle(id)}</h4><p>${T.fireBusy}</p><button class="act" type="button" data-x>${T.cancel}</button>`;
    }
    else if (shabbat)
    {
        const words = shabbat.phase === "ending" ? `<p>${T.shabbatEnding}</p>` : `<button class="act primary" type="button" data-noshabbat>${T.shabbatOff}</button>`;
        pop.innerHTML = `<h4>${T.elevatorTitle(id)} · 🕯</h4><p>${T.shabbatInfo}</p>${words}<button class="act" type="button" data-x>${T.cancel}</button>`;
    }
    else
    {
        pop.innerHTML = `<h4>${T.elevatorTitle(id)}</h4><button class="act primary" type="button" data-go>${out ? T.bringBack : T.takeOut}</button>${fireBtn}${shabbatBtn}<button class="act" type="button" data-x>${T.cancel}</button>`;
    }
    pop.querySelector("[data-noshabbat]")?.addEventListener("click", () =>
    {
        hidePop();
        stopShabbat(state.world, id);
    });
    pop.querySelector("[data-shabbat]")?.addEventListener("click", () =>
    {
        hidePop();
        try
        {
            startShabbat(state.world, id);
        }
        catch (error)
        {
            serviceRefused(id, error);
        }
    });
    pop.querySelector("[data-fire]")?.addEventListener("click", () =>
    {
        hidePop();
        try
        {
            startFire(state.world, id);
        }
        catch (error)
        {
            serviceRefused(id, error);
        }
    });
    pop.querySelector("[data-go]")?.addEventListener("click", () =>
    {
        hidePop();
        try
        {
            state.world.setService(id, out, !out);   // a breakdown: stop at the nearest floor, all out (D85)
            if (out)
            {
                const f = state.world.fires?.get(id);   // brought back by hand: the crew walks back down (D80, D84)
                if (f)
                {
                    state.world.fires.delete(id);
                    if (f.burnAt !== undefined)
                    {
                        f.doneAt = state.world.timeS;
                        f.fixAt = f.fixAt ?? f.doneAt;
                        state.world.fireTrails = state.world.fireTrails ?? new Map();
                        state.world.fireTrails.set(id, f);
                    }
                }
            }
        }
        catch (error)
        {
            serviceRefused(id, error);
        }
    });
    showPop();
}

/** Shows whether the outside effects are on, on their button (D71). */
function renderEffects()
{
    const b = $("fxBtn");
    b.classList.toggle("on", state.effects);
    b.setAttribute("aria-pressed", String(state.effects));
    b.querySelector("span").textContent = state.effects ? t().fxOn : t().fxOff;
}

/** Shows the pop-up near the last pointer position. */
function showPop()
{
    const pop = $("pop");
    pop.hidden = false;
    pop.querySelector("[data-x]").addEventListener("click", hidePop);
    const x = Math.min(state.pointer?.x ?? 200, window.innerWidth - pop.offsetWidth - 12);
    const y = Math.min(state.pointer?.y ?? 200, window.innerHeight - pop.offsetHeight - 12);
    pop.style.left = `${Math.max(12, x)}px`;
    pop.style.top = `${Math.max(12, y)}px`;
}

/** Hides the pop-up. */
function hidePop()
{
    $("pop").hidden = true;
}

// ---------------------------------------------------------------------------
// HELPERS: your own files
// ---------------------------------------------------------------------------

/** Opens the dialog that runs a classmate's config.json and requests.csv. */
function openFiles(preset = {})
{
    const T = t();
    const dlg = $("dlg");
    dlg.innerHTML = `
      <h2>${T.filesTitle}</h2>
      <p>${T.filesText}</p>
      <div class="row">
        <label class="file" id="fConfigL">📄 <span id="fConfigN">${T.pickConfig}</span><input type="file" id="fConfig" accept=".json,application/json"></label>
        <label class="file" id="fReqL">📄 <span id="fReqN">${T.pickRequests}</span><input type="file" id="fReq" accept=".csv,text/csv"></label>
      </div>
      <div class="row">
        <label>${T.traffic}<select id="fProfile">${Object.entries(T.profiles).map(([k, v]) => `<option value="${k}">${v}</option>`).join("")}</select></label>
        <label>${T.count}<input type="number" id="fCount" value="200" min="1" max="2000"></label>
      </div>
      <div class="err" id="fErr"></div>
      <ul class="report" id="fReport" hidden></ul>
      <div class="buttons"><button type="button" id="fCancel">${T.cancel}</button><button type="button" id="fCheck">✔ ${T.checkOnly}</button><button type="button" class="primary" id="fRun">${T.runIt}</button></div>`;
    const files = { config: preset.config ?? null, requests: preset.requests ?? null };
    const mark = () =>
    {
        $("fConfigN").textContent = files.config ? files.config.name : T.pickConfig;
        $("fReqN").textContent = files.requests ? files.requests.name : T.pickRequests;
        $("fConfigL").classList.toggle("has", !!files.config);
        $("fReqL").classList.toggle("has", !!files.requests);
    };
    $("fConfig").addEventListener("change", (e) => { files.config = e.target.files[0] ?? null; mark(); });
    $("fReq").addEventListener("change", (e) => { files.requests = e.target.files[0] ?? null; mark(); });
    $("fCancel").addEventListener("click", () => dlg.close());
    $("fCheck").addEventListener("click", async () =>
    {
        $("fErr").textContent = files.config ? "" : `${T.pickConfig}?`;
        if (files.config)
        {
            renderReport(await checkFiles(files));
        }
    });
    $("fRun").addEventListener("click", async () =>
    {
        try
        {
            if (!files.config)
            {
                throw new ContractError(`${T.pickConfig}?`);
            }
            await runFiles(files, $("fProfile").value, parseInt($("fCount").value, 10) || 200);
            dlg.close();
        }
        catch (error)
        {
            $("fErr").textContent = `${files.config ? files.config.name : ""}: ${error.message}`;
        }
    });
    mark();
    dlg.showModal();
}

/**
 * Checks a building file, and a requests.csv when one is picked, by the class contract, the way the
 * simulator reads them (D73). Never throws. files: {config, requests}. Returns report lines {ok, text}.
 */
async function checkFiles(files)
{
    const T = t();
    const lines = [];
    let obj;
    try
    {
        obj = JSON.parse(await files.config.text());
    }
    catch (error)
    {
        return [{ ok: false, text: `${files.config.name}: ${T.notJson} (${error.message})` }];
    }
    let config = null;
    try
    {
        config = parseConfig(obj);
        const f = config.floors;
        lines.push({ ok: true, text: T.validConfig(files.config.name, config.name, f.length, f[0], f[f.length - 1], config.elevators.map((e) => e.id)) });
    }
    catch (error)
    {
        lines.push({ ok: false, text: `${files.config.name}: ${error.message}` });
        try
        {
            const imported = importConfig(obj);
            config = imported.config;
            lines.push({ ok: null, text: T.convertible(imported.notes.length) });
        }
        catch
        {
            lines.push({ ok: null, text: T.notConvertible });
        }
    }
    if (files.requests && config)
    {
        try
        {
            const requests = parseRequests(await files.requests.text(), config, files.requests.name);
            lines.push({ ok: true, text: T.validRequests(files.requests.name, requests.length) });
        }
        catch (error)
        {
            lines.push({ ok: false, text: error.message });
        }
    }
    return lines;
}

/** Shows a check's report in the files dialog. lines: from checkFiles. */
function renderReport(lines)
{
    const ul = $("fReport");
    ul.hidden = false;
    ul.innerHTML = lines.map((l) => `<li class="${l.ok === true ? "ok" : (l.ok === false ? "bad" : "note")}">${l.ok === true ? "✅" : (l.ok === false ? "❌" : "↪")} ${escapeHtml(l.text)}</li>`).join("");
}

/** Reads the files, checks them by the class format, and runs them. */
async function runFiles(files, profile, count)
{
    let obj;
    try
    {
        obj = JSON.parse(await files.config.text());
    }
    catch (error)
    {
        throw new ContractError(`not JSON: ${error.message}`);
    }
    const imported = importConfig(obj);
    const config = imported.config;
    const notes = imported.notes.slice();
    const lobby = config.lobby ?? (config.floors.includes(0) ? 0 : config.floors[0]);
    let requests;
    if (files.requests)
    {
        const read = importRequests(await files.requests.text(), config, files.requests.name);
        requests = read.requests;
        notes.push(...read.notes);
    }
    else
    {
        requests = makeTraffic(config, profile, count, config.seed, lobby);
    }
    if (requests.length === 0)
    {
        throw new ContractError("no request in the file can be served");
    }
    const name = files.config.name.replace(/\.json$/i, "");
    state.current = { name, title: { he: name, en: name }, theme: themeOf(config), config, requests, weightKg: DEFAULT_WEIGHT_KG, outOfService: [] };
    const sel = $("scenario");
    let opt = sel.querySelector('option[data-own]');
    if (!opt)
    {
        opt = document.createElement("option");
        opt.dataset.own = "1";
        sel.prepend(opt);
    }
    opt.value = "__own__";
    opt.textContent = `📄 ${config.name}`;
    sel.value = "__own__";
    startRun();
    for (const note of notes.reverse())
    {
        addFeed("ℹ", null, [note]);
    }
    if (notes.length)
    {
        showToast(t().converted, true);
    }
}

// ---------------------------------------------------------------------------
// HELPERS: compare the methods
// ---------------------------------------------------------------------------

/** Runs every method on the current scenario's file requests, out of sight, and shows the table. */
function openCompare()
{
    const T = t();
    const c = state.current;
    const rows = [];
    for (const method of METHODS)
    {
        try
        {
            const w = new World(c.config, c.requests, state.spare, { weightKg: c.weightKg, outOfService: c.outOfService, method });
            w.start();
            w.advanceTo(Infinity);
            rows.push({ method, ...summary(w) });
        }
        catch (error)
        {
            rows.push({ method, error: error.message });
        }
    }
    const limit = physicalLimit(c);
    const ok = rows.filter((r) => !r.error);
    const lowest = ok.length ? Math.min(...ok.map((r) => r.meanTotal)) : null;
    const isBest = (r) => !r.error && lowest !== null && r.meanTotal <= lowest + 0.05;   // a tie is shown as a tie
    const fmt = (v) => (v === null || v === undefined ? "–" : `${v.toFixed(1)} ${T.seconds}`);
    $("dlg").innerHTML = `
      <h2>${T.compareTitle}</h2>
      <p>${T.compareNote}</p>
      <table><tr><th>${T.colMethod}</th><th>${T.colWait}</th><th>${T.colTotal}</th><th>${T.colP95}</th><th>${T.colMax}</th></tr>
      ${rows.map((r) => `<tr class="${isBest(r) ? "best" : ""}"><td>${T.methods[r.method]}${isBest(r) ? ` ✓` : ""}</td>${r.error ? `<td colspan="4">${r.error}</td>` : `<td>${fmt(r.meanWait)}</td><td>${fmt(r.meanTotal)}</td><td>${fmt(r.p95)}</td><td>${fmt(r.max)}</td>`}</tr>`).join("")}
      <tr class="limit"><td>${T.colLimit}</td><td>0.0 ${T.seconds}</td><td>${fmt(limit)}</td><td>–</td><td>–</td></tr>
      </table>
      <p class="note">${T.limitNote}</p>
      <div class="buttons"><button type="button" class="primary" id="cClose">${T.close}</button></div>`;
    $("cClose").addEventListener("click", () => $("dlg").close());
    $("dlg").showModal();
}

/**
 * Returns the physical limit of the mean total time, seconds: every passenger finds the fastest elevator
 * that serves both floors already waiting with open doors: boarding, doors closing, the ride, doors opening.
 */
function physicalLimit(c)
{
    let sum = 0;
    for (const r of c.requests)
    {
        let best = Infinity;
        for (const e of c.config.elevators)
        {
            if (e.floorSet.has(r.src) && e.floorSet.has(r.dst))
            {
                const ride = new Leg(0, r.src, 0, r.dst, e.vMax, e.accel).tEnd;
                best = Math.min(best, e.boardingMean + e.doorClose + ride + e.doorOpen);
            }
        }
        sum += best;
    }
    return c.requests.length ? sum / c.requests.length : null;
}

/** Returns the numbers of a run: mean wait, mean total, 95th percentile and longest total, seconds. */
function summary(w)
{
    const finals = new Map();
    for (const p of w.trips)
    {
        if (p.dropoffS !== null)
        {
            finals.set(p.firstId, p);
        }
    }
    const totals = [];
    const waits = [];
    for (const p of finals.values())
    {
        totals.push(p.dropoffS - p.tFirst);
        waits.push(p.pickupS - p.tFirst);
    }
    totals.sort((a, b) => a - b);
    const mean = (a) => (a.length ? a.reduce((x, y) => x + y, 0) / a.length : null);
    return {
        meanWait: mean(waits),
        meanTotal: mean(totals),
        p95: totals.length ? totals[Math.min(totals.length - 1, Math.ceil(totals.length * 0.95) - 1)] : null,
        max: totals.length ? totals[totals.length - 1] : null,
        served: totals.length,
    };
}

// ---------------------------------------------------------------------------
// HELPERS: share
// ---------------------------------------------------------------------------

/** Shows the page's link and a QR code for it. */
function openShare()
{
    const T = t();
    const url = location.href.split("#")[0];
    $("dlg").innerHTML = `
      <h2>${T.shareTitle}</h2>
      <p>${T.shareText}</p>
      <div class="qr"><img src="qr.svg" width="220" height="220" alt="QR"></div>
      <div class="link" id="sLink">${url}</div>
      <div class="buttons"><button type="button" id="sCopy">${T.copy}</button><button type="button" class="primary" id="sClose">${T.close}</button></div>`;
    $("sCopy").addEventListener("click", async () =>
    {
        try
        {
            await navigator.clipboard.writeText(url);
            $("sCopy").textContent = T.copied;
        }
        catch (error)
        {
            $("sCopy").textContent = "✕";
        }
    });
    $("sClose").addEventListener("click", () => $("dlg").close());
    $("dlg").showModal();
}

// ---------------------------------------------------------------------------
// HELPERS: drawing the panels
// ---------------------------------------------------------------------------

/** Returns the texts of the language in use. */
function t()
{
    return TEXTS[state.lang];
}

/** Opens or closes the settings menu (D74). open: true to open it. */
function showSettings(open)
{
    $("settings").hidden = !open;
    $("setBtn").setAttribute("aria-expanded", String(open));
}

/** Writes every fixed text and the direction of the page in the language in use. */
const music = new Music();   // background music, made in code (D69)

/** Fills the music menu in the current language and keeps the style that plays. */
function fillMusicMenu()
{
    const sel = $("music");
    sel.innerHTML = "";
    for (const s of STYLES)
    {
        const o = document.createElement("option");
        o.value = s;
        o.textContent = t().music[s];
        sel.appendChild(o);
    }
    sel.value = music.style === "off" ? Music.saved() : music.style;
}

function applyLanguage()
{
    $("setBtn").title = t().settings;
    $("setBtn").setAttribute("aria-label", t().settings);
    const T = t();
    fillMusicMenu();
    if ($("fxBtn"))
    {
        renderEffects();
    }
    document.documentElement.lang = state.lang;
    document.documentElement.dir = T.dir;
    document.querySelectorAll("[data-t]").forEach((e) =>
    {
        e.textContent = T[e.dataset.t];
    });
    const sel = $("scenario");
    const own = sel.querySelector("option[data-own]");
    sel.innerHTML = "";
    if (own)
    {
        sel.appendChild(own);
    }
    for (const s of state.index)
    {
        const o = document.createElement("option");
        o.value = s.name;
        o.textContent = `${themeIcon(s.theme)} ${s.title[state.lang] ?? s.name}`;
        sel.appendChild(o);
    }
    if (state.current)
    {
        sel.value = own && state.current.name === own.value ? "__own__" : state.current.name;
        if (sel.value === "")
        {
            sel.value = "__own__";
        }
    }
    $("method").innerHTML = METHODS.map((m) => `<option value="${m}">${T.methods[m]}</option>`).join("");
    $("method").value = state.method;
    $("hint").textContent = T.hintFloor;
    document.querySelectorAll("#lang button").forEach((b) => b.classList.toggle("on", b.dataset.lang === state.lang));
    state.feedDirty = true;
    renderControls();
    renderWhy();
}

/** Shows play or pause, and the speed in use. */
function renderControls()
{
    const T = t();
    $("play").textContent = state.playing ? "❚❚" : "▶";
    $("play").setAttribute("aria-label", state.playing ? T.pause : T.play);
    document.querySelectorAll("#speeds button").forEach((b) => b.classList.toggle("on", Number(b.dataset.speed) === state.speed));
}

/** Updates the clock, the counters and the feed. */
function renderNumbers()
{
    const T = t();
    const w = state.world;
    const now = w.timeS;
    $("clock").textContent = clockText(now);
    const asked = w.nextRow;
    $("progress").textContent = ` · ${asked}/${w.requests.length}`;
    $("reqCount").textContent = `${asked}/${w.requests.length} ${T.requests}`;
    let waiting = 0;
    let riding = 0;
    for (const m of w.machines)
    {
        waiting += m.waiting.filter((p) => p.tReq <= now).length + m.left.length;
        riding += m.riders.length;
    }
    waiting += w.retries.length;
    $("sWaiting").textContent = waiting;
    $("sRiding").textContent = riding;
    if (!state.sumAt || now - state.sumAt > 1 || now < state.sumAt)
    {
        const s = summary(w);
        $("sTotal").innerHTML = s.meanTotal === null ? "–" : `${s.meanTotal.toFixed(1)}<small> ${T.seconds}</small>`;
        $("sWait").innerHTML = s.meanWait === null ? "–" : `${s.meanWait.toFixed(1)}<small> ${T.seconds}</small>`;
        state.sumAt = now;
        if (state.picked)
        {
            renderWhy();
        }
    }
    if (state.feedDirty)
    {
        renderFeed();
    }
}

/** Writes the feed list. */
function renderFeed()
{
    $("feed").innerHTML = state.feed.map((f) => `<li><em>${clockText(f.time)}</em><span class="tag">${escapeHtml(f.tag ?? "")}</span><span>${escapeHtml(f.key ? t()[f.key](...f.args) : f.args[0])}</span></li>`).join("");
    state.feedDirty = false;
}

/** Writes the "why this elevator" card for the picked person. */
function renderWhy()
{
    const T = t();
    const p = state.picked;
    if (!p)
    {
        $("whyId").textContent = "";
        $("whyBody").innerHTML = `<div class="empty">${T.whyEmpty}</div>`;
        return;
    }
    $("whyId").textContent = p.requestId;
    const x = p.explain;
    let html = `<div class="who"><span class="dot" style="background:var(--accent)">${p.dst}</span>${T.rides(p.src, p.dst)}</div>`;
    if (p.emergency === true)
    {
        $("whyBody").innerHTML = html + `<p>${T.whySos(p.elevatorId)}</p>`;
        return;
    }
    if (!x || !x.candidates)
    {
        $("whyBody").innerHTML = html + `<p>${T.whyNone}</p>`;
        return;
    }
    const chosen = x.candidates.find((c) => c.elevator_id === x.chosen) ?? x.candidates[0];
    const pickupIn = Math.max(0, (chosen.pickup_s ?? p.tReq) - p.tReq).toFixed(0);
    const added = (chosen.added_s ?? 0).toFixed(0);
    const own = (chosen.own_s ?? 0).toFixed(0);
    if (x.method === "nearest_elevator")
    {
        html += `<p>${T.whyNearest(x.chosen, pickupIn)}</p>`;
    }
    else if (x.method.startsWith("least_added_time"))
    {
        html += `<p>${T.whyLat(x.chosen, own, added, pickupIn)}</p>`;
    }
    else
    {
        html += `<p>${T.whyGroup(x.chosen, own, added, pickupIn)}</p>`;
    }
    html += `<div class="cap">${T.costLabel}</div>`;
    const costs = x.candidates.map((c) => c.cost_s ?? 0);
    const top = Math.max(1, ...costs.filter((v) => isFinite(v)));
    for (const c of x.candidates)
    {
        const out = state.world.outOfService.has(c.elevator_id) && c.elevator_id !== x.chosen;
        const cls = c.elevator_id === x.chosen ? "best" : (!c.has_room || out ? "off" : "");
        const width = Math.max(4, Math.min(100, ((c.cost_s ?? 0) / top) * 100));
        const label = !c.has_room ? T.full : (isFinite(c.cost_s) ? `${c.cost_s.toFixed(0)} ${T.seconds}` : "–");
        html += `<div class="bar ${cls}"><span>${escapeHtml(c.elevator_id)}</span><div class="track"><i style="width:${width}%"></i></div><span class="num">${label}</span></div>`;
    }
    $("whyBody").innerHTML = html;
}

/** Counts the file's requests per BIN_S seconds, for the timeline. */
function binRequests(requests)
{
    const last = requests.length ? requests[requests.length - 1].timeS : 0;
    const bins = new Array(Math.max(1, Math.ceil((last + 1) / BIN_S))).fill(0);
    for (const r of requests)
    {
        bins[Math.floor(r.timeS / BIN_S)] += 1;
    }
    return bins;
}

/** Draws the requests over time, with the part already played in colour. */
function drawTimeline()
{
    const cv = $("timeline");
    const w = cv.clientWidth;
    if (cv.width !== w * 2)
    {
        cv.width = w * 2;
        cv.height = 96;
    }
    const g = cv.getContext("2d");
    g.clearRect(0, 0, cv.width, cv.height);
    const bins = state.timelineBins ?? [0];
    const top = Math.max(1, ...bins);
    const bw = cv.width / bins.length;
    const now = state.world.timeS;
    for (let i = 0; i < bins.length; i++)
    {
        const h = 6 + (bins[i] / top) * (cv.height - 10);
        g.fillStyle = (i + 1) * BIN_S <= now ? "#5cc8ff" : (i * BIN_S <= now ? "#9fdcff" : "rgba(255,255,255,.14)");
        g.fillRect(i * bw + 1, cv.height - h, Math.max(1, bw - 2), h);
    }
}

/** Scrolls the building so the lobby is in view. */
function scrollToLobby()
{
    const wrap = $("stageWrap");
    wrap.scrollTop = wrap.scrollHeight;
}

/** Shows a short message over the building. ok: a good one (blue), otherwise red. */
function showToast(text, ok = false)
{
    const el = $("toast");
    el.textContent = text;
    el.classList.toggle("ok", ok);
    el.hidden = false;
    clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(() => { el.hidden = true; }, 4000);
}

/** Returns a time as mm:ss, or h:mm:ss. seconds: the time. */
function clockText(seconds)
{
    const s = Math.floor(seconds);
    const h = Math.floor(s / 3600);
    const m = Math.floor((s % 3600) / 60);
    const ss = String(s % 60).padStart(2, "0");
    return h > 0 ? `${h}:${String(m).padStart(2, "0")}:${ss}` : `${String(m).padStart(2, "0")}:${ss}`;
}

/** Returns a text safe to put inside HTML. */
function escapeHtml(text)
{
    return String(text).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
}

/** Returns a value saved in this browser, or a default (per-viewer conveniences only). */
function readSaved(key, fallback)
{
    try
    {
        return localStorage.getItem(`ex3.${key}`) ?? fallback;
    }
    catch (error)
    {
        return fallback;
    }
}

/** Saves a value in this browser, if the browser lets us. */
function save(key, value)
{
    try
    {
        localStorage.setItem(`ex3.${key}`, value);
    }
    catch (error)
    {
        // a private window may refuse; the page works the same without it
    }
}

/** Downloads the run's output.csv (contract section 9) and stops.csv (one row per stop, sheet item 10). */
function downloadOutput()
{
    const name = `${state.current.name}.${state.method}`;
    saveText(`${name}.output.csv`, state.world.outputCsv());
    setTimeout(() => saveText(`${name}.stops.csv`, state.world.stopsCsv()), 400);
}

/** Downloads the run log: every line the page sent to the allocator and every reply, as session.jsonl. */
function downloadLog()
{
    const lines = (state.allocator.log ?? []).map((row) => JSON.stringify(row));
    saveText(`${state.current.name}.${state.method}.session.jsonl`, lines.join("\n") + "\n");
}

/** Saves a text as a file on the viewer's device. fileName: its name. text: its content. */
function saveText(fileName, text)
{
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([text], { type: "text/csv" }));
    a.download = fileName;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 2000);
}

/** Connects every button, picker and drop zone. */
function wireControls()
{
    document.addEventListener("pointerdown", (e) =>
    {
        state.pointer = { x: e.clientX, y: e.clientY };
        if (!$("pop").hidden && !$("pop").contains(e.target))
        {
            setTimeout(() => { if (!state.popJustOpened) { hidePop(); } }, 0);
        }
    }, true);
    $("scenario").addEventListener("change", (e) =>
    {
        if (e.target.value !== "__own__")
        {
            openScenario(e.target.value);
        }
    });
    $("music").addEventListener("change", (e) => music.play(e.target.value));
    if (Music.saved() !== "off")
    {
        // browsers start sound only after a tap, so a remembered style waits for the first one
        window.addEventListener("pointerdown", () => music.play(Music.saved()), { once: true });
    }
    $("method").addEventListener("change", (e) =>
    {
        state.method = e.target.value;
        startRun();
    });
    $("speeds").addEventListener("click", (e) =>
    {
        const b = e.target.closest("button");
        if (b)
        {
            state.speed = Number(b.dataset.speed);
            renderControls();
        }
    });
    $("play").addEventListener("click", () =>
    {
        if (state.ended)
        {
            startRun();
            return;
        }
        state.playing = !state.playing;
        renderControls();
    });
    $("restart").addEventListener("click", () => startRun());
    $("fxBtn").addEventListener("click", () =>
    {
        state.effects = !state.effects;
        save("effects", state.effects ? "on" : "off");
        renderEffects();
        if (state.scene)
        {
            state.scene.layout(stageAspect());
        }
    });
    renderEffects();
    $("lang").addEventListener("click", (e) =>
    {
        const b = e.target.closest("button");
        if (b)
        {
            state.lang = b.dataset.lang;
            save("lang", state.lang);
            applyLanguage();
        }
    });
    $("filesBtn").addEventListener("click", () => openFiles());
    $("setBtn").addEventListener("click", () => showSettings($("settings").hidden));
    document.addEventListener("pointerdown", (e) =>
    {
        if (!e.target.closest(".menuWrap"))
        {
            showSettings(false);
        }
    });
    for (const id of ["boardBtn", "logBtn", "downloadBtn"])
    {
        // these open a dialog or save a file, so the menu steps aside
        $(id).addEventListener("click", () => showSettings(false));
    }
    $("boardBtn").addEventListener("click", openBoard);
    $("compareBtn").addEventListener("click", openCompare);
    $("downloadBtn").addEventListener("click", downloadOutput);
    $("logBtn").addEventListener("click", downloadLog);
    $("shareBtn").addEventListener("click", openShare);
    window.addEventListener("keydown", (e) =>
    {
        if (e.key === " " && e.target === document.body)
        {
            e.preventDefault();
            $("play").click();
        }
        if (e.key === "Escape")
        {
            hidePop();
            cancelPick();
            showSettings(false);
        }
    });
    let resizeTimer = 0;
    window.addEventListener("resize", () =>
    {
        clearTimeout(resizeTimer);
        resizeTimer = setTimeout(() => { if (state.scene) { state.scene.layout(stageAspect()); } }, 150);
    });
    let dragDepth = 0;
    window.addEventListener("dragenter", (e) => { e.preventDefault(); dragDepth++; $("drop").hidden = false; });
    window.addEventListener("dragleave", () => { dragDepth--; if (dragDepth <= 0) { $("drop").hidden = true; dragDepth = 0; } });
    window.addEventListener("dragover", (e) => e.preventDefault());
    window.addEventListener("drop", (e) =>
    {
        e.preventDefault();
        dragDepth = 0;
        $("drop").hidden = true;
        const list = Array.from(e.dataTransfer.files);
        openFiles({ config: list.find((f) => /\.json$/i.test(f.name)) ?? null, requests: list.find((f) => /\.csv$/i.test(f.name)) ?? null });
    });
}
