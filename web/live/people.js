// people.js: who the passengers are on the page: a role with a look, a patience, and a walk.
//
// Only the drawing changes: the simulator, the allocator and output.csv never see a role (D62). A role
// comes from the passenger's first request id, so the same person keeps it across retries and across
// runs. Each building theme has its own cast: office workers and couriers, students and teachers,
// doctors and patients, residents and kids, tourists with suitcases. Each role has its own patience:
// the bar over a waiting person empties in that many seconds, and then the person gets visibly annoyed.
// Not run on its own: web/live/scene.js imports it.

// ---------------------------------------------------------------------------
// CONSTANTS
// ---------------------------------------------------------------------------

const SVG_NS = "http://www.w3.org/2000/svg";
const SKIN = ["#f1c7a3", "#d9a47c", "#a8714f", "#7a4a30"];     // skin tones, by the id's hash
const HAIR = ["#2b1d14", "#5a3a22", "#c99b5a", "#1a1a1a", "#8a4b2a"];
const GRAY_HAIR = "#d8d8d8";
const WALK_SPEED = 46;          // drawing units per second for an ordinary walk
const RUN_SPEED = 120;          // drawing units per second for someone running for the doors
const MISSED_S = 6.0;           // asking this soon after an elevator left the floor: they ran for it, seconds

// role: [look, patience in seconds, walk speed factor, scale]. The patience is the page's own guess of
// how long that person waits calmly; it does not change the run.
const ROLES = {
    worker: { patience: 60, speed: 1.0, scale: 1.0 },
    manager: { patience: 35, speed: 1.15, scale: 1.0 },
    courier: { patience: 25, speed: 1.4, scale: 1.0, runs: true },
    cleaner: { patience: 120, speed: 0.8, scale: 1.0 },
    student: { patience: 45, speed: 1.2, scale: 0.82 },
    teacher: { patience: 70, speed: 0.95, scale: 1.0 },
    doctor: { patience: 30, speed: 1.3, scale: 1.0, runs: true },
    nurse: { patience: 50, speed: 1.2, scale: 1.0 },
    patient: { patience: 150, speed: 0.55, scale: 1.0 },
    resident: { patience: 80, speed: 1.0, scale: 1.0 },
    kid: { patience: 30, speed: 1.35, scale: 0.7 },
    elder: { patience: 140, speed: 0.6, scale: 0.97 },
    tourist: { patience: 90, speed: 0.85, scale: 1.0 },
    staff: { patience: 50, speed: 1.15, scale: 1.0 },
    builder: { patience: 0, speed: 0.9, scale: 1.0 },     // works on a floor under construction, never rides (D68)
    shabbat: { patience: 0, speed: 0.85, scale: 1.0 },    // a guest of the hotel's Shabbat elevator, never in the run (D70)
};

const CAST = {          // which roles a theme's building has, with weights
    office: [["worker", 6], ["manager", 2], ["courier", 1], ["cleaner", 1]],
    school: [["student", 7], ["teacher", 2], ["cleaner", 1]],
    hospital: [["doctor", 2], ["nurse", 3], ["patient", 2], ["resident", 2], ["elder", 1]],
    house: [["resident", 5], ["kid", 2], ["elder", 2], ["courier", 1]],
    hotel: [["tourist", 5], ["staff", 2], ["kid", 1], ["courier", 1]],
};

// ---------------------------------------------------------------------------
// PUBLIC
// ---------------------------------------------------------------------------

