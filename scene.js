// scene.js: draws the building in cross-section at night and moves everything in it each frame.
//
// The look is decision D58: a dark building with warm lit rooms, a navy night sky, a moon, a city in two
// layers, a street with cars, and light-blue elevators. Each scenario gets a theme (office, school,
// hospital, house, hotel) that changes what stands in the rooms. Room lights follow the run: a floor
// lights up as people arrive there and goes dark as they leave.
// Not run on its own: web/live/app.js makes one Scene per run and calls draw(world) every frame.

import { IDLE, MOVING, OPENING, OPEN, CLOSING } from "./sim.js?v=1c9f8d1";
import { shabbatOf } from "./shabbat.js?v=1c9f8d1";
import { fireRecord, walkS, TRUCK_S, DOOR_S, FLIGHT_S, HALL_S, LEAVE_EXTRA_S } from "./fire.js?v=1c9f8d1";
import { builderRole, crewRole, shabbatRole, roleOf, justMissed, walkSpeed, drawPerson, animatePerson, showPatience, makePatience } from "./people.js?v=1c9f8d1";

// ---------------------------------------------------------------------------
// CONSTANTS
// ---------------------------------------------------------------------------

const SVG_NS = "http://www.w3.org/2000/svg";
const FH = 46;                  // the height of one floor, in drawing units
const ROOM_W_WIDE = 300;        // the width of the rooms on each side of the core on a wide screen, units
const ROOM_W_NARROW = 130;      // the same on a phone, so the building is big enough to tap
const HALL_W = 150;             // the hallway in front of the shafts, where people wait, drawing units
const SHAFT_W = 54;             // one shaft, drawing units
const SHAFT_GAP = 8;            // between two shafts, drawing units
const SIDE = 70;                // sky beside the building, drawing units
const TOP = 120;                // sky above the roof, drawing units
const STREET = 54;              // the street below the building, drawing units
const DEPTH_X = 26;             // the building's depth drawn to the right, drawing units (a little 3D, D62)
const DEPTH_Y = 13;             // and upward
const PERSON_W = 18;             // the space one waiting person takes in a line, drawing units
const WALK_S = 2.5;             // how long an arrived passenger is seen walking into the room, seconds
const STAIR_W = 40;             // the emergency staircase on the building's left side, drawing units (D68)
const STAIR_WALKERS = 3;        // people seen on the stairs at once; only a picture, never in the run (D68)
const STAIR_FLOOR_S = 9;        // how long a walker takes for one flight of stairs, seconds of the run
const LIT_SHARE = 3;            // people on a floor at which every room of it is lit

// ---------------------------------------------------------------------------
// PUBLIC
// ---------------------------------------------------------------------------

export class Scene
{
    /**
     * Builds the still part of the drawing for one building.
     * svg: the <svg> element. config: the parsed config. theme: office, school, hospital, house or hotel.
     * requests: the file's requests (to know which floors start full). onPick(trip): a person was clicked.
     * onFloor(floor): a floor was clicked. onElevator(id): an elevator was clicked.
     */
    constructor(svg, config, theme, requests, handlers)
    {
        this.svg = svg;
        this.config = config;
        this.theme = theme;
        this.handlers = handlers;
        this.floors = config.floors;
        this.minFloor = this.floors[0];
        this.maxFloor = this.floors[this.floors.length - 1];
        this.levels = this.maxFloor - this.minFloor + 1;
        this.n = config.elevators.length;
        this.coreW = this.n * SHAFT_W + (this.n - 1) * SHAFT_GAP;
        this.base = TOP + this.levels * FH;
        this.height = this.base + STREET;
        this.selected = null;
        this.occupancy = new Map();    // floor -> people on that floor now (for the lights)
        this.startOccupancy(requests);
        this.layout(handlers.aspect ?? 1.6);
    }

    /**
     * Lays the drawing out for a stage of a given width / height, and draws the still parts again.
     * aspect: the stage's width divided by its height; wider stages get more sky and city at the sides.
     */
    layout(aspect)
    {
        const svg = this.svg;
        this.effects = this.handlers.effects ? this.handlers.effects() : true;  // outside effects on (D71)
        this.roomW = aspect > 0 ? ROOM_W_WIDE : ROOM_W_NARROW;
        this.buildW = this.roomW + HALL_W + this.coreW + this.roomW + 24;
        const side = Math.max(SIDE, (this.height * aspect - this.buildW) / 2);
        this.bx = side;
        this.hallX = this.bx + 12 + this.roomW;
        this.coreX = this.hallX + HALL_W;
        this.rightX = this.coreX + this.coreW;
        this.width = this.buildW + 2 * side;
        this.people = new Map();       // trip -> its drawing
        this.plusChips = new Map();    // floor -> its "+" mark
        svg.setAttribute("viewBox", `0 0 ${this.width} ${this.height}`);
        svg.setAttribute("preserveAspectRatio", "xMidYMax meet");
        svg.innerHTML = "";
        this.defs();
        this.layerStill = this.group(svg);
        this.layerRooms = this.group(svg);
        this.layerShafts = this.group(svg);
        this.layerPeople = this.group(svg);
        this.layerCabins = this.group(svg);
        this.layerTop = this.group(svg);
        this.drawSky();
        this.drawBuilding();
        this.drawStairs();
        this.drawStreet();
        this.drawShafts();
        this.drawShabbat();
        this.drawPick();
        for (const [f, lit] of this.rooms)
        {
            const on = (this.occupancy.get(f) ?? 0) > 0 ? 1 : 0;
            lit.forEach((room) =>
            {
                room.glow.setAttribute("opacity", on);
                room.things.setAttribute("opacity", 0.35 + 0.65 * on);
            });
        }
    }

    /** Returns the y of the floor slab under floor f (people stand on it). */
    floorY(f)
    {
        return this.base - (f - this.minFloor) * FH;
    }

    /** Returns the x of the middle of elevator i's shaft. */
    shaftX(i)
    {
        return this.coreX + i * (SHAFT_W + SHAFT_GAP) + SHAFT_W / 2;
    }

    /**
     * Updates every moving part to the world's clock. world: the running World (web/live/sim.js).
     * t: the time to draw, seconds (the world's clock).
     */
    draw(world, t)
    {
        this.busy = false;          // set below while someone walks or the truck drives: the run may not end yet
        this.drawCabins(world, t);
        this.drawPeople(world, t);
        this.drawLights(t);
        this.animateStreet(t);
        this.moveStairWalkers(t);
        this.moveShabbat(world, t);
        this.moveTruck(world, t);
    }

    /** Notes a passenger event for the lights. kind: PICKUP or DROPOFF. trip: the passenger. */
    noteEvent(kind, trip)
    {
        if (kind === "PICKUP")
        {
            this.addPeople(trip.src, -1);
        }
        else if (kind === "EXITED")
        {
            this.addPeople(trip.exitFloor ?? trip.dst, 1);
        }
    }

    /** Marks one passenger as picked (or null): the ring follows them. */
    select(trip)
    {
        this.selected = trip;
    }

    // -----------------------------------------------------------------------
    // HELPERS: the still drawing
    // -----------------------------------------------------------------------

    /** Makes an SVG element with attributes under a parent and returns it. */
    el(tag, attrs, parent)
    {
        const e = document.createElementNS(SVG_NS, tag);
        for (const k in attrs)
        {
            e.setAttribute(k, attrs[k]);
        }
        (parent ?? this.layerStill).appendChild(e);
        return e;
    }

    /** Makes a group under a parent. */
    group(parent, attrs = {})
    {
        return this.el("g", attrs, parent);
    }

    /** Writes the gradients the drawing uses. */
    defs()
    {
        const d = this.el("defs", {}, this.svg);
        const grad = (id, stops, vertical = true) =>
        {
            const g = this.el("linearGradient", { id, x1: 0, y1: 0, x2: vertical ? 0 : 1, y2: vertical ? 1 : 0 }, d);
            stops.forEach(([o, c, a]) => this.el("stop", { offset: o, "stop-color": c, "stop-opacity": a ?? 1 }, g));
        };
        grad("sky", [[0, "#03060e"], [0.55, "#08111f"], [1, "#132a46"]]);
        grad("warm", [[0, "#f2b27a", 0.85], [1, "#a8572f", 0.8]]);
        grad("soft", [[0, "#fff0d8", 0.82], [1, "#c9a27c", 0.72]]);
        grad("cool", [[0, "#e6f3ff", 0.75], [1, "#8fb0cf", 0.6]]);
        grad("cab", [[0, "#ffe9c4"], [1, "#d9a86a"]]);
        grad("steel", [[0, "#dfe7f1"], [0.45, "#a9b6c8"], [0.55, "#c4cfdd"], [1, "#7f8ca3"]], false);
        const works = this.el("pattern", { id: "works", width: 10, height: 10, patternUnits: "userSpaceOnUse", patternTransform: "rotate(45)" }, d);
        this.el("rect", { x: 0, y: 0, width: 5, height: 10, fill: "#f5a524" }, works);
        this.el("rect", { x: 5, y: 0, width: 5, height: 10, fill: "#1a1a1a" }, works);
        const lamp = this.el("radialGradient", { id: "lampGlow", cx: 0.62, cy: 0.3, r: 0.6 }, d);   // a work lamp's light
        this.el("stop", { offset: 0, "stop-color": "#ffe9a8", "stop-opacity": 0.95 }, lamp);
        this.el("stop", { offset: 1, "stop-color": "#3a2a10", "stop-opacity": 0.2 }, lamp);
    }

