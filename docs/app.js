// Opens the encrypted files in the browser. The key never leaves this page.
const RAW = "https://raw.githubusercontent.com/dmymat/heat-pump/";
const DEMO_KEY = "ZGVtby1kZW1vLWRlbW8tZGVtby1kZW1vLWRlbW8tMDA";
const $ = id => document.getElementById(id);
const S = { key: null, demo: false, live: null, index: null, days: new Map(), shown: null };

// ---- encrypted files ---------------------------------------------------------
const b64 = s => Uint8Array.from(atob(s.replace(/-/g, "+").replace(/_/g, "/")), c => c.charCodeAt(0));
class WrongKey extends Error {}

async function importKey(text) {
  if (/^[\w-]{43}$/.test(text)) {            // a long random key; anything else is a password (heatpump/box.py does the same)
    const raw = Uint8Array.from(atob(text.replace(/-/g, "+").replace(/_/g, "/") + "="), c => c.charCodeAt(0));
    return crypto.subtle.importKey("raw", raw, "AES-GCM", false, ["decrypt"]);
  }
  const utf8 = new TextEncoder(), pw = await crypto.subtle.importKey("raw", utf8.encode(text), "PBKDF2", false, ["deriveKey"]);
  return crypto.subtle.deriveKey({ name: "PBKDF2", hash: "SHA-256", salt: utf8.encode("heat-pump"), iterations: 600000 }, pw,
    { name: "AES-GCM", length: 256 }, false, ["decrypt"]);
}

async function load(name) {
  const branch = name === "live" ? "live/" : "data/";
  const r = await fetch(S.demo ? `demo/${name}.enc` : `${RAW}${branch}${name}.enc`, { cache: "no-cache" });
  if (r.status === 404) return null;
  if (!r.ok) throw Error(`GitHub відповів ${r.status}`);
  const buf = await r.arrayBuffer();
  let plain;
  try {
    plain = await crypto.subtle.decrypt({ name: "AES-GCM", iv: buf.slice(3, 15), additionalData: new TextEncoder().encode(name) },
      S.key, buf.slice(15));
  } catch { throw new WrongKey(); }
  const n = new DataView(plain).getUint32(0);
  return new Response(new Blob([plain.slice(4, 4 + n)]).stream().pipeThrough(new DecompressionStream("gzip"))).json();
}

// ---- small helpers -------------------------------------------------------------
function el(tag, attrs = {}, ...kids) {
  const svg = ["svg", "path", "line", "text", "rect", "circle", "g"].includes(tag);
  const e = svg ? document.createElementNS("http://www.w3.org/2000/svg", tag) : document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) k.startsWith("on") ? e.addEventListener(k.slice(2), v) : e.setAttribute(k, v);
  e.append(...kids.filter(k => k != null));
  return e;
}
const num = (v, d = 1) => v == null ? "–" : v.toLocaleString("uk", { maximumFractionDigits: d });
const value = (v, unit) => v == null ? "–" : unit === "0/1" ? (v ? "так" : "ні") : `${typeof v === "number" ? num(v, 2) : v} ${unit}`;
const when = (t, o) => new Date(t * 1000).toLocaleString("uk", { timeZone: S.live.tz, ...o });
const HM = { hour: "2-digit", minute: "2-digit" }, DM = { day: "numeric", month: "short" };
const dayName = d => new Date(d + "T12:00Z").toLocaleDateString("uk", { ...DM, timeZone: "UTC" });
function span(min) {
  if (min < 60) return `${Math.round(min)} хв`;
  const h = Math.floor(min / 60), m = Math.round(min % 60);
  return h < 48 ? `${h} год${m ? ` ${m} хв` : ""}` : `${Math.round(h / 24)} дн`;
}
function table(head, rows, cls = "") {
  return el("table", { class: cls }, el("thead", {}, el("tr", {}, ...head.map(h => el("th", { scope: "col" }, h)))),
    el("tbody", {}, ...rows.map(r => el("tr", {}, ...r.map(c => el("td", {}, String(c)))))));
}
function ticks(lo, hi, n) {
  const raw = (hi - lo) / n || 1, p = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 5, 10].map(k => k * p).find(k => k >= raw);
  const out = [];
  for (let v = Math.floor(lo / step) * step; v < hi + step * 0.999; v += step) out.push(+v.toFixed(6));
  return out;
}