/** Returns a passenger's role record { name, patience, speed, scale, runs, colors } for a theme. */
export function roleOf(trip, theme)
{
    const h = hash(trip.firstId);
    if (trip.emergency === true)
    {
        return { name: "stretcher", patience: Infinity, speed: 1.1, scale: 1.0, runs: false, skin: SKIN[h % SKIN.length], hair: HAIR[h % HAIR.length], shirt: "#3fb6a8" };
    }
    const cast = CAST[theme] ?? CAST.office;
    let total = 0;
    for (const [, w] of cast)
    {
        total += w;
    }
    let pick = h % total;
    let name = cast[0][0];
    for (const [role, w] of cast)
    {
        if (pick < w)
        {
            name = role;
            break;
        }
        pick -= w;
    }
    const base = ROLES[name];
    return {
        name,
        patience: base.patience,
        speed: base.speed * (0.8 + ((h >>> 11) % 41) / 100),   // each person walks a little faster or slower
        scale: base.scale,
        runs: base.runs === true,
        skin: SKIN[(h >>> 3) % SKIN.length],
        hair: name === "elder" ? GRAY_HAIR : HAIR[(h >>> 5) % HAIR.length],
        shirt: ["#5cc8ff", "#b58cff", "#ff8f6b", "#7be0b4", "#ffd27a", "#ff6b9a"][(h >>> 7) % 6],
    };
}

/** Returns the look of a builder on a floor under construction; seed: any text, the same text gives the same builder. */
export function builderRole(seed)
{
    const h = hash(seed);
    return { name: "builder", patience: 0, speed: 0.9, scale: 1.0, runs: false, skin: SKIN[(h >>> 3) % SKIN.length], hair: HAIR[(h >>> 5) % HAIR.length], shirt: "#ff7a1a" };
}

/** Returns the look of a firefighter or a mechanic who comes to a burning elevator (D71). kind: "firefighter" or "mechanic". */
export function crewRole(kind, seed)
{
    const h = hash(seed);
    return { name: kind, patience: 0, speed: 1.0, scale: 1.0, runs: false, skin: SKIN[(h >>> 3) % SKIN.length], hair: HAIR[(h >>> 5) % HAIR.length], shirt: kind === "firefighter" ? "#3a3020" : "#2f5fa8" };
}

/** Returns the look of a hotel guest who keeps Shabbat: a dark suit and a black hat. seed: any text. */
export function shabbatRole(seed)
{
    const h = hash(seed);
    return { name: "shabbat", patience: 0, speed: 0.85, scale: 1.0, runs: false, skin: SKIN[(h >>> 3) % SKIN.length], hair: "#2b2118", shirt: "#1d1f26" };
}

/**
 * Checks whether a passenger just missed an elevator: one left their floor moments before they asked.
 * world: the run. trip: the passenger. Returns true or false.
 */
export function justMissed(world, trip)
{
    for (const m of world.machines)
    {
        const leg = m.leg;
        if (leg && leg.x0 === trip.src && leg.v0 === 0 && trip.tReq - leg.t0 >= 0 && trip.tReq - leg.t0 < MISSED_S)
        {
            return true;
        }
    }
    return false;
}

/** Returns the walking speed of a role, drawing units per second. running: they run for it. */
export function walkSpeed(role, running)
{
    return running ? RUN_SPEED : WALK_SPEED * role.speed;
}

/**
 * Draws one person of a role into a group, feet at (0, 0). Returns the parts that move: legs, arms, body.
 * parent: the group. role: from roleOf. scale: an extra scale (0.72 inside a cabin).
 */