    /** Draws the sky, the stars, the moon and the city behind. */
    drawSky()
    {
        this.el("rect", { x: 0, y: 0, width: this.width, height: this.height, fill: "url(#sky)" });
        this.el("ellipse", { cx: this.width / 2, cy: this.base, rx: this.width * 0.7, ry: 180, fill: "#2b4a7a", opacity: 0.2 });
        for (let i = 0; i < 70; i++)
        {
            this.el("circle", { cx: (i * 137.5) % this.width, cy: (i * 61) % (this.base * 0.6), r: i % 5 ? 0.7 : 1.3, fill: "#fff", opacity: 0.4 });
        }
        const mx = this.width - SIDE - 20;
        this.el("circle", { cx: mx, cy: 70, r: 44, fill: "#e8eeff", opacity: 0.08 });
        this.el("circle", { cx: mx, cy: 70, r: 26, fill: "#fff3dc", opacity: 0.92 });
        for (let i = 0; i * 46 < this.width; i++)
        {
            const w = 34 + (i * 23) % 30;
            const h = 70 + (i * 41) % 150;
            this.el("rect", { x: i * 46 - 12, y: this.base - h, width: w, height: h, fill: "#0f1b30" });
        }
        for (let i = 0; i * 66 < this.width; i++)
        {
            const w = 48 + (i * 37) % 40;
            const h = 110 + (i * 53) % 210;
            const x0 = i * 66 - 10;
            const y0 = this.base - h;
            this.el("rect", { x: x0, y: y0, width: w, height: h, fill: "#0a1322" });
            for (let yy = y0 + 10; yy < this.base - 6; yy += 14)
            {
                for (let xx = x0 + 6; xx < x0 + w - 6; xx += 10)
                {
                    if ((xx * 7 + yy * 3) % 11 < 4)
                    {
                        this.el("rect", { x: xx, y: yy, width: 5, height: 6, fill: (xx + yy) % 4 ? "#ffd9a0" : "#dfe8ff", opacity: 0.45 });
                    }
                }
            }
        }
    }

    /** Draws the facade, the roof with its sign and antenna, every room and its things. */
    drawBuilding()
    {
        const top = this.floorY(this.maxFloor) - FH;
        const roofY = top - 14;
        const dx = DEPTH_X;
        const dy = DEPTH_Y;
        const right = this.bx + this.buildW;
        // A tower with a step (D62): above the second-highest elevator only the taller shafts go on, so the
        // building narrows there, like a real tower whose top holds fewer lifts.
        const tops = this.config.elevators.map((e) => e.floors[e.floors.length - 1]);
        const tallest = Math.max(...tops);
        const others = tops.filter((v, i) => i !== tops.indexOf(tallest));
        this.stepFloor = others.length > 0 && Math.max(...others) < tallest - 1 ? Math.max(...others) : this.maxFloor;
        let narrow = right;
        if (this.stepFloor < this.maxFloor)
        {
            narrow = this.bx + 12;
            this.config.elevators.forEach((e, i) =>
            {
                if (tops[i] > this.stepFloor)
                {
                    narrow = Math.max(narrow, this.shaftX(i) + SHAFT_W / 2 + 14);
                }
            });
            narrow = Math.max(narrow, this.coreX + 20);
        }
        this.narrowRight = narrow;
        const stepY = this.stepFloor < this.maxFloor ? this.floorY(this.stepFloor) - FH - 6 : roofY;
        this.el("ellipse", { cx: this.bx + this.buildW / 2 + dx, cy: this.base + 4, rx: this.buildW / 2 + 40, ry: 10, fill: "#000", opacity: 0.45 });
        const face = (x, y0, y1) =>
        {
            this.el("polygon", { points: `${x},${y0} ${x + dx},${y0 - dy} ${x + dx},${y1 - dy} ${x},${y1}`, fill: "#0b111d", stroke: "rgba(150,205,255,.18)" });
            for (let f = this.minFloor; f <= this.maxFloor; f++)
            {
                const yy = this.floorY(f);
                if (yy - FH < y0 - 1 || yy > y1 + 1)
                {
                    continue;
                }
                this.el("line", { x1: x, y1: yy, x2: x + dx, y2: yy - dy, stroke: "rgba(150,205,255,.10)" });
                if ((f * 7) % 3 !== 0)
                {
                    this.el("polygon", { points: `${x + 4},${yy - FH + 10} ${x + dx - 4},${yy - FH + 10 - dy + 4} ${x + dx - 4},${yy - 8 - dy + 4} ${x + 4},${yy - 8}`, fill: "#ffcf8f", opacity: 0.12 });
                }
            }
        };
        const roof = (x0, x1, y) =>
        {
            this.el("polygon", { points: `${x0},${y} ${x0 + dx},${y - dy} ${x1 + dx},${y - dy} ${x1},${y}`, fill: "#1b2438", stroke: "rgba(150,205,255,.22)" });
        };
        face(right, stepY, this.base);
        roof(this.bx, right, stepY);
        this.el("rect", { x: this.bx, y: stepY, width: this.buildW, height: this.base - stepY, fill: "#111827", stroke: "rgba(150,205,255,.22)" });
        if (stepY !== roofY)
        {
            face(narrow, roofY, stepY);
            roof(this.bx, narrow, roofY);
            this.el("rect", { x: this.bx, y: roofY, width: narrow - this.bx, height: stepY - roofY + 2, fill: "#111827", stroke: "rgba(150,205,255,.22)" });
        }
        this.el("rect", { x: this.bx + 40, y: roofY - 26, width: 170, height: 26, fill: "#111827", stroke: "rgba(150,205,255,.18)" });
        const sign = this.el("text", { x: this.bx + 125, y: roofY - 9, "text-anchor": "middle", "font-size": 11, "font-weight": 600, fill: "#9fdcff", "letter-spacing": "2px" });
        sign.textContent = this.config.name.toUpperCase().slice(0, 22);
        const ax = Math.max(this.bx + 260, narrow - 80);
        const antennaY = ax < narrow ? roofY : stepY;
        this.el("rect", { x: ax - 40, y: antennaY - 34, width: 80, height: 34, fill: "#111827", stroke: "rgba(150,205,255,.18)" });
        this.el("line", { x1: ax, y1: antennaY - 34, x2: ax, y2: antennaY - 100, stroke: "#5b6b85", "stroke-width": 2 });
        this.beacon = this.el("circle", { cx: ax, cy: antennaY - 102, r: 3.5, fill: "#ff4d5e" });
        this.beaconGlow = this.el("circle", { cx: ax, cy: antennaY - 102, r: 12, fill: "#ff4d5e", opacity: 0.18 });
        this.rooms = new Map();
        for (const f of rangeOf(this.minFloor, this.maxFloor))
        {
            const y = this.floorY(f) - FH;
            const inBuilding = this.floors.includes(f);
            const served = this.config.elevators.some((e) => e.floorSet.has(f));
            const isFloor = inBuilding && served;
            const works = inBuilding && !served;      // no elevator stops here: shown as a floor still being built
            const left = { x: this.bx + 12, w: this.roomW };
            const right = { x: this.rightX + 8, w: this.bx + this.buildW - 12 - this.rightX - 8 };
            const wings = f > this.stepFloor ? [[0, left]] : [[0, left], [1, right]];
            this.el("rect", { x: this.hallX, y, width: HALL_W, height: FH - 4, fill: "#151d2e" });
            this.el("rect", { x: this.hallX, y: y + 1, width: HALL_W, height: 2, fill: "#2a3550" });
            const lit = [];
            for (const [k, side] of wings)
            {
                this.el("rect", { x: side.x, y, width: side.w, height: FH - 4, fill: "#170f2b", rx: k ? 0 : 8 });
                const glow = this.el("rect", { x: side.x, y, width: side.w, height: FH - 4, fill: `url(#${roomTint(this.theme, f, k)})`, rx: k ? 0 : 8, opacity: 0 }, this.layerRooms);
                const things = this.group(this.layerRooms, { opacity: 0.35 });
                lit.push({ glow, things });
                this.el("polygon", { points: `${side.x},${y} ${side.x + side.w},${y} ${side.x + side.w - 10},${y + 6} ${side.x + 10},${y + 6}`, fill: "#000", opacity: 0.28 }, this.layerRooms);
                this.el("polygon", { points: `${side.x + 10},${y + FH - 10} ${side.x + side.w - 10},${y + FH - 10} ${side.x + side.w},${y + FH - 4} ${side.x},${y + FH - 4}`, fill: "#fff", opacity: 0.07 }, this.layerRooms);
                for (let m = side.x + 36; m < side.x + side.w; m += 36)
                {
                    this.el("rect", { x: m, y, width: 1.5, height: FH - 4, fill: "rgba(255,255,255,.04)" });
                }
                if (isFloor)
                {
                    this.drawProps(side, y, f, k, things);
                }
                if (works)
                {
                    this.drawWorks(side, y, `${f}:${k}`);
                }
            }
            const slabRight = f > this.stepFloor ? this.narrowRight - 12 : this.bx + this.buildW - 12;
            this.el("rect", { x: this.bx + 12, y: y + FH - 4, width: slabRight - this.bx - 12, height: 4, fill: "#2a1f45" });
            this.rooms.set(f, lit);
            const label = this.group(this.layerTop, { cursor: isFloor ? "pointer" : "default" });
            this.el("rect", { x: this.hallX + 6, y: y + 5, width: 28, height: 16, rx: 5, fill: "rgba(20,12,40,.75)", stroke: "rgba(150,205,255,.25)" }, label);
            const tx = this.el("text", { x: this.hallX + 20, y: y + 17, "text-anchor": "middle", "font-size": 11, "font-weight": 600, fill: isFloor ? "#c7d6f0" : "#56627a" }, label);
            tx.textContent = String(f);
            if (works)
            {
                this.drawHallBarrier(y, f);
            }
            if (isFloor)
            {
                const hit = this.el("rect", { x: this.hallX, y, width: HALL_W, height: FH - 4, fill: "transparent", cursor: "pointer" }, this.layerTop);
                hit.addEventListener("click", () => this.handlers.onFloor(f));
                label.addEventListener("click", () => this.handlers.onFloor(f));
                hit.appendChild(document.createElementNS(SVG_NS, "title")).textContent = "+";
                const plus = this.drawControl(this.hallX + 47, y + 13, "+", () => this.handlers.onFloor(f));  // add a passenger here
                this.plusChips.set(f, plus);
                if (this.effects && this.theme === "hospital" && this.handlers.onSos)
                {
                    this.drawControl(this.hallX + 67, y + 13, "✚", () => this.handlers.onSos(f), "#ff4d5e");  // a stretcher (D63)
                }
            }
        }
    }