// ---- charts ----------------------------------------------------------------------
const drawn = new Set();
new ResizeObserver(() => drawn.forEach(d => d.isConnected ? d.draw() : drawn.delete(d))).observe(document.body);

function frame(title, legend) {
  const box = el("div", { class: "chart" }, el("h3", {}, title));
  if (legend.length > 1) box.append(el("div", { class: "legend" }, ...legend.map(l => el("span", {}, el("i", { class: l.cls + (l.line ? " line" : "") }), l.label))));
  const svg = el("svg", { tabindex: "0", role: "img", "aria-label": title }), tip = el("div", { class: "tip" });
  tip.hidden = true;
  box.append(svg, tip);
  box.svg = svg;
  box.tip = (x, W, title, rows) => {
    tip.replaceChildren(el("strong", {}, title), ...rows.map(r => el("div", {}, el("i", { class: r.cls }), r.label, el("b", {}, r.text))));
    tip.hidden = false;
    const a = svg.getBoundingClientRect(), b = box.getBoundingClientRect(), left = a.left - b.left + x, w = tip.offsetWidth;
    tip.style.left = `${x + w + 14 > W ? Math.max(0, left - w - 14) : left + 12}px`;
    tip.style.top = `${a.top - b.top + 4}px`;
  };
  box.untip = () => { tip.hidden = true; };
  drawn.add(box);
  return box;
}

function axisY(svg, ys, y, L, W, unit) {
  for (const v of ys) svg.append(el("line", { class: "grid", x1: L, x2: W, y1: y(v), y2: y(v) }), el("text", { x: L - 6, y: y(v) + 4, "text-anchor": "end" }, num(v)));
  svg.append(el("text", { x: 0, y: 10 }, unit));
}

