// contract.js: reads the class's shared format in the browser: any student's config JSON and requests CSV.
//
// The same rules as sim/contract_io.py: the keys of the class format (contract/), contract rules 1 to 7,
// and plain-words errors that name the place, so a classmate's file either runs or says what is wrong.
// Not run on its own: web/live/app.js and tools/live_parity.mjs import it.

// ---------------------------------------------------------------------------
// CONSTANTS
// ---------------------------------------------------------------------------

const REQUESTS_HEADER = "request_id,time_s,src,dst";   // the first line of requests.csv (contract §8)
const BUILDING_TYPES = ["office", "residential", "hotel", "hospital", "mixed"]; // contract BuildingMetadata
const MAX_RANGE_FLOORS = 1000;      // a floor range longer than this is surely a typo
const ID_BYTES = 31;                // the longest id the allocator takes, UTF-8 bytes (BUILD_SPEC 8.3 V7)
const CSV_TIME = /^\d+(\.\d+)?([eE][+-]?\d+)?$/;  // seconds, 0 or more
const CSV_FLOOR = /^-?\d+$/;        // a whole floor number

// ---------------------------------------------------------------------------
// PUBLIC
// ---------------------------------------------------------------------------

export class ContractError extends Error {}

/**
 * Returns our record of a parsed class config (SimulationConfig), after every check.
 * obj: the parsed JSON. Throws ContractError in plain words, naming the key.
 * The record keeps `raw`, the object as read, which is what the allocator is sent.
 */
export function parseConfig(obj)
{
    const root = object(obj, "the config", ["seed", "building"], []);
    const seed = whole(root.seed, "seed");
    const b = object(root.building, "building", ["name", "floors", "elevators"], ["address", "metadata"]);
    const name = text(b.name, "building.name", true);
    if ("address" in b)
    {
        text(b.address, "building.address");
    }
    const floors = parseFloors(b.floors, "building.floors");
    let lobby = null;
    let type = null;
    let notes = "";
    if ("metadata" in b)
    {
        const meta = object(b.metadata, "building.metadata", [], ["building_type", "lobby_floor", "occupants", "timezone", "notes"]);
        if ("building_type" in meta)
        {
            if (!BUILDING_TYPES.includes(meta.building_type))
            {
                fail(`building.metadata.building_type must be one of: ${BUILDING_TYPES.join(", ")}`);
            }
            type = meta.building_type;
        }
        if ("occupants" in meta)
        {
            whole(meta.occupants, "building.metadata.occupants", 0);
        }
        for (const key of ["timezone", "notes"])
        {
            if (key in meta)
            {
                text(meta[key], `building.metadata.${key}`);
            }
        }
        notes = meta.notes ?? "";
        if ("lobby_floor" in meta)
        {
            lobby = whole(meta.lobby_floor, "building.metadata.lobby_floor");
            if (!floors.includes(lobby))
            {
                fail(`building.metadata.lobby_floor ${lobby} is not a floor of the building (contract rule 7)`);
            }
        }
    }
    const items = list(b.elevators, "building.elevators");
    if (items.length === 0)
    {
        fail("building.elevators must hold at least one elevator");
    }
    const elevators = [];
    items.forEach((item, index) =>
    {
        const e = parseElevator(item, `building.elevators[${index}]`, floors);
        if (elevators.some((x) => x.id === e.id))
        {
            fail(`building.elevators[${index}].id: the id "${e.id}" is used twice (contract rule 1)`);
        }
        elevators.push(e);
    });
    return { seed, name, floors, lobby, type, notes, elevators, raw: JSON.parse(JSON.stringify(root)) };
}

/**
 * Returns the requests of a requests.csv text, in file order, after every check.
 * csvText: the file's text. config: the building. fileName: for the messages. Throws ContractError.
 */
