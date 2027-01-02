// What the server puts in the page. A: names for the addresses used here, GROUPS: [title,
// addresses] for every group, INFO: title, name in the manual and explanation by address. All
// come from registers.py
const { POLL_MS, STALE_S, A, GROUPS, INFO, READ_ONCE } = JSON.parse(document.getElementById("config").textContent);
const ELSEWHERE = ["Week program", "Unit", "Filter"];   // Groups with a place of their own on the page
const DAYS    = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const $ = id => document.getElementById(id);
const el = (tag, props = {}, ...children) => {
    const e = Object.assign(document.createElement(tag), props);
    e.append(...children);
    return e;
};

let regs = {};
let coeff = null;    // Heat recovery in %, null when it can't be calculated
let utcOffset = 0;   // Of the server, in minutes
const rows = {};

const raw = a => regs[a]?.raw ?? null;
const number = r => r.value.toFixed(r.scale > 1 ? 1 : 0);
const unit = r => ["-", "val"].includes(r.unit) ? "" : r.unit === "°C" || r.unit === "%" ? r.unit : " " + r.unit;
const show = a => raw(a) === null ? "–" : number(regs[a]) + unit(regs[a]);

// What the value means, e.g. "summer mode", empty when there is nothing to explain.
// Some values are a sum, e.g. of all alarms that are on
const parts = a => Object.entries(INFO[a].bits ?? {}).filter(([bit]) => raw(a) & bit).map(([, text]) => text);
const meaning = a => INFO[a].values?.[raw(a)] ?? parts(a).join(", ");
const capital = text => text.charAt(0).toUpperCase() + text.slice(1);
const meaningOr = (a, other) => capital(meaning(a)) || (raw(a) === null ? "–" : other ?? String(raw(a)));

const fill = (id, facts) => $(id).replaceChildren(...facts.map(([k, v]) =>
    el("div", {}, el("dt", { textContent: k }), el("dd", { textContent: v }))));

// How wrong the unit's clock is, e.g. "about 1 h 5 min behind", empty when it is right.
// Compared with the time of the reading, in the time zone of the server. The unit gives no
// seconds, so the difference varies by a minute. Rounding to 5 minutes, and a lower limit for
// removing the warning than for showing it, keep it from changing all the time
let clockWrong = false;
function clockError() {
    const [minute, hour, day, month, year] = [A.clock_minute, A.clock_hour, A.clock_day, A.clock_month, A.clock_year].map(raw);
    if ([minute, hour, day, month, year].includes(null)) return "";
    const off = Math.round((Date.UTC(2000 + year, month - 1, day, hour, minute) - new Date(regs[A.clock_minute].timestamp)) / 60000) - utcOffset;
    clockWrong = Math.abs(off) >= (clockWrong ? 3 : 5);
    if (!clockWrong) return "";
    const size = Math.round(Math.abs(off) / 5) * 5, hours = Math.floor(size / 60), minutes = size % 60;
    const text = hours >= 48 ? `${Math.round(hours / 24)} days` : [hours && `${hours} h`, minutes && `${minutes} min`].filter(Boolean).join(" ");
    return `about ${text} ${off > 0 ? "ahead" : "behind"}`;
}

// One register tells if the rotor is turning, like the wheel in the picture. The other tells why, 0 is normal
function rotor() {
    const turning = ["Not rotating", "Rotating"][raw(A.rotor_turning)] ?? "–";
    const state = raw(A.rotor_state) ? meaning(A.rotor_state) || `state ${raw(A.rotor_state)}` : "";
    return state ? `${turning}, ${state}` : turning;
}

// What is wrong with the humidity, empty when nothing is. The unit tells if the sensor
// gives valid data, 0 is no
function humidityFault() {
    if (raw(A.humidity_valid) === 0) return "The humidity is not valid";
    return raw(A.humidity) !== null && (raw(A.humidity) < 1 || raw(A.humidity) > 100) ? `Humidity can't be ${show(A.humidity)}` : "";
}