// series: [{label, cls, v}], t: unix seconds, off: [[from, to], ...] shaded as "controller was off"
function lineChart(title, unit, t, series, off, digits = 1) {
  series = series.filter(s => s.v && s.v.some(x => x != null));
  const legend = series.map(s => ({ ...s, line: true }));
  if (off.length) legend.push({ cls: "off", label: "немає даних" });
  const box = frame(`${title}${unit ? `, ${unit}` : ""}`, legend), svg = box.svg;
  if (!series.length || t.length < 2) { box.append(el("p", { class: "dim" }, "За цей період даних немає.")); svg.remove(); box.draw = () => {}; return box; }
  const all = series.flatMap(s => s.v).filter(x => x != null);
  let lo = all.reduce((a, b) => Math.min(a, b)), hi = all.reduce((a, b) => Math.max(a, b));
  if (lo >= 0 && lo < hi * 0.5) lo = 0;
  if (hi - lo < 1) hi = lo + 1;
  const ys = ticks(lo, hi, 4), t0 = t[0], t1 = t.at(-1);
  box.draw = () => {
    const W = svg.clientWidth, H = 210, L = 40, T = 18, B = 22;
    if (!W) return;
    svg.setAttribute("height", H);
    svg.replaceChildren();
    const x = v => L + (v - t0) / (t1 - t0) * (W - L), y = v => T + (ys.at(-1) - v) / (ys.at(-1) - ys[0]) * (H - T - B);
    for (const [a, b] of off) {
      const p = Math.max(x(a), L), q = Math.min(x(b), W);
      if (q > p) svg.append(el("rect", { class: "off fill", x: p, y: T, width: q - p, height: H - T - B }));
    }
    axisY(svg, ys, y, L, W, "");
    const hours = (t1 - t0) / 3600, every = [1, 3, 6, 12, 24].find(h => hours / h * 52 < W - L) || 24;
    for (let h = Math.ceil(t0 / 3600) * 3600; h <= t1; h += 3600) {
      const hour = +when(h, { hour: "2-digit", hourCycle: "h23" });
      if (hour % every || x(h) > W - 16 || x(h) < L + 14) continue;
      svg.append(el("text", { x: x(h), y: H - 5, "text-anchor": "middle" }, hour ? when(h, HM) : when(h, DM)));
    }
    for (const s of series) {
      let d = "", pen = false;
      s.v.forEach((v, i) => {
        if (v == null) { pen = false; return; }
        if (i && t[i] - t[i - 1] > 300) pen = false;
        d += `${pen ? "L" : "M"}${x(t[i]).toFixed(1)} ${y(v).toFixed(1)}`;
        pen = true;
      });
      svg.append(el("path", { class: `ln ${s.cls}`, d }));
    }
    const cross = el("g"), hit = el("rect", { class: "hit", x: L, y: 0, width: W - L, height: H });
    svg.append(cross, hit);
    let at = -1;
    const show = i => {
      at = Math.max(0, Math.min(t.length - 1, i));
      const X = x(t[at]);
      cross.replaceChildren(el("line", { class: "cross", x1: X, x2: X, y1: T, y2: H - B }),
        ...series.filter(s => s.v[at] != null).map(s => el("circle", { class: s.cls, cx: X, cy: y(s.v[at]), r: 5 })));
      box.tip(X, W, when(t[at], { ...DM, ...HM }), series.map(s => ({ cls: `${s.cls} line`, label: s.label, text: `${num(s.v[at], digits)} ${unit}` })));
    };
    const hide = () => { cross.replaceChildren(); box.untip(); };
    hit.onpointermove = hit.onpointerdown = e => {
      const want = t0 + (e.clientX - svg.getBoundingClientRect().left - L) / (W - L) * (t1 - t0);
      let a = 0, b = t.length - 1;
      while (b - a > 1) { const m = a + b >> 1; t[m] < want ? a = m : b = m; }
      show(want - t[a] < t[b] - want ? a : b);
    };
    hit.onpointerleave = svg.onblur = hide;
    svg.onkeydown = e => {
      const step = { ArrowLeft: -10, ArrowRight: 10 }[e.key];
      if (step) { e.preventDefault(); show(at < 0 ? t.length - 1 : at + step); }
    };
  };
  return box;
}

function barChart(title, unit, days, series, digits = 1) {
  const box = frame(`${title}${unit ? `, ${unit}` : ""}`, series), svg = box.svg;
  const ys = ticks(0, Math.max(1, ...series.flatMap(s => days.map(d => d[s.key] ?? 0))), 4);
  box.draw = () => {
    const W = svg.clientWidth, H = 210, L = 40, T = 18, B = 22;
    if (!W) return;
    svg.setAttribute("height", H);
    svg.replaceChildren();
    const slot = (W - L) / days.length, y = v => T + (ys.at(-1) - v) / ys.at(-1) * (H - T - B);
    const w = Math.max(1, Math.min(22, (slot * 0.7 - 2) / series.length)), base = y(0);
    axisY(svg, ys, y, L, W, "");
    const every = Math.ceil(56 / slot);
    let at = -1;
    const show = i => {
      at = Math.max(0, Math.min(days.length - 1, i));
      box.tip(L + slot * (at + 0.5), W, dayName(days[at].day), series.map(s => ({ cls: s.cls, label: s.label, text: `${num(days[at][s.key], digits)} ${unit}` })));
    };
    days.forEach((d, i) => {
      const x0 = L + slot * (i + 0.5) - (w * series.length + 2 * (series.length - 1)) / 2;
      series.forEach((s, j) => {
        const v = d[s.key], x = x0 + j * (w + 2), top = y(v ?? 0), r = Math.min(4, w / 2, base - top);
        if (v) svg.append(el("path", { class: `fill ${s.cls}`, d: `M${x} ${base}V${top + r}Q${x} ${top} ${x + r} ${top}H${x + w - r}Q${x + w} ${top} ${x + w} ${top + r}V${base}Z` }));
      });
      if ((days.length - 1 - i) % every === 0) svg.append(el("text", { x: L + slot * (i + 0.5), y: H - 5, "text-anchor": "middle" }, dayName(d.day)));
      const hit = el("rect", { class: "hit", x: L + slot * i, y: 0, width: slot, height: H });
      hit.onpointerenter = hit.onpointerdown = () => show(i);
      svg.append(hit);
    });
    svg.onpointerleave = svg.onblur = box.untip;
    svg.onkeydown = e => {
      const step = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
      if (step) { e.preventDefault(); show(at < 0 ? days.length - 1 : at + step); }
    };
  };
  return box;
}