export function drawPerson(parent, role, scale = 1)
{
    const s = role.scale * scale;
    const g = make("g", { transform: `scale(${s})` }, parent);
    if (role.name === "stretcher")
    {
        return drawStretcher(g, role);
    }
    const shirt = roleShirt(role);
    const legColor = role.name === "patient" ? "#cfe3f0" : (role.name === "doctor" || role.name === "nurse" ? shirt : "#2f3550");
    const legL = make("rect", { x: -4, y: -7, width: 3.4, height: 7, rx: 1.2, fill: legColor }, g);
    const legR = make("rect", { x: 0.6, y: -7, width: 3.4, height: 7, rx: 1.2, fill: legColor }, g);
    const body = make("g", {}, g);
    make("rect", { x: -5.5, y: -19, width: 11, height: 13, rx: 4.5, fill: shirt }, body);
    if (role.name === "doctor")
    {
        make("rect", { x: -6, y: -19, width: 12, height: 16, rx: 3, fill: "#f4f7fb" }, body);
        make("path", { d: "M-2 -17 q2 6 4 0", stroke: "#5cc8ff", fill: "none", "stroke-width": 1.2 }, body);
    }
    if (role.name === "manager")
    {
        make("path", { d: "M0 -18 l-1.4 3 1.4 6 1.4 -6 z", fill: "#e5484d" }, body);
    }
    const sleeve = role.name === "doctor" ? "#f4f7fb" : shirt;     // sleeves are the outer layer's colour
    const armL = make("g", {}, body);
    const armR = make("g", {}, body);
    for (const [arm, x] of [[armL, -7.5], [armR, 4.9]])
    {
        make("rect", { x, y: -18, width: 2.6, height: 8, rx: 1.3, fill: sleeve }, arm);
        make("rect", { x, y: -10.6, width: 2.6, height: 2.4, rx: 1.1, fill: role.skin }, arm);   // the hand
    }
    make("circle", { cx: 0, cy: -24, r: 5, fill: role.skin }, body);
    make("path", { d: "M-5 -25 a5 5 0 0 1 10 0 q-5 -3 -10 0", fill: role.hair }, body);
    accessory(body, role);
    return { g, legL, legR, armL, armR, body };
}

/**
 * Moves the legs and arms for one frame. parts: from drawPerson. t: the page's clock, s. moving: walking.
 * running: running (bigger steps, leaning forward). facing: +1 right, -1 left.
 */
export function animatePerson(parts, t, moving, running, facing)
{
    const swing = moving ? Math.sin(t * (running ? 22 : 11)) * (running ? 3.2 : 1.8) : 0;
    parts.legL.setAttribute("transform", `translate(${swing.toFixed(2)},0)`);
    parts.legR.setAttribute("transform", `translate(${(-swing).toFixed(2)},0)`);
    parts.armL.setAttribute("transform", `translate(${(-swing * 0.6).toFixed(2)},0)`);
    parts.armR.setAttribute("transform", `translate(${(swing * 0.6).toFixed(2)},0)`);
    const lean = running ? 12 * facing : 0;
    parts.body.setAttribute("transform", lean ? `rotate(${lean} 0 -6)` : "");
}

/**
 * Updates a patience bar. bar: { back, fill, mood }. waited: seconds since the first request. role: the role.
 * t: the page's clock (for the shake). Returns the share of patience left, 0 to 1.
 */
export function showPatience(bar, waited, role, t)
{
    const left = Math.max(0, 1 - waited / role.patience);
    const width = 22 * left;
    bar.fill.setAttribute("width", width.toFixed(1));
    bar.fill.setAttribute("fill", left > 0.5 ? "#7be0b4" : (left > 0.2 ? "#ffcf5a" : "#ff6b6b"));
    const angry = left <= 0;
    bar.mood.setAttribute("visibility", angry ? "visible" : "hidden");
    if (angry)
    {
        bar.mood.setAttribute("transform", `translate(${(Math.sin(t * 30) * 0.8).toFixed(2)},0)`);
    }
    return left;
}

/** Makes an empty patience bar over a person, under the floor bubble. parent: the person's group. */
export function makePatience(parent)
{
    const g = make("g", {}, parent);
    make("rect", { x: -11, y: -31, width: 22, height: 3, rx: 1.5, fill: "rgba(255,255,255,.18)" }, g);
    const fill = make("rect", { x: -11, y: -31, width: 22, height: 3, rx: 1.5, fill: "#7be0b4" }, g);
    const mood = make("text", { x: 14, y: -26, "font-size": 9, "font-weight": 700, fill: "#ff6b6b", visibility: "hidden" }, g);
    mood.textContent = "!";
    return { g, fill, mood };
}

// ---------------------------------------------------------------------------
// HELPERS
// ---------------------------------------------------------------------------

/** Makes an SVG element under a parent. */
function make(tag, attrs, parent)
{
    const e = document.createElementNS(SVG_NS, tag);
    for (const k in attrs)
    {
        e.setAttribute(k, attrs[k]);
    }
    parent.appendChild(e);
    return e;
}