// When the values were read, and whether they make sense. Uses the server's clock, so
// that a phone with the wrong time doesn't matter.
const when = date => date.toLocaleString("sv-SE");   // 2026-02-03 14:05:10
function check(now) {
    const problems = [], old = [], missing = [];
    let oldest = null;
    for (const a in regs) {
        if (READ_ONCE.includes(Number(a))) continue;
        if (regs[a].timestamp === null) { missing.push(a); continue; }
        const read = new Date(regs[a].timestamp);
        if (!oldest || read < oldest) oldest = read;
        if (now - read > STALE_S * 1000) old.push(a);
    }
    const list = addrs => addrs.slice(0, 5).join(", ") + (addrs.length > 5 ? ` and ${addrs.length - 5} more` : "");
    if (missing.length) problems.push(`Not read yet: register ${list(missing)}`);
    if (old.length) problems.push(`Old values: register ${list(old)}`);
    for (const [a, name] of [[A.supply_air, "Supply air"], [A.extract_air, "Extract air"], [A.outdoor_air, "Outdoor air"]])
        if (raw(a) !== null && (regs[a].value <= -40 || regs[a].value > 60)) problems.push(`${name} can't be ${show(a)}`);
    if (humidityFault()) problems.push(humidityFault());
    if (raw(A.sensor_fault)) problems.push("The unit reports a faulty temperature sensor");

    $("read_time").textContent = oldest ? when(oldest) : "–";
    $("page_time").textContent = when(now);
    $("verdict").textContent = problems.length ? "Check the values" : "The values look right";
    $("verdict").className = problems.length ? "bad" : "";

    // A wrong clock doesn't make the values wrong
    $("checks").className = problems.length ? "" : "warn";
    const clock = clockError();
    if (clock) problems.push(`The unit's clock is ${clock}`);
    $("checks").hidden = !problems.length;
    const text = problems.join(". ");
    if ($("checks").textContent !== text) $("checks").textContent = text;
}

// An error stays until its time is up or the same register is saved, so that "Saved" for one
// register can't hide that another one failed
const errors = new Map();
function toast(addr, text, bad = false) {
    const t = $("toast");
    errors.delete(Number(addr));
    if (bad) errors.set(Number(addr), text);
    t.className = errors.size ? "bad" : "";
    t.textContent = errors.size ? [...errors.values()].join(". ") : text;
    t.hidden = false;
    if (!bad && errors.size) return;
    clearTimeout(toast.timer);
    toast.timer = setTimeout(() => { t.hidden = true; errors.clear(); }, bad ? 7000 : 2500);
}

function ask(dialog) {
    return new Promise(resolve => {
        dialog.returnValue = "";
        dialog.addEventListener("close", () => resolve(dialog.returnValue === "ok"), { once: true });
        dialog.showModal();
    });
}

// Not a submit button, or Enter in the token field would press it
$("token_cancel").onclick = () => $("token_dialog").close();

// Give up when there is no answer, e.g. without Wi-Fi. The server answers a write within 10 s
const timeLimit = () => AbortSignal.timeout?.(15000);

// One write at a time, the server only lets a few wait
let lastWrite = Promise.resolve();
const write = (addr, value) => lastWrite = lastWrite.catch(() => {}).then(() => writeNow(addr, value));

const WRITTEN = { [A.fan_mode]: "Fan mode", [A.set_point]: "Set temperature", [A.humidity_set_point]: "Set humidity",
                  [A.filter_days]: "Filter change" };