    /**
     * Draws a small round button on the building: "+" beside a floor, a warning "!" above an elevator.
     * cx, cy: its centre, px. sign: the text inside. onClick: what a tap does. warn: amber instead of blue.
     */
    drawControl(cx, cy, sign, onClick, warn = false)
    {
        const colour = typeof warn === "string" ? warn : (warn ? "#ffb547" : "#5cc8ff");
        const g = this.group(this.layerTop, { cursor: "pointer", class: "ctl" });
        this.el("circle", { cx, cy, r: 13, fill: "transparent" }, g);  // a bigger target than the mark
        this.el("circle", { cx, cy, r: 8, fill: "rgba(11,16,32,.85)", stroke: colour, "stroke-width": 1.4 }, g);
        const tx = this.el("text", { x: cx, y: cy + 4, "text-anchor": "middle", "font-size": 12, "font-weight": 800, fill: colour }, g);
        tx.textContent = sign;
        g.addEventListener("click", (ev) =>
        {
            ev.stopPropagation();
            onClick();
        });
        return g;
    }

    /**
     * Shows where a new passenger can go: a green "−" replaces the "+" of every floor it can reach, and its own
     * "+" pulses. Tapping a "−" calls onPick with that floor (the passenger gets out there).
     * src: the passenger's floor. targets: the floors it can reach. onPick: (floor) => void.
     */
    pickDestination(src, targets, onPick)
    {
        this.pick = { src, targets, onPick };
        this.drawPick();
    }

    /** Ends the destination choice and brings the "+" marks back. */
    endPick()
    {
        this.pick = null;
        this.drawPick();
    }

    /** Draws the current destination choice, or nothing; called again after every layout. */
    drawPick()
    {
        this.pickLayer?.remove();
        this.pickLayer = null;
        for (const chip of this.plusChips.values())
        {
            chip.setAttribute("visibility", "visible");
        }
        if (!this.pick)
        {
            return;
        }
        this.pickLayer = this.group(this.layerTop);
        const cx = this.hallX + 47;
        const ring = this.el("circle", { cx, cy: this.floorY(this.pick.src) - FH + 13, r: 11, fill: "none", stroke: "#5cc8ff", "stroke-width": 2 }, this.pickLayer);
        this.el("animate", { attributeName: "r", values: "9;14;9", dur: "1s", repeatCount: "indefinite" }, ring);
        for (const f of this.pick.targets)
        {
            this.plusChips.get(f)?.setAttribute("visibility", "hidden");
            const g = this.group(this.pickLayer, { cursor: "pointer", class: "ctl" });
            const cy = this.floorY(f) - FH + 13;
            this.el("circle", { cx, cy, r: 13, fill: "transparent" }, g);
            this.el("circle", { cx, cy, r: 8, fill: "rgba(11,32,22,.9)", stroke: "#3ddc97", "stroke-width": 1.6 }, g);
            const tx = this.el("text", { x: cx, y: cy + 4.5, "text-anchor": "middle", "font-size": 14, "font-weight": 800, fill: "#3ddc97" }, g);
            tx.textContent = "−";
            g.addEventListener("click", (ev) =>
            {
                ev.stopPropagation();
                this.pick.onPick(f);
            });
        }
    }

    /**
     * Draws a room of a floor still being built (no elevator stops there, D62, D68): a work lamp, bare
     * scaffolding, yellow and black tape along the ceiling and the floor, cones, a ladder, and a builder at work.
     * side: {x, w}. y: the room's top. seed: text that picks the builder's look.
     */
    drawWorks(side, y, seed)
    {
        const g = this.layerRooms;
        const floorLine = y + FH - 6;
        this.el("rect", { x: side.x, y, width: side.w, height: FH - 4, fill: "url(#lampGlow)", opacity: 0.85 }, g);
        for (let x = side.x + 14; x < side.x + side.w - 10; x += 46)
        {
            this.el("line", { x1: x, y1: y + 6, x2: x, y2: floorLine, stroke: "#8a97ad", "stroke-width": 1.5, opacity: 0.55 }, g);
            this.el("line", { x1: x, y1: y + 6, x2: x + 46, y2: floorLine, stroke: "#8a97ad", "stroke-width": 1, opacity: 0.3 }, g);
        }
        this.el("rect", { x: side.x + 4, y: y + 2, width: side.w - 8, height: 5, fill: "url(#works)" }, g);
        this.el("rect", { x: side.x + 4, y: floorLine - 1, width: side.w - 8, height: 4, fill: "url(#works)" }, g);
        const lampX = side.x + side.w * 0.62;
        this.el("line", { x1: lampX, y1: y + 7, x2: lampX, y2: y + 13, stroke: "#333", "stroke-width": 1 }, g);
        this.el("path", { d: `M${lampX - 5} ${y + 17} l2 -4 h6 l2 4 z`, fill: "#ffd21f" }, g);
        for (const cx of [side.x + 22, side.x + side.w - 30])
        {
            this.el("path", { d: `M${cx - 5} ${floorLine} l5 -13 l5 13 z`, fill: "#ff7a1a" }, g);
            this.el("rect", { x: cx - 3, y: floorLine - 8, width: 6, height: 2, fill: "#fff", opacity: 0.85 }, g);
        }
        const lx = side.x + side.w * 0.3;
        this.el("path", { d: `M${lx} ${floorLine} l8 -30 M${lx + 9} ${floorLine} l8 -30`, stroke: "#c9a27c", "stroke-width": 1.4, fill: "none" }, g);
        for (let r = 1; r <= 4; r++)
        {
            this.el("line", { x1: lx + r * 1.8, y1: floorLine - r * 6.8, x2: lx + 9 + r * 1.8, y2: floorLine - r * 6.8, stroke: "#c9a27c", "stroke-width": 1.2 }, g);
        }
        this.el("rect", { x: side.x + side.w * 0.78, y: floorLine - 7, width: 16, height: 7, rx: 2, fill: "#b9b2a4" }, g);
        const builder = this.group(g, { transform: `translate(${side.x + side.w * 0.5},${floorLine})` });
        const parts = drawPerson(builder, builderRole(seed));
        this.el("rect", { x: 5, y: -14, width: 2, height: 7, fill: "#6b4a2a" }, parts.armR);        // the hammer
        this.el("rect", { x: 3, y: -15.5, width: 6, height: 3, rx: 0.8, fill: "#9aa4b2" }, parts.armR);
        const swing = this.el("animateTransform", { attributeName: "transform", type: "rotate", values: "0 6 -18; -55 6 -18; 0 6 -18", dur: "0.9s", repeatCount: "indefinite" }, parts.armR);
        swing.setAttribute("begin", `${(seed.length % 5) * 0.17}s`);
    }