export function parseRequests(csvText, config, fileName = "requests.csv")
{
    const lines = csvText.replace(/^﻿/, "").split(/\r?\n/);
    if (lines[0] !== REQUESTS_HEADER)
    {
        fail(`${fileName}: the first line must be exactly ${REQUESTS_HEADER}`);
    }
    const out = [];
    const seen = new Set();
    for (let i = 1; i < lines.length; i++)
    {
        if (lines[i].trim() === "")
        {
            continue;
        }
        const where = `${fileName} line ${i + 1}`;
        const cells = splitCsv(lines[i]);
        if (cells.length !== 4)
        {
            fail(`${where}: a row must have exactly 4 cells: ${REQUESTS_HEADER}`);
        }
        const [id, time, src, dst] = cells;
        if (id === "")
        {
            fail(`${where}: request_id must not be empty`);
        }
        if (new TextEncoder().encode(id).length > ID_BYTES - 4)
        {
            fail(`${where}: request_id "${id}" is too long (at most ${ID_BYTES - 4} bytes)`);
        }
        if (!CSV_TIME.test(time) || !isFinite(parseFloat(time)))
        {
            fail(`${where}: time_s must be a number of seconds, 0 or more, like 3.10; found "${time}"`);
        }
        for (const [key, cell] of [["src", src], ["dst", dst]])
        {
            if (!CSV_FLOOR.test(cell))
            {
                fail(`${where}: ${key} must be a whole floor number; found "${cell}"`);
            }
        }
        const r = { requestId: id, timeS: parseFloat(time), src: parseInt(src, 10), dst: parseInt(dst, 10) };
        if (seen.has(id))
        {
            fail(`${where}: request_id "${id}" is used twice`);
        }
        if (out.length > 0 && r.timeS < out[out.length - 1].timeS)
        {
            fail(`${where}: time_s goes back; the rows must be sorted by time_s`);
        }
        checkRule6(r, config, where);
        seen.add(id);
        out.push(r);
    }
    return out;
}

/** Checks contract rule 6 for one request; throws ContractError. where: what the message names first. */
export function checkRule6(r, config, where)
{
    if (r.src === r.dst)
    {
        fail(`${where}: src and dst are the same floor, ${r.src} (contract rule 6)`);
    }
    if (!config.elevators.some((e) => e.floorSet.has(r.src) && e.floorSet.has(r.dst)))
    {
        fail(`${where}: no elevator stops at both src ${r.src} and dst ${r.dst} (contract rule 6)`);
    }
}

/** Returns a requests.csv text for a list of requests. */
export function requestsCsv(requests)
{
    const lines = [REQUESTS_HEADER];
    for (const r of requests)
    {
        lines.push(`${r.requestId},${r.timeS},${r.src},${r.dst}`);
    }
    return lines.join("\n") + "\n";
}

// ---------------------------------------------------------------------------
// HELPERS
// ---------------------------------------------------------------------------

/** Throws a ContractError with a message. */
function fail(message)
{
    throw new ContractError(message);
}

/** Returns one elevator record, with contract rules 2, 3 and 5 checked. */
function parseElevator(value, where, buildingFloors)
{
    const keys = ["id", "floors", "initial_floor", "max_weight_kg", "max_persons", "door_open_s", "door_close_s",
        "max_speed_floors_per_s", "acceleration_floors_per_s2", "boarding_time_s"];
    const o = object(value, where, keys, []);
    const id = text(o.id, `${where}.id`, true);
    if (new TextEncoder().encode(id).length > ID_BYTES)
    {
        fail(`${where}.id "${id}" is too long (at most ${ID_BYTES} bytes)`);
    }
    const floors = parseFloors(o.floors, `${where}.floors`);
    for (const f of floors)
    {
        if (!buildingFloors.includes(f))
        {
            fail(`${where}.floors: floor ${f} is not a floor of the building (contract rule 2)`);
        }
    }
    const initialFloor = whole(o.initial_floor, `${where}.initial_floor`);
    if (!floors.includes(initialFloor))
    {
        fail(`${where}.initial_floor ${initialFloor} is not one of this elevator's floors (contract rule 3)`);
    }
    const bt = object(o.boarding_time_s, `${where}.boarding_time_s`, ["mean", "std", "min"], []);
    const mean = number(bt.mean, `${where}.boarding_time_s.mean`, true);
    const least = number(bt.min, `${where}.boarding_time_s.min`);
    if (least > mean)
    {
        fail(`${where}.boarding_time_s: min must not be above mean (contract rule 5)`);
    }
    return {
        id,
        floors,
        floorSet: new Set(floors),
        initialFloor,
        maxWeightKg: number(o.max_weight_kg, `${where}.max_weight_kg`, true),
        maxPersons: whole(o.max_persons, `${where}.max_persons`, 1),
        doorOpen: number(o.door_open_s, `${where}.door_open_s`),
        doorClose: number(o.door_close_s, `${where}.door_close_s`),
        vMax: number(o.max_speed_floors_per_s, `${where}.max_speed_floors_per_s`, true),
        accel: number(o.acceleration_floors_per_s2, `${where}.acceleration_floors_per_s2`, true),
        boardingMean: mean,
        boardingStd: number(bt.std, `${where}.boarding_time_s.std`),
        boardingMin: least,
    };
}