/** Draws a nurse pushing a stretcher with a patient on it, feet at (0, 0). Returns the moving parts. */
function drawStretcher(g, role)
{
    const body = make("g", {}, g);
    make("rect", { x: -2, y: -10, width: 28, height: 4, rx: 2, fill: "#e9f2f5" }, body);
    make("circle", { cx: 1, cy: -1.5, r: 1.6, fill: "#3a4458" }, body);
    make("circle", { cx: 23, cy: -1.5, r: 1.6, fill: "#3a4458" }, body);
    make("line", { x1: 1, y1: -6, x2: 1, y2: -3, stroke: "#9fb6c4" }, body);
    make("line", { x1: 23, y1: -6, x2: 23, y2: -3, stroke: "#9fb6c4" }, body);
    make("rect", { x: 3, y: -14, width: 18, height: 4.5, rx: 2, fill: "#a9c6dc" }, body);
    make("circle", { cx: 21, cy: -12.5, r: 3, fill: role.skin }, body);
    make("rect", { x: 9, y: -15.5, width: 5, height: 5, rx: 1, fill: "#e5484d" }, body);
    make("rect", { x: 10.8, y: -15, width: 1.4, height: 4, fill: "#fff" }, body);
    make("rect", { x: 9.5, y: -13.7, width: 4, height: 1.4, fill: "#fff" }, body);
    const nurse = make("g", { transform: "translate(-8,0)" }, g);
    const legL = make("rect", { x: -4, y: -7, width: 3.4, height: 7, rx: 1.2, fill: role.shirt }, nurse);
    const legR = make("rect", { x: 0.6, y: -7, width: 3.4, height: 7, rx: 1.2, fill: role.shirt }, nurse);
    make("rect", { x: -5.5, y: -19, width: 11, height: 13, rx: 4.5, fill: role.shirt }, nurse);
    const armL = make("g", {}, nurse);
    const armR = make("g", {}, nurse);
    make("rect", { x: 4, y: -16, width: 8, height: 2.6, rx: 1.3, fill: role.shirt }, armR);
    make("rect", { x: -7.5, y: -18, width: 2.6, height: 8, rx: 1.3, fill: role.shirt }, armL);
    make("circle", { cx: 0, cy: -24, r: 5, fill: role.skin }, nurse);
    make("path", { d: "M-5 -25 a5 5 0 0 1 10 0 q-5 -3 -10 0", fill: role.hair }, nurse);
    make("rect", { x: -3, y: -31, width: 6, height: 3, rx: 1, fill: "#fff" }, nurse);
    return { g, legL, legR, armL, armR, body: make("g", {}, g) };
}

/** Returns the shirt colour of a role: a uniform for some roles, the person's own colour for the rest. */
function roleShirt(role)
{
    const uniform = { firefighter: "#3a3020", mechanic: "#2f5fa8", shabbat: "#1d1f26", builder: "#ff7a1a", courier: "#f5a524", cleaner: "#4f8a5a", nurse: "#3fb6a8", patient: "#a9c6dc", staff: "#8a2a3a", manager: "#2a3550", doctor: "#5cc8ff" };
    return uniform[role.name] ?? role.shirt;
}