// One dot is one day: temperature outside against electricity used.
function dotChart(title, days) {
  const box = frame(`${title}: кожна крапка це день, кВт·год`, [{ cls: "s1", label: "день" }]), svg = box.svg;
  if (days.length < 2) { box.append(el("p", { class: "dim" }, "Потрібно хоча б два повні дні.")); svg.remove(); box.draw = () => {}; return box; }
  const temps = days.map(cold), xs = ticks(Math.min(...temps) - 0.5, Math.max(...temps) + 0.5, 6), ys = ticks(0, Math.max(1, ...days.map(d => d.kwh_in)), 4);
  const line = trend(days);
  box.draw = () => {
    const W = svg.clientWidth, H = 230, L = 40, T = 18, B = 40, R = 12;
    if (!W) return;
    svg.setAttribute("height", H);
    svg.replaceChildren();
    const x = v => L + (v - xs[0]) / (xs.at(-1) - xs[0]) * (W - L - R), y = v => T + (ys.at(-1) - v) / ys.at(-1) * (H - T - B);
    axisY(svg, ys, y, L, W, "");
    for (const v of xs) svg.append(el("text", { x: x(v), y: H - B + 17, "text-anchor": "middle" }, `${num(v)}°`));
    svg.append(el("text", { x: L + (W - L) / 2, y: H - 4, "text-anchor": "middle" }, "середня температура надворі"));
    if (line) { const a = Math.min(...temps), b = Math.max(...temps); svg.append(el("line", { class: "cross", x1: x(a), y1: y(line.at(a)), x2: x(b), y2: y(line.at(b)) })); }
    const dots = days.map(d => el("circle", { class: "s1", cx: x(cold(d)), cy: y(d.kwh_in), r: 5 }));
    svg.append(...dots);
    let at = -1;
    const show = i => {
      dots[at]?.setAttribute("r", 5);
      at = Math.max(0, Math.min(days.length - 1, i));
      dots[at].setAttribute("r", 7);
      const d = days[at];
      box.tip(x(cold(d)), W, dayName(d.day), [{ cls: "s1", label: "струм", text: `${num(d.kwh_in)} кВт·год` }, { cls: "s1", label: "надворі", text: `${num(cold(d))}°` },
        ...(d.wind_avg != null ? [{ cls: "s1", label: "вітер", text: `${num(d.wind_avg)} м/с` }] : [])]);
    };
    const hide = () => { dots[at]?.setAttribute("r", 5); box.untip(); };
    const hit = el("rect", { class: "hit", x: L, y: 0, width: W - L, height: H });
    svg.append(hit);
    hit.onpointermove = hit.onpointerdown = e => {
      const r = svg.getBoundingClientRect(), far = d => Math.hypot(x(cold(d)) - e.clientX + r.left, y(d.kwh_in) - e.clientY + r.top);
      show(days.reduce((best, d, i) => far(d) < far(days[best]) ? i : best, 0));
    };
    hit.onpointerleave = svg.onblur = hide;
    svg.onkeydown = e => {
      const step = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
      if (step) { e.preventDefault(); show(at < 0 ? days.length - 1 : at + step); }
    };
  };
  return box;
}