    /** Closes a hallway under construction with striped tape and a sign. y: the floor's top. f: the floor. */
    drawHallBarrier(y, f)
    {
        const g = this.layerTop;
        const floorLine = y + FH - 6;
        this.el("rect", { x: this.hallX + 4, y: y + 20, width: HALL_W - 8, height: 5, fill: "url(#works)" }, g);
        for (const px of [this.hallX + 8, this.hallX + HALL_W - 10])
        {
            this.el("rect", { x: px, y: y + 18, width: 2, height: floorLine - y - 18, fill: "#d7dbe3" }, g);
        }
        this.el("rect", { x: this.hallX + HALL_W / 2 - 22, y: y + 28, width: 44, height: 11, rx: 2, fill: "#ffd21f" }, g);
        const t = this.el("text", { x: this.hallX + HALL_W / 2, y: y + 36.5, "text-anchor": "middle", "font-size": 7.5, "font-weight": 800, fill: "#1a1a1a" }, g);
        t.textContent = f % 2 ? "UNDER CONSTRUCTION" : "WORK ZONE";
        t.setAttribute("textLength", "40");
        t.setAttribute("lengthAdjust", "spacingAndGlyphs");
    }

    /**
     * Draws the emergency staircase on the building's left side: one zigzag flight per floor, a landing,
     * a green exit sign, and a few people walking it. Only a picture: the run never sends anyone there (D68).
     */
    drawStairs()
    {
        const x0 = this.bx - STAIR_W - 2;
        const topY = this.floorY(this.maxFloor) - FH;
        this.el("rect", { x: x0, y: topY, width: STAIR_W, height: this.base - topY, fill: "#0d1424", stroke: "rgba(150,205,255,.2)" });
        this.flights = [];
        for (const f of rangeOf(this.minFloor, this.maxFloor))
        {
            const yB = this.floorY(f);
            const yT = yB - FH;
            const up = (f - this.minFloor) % 2 === 0;
            const xa = up ? x0 + 5 : x0 + STAIR_W - 5;
            const xb = up ? x0 + STAIR_W - 5 : x0 + 5;
            this.flights.push({ xa, ya: yB - 2, xb, yb: yT - 2 });
            this.el("line", { x1: x0, y1: yB - 1, x2: x0 + STAIR_W, y2: yB - 1, stroke: "#2a3550", "stroke-width": 2 });
            let path = `M${xa} ${yB - 2}`;
            const steps = 7;
            for (let s = 1; s <= steps; s++)
            {
                const xs = xa + (xb - xa) * (s / steps);
                const ys = yB - 2 - (FH * s) / steps;
                path += ` V${ys.toFixed(1)} H${xs.toFixed(1)}`;
            }
            this.el("path", { d: path, stroke: "#55627c", "stroke-width": 1.4, fill: "none" });
            this.el("rect", { x: x0 + STAIR_W / 2 - 7, y: yT + 4, width: 14, height: 6, rx: 1, fill: "#1fbf5f", opacity: 0.85 });
        }
        const t = this.el("text", { x: x0 + STAIR_W / 2, y: topY - 6, "text-anchor": "middle", "font-size": 8, "font-weight": 700, fill: "#1fbf5f" });
        t.textContent = "EXIT";
        this.stairWalkers = [];
        for (let i = 0; i < (this.effects ? STAIR_WALKERS : 0); i++)
        {
            const g = this.group(this.layerPeople);
            const parts = drawPerson(g, roleOf({ firstId: `stairs-${i}` }, this.theme), 0.7);
            this.stairWalkers.push({ g, parts, offset: i * 3.7, down: i % 2 === 1 });
        }
    }

    /**
     * Draws the Shabbat sign of every elevator (D83): two candles and the word, above its shaft, shown
     * while that elevator is in Shabbat mode. Its guests are drawn as they come (moveShabbat).
     */
    drawShabbat()
    {
        this.shabbatSigns = [];
        this.shabbatGuests = new Map();       // guest id -> its drawing
        const topY = this.floorY(this.maxFloor) - FH;
        for (let i = 0; i < this.cabins.length; i++)
        {
            const x = this.shaftX(i);
            const g = this.group(this.layerTop, { visibility: "hidden" });
            this.el("rect", { x: x - 22, y: topY - 50, width: 44, height: 22, rx: 5, fill: "#1b2340", stroke: "#e9c46a", "stroke-width": 1.5 }, g);
            for (const cx of [x - 16, x + 16])
            {
                this.el("rect", { x: cx - 1.6, y: topY - 44, width: 3.2, height: 10, fill: "#f4efe2" }, g);
                this.el("ellipse", { cx, cy: topY - 46.5, rx: 1.8, ry: 2.8, fill: "#ffcf5a" }, g);
            }
            const word = this.el("text", { x, y: topY - 34, "text-anchor": "middle", "font-size": 11, "font-weight": 800, fill: "#e9c46a" }, g);
            word.textContent = "שבת";
            this.shabbatSigns.push(g);
        }
    }

    /** Moves the guests of every elevator in Shabbat mode to time t (D83). world: the run. t: seconds. */
    moveShabbat(world, t)
    {
        const seen = new Set();
        world.machines.forEach((m, i) =>
        {
            const sh = shabbatOf(world, m.model.id, t);
            this.shabbatSigns[i].setAttribute("visibility", sh ? "visible" : "hidden");
            if (!sh || !sh.pos)
            {
                return;
            }
            const c = this.cabins[i];
            const cabTop = this.floorY(sh.pos.floor) - FH + 2;
            let riding = 0;
            for (const { guest, state } of sh.guests)
            {
                seen.add(guest.id + m.model.id);
                let d = this.shabbatGuests.get(guest.id + m.model.id);
                if (!d)
                {
                    const g = this.group(this.layerPeople);
                    d = { g, parts: drawPerson(g, shabbatRole(guest.id), 0.9) };
                    this.shabbatGuests.set(guest.id + m.model.id, d);
                }
                let x = c.x - 12;
                let y = this.floorY(guest.src) - 6;
                let facing = 1;
                let moving = false;
                if (state === "ride")
                {
                    x = c.x + 6 + (riding % 3) * 7;
                    y = cabTop + FH - 10;
                    riding++;
                }
                else if (state === "leave")
                {
                    x = c.x - 12 - 14 * Math.min(1, (t - guest.exit) / 3);
                    y = this.floorY(guest.dst) - 6;
                    facing = -1;
                    moving = true;
                }
                d.g.setAttribute("transform", `translate(${x.toFixed(1)},${y.toFixed(1)}) scale(${facing},1)`);
                d.g.setAttribute("opacity", state === "leave" ? Math.max(0, 1 - (t - guest.exit) / 3).toFixed(2) : "1");
                animatePerson(d.parts, performance.now() / 1000, moving, false, facing);
            }
        });
        for (const [id, d] of this.shabbatGuests)
        {
            if (!seen.has(id))
            {
                d.g.remove();
                this.shabbatGuests.delete(id);
            }
        }
    }

    /**
     * Shows a cabin's fire, and the crew who come for it (D71, D84): the firefighters come up the
     * emergency stairs from the truck, put it out, and walk back down; then a mechanic does the same.
     * An elevator broken by hand (D80) gets the mechanic only, from the street, until it is brought back.
     * c: the cabin drawing. m: its machine. world: the run. out: it is broken by hand. t: seconds of the run.
     */
    drawCrew(c, m, world, out, t)
    {
        const r = fireRecord(world, m.model.id);
        const burning = r !== null && (r.phase === "burning" || r.phase === "rescue") && !r.doneAt;
        c.fire.setAttribute("visibility", burning ? "visible" : "hidden");
        c.fire.setAttribute("opacity", r?.phase === "rescue" ? "0.45" : "1");
        let fighter = null;
        let mechanic = null;
        if (r && r.burnAt !== undefined)
        {
            const end = r.doneAt ?? Infinity;
            fighter = this.crewAt(r.floor, r.burnAt + TRUCK_S, r.fixAt ?? (r.doneAt ?? Infinity), t);
            mechanic = r.fixAt !== undefined ? this.crewAt(r.floor, r.fixAt, end, t) : null;
            if (r.doneAt !== undefined && t > r.doneAt + walkS(r.flights) + LEAVE_EXTRA_S + TRUCK_S)
            {
                world.fireTrails?.delete(m.model.id);        // the crew is gone and the truck has left
            }
        }
        else if (!r)
        {
            // a breakdown by hand: the mechanic walks in once the elevator stands still, and out when it is back
            const still = out && m.phase === "idle" && m.riders.length === 0;
            if (still && c.repairIn === undefined)
            {
                c.repairIn = t;
                c.repairFloor = m.floor;
                c.repairOut = undefined;
            }
            if (!out && c.repairIn !== undefined && c.repairOut === undefined)
            {
                c.repairOut = t;
            }
            if (c.repairIn !== undefined)
            {
                mechanic = this.crewAt(c.repairFloor, c.repairIn, c.repairOut ?? Infinity, t);
                if (mechanic === null && c.repairOut !== undefined)
                {
                    c.repairIn = undefined;
                }
            }
        }
        this.placeCrew(c.fighter, c.fParts, fighter);
        this.placeCrew(c.mechanic, c.mParts, mechanic);
        c.crew.setAttribute("visibility", fighter || mechanic ? "visible" : "hidden");
        c.spray.setAttribute("visibility", fighter?.working && r?.phase === "rescue" ? "visible" : "hidden");
        if (fighter?.working)
        {
            const reach = (c.x + SHAFT_W / 2 - fighter.x) / 1.15;      // from the hall to the burning cabin
            c.spray.setAttribute("d", `M8 -16 Q${reach / 2} ${-16 - reach * 0.15} ${reach} -12`);
        }
    }