/** Draws what a role carries. g: the body group. role: the role. */
function accessory(g, role)
{
    switch (role.name)
    {
    case "worker":
    case "manager":
        make("rect", { x: 6, y: -11, width: 7, height: 5, rx: 1, fill: "#3a2a1a" }, g);
        break;
    case "courier":
        make("rect", { x: 4, y: -17, width: 9, height: 8, rx: 1, fill: "#c98b4f", stroke: "#8a5a2a", "stroke-width": 0.8 }, g);
        make("rect", { x: -5, y: -30, width: 10, height: 2.5, rx: 1, fill: "#f5a524" }, g);
        break;
    case "cleaner":
        make("line", { x1: 8, y1: -14, x2: 10, y2: 0, stroke: "#c9a27c", "stroke-width": 1.2 }, g);
        make("rect", { x: 7, y: -2, width: 7, height: 2.5, rx: 1, fill: "#4f8a5a" }, g);
        break;
    case "student":
    case "kid":
        make("rect", { x: -9, y: -18, width: 4, height: 9, rx: 1.5, fill: ["#ff6b6b", "#5cc8ff", "#ffd27a"][hash(role.shirt) % 3] }, g);
        break;
    case "teacher":
        make("rect", { x: 5, y: -15, width: 6, height: 7, rx: 0.8, fill: "#8a6cd8" }, g);
        break;
    case "patient":
        make("line", { x1: 10, y1: -30, x2: 10, y2: 0, stroke: "#9fb6c4", "stroke-width": 1 }, g);
        make("rect", { x: 7.5, y: -31, width: 5, height: 6, rx: 1.5, fill: "#dff3ff" }, g);
        break;
    case "elder":
        make("path", { d: "M8 -13 q3 0 2 3 l-1 10", stroke: "#8a5a2a", fill: "none", "stroke-width": 1.3 }, g);
        break;
    case "resident":
        make("path", { d: "M6 -11 h7 l-1 6 h-5 z", fill: "#e9dcc6" }, g);
        make("circle", { cx: 9.5, cy: -12, r: 1.8, fill: "#7be0b4" }, g);
        break;
    case "tourist":
        make("rect", { x: 7, y: -12, width: 8, height: 11, rx: 2, fill: ["#e5484d", "#3f8cff", "#ffd27a"][hash(role.shirt) % 3] }, g);
        make("line", { x1: 11, y1: -12, x2: 11, y2: -16, stroke: "#555", "stroke-width": 1.2 }, g);
        break;
    case "staff":
        make("rect", { x: -5, y: -31, width: 10, height: 3, rx: 1, fill: "#1a1a1a" }, g);
        break;
    case "firefighter":
        make("rect", { x: -5.5, y: -14, width: 11, height: 1.6, fill: "#e8ff3a" }, g);                  // reflective stripes
        make("rect", { x: -5.5, y: -10, width: 11, height: 1.6, fill: "#e8ff3a" }, g);
        make("path", { d: "M-6.5 -26 a6.5 6 0 0 1 13 0 l2.5 1 h-18 z", fill: "#d62828" }, g);          // the helmet
        break;
    case "mechanic":
        make("rect", { x: -5, y: -30.5, width: 10, height: 3, rx: 1.2, fill: "#2f5fa8" }, g);           // the cap
        make("rect", { x: 0, y: -31, width: 7, height: 1.6, rx: 0.8, fill: "#2f5fa8" }, g);
        make("rect", { x: -2.5, y: -17, width: 5, height: 6, rx: 1, fill: "#284f8c" }, g);              // the bib
        break;
    case "shabbat":
        make("path", { d: "M-2.4 -19 L0 -15 L2.4 -19 z", fill: "#f4f4f4" }, g);                          // the white shirt
        make("ellipse", { cx: 0, cy: -27.5, rx: 8, ry: 1.6, fill: "#0b0b0e" }, g);                      // the brim
        make("rect", { x: -4.6, y: -33, width: 9.2, height: 5.8, rx: 2, fill: "#0b0b0e" }, g);          // the crown
        make("path", { d: "M-4 -21 q4 5 8 0 q-4 2.5 -8 0", fill: "#2b2118" }, g);                     // the beard
        break;
    case "builder":
        make("rect", { x: -5.5, y: -15, width: 11, height: 1.6, fill: "#e8f4ff", opacity: 0.85 }, g);    // the vest's stripe
        make("path", { d: "M-6.5 -26 a6.5 5.5 0 0 1 13 0 z", fill: "#ffd21f" }, g);                     // the hard hat
        make("rect", { x: -7.5, y: -26.5, width: 15, height: 1.8, rx: 0.9, fill: "#e6b800" }, g);
        break;
    default:
        break;
    }
}

/** Returns a whole-number hash of a text: the same text gives the same number on every run. */
function hash(text)
{
    let h = 2166136261;
    for (let i = 0; i < text.length; i++)
    {
        h = Math.imul(h ^ text.charCodeAt(i), 16777619) >>> 0;
    }
    return h;
}