// ---- page ------------------------------------------------------------------------
const EVENTS = { pump_error: "Помилка помпи", pump_offline: "Помпа не відповідала", short_cycling: "Часті пуски компресора",
  backup_heater: "Працював резервний тен", controller_off: "Контролер був вимкнений", internet_off: "Не було інтернету" };
const REASON = { planned: "планове перезавантаження", power: "зникло живлення або зависання", service: "зупинилася програма" };

function render() {
  const { live } = S, r = live.latest, ev = live.events;
  $("state").textContent = live.headline;
  $("story").textContent = live.story;
  const age = (Date.now() / 1000 - live.now) / 60;
  $("fresh").textContent = `Оновлено ${when(live.now, { ...DM, ...HM })}`;
  $("demonote").hidden = !S.demo;
  $("leave").textContent = S.demo ? "Ввести ключ" : "Забути ключ";
  const alerts = ev.filter(e => !e.end).map(e => `${EVENTS[e.kind] || e.kind}${e.detail ? `: ${e.detail}` : ""}, з ${when(e.start, { ...DM, ...HM })}`);
  if (age > 60 && !S.demo) alerts.unshift(`Контролер мовчить уже ${span(age)}: немає живлення або інтернету`);
  $("alerts").replaceChildren(...alerts.map(a => el("p", { class: "alert" }, a)));

  const tile = (label, v, unit, note, d = 1) => el("div", { class: "tile" }, el("span", {}, label), el("b", {}, v == null ? "–" : `${num(v, d)}${unit}`), el("span", {}, note));
  $("tiles").replaceChildren(
    tile("Вода в трубах", r.water_out, "°", `задано ${num(r.zone1_target)}°, повертається ${num(r.water_in)}°`),
    tile("Бойлер", r.tank_temp, "°", `задано ${num(r.dhw_target)}°`),
    tile("Надворі", r.outdoor_temp, "°", `сьогодні від ${num(live.day.outdoor_min)}° до ${num(live.day.outdoor_max)}°`),
    ...(r.wx_temp != null ? [tile("Погода", r.wx_temp, "°", `вітер ${num(r.wx_wind)} м/с, сонце ${num(r.wx_sun, 0)} Вт/м²`)] : []),
    tile("Бере струму", r.power_in, " кВт", `сьогодні ${num(live.day.kwh_in)} кВт·год`, 2),
    tile("Вигода сьогодні", live.day.cop, "", `COP, тепла ${num(live.day.kwh_out)} кВт·год`),
    tile("Запусків сьогодні", live.day.starts, "", `компресор працював ${span(live.day.comp_min)}`));

  const sel = $("period"), keep = sel.value;
  sel.replaceChildren(el("option", { value: "" }, "останні 48 годин"),
    ...(S.index?.days || []).slice().reverse().map(d => el("option", { value: d.day }, dayName(d.day))));
  sel.value = [...sel.options].some(o => o.value === keep) ? keep : "";
  renderDays();
  renderEvents(ev);
  renderAll(r);
  return renderPeriod();
}