    /**
     * Returns where a crew member is at time t, or null when not seen: walking from the street up the
     * emergency stairs to the elevator's floor from tIn, working there, and walking back from tOut.
     * floor: the elevator's floor. tIn, tOut: seconds of the run (tOut may be Infinity).
     */
    crewAt(floor, tIn, tOut, t)
    {
        const flights = floor - this.minFloor;
        const w = walkS(flights);
        const reached = Math.min(w, tOut - tIn);              // called back before arriving: turns round where it is
        if (t < tIn || t > tOut + reached)
        {
            return null;
        }
        const path = this.crewPath(floor);
        if (t >= tIn + w && t <= tOut)
        {
            const last = path[path.length - 1];
            return { x: last.x, y: last.y, facing: 1, moving: false, working: true };
        }
        const back = t > tOut;
        const e = back ? reached - (t - tOut) : t - tIn;      // seconds along the path from the street
        let left = e;
        for (let k = 1; k < path.length; k++)
        {
            const a = path[k - 1];
            const b = path[k];
            if (left <= b.s || k === path.length - 1)
            {
                const u = Math.min(1, Math.max(0, left / b.s));
                const toRight = (b.x > a.x) !== back;
                return { x: a.x + (b.x - a.x) * u, y: a.y + (b.y - a.y) * u, facing: toRight ? 1 : -1, moving: true, working: false };
            }
            left -= b.s;
        }
        return null;
    }

    /** Returns the crew's way from the truck to an elevator's floor: points {x, y, s} (s: seconds to reach it). */
    crewPath(floor)
    {
        const x0 = this.bx - STAIR_W - 2;
        const target = { x: this.coreX - 18, y: this.floorY(floor) - 6 };
        const path = [{ x: this.truckX() + 6, y: this.base - 2, s: 0 }];
        const flights = floor - this.minFloor;
        path.push({ x: this.flights[0].xa, y: this.flights[0].ya, s: DOOR_S });
        for (let k = 0; k < flights; k++)
        {
            path.push({ x: this.flights[k].xb, y: this.flights[k].yb, s: FLIGHT_S });
        }
        path.push({ x: x0 + STAIR_W, y: this.floorY(floor) - 2, s: HALL_S / 3 });
        path.push({ x: target.x, y: target.y, s: (HALL_S * 2) / 3 });
        return path;
    }

    /** Shows one crew member where crewAt put it, or hides it. g: its group. parts: its drawing. at: crewAt's answer. */
    placeCrew(g, parts, at)
    {
        g.setAttribute("visibility", at ? "visible" : "hidden");
        if (!at)
        {
            return;
        }
        this.busy = this.busy || at.moving;
        g.setAttribute("transform", `translate(${at.x.toFixed(1)},${at.y.toFixed(1)}) scale(${1.15 * at.facing},1.15)`);
        animatePerson(parts, performance.now() / 1000, at.moving, false, at.facing);
    }

    /** Returns where the fire truck parks: on the street in front of the building, near the stairs. */
    truckX()
    {
        return this.bx + 14;
    }

    /** Drives the fire truck in when a fire calls it, parks it by the stairs, and drives it away (D84). */
    moveTruck(world, t)
    {
        const parked = this.truckX();
        let x = null;
        for (const m of world.machines)
        {
            const r = fireRecord(world, m.model.id);
            if (!r || r.burnAt === undefined)
            {
                continue;
            }
            const back = r.doneAt === undefined ? Infinity : r.doneAt + walkS(r.flights) + LEAVE_EXTRA_S;
            if (t < r.burnAt || t > back + TRUCK_S)
            {
                continue;
            }
            const arrive = Math.min(1, (t - r.burnAt) / TRUCK_S);
            const leave = t > back ? (t - back) / TRUCK_S : 0;
            this.busy = this.busy || arrive < 1 || leave > 0 || t > r.doneAt;
            x = -80 + (parked + 80) * arrive - (parked + 80) * leave;
            break;
        }
        this.truck.setAttribute("visibility", x === null ? "hidden" : "visible");
        if (x !== null)
        {
            this.truck.setAttribute("transform", `translate(${x.toFixed(1)},${this.base + 26})`);
            this.truckLamp.setAttribute("fill", Math.floor(performance.now() / 250) % 2 ? "#ff4d5e" : "#3f8cff");
        }
    }

    /** Moves the people on the stairs: each climbs or walks down one flight after another, by the run's clock. t: s. */
    moveStairWalkers(t)
    {
        const n = this.flights.length;
        for (const w of this.stairWalkers)
        {
            const phase = t / STAIR_FLOOR_S + w.offset;
            let k = Math.floor(phase) % n;
            let u = phase - Math.floor(phase);
            if (w.down)
            {
                k = n - 1 - k;
                u = 1 - u;
            }
            const fl = this.flights[k];
            const x = fl.xa + (fl.xb - fl.xa) * u;
            const y = fl.ya + (fl.yb - fl.ya) * u;
            const goingRight = (fl.xb > fl.xa) !== w.down;
            w.g.setAttribute("transform", `translate(${x.toFixed(1)},${y.toFixed(1)}) scale(${goingRight ? 1 : -1},1)`);
            animatePerson(w.parts, performance.now() / 1000, true, false, goingRight ? 1 : -1);
        }
    }

    /** Draws the things that stand in one room, by theme. side: {x, w}. y: the room's top. f: floor. k: 0 left, 1 right. */
    drawProps(side, y, f, k, g)
    {
        const floorLine = y + FH - 6;
        const dark = "rgba(30,14,8,.42)";
        const lobby = this.config.lobby ?? this.minFloorWithEntry();
        if (f === lobby)
        {
            if (k === 0)
            {
                this.el("rect", { x: side.x + 40, y: floorLine - 18, width: 120, height: 18, rx: 5, fill: "#f2994a", opacity: 0.9 }, g);
                const t = this.el("text", { x: side.x + 100, y: floorLine - 5, "text-anchor": "middle", "font-size": 10, "font-weight": 600, fill: "#2a1206" }, g);
                t.textContent = { office: "RECEPTION", school: "OFFICE", hospital: "ER", house: "LOBBY", hotel: "RECEPTION" }[this.theme];
            }
            else
            {
                this.el("rect", { x: side.x + side.w - 150, y: y + 6, width: 120, height: FH - 14, rx: 3, fill: "#cfe6fa", opacity: 0.85 }, g);
                this.el("line", { x1: side.x + side.w - 90, y1: y + 6, x2: side.x + side.w - 90, y2: y + FH - 8, stroke: "#7aa0c0" }, g);
            }
            return;
        }
        if (f < (this.config.lobby ?? this.minFloor) && f < 0)
        {
            const colors = ["#8a6cd8", "#c98b4f", "#c2507a", "#4f8ac9"];
            for (let i = 0; i * 72 + 30 < side.w - 40; i++)
            {
                this.el("rect", { x: side.x + 20 + i * 72, y: floorLine - 12, width: 54, height: 12, rx: 5, fill: colors[(i + f + k) % 4], opacity: 0.85 }, g);
            }
            return;
        }
        const step = this.theme === "house" ? 150 : 96;
        for (let i = 0; side.x + 24 + i * step + 70 < side.x + side.w; i++)
        {
            const x = side.x + 24 + i * step;
            const v = (i + f + k) % 3;
            if (this.theme === "office")
            {
                this.el("rect", { x, y: floorLine - 9, width: 56, height: 4, rx: 1, fill: dark }, g);
                this.el("rect", { x: x + 8, y: floorLine - 5, width: 3, height: 5, fill: dark }, g);
                this.el("rect", { x: x + 45, y: floorLine - 5, width: 3, height: 5, fill: dark }, g);
                this.el("rect", { x: x + 18, y: floorLine - 22, width: 20, height: 13, rx: 2, fill: v ? "#ff9a4d" : "#8fd3ff", opacity: 0.85 }, g);
                if (v === 2)
                {
                    this.el("circle", { cx: x + 78, cy: floorLine - 9, r: 8, fill: "#4f8a5a" }, g);
                    this.el("rect", { x: x + 74, y: floorLine - 4, width: 8, height: 4, fill: "#6b4a2a" }, g);
                }
            }
            else if (this.theme === "school")
            {
                if (i === 0)
                {
                    this.el("rect", { x, y: y + 8, width: 70, height: 20, rx: 2, fill: "#2f5a45", stroke: "#8a6a4a", "stroke-width": 2 }, g);
                    this.el("path", { d: `M${x + 8} ${y + 20} q6 -6 12 0 t12 0`, stroke: "#e8f0e8", fill: "none", "stroke-width": 1.2 }, g);
                }
                else
                {
                    this.el("rect", { x, y: floorLine - 10, width: 30, height: 4, fill: dark }, g);
                    this.el("rect", { x: x + 40, y: floorLine - 10, width: 30, height: 4, fill: dark }, g);
                    this.el("rect", { x: x + 4, y: floorLine - 6, width: 3, height: 6, fill: dark }, g);
                    this.el("rect", { x: x + 44, y: floorLine - 6, width: 3, height: 6, fill: dark }, g);
                    this.el("circle", { cx: x + 15, cy: floorLine - 16, r: 4, fill: ["#ff6b6b", "#ffd166", "#6bc6ff"][v] }, g);
                }
            }
            else if (this.theme === "hospital")
            {
                this.el("rect", { x, y: floorLine - 11, width: 58, height: 7, rx: 3, fill: "#e9f2f5", opacity: 0.85 }, g);
                this.el("rect", { x, y: floorLine - 18, width: 6, height: 18, fill: "#9fb6c4" }, g);
                this.el("rect", { x: x + 8, y: floorLine - 15, width: 14, height: 5, rx: 2, fill: "#ffffff" }, g);
                this.el("rect", { x: x + 70, y: y + 10, width: 14, height: 14, rx: 2, fill: "#ffffff", opacity: 0.8 }, g);
                this.el("rect", { x: x + 75, y: y + 12, width: 4, height: 10, fill: "#e5484d" }, g);
                this.el("rect", { x: x + 72, y: y + 15, width: 10, height: 4, fill: "#e5484d" }, g);
            }
            else if (this.theme === "hotel")
            {
                this.el("rect", { x, y: floorLine - 10, width: 52, height: 10, rx: 3, fill: "#f3e7d3", opacity: 0.85 }, g);
                this.el("rect", { x, y: floorLine - 18, width: 6, height: 18, rx: 2, fill: "#7a4f32" }, g);
                this.el("rect", { x: x + 8, y: floorLine - 14, width: 12, height: 5, rx: 2, fill: "#ffffff" }, g);
                this.el("rect", { x: x + 64, y: floorLine - 26, width: 10, height: 6, rx: 3, fill: "#ffe3a8" }, g);
                this.el("line", { x1: x + 69, y1: floorLine - 20, x2: x + 69, y2: floorLine, stroke: "#7a5f45", "stroke-width": 2 }, g);
            }
            else
            {
                this.el("rect", { x, y: floorLine - 12, width: 60, height: 12, rx: 5, fill: ["#6b5fa8", "#a85f5f", "#5f8aa8"][v], opacity: 0.9 }, g);
                this.el("rect", { x: x + 4, y: floorLine - 18, width: 52, height: 8, rx: 4, fill: ["#7d70c0", "#c07070", "#70a0c0"][v], opacity: 0.9 }, g);
                this.el("rect", { x: x + 84, y: y + 10, width: 34, height: 20, rx: 2, fill: "#0b1424", stroke: "#2a3550" }, g);
                this.el("rect", { x: x + 86, y: y + 12, width: 30, height: 16, fill: "#8fd3ff", opacity: 0.35 }, g);
                this.el("line", { x1: x + 101, y1: y + 30, x2: x + 101, y2: floorLine, stroke: "#2a3550", "stroke-width": 2 }, g);
            }
        }
    }