/** Returns the floors of a contract Floors value, sorted: a range {min, max} or an array. */
function parseFloors(value, where)
{
    if (Array.isArray(value))
    {
        const floors = value.map((f, i) => whole(f, `${where}[${i}]`));
        if (floors.length === 0)
        {
            fail(`${where} must hold at least one floor`);
        }
        if (new Set(floors).size !== floors.length)
        {
            fail(`${where} holds the same floor twice`);
        }
        return floors.sort((a, b) => a - b);
    }
    const span = object(value, where, ["min", "max"], []);
    const low = whole(span.min, `${where}.min`);
    const high = whole(span.max, `${where}.max`);
    if (high < low)
    {
        fail(`${where}: max must not be below min (contract rule 4)`);
    }
    if (high - low >= MAX_RANGE_FLOORS)
    {
        fail(`${where}: a range of more than ${MAX_RANGE_FLOORS} floors is not supported`);
    }
    const floors = [];
    for (let f = low; f <= high; f++)
    {
        floors.push(f);
    }
    return floors;
}

/** Returns an object after checking its keys: every required one there, no unknown one. */
function object(value, where, required, optional)
{
    if (value === null || typeof value !== "object" || Array.isArray(value))
    {
        fail(`${where} must be an object`);
    }
    for (const key of required)
    {
        if (!(key in value))
        {
            fail(`${where} is missing "${key}"`);
        }
    }
    for (const key of Object.keys(value))
    {
        if (!required.includes(key) && !optional.includes(key))
        {
            fail(`${where} has a key the class format does not know: "${key}"`);
        }
    }
    return value;
}

/** Returns a list, or throws. */
function list(value, where)
{
    if (!Array.isArray(value))
    {
        fail(`${where} must be a list`);
    }
    return value;
}

/** Returns a whole number, at least `low` when given, or throws. */
function whole(value, where, low = null)
{
    if (typeof value !== "number" || !Number.isInteger(value))
    {
        fail(`${where} must be a whole number`);
    }
    if (low !== null && value < low)
    {
        fail(`${where} must be ${low} or more`);
    }
    return value;
}

/** Returns a finite number, 0 or more (above 0 when asked), or throws. */
function number(value, where, aboveZero = false)
{
    if (typeof value !== "number" || !isFinite(value))
    {
        fail(`${where} must be a number`);
    }
    if (aboveZero ? value <= 0 : value < 0)
    {
        fail(`${where} must be ${aboveZero ? "above 0" : "0 or more"}`);
    }
    return value;
}

/** Returns a text, non-empty when asked, or throws. */
function text(value, where, nonEmpty = false)
{
    if (typeof value !== "string")
    {
        fail(`${where} must be text`);
    }
    if (nonEmpty && value === "")
    {
        fail(`${where} must not be empty`);
    }
    return value;
}

/** Returns the cells of one CSV line, quotes handled. */
function splitCsv(line)
{
    const cells = [];
    let cell = "";
    let quoted = false;
    for (let i = 0; i < line.length; i++)
    {
        const c = line[i];
        if (quoted)
        {
            if (c === '"' && line[i + 1] === '"')
            {
                cell += '"';
                i++;
            }
            else if (c === '"')
            {
                quoted = false;
            }
            else
            {
                cell += c;
            }
        }
        else if (c === '"')
        {
            quoted = true;
        }
        else if (c === ",")
        {
            cells.push(cell);
            cell = "";
        }
        else
        {
            cell += c;
        }
    }
    cells.push(cell);
    return cells;
}