async function renderPeriod() {
  const day = $("period").value;
  let part = { ...S.live.recent, events: S.live.events };
  if (day) {
    if (!S.days.has(day)) S.days.set(day, await load(`days/${day}`));
    part = S.days.get(day);
    if (!part) throw Error("Файл цього дня не знайдено.");
    if ($("period").value !== day) return;
  }
  S.shown = part;
  const { t, v } = part;
  const off = part.events.filter(e => ["controller_off", "pump_offline"].includes(e.kind)).map(e => [e.start, e.end || Date.now() / 1000])
    .filter(([a, b]) => t.length && b > t[0] && a < t.at(-1));
  $("charts").replaceChildren(
    lineChart("Вода", "°C", t, [{ cls: "s1", label: "у труби", v: v.water_out }, { cls: "s2", label: "повертається", v: v.water_in },
      { cls: "s3", label: "задана", v: v.zone1_target }, { cls: "s4", label: "бойлер", v: v.tank_temp }], off),
    lineChart("Повітря", "°C", t, [{ cls: "s1", label: "надворі", v: v.outdoor_temp }, { cls: "s2", label: "кімната, пульт", v: v.ta_room },
      { cls: "s3", label: "біля контролера", v: v.room_temp }, ...(v.wx_temp ? [{ cls: "s4", label: "погода", v: v.wx_temp }] : [])], off),
    ...(v.wx_temp ? [lineChart("Вітер", "м/с", t, [{ cls: "s1", label: "вітер", v: v.wx_wind || [] }, { cls: "s2", label: "пориви", v: v.wx_gust || [] }], off),
      lineChart("Сонце", "Вт/м²", t, [{ cls: "s1", label: "сонце", v: v.wx_sun || [] }], off, 0)] : []),
    lineChart("Потужність", "кВт", t, [{ cls: "s1", label: "бере струму", v: v.power_in }, { cls: "s2", label: "дає тепла", v: v.heat_kw }], off, 2),
    lineChart("Частота компресора", "Гц", t, [{ cls: "s1", label: "компресор", v: v.comp_hz }], off, 0));
  const any = $("any"), keep = any.value, fields = S.live.fields.filter(f => v[f.key]);
  any.replaceChildren(...fields.map(f => el("option", { value: f.key }, f.label)));
  any.value = fields.some(f => f.key === keep) ? keep : fields.some(f => f.key === "press_high") ? "press_high" : fields[0]?.key;
  S.off = off;
  renderAny();
  const cols = ["outdoor_temp", "water_out", "water_in", "tank_temp", "power_in", "heat_kw", "comp_hz"];
  const hours = new Map();
  t.forEach((x, i) => { const h = Math.floor(x / 3600) * 3600; if (!hours.has(h)) hours.set(h, []); hours.get(h).push(i); });
  const mean = (k, idx) => { const a = idx.map(i => v[k]?.[i]).filter(x => x != null); return a.length ? num(a.reduce((p, q) => p + q) / a.length) : "–"; };
  $("hourly").querySelector(".scroll").replaceChildren(table(["Година", "Надворі, °C", "У труби, °C", "Повертається, °C", "Бойлер, °C", "Струм, кВт", "Тепло, кВт", "Компресор, Гц"],
    [...hours].reverse().map(([h, idx]) => [when(h, { ...DM, ...HM }), ...cols.map(k => mean(k, idx))])));
  drawn.forEach(d => d.draw());
}

function renderAny() {
  const f = S.live.fields.find(x => x.key === $("any").value);
  if (!f) return;
  const box = lineChart(f.label, f.unit, S.shown.t, [{ cls: "s1", label: f.label, v: S.shown.v[f.key] }], S.off, 2);
  $("anychart").replaceChildren(box);
  box.draw();
}

function renderDays() {
  const days = (S.index?.days || []).slice(-60);
  $("hints").replaceChildren(); $("daily").replaceChildren(); $("daytable").replaceChildren();
  if (!days.length) { $("daily").append(el("p", { class: "dim" }, "Перший повний день зʼявиться після півночі.")); return; }
  const tips = hints(days.slice(-7));
  $("hints").append(el("ul", {}, ...tips.map(x => el("li", {}, x))));
  $("daily").append(
    barChart("Струм і тепло", "кВт·год", days, [{ key: "kwh_in", cls: "s1", label: "взяла струму" }, { key: "kwh_out", cls: "s2", label: "дала тепла" }]),
    barChart("Вигода (COP): скільки тепла дає 1 кВт·год струму", "", days, [{ key: "cop", cls: "s1", label: "вигода" }], 2),
    dotChart("Скільки струму треба в холод", days.filter(d => cold(d) != null && d.kwh_in)));
  $("daytable").append(table(["День", "Надворі, °C", "Струм, кВт·год", "Тепло, кВт·год", "Вигода (COP)", "Вітер, м/с", "Сонце, кВт·год/м²", "Опади, мм", "Вода в трубах, °C", "Запуски", "Робота", "Гаряча вода", "Тен", "Без звʼязку"],
    days.slice().reverse().map(d => [dayName(d.day), num(cold(d)), num(d.kwh_in), num(d.kwh_out), num(d.cop, 2), num(d.wind_avg), num(d.sun_kwh_m2, 2), num(d.precip_mm), num(d.supply_avg), d.starts,
      span(d.comp_min), span(d.dhw_min), d.ibh_min ? span(d.ibh_min) : "–", d.off_min + d.pump_off_min ? span(d.off_min + d.pump_off_min) : "–"])));
}