    /** Returns the lowest floor that most requests start at, when the config names no lobby. */
    minFloorWithEntry()
    {
        return this.floors.includes(0) ? 0 : this.minFloor;
    }

    /** Draws the street: road, lamps, trees and the cars that drive by. */
    drawStreet()
    {
        const y = this.base;
        this.el("rect", { x: 0, y, width: this.width, height: STREET, fill: "#0b0f18" });
        for (let k = 0; k < this.width; k += 46)
        {
            this.el("rect", { x: k, y: y + 30, width: 22, height: 2, fill: "#3a4458" });
        }
        for (const lx of [36, this.width - 40])
        {
            this.el("line", { x1: lx, y1: y, x2: lx, y2: y - 48, stroke: "#3a4458", "stroke-width": 2 });
            this.el("circle", { cx: lx, cy: y - 49, r: 3, fill: "#ffe3a8" });
            this.el("ellipse", { cx: lx, cy: y - 2, rx: 26, ry: 5, fill: "#ffe3a8", opacity: 0.12 });
        }
        // the fire truck (D84): hidden until a fire calls it; it drives up to the stairs and back
        this.truck = this.group(this.layerStill, { visibility: "hidden" });
        this.el("rect", { x: 0, y: -26, width: 62, height: 20, rx: 3, fill: "#c62828" }, this.truck);
        this.el("rect", { x: 44, y: -34, width: 18, height: 14, rx: 2, fill: "#d84343" }, this.truck);
        this.el("rect", { x: 47, y: -31, width: 12, height: 7, rx: 1, fill: "#9fd3ff" }, this.truck);
        this.el("line", { x1: 4, y1: -30, x2: 42, y2: -30, stroke: "#e0e0e0", "stroke-width": 2 }, this.truck);
        for (let k = 0; k < 6; k++)
        {
            this.el("line", { x1: 7 + k * 7, y1: -33, x2: 7 + k * 7, y2: -27, stroke: "#e0e0e0", "stroke-width": 1 }, this.truck);
        }
        this.el("rect", { x: 2, y: -15, width: 40, height: 3, fill: "#f4f4f4" }, this.truck);
        for (const wx of [12, 50])
        {
            this.el("circle", { cx: wx, cy: -5, r: 5, fill: "#1a1a1a" }, this.truck);
        }
        this.truckLamp = this.el("rect", { x: 49, y: -38, width: 8, height: 4, rx: 1, fill: "#ff4d5e" }, this.truck);
        this.cars = [];
        for (let i = 0; i < 4; i++)
        {
            const dir = i % 2 ? -1 : 1;
            const g = this.group(this.layerStill);
            const lane = y + (dir > 0 ? 38 : 20);
            this.el("rect", { x: -16, y: lane - 6, width: 32, height: 11, rx: 4, fill: ["#1e2a40", "#3a2a40", "#203a3a", "#2a2a2a"][i] }, g);
            this.el("circle", { cx: dir > 0 ? 16 : -16, cy: lane, r: 2.2, fill: dir > 0 ? "#fff4c8" : "#ff4d5e" }, g);
            this.el("ellipse", { cx: dir > 0 ? 38 : -38, cy: lane, rx: 22, ry: 4, fill: dir > 0 ? "#fff4c8" : "#ff4d5e", opacity: 0.12 }, g);
            this.cars.push({ g, dir, speed: 30 + i * 9, offset: i * 310 });
        }
    }