for (const speed of ["low", "normal", "high"]) {
    WRITTEN[A["supply_speed_" + speed]] = "Supply fan";
    WRITTEN[A["extract_speed_" + speed]] = "Extract fan";
}
async function writeNow(addr, value) {
    const send = () => fetch(`/write/${addr}`, {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-API-Token": localStorage.getItem("apiToken") ?? sessionStorage.getItem("apiToken") ?? "" },
        body: JSON.stringify({ value }),
        signal: timeLimit()
    });
    try {
        let res = await send();
        while (res.status === 401) {
            $("token").value = "";
            if (!await ask($("token_dialog"))) return false;
            // Header values are limited to latin-1
            const token = $("token").value.trim().replace(/[^\x20-\x7e\xa0-\xff]/g, "");
            localStorage.removeItem("apiToken");
            ($("remember").checked ? localStorage : sessionStorage).setItem("apiToken", token);
            res = await send();
            if (res.status === 401) toast(addr, "Wrong API token", true);
        }
        if (!res.ok) throw new Error((await res.json().catch(() => ({}))).error ?? `HTTP ${res.status}`);
        toast(addr, "Saved");
        return true;
    } catch (e) {
        toast(addr, `${WRITTEN[addr] ?? INFO[addr].title} not saved: ${e.name === "TimeoutError" ? "no answer from the server" : e.message}`, true);
        return false;
    } finally {
        await load();
    }
}

async function busy(buttons, action) {
    buttons.forEach(b => b.disabled = true);
    try { return await action(); } finally { buttons.forEach(b => b.disabled = false); }
}

// Controls
// Without Auto, it needs sensors that this unit does not have
const modeButtons = Object.values(INFO[A.fan_mode].values).slice(0, 4).map(capital).map((name, value) => {
    const b = el("button", { type: "button", textContent: name });
    b.onclick = async () => {
        if (value === 0 && !await ask($("off_dialog"))) return;
        busy(modeButtons, () => write(A.fan_mode, value));
    };
    return b;
});
$("modes").append(...modeButtons);

// Plus and minus for a register. Quick clicks are collected into one write
function stepper(id, address, next, text) {
    const buttons = [$(id + "_down"), $(id + "_up")];
    let target = null, wanted = null, timer;
    const step = direction => {
        target ??= address();
        // The fan mode changed since the first click, save that one first
        if (target !== address()) return;
        const r = regs[target];
        if (!r || r.raw === null) return target = null;
        wanted = Math.min(r.max, Math.max(r.min, next(wanted ?? r.raw, direction)));
        show();
        clearTimeout(timer);
        timer = setTimeout(async () => {
            await busy(buttons, () => write(target, wanted));
            target = wanted = null;
            render();
        }, 900);
    };
    const show = () => {
        const a = address();
        const value = a === target ? wanted ?? raw(a) : raw(a), r = regs[a];
        $(id).textContent = text(value, a);
        // The scale around the knob is three quarters of a circle, from the lowest to the highest allowed value
        const part = value === null || !r ? 0 : Math.min(1, Math.max(0, (value - r.min) / (r.max - r.min)));
        $(id + "_scale").setAttribute("stroke-dasharray", `${75 * part} 100`);
        $(id + "_scale").style.visibility = part > 0 ? "visible" : "hidden";
    };
    buttons.forEach((b, i) => b.onclick = () => step(i ? 1 : -1));
    return show;
}

// The fans have their own speeds for low, normal and high. The buttons change the active one
const fanSpeed = fan => () => A[`${fan}_speed_${["", "low", "normal", "high"][raw(A.fan_mode)]}`] ?? null;
const nextPercent = (from, direction) => from + direction;
const percent = (value, a) => value === null ? "–" : value + unit(regs[a]);
const showSteppers = [
    stepper("sp", () => A.set_point, (from, direction) => from + direction * (raw(A.set_point_step) > 0 ? raw(A.set_point_step) : 10),
        value => value === null ? "–" : (value / regs[A.set_point].scale).toFixed(1) + "°C"),
    // The manual gives no unit for it, so the API doesn't either
    stepper("rh", () => A.humidity_set_point, nextPercent, value => value === null ? "–" : value + "%"),
    stepper("supply_speed", fanSpeed("supply"), nextPercent, percent),
    stepper("extract_speed", fanSpeed("extract"), nextPercent, percent)
];