// Plain statements from the last week. Limits are rules of thumb, not measurements of this house.
function hints(week) {
  const sum = k => week.reduce((a, d) => a + (d[k] || 0), 0), avg = k => { const a = week.filter(d => d[k] != null); return a.length ? a.reduce((p, d) => p + d[k], 0) / a.length : null; };
  const out = [], used = sum("kwh_in"), made = sum("kwh_out"), n = week.length, gain = Math.round(made / used * 10) / 10;
  if (used >= 1) out.push(`За останні дні (${n}) помпа взяла ${num(used, 0)} кВт·год струму й дала ${num(made, 0)} кВт·год тепла. Вигода ${num(gain)}: ${gain >= 3 ? "добре" : gain >= 2 ? "нормально для морозу, у теплу погоду має бути більше" : "слабо, варто шукати причину"}.`);
  const supply = avg("supply_avg"), out_t = avg("outdoor_avg"), starts = sum("starts") / n;
  if (supply > 40 && out_t > -5) out.push(`Вода в трубах у середньому ${num(supply)}° при ${num(out_t)}° надворі. Для теплої підлоги це забагато. Кожен градус менше дає приблизно 2–3 % економії, якщо в кімнатах лишається тепло.`);
  if (starts > 20) out.push(`Компресор стартує в середньому ${num(starts, 0)} разів на день. Часті короткі запуски зношують його й марнують струм. Допомагає прохолодніша вода в трубах.`);
  if (sum("ibh_min") > 0) out.push(`Резервний тен працював ${span(sum("ibh_min"))}. Він бере втричі більше струму на те саме тепло.`);
  if (S.live.latest.dhw_target > 50) out.push(`Бойлер налаштований на ${S.live.latest.dhw_target}°. Вода вище 50° гріється помітно дорожче.`);
  const line = trend((S.index?.days || []).slice(-60).filter(d => cold(d) != null && d.kwh_in));
  if (line && line.k < -0.05) out.push(`Коли надворі холодніше на 1°, помпа бере за день приблизно на ${num(-line.k)} кВт·год більше.`);
  const off = sum("off_min") + sum("pump_off_min");
  if (off > 10) out.push(`Без даних було ${span(off)}, тому підсумки цих днів занижені.`);
  return out;
}

// Average outdoor temperature of a day: the weather service if it was on, otherwise the sensor of the pump.
function cold(d) { return d.wx_avg ?? d.outdoor_avg; }

// Straight line through (temperature, kWh a day); only when there are enough different days to mean something.
function trend(days) {
  const n = days.length, xs = days.map(cold), ys = days.map(d => d.kwh_in);
  if (n < 7 || Math.max(...xs) - Math.min(...xs) < 4) return null;
  const mx = xs.reduce((a, b) => a + b) / n, my = ys.reduce((a, b) => a + b) / n;
  const k = xs.reduce((a, x, i) => a + (x - mx) * (ys[i] - my), 0) / xs.reduce((a, x) => a + (x - mx) ** 2, 0);
  return { k, at: x => my + k * (x - mx) };
}

function renderEvents(ev) {
  if (!ev.length) { $("events").replaceChildren(el("p", { class: "dim" }, "Подій не було.")); return; }
  $("events").replaceChildren(table(["Початок", "Тривалість", "Що сталося"], ev.map(e => [when(e.start, { ...DM, ...HM }),
    e.end ? span((e.end - e.start) / 60) : "триває", (EVENTS[e.kind] || e.kind) + (e.detail ? `: ${REASON[e.detail] || e.detail}` : "")]), "left"));
}