    /** Draws the shafts, their letters, and one cabin per elevator. */
    drawShafts()
    {
        this.cabins = [];
        this.config.elevators.forEach((e, i) =>
        {
            const x = this.shaftX(i) - SHAFT_W / 2;
            const top = this.floorY(e.floors[e.floors.length - 1]) - FH;
            const bottom = this.floorY(e.floors[0]);
            const shaft = this.layerShafts;
            this.el("rect", { x, y: top, width: SHAFT_W, height: bottom - top, fill: "#0a101c", stroke: "rgba(150,205,255,.3)" }, shaft);
            this.el("line", { x1: x + 4, y1: top, x2: x + 4, y2: bottom, stroke: "#3a4a66", "stroke-width": 1.5 }, shaft);
            this.el("line", { x1: x + SHAFT_W - 4, y1: top, x2: x + SHAFT_W - 4, y2: bottom, stroke: "#3a4a66", "stroke-width": 1.5 }, shaft);
            for (const f of rangeOf(e.floors[0], e.floors[e.floors.length - 1]))
            {
                const yy = this.floorY(f) - FH;
                if (e.floorSet.has(f))
                {
                    this.el("rect", { x: x - 3, y: yy + 4, width: 3, height: FH - 10, fill: "#8fb0cf", opacity: 0.55 }, shaft);
                }
                else
                {
                    this.el("rect", { x: x + 6, y: yy + 3, width: SHAFT_W - 12, height: FH - 8, fill: "url(#works)", opacity: 0.35 }, shaft);
                }
            }
            this.el("rect", { x: x + 6, y: top - 10, width: SHAFT_W - 12, height: 10, rx: 2, fill: "#1b2438", stroke: "rgba(150,205,255,.3)" }, shaft);
            this.el("circle", { cx: x + SHAFT_W / 2, cy: top - 5, r: 3.5, fill: "#3a4a66", stroke: "#8fb0cf" }, shaft);
            const letter = this.el("text", { x: x + SHAFT_W / 2, y: top - 15, "text-anchor": "middle", "font-size": 15, "font-weight": 700, fill: "#5cc8ff" }, shaft);
            letter.textContent = e.id;
            if (this.effects)
            {
                this.drawControl(x + SHAFT_W / 2 + 19, top - 20, "!", () => this.handlers.onElevator(e.id), true);  // break, burn or mend
            }
            const cable = this.el("line", { x1: x + SHAFT_W / 2, y1: top - 2, x2: x + SHAFT_W / 2, y2: top, stroke: "#9fb3c8", "stroke-width": 1.2, opacity: 0.6 }, this.layerCabins);
            const g = this.group(this.layerCabins, { cursor: "pointer" });
            g.addEventListener("click", () => this.handlers.onElevator(e.id));
            const cw = SHAFT_W - 6;
            const ch = FH - 8;
            const glow = this.el("rect", { x: -6, y: -6, width: cw + 12, height: ch + 12, rx: 10, fill: "#5cc8ff", opacity: 0.08 }, g);
            this.el("rect", { x: -1, y: -1, width: cw + 2, height: ch + 2, rx: 3, fill: "#1c2436", stroke: "#8fb0cf", "stroke-width": 1.4 }, g);
            this.el("rect", { x: 2, y: 2, width: cw - 4, height: ch - 4, rx: 2, fill: "url(#cab)" }, g);
            this.el("rect", { x: 4, y: 3, width: cw - 8, height: 2, rx: 1, fill: "#fffbe8", opacity: 0.9 }, g);
            const inside = this.group(g);
            const doorL = this.el("rect", { x: 2, y: 2, width: cw / 2 - 2, height: ch - 4, fill: "url(#steel)" }, g);
            const doorR = this.el("rect", { x: cw / 2, y: 2, width: cw / 2 - 2, height: ch - 4, fill: "url(#steel)" }, g);
            this.el("rect", { x: cw / 2 - 1, y: -6, width: 2, height: 5, fill: "#9fb3c8" }, g);
            const tag = this.group(g);
            this.el("rect", { x: cw / 2 - 19, y: -19, width: 38, height: 13, rx: 3, fill: "#06101c", stroke: "#2a3a55" }, tag);
            const tagText = this.el("text", { x: cw / 2, y: -9.5, "text-anchor": "middle", "font-size": 9, "font-weight": 700, fill: "#5cc8ff", "font-family": "ui-monospace, monospace" }, tag);
            const broken = this.group(g, { visibility: "hidden" });
            this.el("rect", { x: -3, y: -3, width: cw + 6, height: ch + 6, rx: 5, fill: "rgba(229,72,77,.22)", stroke: "#e5484d", "stroke-width": 2, "stroke-dasharray": "5 3" }, broken);
            const bt = this.el("text", { x: cw / 2, y: ch / 2 + 6, "text-anchor": "middle", "font-size": 16, "font-weight": 700, fill: "#ff6b6b" }, broken);
            bt.textContent = "✕";
            const siren = this.group(g, { visibility: "hidden" });     // an elevator reserved for a stretcher (D63)
            this.el("rect", { x: -3, y: -3, width: cw + 6, height: ch + 6, rx: 5, fill: "none", stroke: "#ff4d5e", "stroke-width": 2.5 }, siren);
            const lamp = this.el("circle", { cx: cw - 6, cy: -24, r: 4, fill: "#ff4d5e" }, siren);
            const fire = this.group(g, { visibility: "hidden" });     // a burning elevator (D71)
            for (const [fx, fh, dur] of [[cw * 0.22, 34, "0.5s"], [cw * 0.5, 48, "0.4s"], [cw * 0.78, 30, "0.6s"]])
            {
                const flame = this.el("path", { d: `M${fx - 8} ${ch} q0 -${fh * 0.6} 8 -${fh} q8 ${fh * 0.4} 8 ${fh} z`, fill: "#ff7a1a", opacity: 0.9 }, fire);
                this.el("path", { d: `M${fx - 4} ${ch} q0 -${fh * 0.35} 4 -${fh * 0.6} q4 ${fh * 0.25} 4 ${fh * 0.6} z`, fill: "#ffd21f" }, fire);
                this.el("animateTransform", { attributeName: "transform", type: "scale", values: "1 1; 1 1.15; 1 0.92; 1 1", dur, repeatCount: "indefinite", additive: "sum" }, flame);
            }
            for (let k = 0; k < 3; k++)
            {
                const puff = this.el("circle", { cx: cw / 2 - 8 + k * 8, cy: -6, r: 6, fill: "#6b6f7a", opacity: 0.5 }, fire);
                this.el("animate", { attributeName: "cy", values: "-2;-40", dur: `${1.6 + k * 0.4}s`, repeatCount: "indefinite" }, puff);
                this.el("animate", { attributeName: "opacity", values: "0.55;0", dur: `${1.6 + k * 0.4}s`, repeatCount: "indefinite" }, puff);
            }
            const crew = this.group(this.layerPeople, { visibility: "hidden" });
            const fighter = this.group(crew);
            const fParts = drawPerson(fighter, crewRole("firefighter", e.id));
            const spray = this.el("path", { stroke: "#cfe8ff", "stroke-width": 3, fill: "none", "stroke-dasharray": "4 3", opacity: 0.85 }, fighter);  // the hose
            const mechanic = this.group(crew);
            const mParts = drawPerson(mechanic, crewRole("mechanic", e.id));
            this.el("rect", { x: 6, y: -15, width: 8, height: 2, rx: 1, fill: "#9aa4b2" }, mParts.armR);   // the wrench
            this.cabins.push({ g, glow, inside, doorL, doorR, tagText, cable, broken, siren, lamp, fire, crew, fighter, mechanic, fParts, mParts, spray, x: x + 3, top });
        });
    }

    // -----------------------------------------------------------------------
    // HELPERS: the moving parts
    // -----------------------------------------------------------------------

    /** Moves every cabin, opens and closes its doors, fills it with its riders. */
    drawCabins(world, t)
    {
        world.machines.forEach((m, i) =>
        {
            const c = this.cabins[i];
            let x = m.floor;
            let arrow = "";
            if (m.phase === MOVING && m.leg)
            {
                x = m.leg.at(t)[0];
                arrow = m.leg.dir > 0 ? "▲" : "▼";
            }
            else if (m.dir !== 0)
            {
                arrow = m.dir > 0 ? "△" : "▽";
            }
            const sh = shabbatOf(world, m.model.id, t);
            if (sh && sh.pos)
            {
                x = sh.pos.floor;                 // the Shabbat round moves the cabin (D83)
                arrow = sh.pos.dir > 0 ? "▲" : "▼";
            }
            const y = this.floorY(x) - FH + 2;
            c.g.setAttribute("transform", `translate(${c.x},${y})`);
            c.cable.setAttribute("y2", y - 6);
            let open = 0;
            const since = t - m.segmentT0;
            if (m.phase === OPENING)
            {
                open = clamp(since / Math.max(m.model.doorOpen, 0.01));
            }
            else if (m.phase === OPEN)
            {
                open = 1;
            }
            else if (m.phase === CLOSING)
            {
                open = 1 - clamp(since / Math.max(m.model.doorClose, 0.01));
            }
            if (sh && sh.pos)
            {
                open = sh.pos.doors;
            }
            const half = (SHAFT_W - 6) / 2 - 2;
            const w = Math.max(1.5, half * (1 - open * 0.94));
            c.doorL.setAttribute("width", w);
            c.doorR.setAttribute("x", SHAFT_W - 6 - 2 - w);
            c.doorR.setAttribute("width", w);
            c.tagText.textContent = `${arrow} ${m.riders.length}/${m.model.maxPersons}`;
            const rescue = m.riders.concat(m.waiting).some((p) => p.emergency === true);
            const out = world.outOfService.has(m.model.id) && !rescue && !sh;   // Shabbat mode is not a breakdown
            c.broken.setAttribute("visibility", out ? "visible" : "hidden");
            c.siren.setAttribute("visibility", rescue ? "visible" : "hidden");
            this.drawCrew(c, m, world, out && this.effects, t);
            if (rescue)
            {
                c.lamp.setAttribute("fill", Math.floor(performance.now() / 250) % 2 ? "#ff4d5e" : "#3f8cff");
            }
            c.glow.setAttribute("opacity", out ? 0 : (m.phase === MOVING ? 0.16 : 0.08));
            const riders = m.riders.filter((p) => p.boardedS !== null && p.boardedS <= t);
            if (c.shown !== riders.length)
            {
                c.inside.innerHTML = "";
                riders.slice(0, 6).forEach((p, k) =>
                {
                    const spot = this.group(c.inside, { transform: `translate(${8 + (k % 3) * 14},${FH - 9 - Math.floor(k / 3) * 3})` });
                    drawPerson(spot, this.roleFor(p), 0.72);
                });
                c.shown = riders.length;
            }
        });
    }