$("filter_changed").onclick = async () => {
    if (await ask($("filter_dialog"))) busy([$("filter_changed")], () => write(A.filter_days, 0));
};

// Register list, built once so that typing isn't disturbed by updates
function buildRows() {
    for (const [title, addrs] of GROUPS) {
        if (ELSEWHERE.includes(title)) continue;
        const box = el("details", {}, el("summary", { textContent: title }));
        for (const a of addrs) {
            const r = regs[a];
            const means = el("span", { className: "means muted" }), figure = el("span", { className: "num" });
            // Shown when pointing at the name, and below it after a click, as phones can't point
            const { title, manual, info } = INFO[a];
            const about = el("div", { className: "about muted", id: `about_${a}`, hidden: true },
                el("div", { textContent: info }),
                el("div", { textContent: `Manual: ${manual}, register ${a + 1}` }),
                el("div", { textContent: `API: ${r.name.trim()}` }));
            const name = el("button", { className: "name", type: "button", textContent: title,
                                        title: [...about.children].map(line => line.textContent).join("\n") });
            name.setAttribute("aria-expanded", false);
            name.setAttribute("aria-controls", about.id);
            name.onclick = () => name.setAttribute("aria-expanded", !(about.hidden = !about.hidden));
            const row = el("div", { className: "reg" },
                el("span", { className: "muted num", textContent: a }), name, el("span", { className: "val" }, means, figure));
            if (r.rw === "RW" && r.min < r.max) {
                const range = `${r.min / r.scale} to ${r.max / r.scale}`;
                const input = el("input", { type: "text", inputMode: "decimal", placeholder: range.replace(" to ", "…"), title: range });
                input.setAttribute("aria-label", `New value for ${title}, ${range}`);
                const button = el("button", { textContent: "Write" });
                const form = el("form", {}, input, button);
                form.onsubmit = async ev => {
                    ev.preventDefault();
                    const n = Number(input.value.trim().replace(",", "."));
                    if (input.value.trim() === "" || Number.isNaN(n)) return toast(a, "Enter a number", true);
                    const scaled = n * r.scale;
                    if (Math.abs(scaled - Math.round(scaled)) > 1e-6)
                        return toast(a, r.scale > 1 ? "Use at most one decimal" : "Enter a whole number", true);
                    const value = Math.round(scaled);
                    if (value < r.min || value > r.max || (value - r.min) % r.step)
                        return toast(a, `Allowed: ${range}${unit(r)}` + (r.step > 1 ? ` in steps of ${r.step / r.scale}` : ""), true);
                    if (await busy([button], () => write(a, value))) input.value = "";
                };
                row.append(form);
            }
            row.append(about);
            rows[a] = { row, means, figure };
            box.append(row);
        }
        $("groups").append(box);
    }
}