function renderAll(r) {
  const groups = Object.groupBy ? Object.groupBy(S.live.fields, f => f.group) : S.live.fields.reduce((a, f) => ((a[f.group] ??= []).push(f), a), {});
  $("all").replaceChildren(...Object.entries(groups).map(([g, fs]) => el("div", {}, el("h3", {}, g),
    el("table", {}, el("tbody", {}, ...fs.map(f => el("tr", {}, el("td", {}, f.label), el("td", {}, value(r[f.key], f.unit)))))))));
}

function save(name, type, text) {
  const a = el("a", { href: URL.createObjectURL(new Blob([text], { type })), download: name });
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

// ---- start -------------------------------------------------------------------------
async function enter(text, demo) {
  S.demo = demo;
  S.key = await importKey(text.trim());
  S.days.clear();
  const live = await load("live");
  if (!live) throw Error("Контролер ще нічого не опублікував.");
  S.live = live;
  S.index = await load("index");
  $("gate").hidden = true;
  $("app").hidden = false;
  await render();
}

function gate(msg = "") {
  $("app").hidden = true;
  $("gate").hidden = false;
  $("gatemsg").textContent = msg;
}

const explain = e => e instanceof WrongKey ? "Ключ не підходить." : e instanceof TypeError ? "Немає звʼязку з GitHub." : e.message;

async function start() {
  const hash = location.hash;
  if (hash.startsWith("#k=")) {
    localStorage.setItem("hp-key", hash.slice(3));
    history.replaceState(null, "", location.pathname);   // keep the key out of the address bar
  }
  const demo = hash === "#demo", key = demo ? DEMO_KEY : localStorage.getItem("hp-key");
  if (!key) return gate();
  try { await enter(key, demo); } catch (e) {
    if (e instanceof WrongKey) localStorage.removeItem("hp-key");
    gate(explain(e));
  }
}

$("keyform").onsubmit = async e => {
  e.preventDefault();
  const v = $("key").value.trim();
  try { await enter(v, false); localStorage.setItem("hp-key", v); $("key").value = ""; } catch (x) { gate(explain(x)); }
};
$("leave").onclick = () => { if (!S.demo) localStorage.removeItem("hp-key"); history.replaceState(null, "", location.pathname); location.reload(); };
$("period").onchange = () => renderPeriod().catch(e => { $("charts").replaceChildren(el("p", { class: "alert" }, explain(e))); });
$("any").onchange = renderAny;
$("csv").onclick = () => {
  const { t, v } = S.shown, keys = Object.keys(v);
  save(`pump-${$("period").value || "48h"}.csv`, "text/csv", [["time", ...keys].join(","),
    ...t.map((x, i) => [new Date(x * 1000).toISOString(), ...keys.map(k => v[k][i] ?? "")].join(","))].join("\n"));
};
$("json").onclick = async e => {
  const b = e.currentTarget, list = S.index?.days || [];
  b.disabled = true;
  try {
    const days = {};
    for (const [i, d] of list.entries()) {
      $("dlmsg").textContent = `Завантажую ${i + 1} з ${list.length}…`;
      days[d.day] = S.days.get(d.day) || await load(`days/${d.day}`);
    }
    save("pump-all.json", "application/json", JSON.stringify({ about: "Midea/Kaisai air-to-water heat pump log. fields: meaning of every key. days: per-day columns (t = unix seconds, v = values) with daily summary, events and raw protocol frames. live: last 48 hours.", fields: S.live.fields, days, live: S.live }));
    $("dlmsg").textContent = "Готово.";
  } catch (x) { $("dlmsg").textContent = explain(x); }
  b.disabled = false;
};
addEventListener("hashchange", start);
setInterval(async () => {
  if (S.demo || !S.live || document.hidden) return;
  try { const l = await load("live"); if (l && l.now !== S.live.now) { S.live = l; S.index = await load("index"); await render(); } } catch { /* try again in 5 minutes */ }
}, 300000);
start();