    /** Draws everyone waiting, walking in, or walking away. */
    drawPeople(world, t)
    {
        const seen = new Set();
        const lines = new Map();       // floor -> how many people stand in its line so far
        const visible = [];
        for (const m of world.machines)
        {
            const index = world.machines.indexOf(m);
            for (const p of m.waiting.concat(m.left))
            {
                if (p.tReq <= t + 1e-9 && p.leftS === null)
                {
                    visible.push({ p, index, mode: "wait" });
                }
            }
            for (const p of m.riders)
            {
                if (p.boardedS !== null && p.boardedS > t)
                {
                    visible.push({ p, index, mode: "board" });
                }
            }
        }
        for (const p of world.trips)
        {
            if (p.exitedS !== null && p.exitedS <= t && t < p.exitedS + WALK_S && p.exitFloor === undefined)
            {
                visible.push({ p, index: world.machines.findIndex((m) => m.model.id === p.elevatorId), mode: "away" });
            }
            else if (p.exitStart !== undefined && p.exitedS !== null && p.exitStart <= t && t < p.exitedS)
            {
                visible.push({ p, index: world.machines.findIndex((m) => m.model.id === p.elevatorId), mode: "exit" });
            }
        }
        for (const v of visible)
        {
            const p = v.p;
            seen.add(p);
            let d = this.people.get(p);
            if (!d)
            {
                d = this.makePerson(p, world, v.mode);
                this.people.set(p, d);
            }
            let moving = v.mode !== "wait";
            this.busy = this.busy || v.mode === "exit" || v.mode === "away";
            let facing = v.mode === "exit" || v.mode === "away" ? -1 : 1;
            const shaft = this.shaftX(v.index);
            let x;
            let y;
            let opacity = 1;
            if (v.mode === "wait")
            {
                const k = lines.get(p.src) ?? 0;
                lines.set(p.src, k + 1);
                x = this.coreX - 14 - k * PERSON_W;
                if (x < this.hallX + 40)
                {
                    x = this.hallX + 40 + ((k * 5) % 20);
                }
                if (d.enterFrom !== null)
                {
                    const walked = d.enterFrom + walkSpeed(d.role, d.running) * Math.max(0, t - p.tReq);
                    if (walked < x)
                    {
                        x = walked;
                        moving = true;
                    }
                    else
                    {
                        d.enterFrom = null;
                        d.running = false;
                    }
                }
                y = this.floorY(p.src) - 6;
                d.bubble.setAttribute("visibility", "visible");
                showPatience(d.patience, t - p.tFirst, d.role, t);
            }
            else if (v.mode === "board")
            {
                const start = p.boardStart ?? p.pickupS ?? t;
                const f = clamp((t - start) / Math.max(p.boardedS - start, 0.01));
                x = (this.coreX - 14) + (shaft - (this.coreX - 14)) * f;
                y = this.floorY(p.src) - 6;
                d.bubble.setAttribute("visibility", "visible");
            }
            else if (v.mode === "exit")
            {
                const f = clamp((t - p.exitStart) / Math.max(p.exitedS - p.exitStart, 0.01));
                x = shaft + (this.coreX - 30 - shaft) * f;
                y = this.floorY(p.exitFloor ?? p.dst) - 6;
                d.bubble.setAttribute("visibility", "hidden");
            }
            else
            {
                const f = clamp((t - p.exitedS) / WALK_S);
                x = this.coreX - 30 - f * (HALL_W + 60);
                y = this.floorY(p.dst) - 6;
                opacity = 1 - f;
                d.bubble.setAttribute("visibility", "hidden");
            }
            d.g.setAttribute("transform", `translate(${x.toFixed(1)},${y.toFixed(1)})`);
            d.g.setAttribute("opacity", opacity.toFixed(2));
            d.fig.setAttribute("transform", facing < 0 ? "scale(-1,1)" : "");
            animatePerson(d.parts, t, moving, d.running && moving, facing);
            d.dust.setAttribute("visibility", d.running && moving ? "visible" : "hidden");
            d.patience.g.setAttribute("visibility", this.effects && v.mode === "wait" && p.emergency !== true ? "visible" : "hidden");
            d.ring.setAttribute("visibility", this.selected && (this.selected === p || this.selected.firstId === p.firstId) ? "visible" : "hidden");
        }
        for (const [p, d] of this.people)
        {
            if (!seen.has(p))
            {
                d.g.remove();
                this.people.delete(p);
            }
        }
        if (this.selected)
        {
            const ring = this.layerPeople.querySelector(".sel-cabin");
            if (ring)
            {
                ring.remove();
            }
        }
    }

    /** Returns a passenger's role (people.js), the same for the whole trip, also after a retry. */
    roleFor(p)
    {
        if (!this.roles)
        {
            this.roles = new Map();
        }
        let role = this.roles.get(p.firstId);
        if (!role)
        {
            role = roleOf(p, this.theme);
            this.roles.set(p.firstId, role);
        }
        return role;
    }

    /**
     * Makes the drawing of one person: the figure of their role, a bubble with the destination, a patience
     * bar, and a pick ring. A new caller walks in from the room; one who just missed an elevator runs.
     */
    makePerson(p, world, mode)
    {
        const role = this.roleFor(p);
        const g = this.group(this.layerPeople, { cursor: "pointer" });
        const ring = this.el("circle", { cx: 0, cy: -16, r: 17, fill: "none", stroke: "#5cc8ff", "stroke-width": 2.2, "stroke-dasharray": "4 3", visibility: "hidden" }, g);
        const dust = this.group(g, { visibility: "hidden" });
        for (let k = 0; k < 3; k++)
        {
            this.el("line", { x1: -10 - k * 4, y1: -20 + k * 6, x2: -18 - k * 5, y2: -20 + k * 6, stroke: "#cfe3f0", "stroke-width": 1.2, opacity: 0.7 }, dust);
        }
        const fig = this.group(g);
        const parts = drawPerson(fig, role, 1);
        const bubble = this.group(g);
        const label = String(p.dst);
        const w = 10 + label.length * 6;
        this.el("rect", { x: -w / 2, y: -50, width: w, height: 14, rx: 7, fill: p.live ? "#5cc8ff" : "#ffffff" }, bubble);
        const tx = this.el("text", { x: 0, y: -39.5, "text-anchor": "middle", "font-size": 10, "font-weight": 700, fill: "#0b1020" }, bubble);
        tx.textContent = label;
        const patience = makePatience(g);
        this.el("rect", { x: -9, y: -32, width: 18, height: 34, fill: "transparent" }, g);
        g.addEventListener("click", (ev) =>
        {
            ev.stopPropagation();
            this.handlers.onPick(p);
        });
        const fresh = mode === "wait" && p.attempt === 1;
        const running = fresh && (role.runs || justMissed(world, p));
        return { g, bubble, ring, fig, parts, role, patience, dust, running, enterFrom: fresh ? this.hallX - 6 : null };
    }

    /** Starts the people count of each floor: the floors that people will leave from start full. */
    startOccupancy(requests)
    {
        const lobby = this.config.lobby ?? this.minFloorWithEntry();
        for (const r of requests)
        {
            if (r.src !== lobby && r.src >= 0)
            {
                this.occupancy.set(r.src, (this.occupancy.get(r.src) ?? 0) + 1);
            }
        }
    }

    /** Adds people to a floor's count (negative to take away). */
    addPeople(floor, n)
    {
        this.occupancy.set(floor, Math.max(0, (this.occupancy.get(floor) ?? 0) + n));
    }

    /** Fades each room's light toward on or off by how many people are on its floor. */
    drawLights(t)
    {
        const lobby = this.config.lobby ?? this.minFloorWithEntry();
        for (const [f, lit] of this.rooms)
        {
            const people = f === lobby ? LIT_SHARE : (this.occupancy.get(f) ?? 0);
            lit.forEach((room, k) =>
            {
                const want = people > k * (LIT_SHARE - 1) ? 1 : (people > 0 && k === 0 ? 1 : 0);
                const now = parseFloat(room.glow.getAttribute("opacity"));
                const next = now + (want - now) * 0.08;
                if (Math.abs(next - now) > 0.002)
                {
                    room.glow.setAttribute("opacity", next.toFixed(3));
                    room.things.setAttribute("opacity", (0.35 + 0.65 * next).toFixed(3));
                }
            });
        }
        const on = Math.floor(t * 1.2) % 2 === 0;
        this.beacon.setAttribute("opacity", on ? 1 : 0.25);
        this.beaconGlow.setAttribute("opacity", on ? 0.2 : 0.05);
    }

    /** Drives the cars along the street by the real clock, so they keep moving even when paused. */
    animateStreet()
    {
        const now = performance.now() / 1000;
        for (const car of this.cars)
        {
            const span = this.width + 120;
            let x = (car.offset + now * car.speed) % span - 60;
            if (car.dir < 0)
            {
                x = this.width - x;
            }
            car.g.setAttribute("transform", `translate(${x.toFixed(1)},0)`);
        }
    }
}

// ---------------------------------------------------------------------------
// HELPERS
// ---------------------------------------------------------------------------

/** Returns the floors from low to high. */
function rangeOf(low, high)
{
    const out = [];
    for (let f = low; f <= high; f++)
    {
        out.push(f);
    }
    return out;
}

/** Returns a value held between 0 and 1. */
function clamp(v)
{
    return Math.max(0, Math.min(1, v));
}

/** Returns which light a room has: warm, soft white, or cool for a hospital. */
function roomTint(theme, f, k)
{
    if (theme === "hospital")
    {
        return (f + k) % 3 === 0 ? "soft" : "cool";
    }
    return (f * 5 + k) % 4 === 1 ? "soft" : "warm";
}