function render() {
    if (!Object.keys(rows).length) buildRows();
    for (const a in rows) {
        // Only the first part of a sum, all of them are shown when pointing at it
        const more = parts(a).length - 1;
        rows[a].means.textContent = more > 0 ? `${parts(a)[0]} +${more}` : meaning(a);
        rows[a].means.title = meaning(a);
        rows[a].figure.textContent = show(a);
        rows[a].row.title = regs[a].timestamp ? `Raw ${regs[a].raw}, read ${new Date(regs[a].timestamp).toLocaleString()}` : "Not read yet";
    }

    $("t_extract").textContent = show(A.extract_air);
    $("t_outdoor").textContent = show(A.outdoor_air);
    $("t_supply").textContent = show(A.supply_air);
    showSteppers.forEach(show => show());
    // Both in the picture and on the knobs
    for (const e of document.querySelectorAll(".supply_rpm")) e.textContent = show(A.supply_rpm);
    for (const e of document.querySelectorAll(".extract_rpm")) e.textContent = show(A.extract_rpm);
    // Off and auto have no speed of their own, and the limits are only right for speeds in %
    $("fans").hidden = ![1, 2, 3].includes(raw(A.fan_mode)) || raw(A.fan_control) !== 1;
    modeButtons.forEach((b, i) => b.setAttribute("aria-pressed", raw(A.fan_mode) === i));
    $("air").classList.toggle("turning", raw(A.rotor_turning) === 1);
    for (const id of ["duct_in", "fan_in"]) $(id).classList.toggle("flowing", raw(A.supply_rpm) > 0);
    for (const id of ["duct_out", "fan_out"]) $(id).classList.toggle("flowing", raw(A.extract_rpm) > 0);
    $("motor").textContent = meaningOr(A.rotor_turning);

    $("coeff").textContent = coeff === null ? "–" : Math.round(coeff) + "%";
    const arc = Math.min(100, Math.max(0, coeff ?? 0));
    $("level").setAttribute("stroke-dasharray", `${arc} 100`);
    $("level").style.visibility = arc > 0 ? "visible" : "hidden";

    $("rh_output").textContent = `output ${show(A.humidity_output)}`;
    $("humidity_value").textContent = show(A.humidity);
    $("humidity_label").textContent = raw(A.humidity_valid) === 0 ? "humidity, not valid" : "humidity";
    $("humidity").classList.toggle("bad", humidityFault() !== "");

    const facts = [
        ["Heater output", show(A.heater_output)], ["Rotor", rotor()],
        ["Defrosting", meaningOr(A.defrosting)]
    ];
    fill("facts", facts);

    const clock = [A.clock_minute, A.clock_hour, A.clock_day, A.clock_month, A.clock_year, A.clock_weekday].map(raw);
    const [minute, hour, day, month, year, weekday] = clock;
    const two = n => String(n).padStart(2, "0");
    const wrong = clockError();
    const time = a => raw(a) === null || raw(a + 1) === null ? "–" : `${two(raw(a))}:${two(raw(a + 1))}`;
    $("week_mode").textContent = `${meaningOr(A.week_active)}. Fan mode ${meaningOr(A.week_mode_on)} during the periods, ${meaningOr(A.week_mode_off)} otherwise.`;
    // Each day has two periods of four registers: start hour and minute, end hour and minute
    $("week").replaceChildren(...DAYS.map((_, day) => el("tr", {}, el("th", { textContent: day + 1 }),
        ...[0, 4].map(i => A.week_times + day * 8 + i).map(a => el("td", { textContent: `${time(a)} – ${time(a + 2)}` })))));
    const version = [A.version_high, A.version_middle, A.version_low].map(raw);
    fill("unit", [
        ["Model", meaningOr(A.model, `Type ${raw(A.model)}`)],
        ["Software", version.includes(null) ? "–" : version.join(".")],
        ["Clock", clock.includes(null) ? "–" : `${DAYS[weekday] ?? ""} ${2000 + year}\u2011${two(month)}\u2011${two(day)} ${two(hour)}:${two(minute)}${wrong && ` (${wrong})`}`]
    ]);

    const months = raw(A.filter_months), days = raw(A.filter_days);
    const left = months > 0 && days !== null ? Math.round(months * 365 / 12 - days) : null;
    const amount = n => `${n} day${n === 1 ? "" : "s"}`;
    $("filter").textContent = left === null ? "–" : left > 0 ? `Change in about ${amount(left)}` : "Time to change";
    $("filter_age").textContent = days === null ? "" : `Last changed ${amount(days)} ago`;

}

// Alarms in the unit. "No alarms" is only shown when all three registers are fresh and 0
function showAlarms(now) {
    const addrs = [A.alarms, A.alarm_relay, A.alarms_detailed];
    // alarms_detailed has the same alarms, but tells which temperature sensor it is
    const details = parts(A.alarms_detailed), sensors = details.some(name => name.endsWith("sensor") && name !== "humidity sensor");
    const names = new Set([...parts(A.alarms).filter(name => !(name === "temperature sensor" && sensors)), ...details].map(capital));
    const active = addrs.some(a => raw(a));
    const fresh = addrs.every(a => raw(a) !== null && now - new Date(regs[a].timestamp) <= STALE_S * 1000);

    $("alarm_state").className = active ? "bad" : fresh ? "ok" : "unknown";
    $("alarm_state").textContent = active ? "Alarm" : fresh ? "No alarms" : "Alarms unknown";
    $("alarms").hidden = !active;
    const text = `Alarm in the unit: ${[...names].join(", ") || `unknown (${addrs.map(a => `${a}: ${raw(a) ?? "–"}`).join(", ")})`}`;
    if ($("alarms").textContent !== text) $("alarms").textContent = text;
}

let lastRead = null;   // When the server last got an answer from the unit
function setStatus(ok, text) {
    // With a fault the time is shown at once, otherwise only when asked for
    if (!ok && lastRead) text += `, last read ${when(lastRead)}`;
    $("status").classList.toggle("ok", ok);
    $("status").classList.toggle("bad", !ok);
    for (const id of ["status_text", "status_news"])
        if ($(id).textContent !== text) $(id).textContent = text;
    document.body.classList.toggle("offline", !ok);
}

let loads = 0, newest = 0;
async function load() {
    const id = ++loads;
    // A late answer, or a late error, must not replace a newer one
    const late = () => id < newest || (newest = id, false);
    try {
        let now = new Date();
        const [r, h, c] = await Promise.all(["/registers", "/health", "/heat_coeff"].map(async url => {
            const res = await fetch(url, { signal: timeLimit() });
            if (!res.ok) throw new Error(res.status);
            if (res.headers.has("Date")) now = new Date(res.headers.get("Date"));
            return res.json();
        }));
        if (late()) return;
        regs = r;
        coeff = c.heat_coeff_in_p;
        utcOffset = h.utc_offset_min;
        render();
        check(now);
        showAlarms(now);
        const age = h.last_read_age_s;
        // The age is in whole seconds, so the time can differ by a second although it is the same reading
        const read = age === null ? null : new Date(now - age * 1000);
        if (!read || !lastRead || Math.abs(read - lastRead) > 2000) lastRead = read;
        if (age === null) setStatus(false, "No contact with the unit yet");
        else if (age > STALE_S) setStatus(false, "No contact with the unit");
        else setStatus(true, "Online");
    } catch {
        if (late()) return;
        setStatus(false, "Server not reachable");
        $("verdict").textContent = "Not updated";
        if ($("alarm_state").className === "ok") {
            $("alarm_state").className = "unknown";
            $("alarm_state").textContent = "Alarms unknown";
        }
        $("verdict").className = "bad";
    }
}

// The times are shown when pointing at the status, or after pressing it
const showTimes = open => {
    $("status").classList.toggle("open", open);
    $("status_button").setAttribute("aria-expanded", open);
};
$("status_button").onclick = () => showTimes($("status_button").getAttribute("aria-expanded") !== "true");
document.addEventListener("click", event => { if (!$("status").contains(event.target)) showTimes(false); });
document.addEventListener("keydown", event => { if (event.key === "Escape") showTimes(false); });

// Light or dark. The same as the device has is not saved, then the page follows the device again
const deviceDark = matchMedia("(prefers-color-scheme: dark)");
const isDark = () => (document.documentElement.style.colorScheme || (deviceDark.matches ? "dark" : "light")) === "dark";
const showDark = () => $("dark").setAttribute("aria-pressed", isDark());
$("dark").onclick = () => {
    const dark = !isDark(), chosen = dark === deviceDark.matches ? "" : dark ? "dark" : "light";
    document.documentElement.style.colorScheme = chosen;
    try { chosen ? localStorage.setItem("colours", chosen) : localStorage.removeItem("colours"); } catch { }
    showDark();
};
deviceDark.addEventListener("change", showDark);
showDark();

load();
setInterval(load, POLL_MS);
// Browsers slow down pages in the background, so update at once when this one is shown again
document.addEventListener("visibilitychange", () => { if (!document.hidden) load(); });
