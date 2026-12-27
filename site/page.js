"use strict";
const $ = (id) => document.getElementById(id);
const whole = new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 });
const share = (v) => `${Math.round(v * 100)}%`;
const longDay = (d) => new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "long", year: "numeric", timeZone: "UTC" }).format(new Date(`${d}T00:00Z`));
const shortDay = (d) => new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" }).format(new Date(`${d}T00:00Z`));
const spent = (s) => (s < 60 ? `${Math.max(1, Math.round(s))} s` : `${Math.round(s / 60)} min`);
const many = (n) => (n >= 1e9 ? `${(n / 1e9).toFixed(1)} billion` : n >= 1e6 ? `${(n / 1e6).toFixed(1)} million` : whole.format(n));
const NARROW = matchMedia("(max-width: 820px)"); // as in style.css
const SVG = "http://www.w3.org/2000/svg";

function add(parent, tag, attributes = {}, text) {
  const e = parent.namespaceURI === SVG ? document.createElementNS(SVG, tag) : document.createElement(tag);
  for (const [k, v] of Object.entries(attributes)) e.setAttribute(k, v);
  if (text !== undefined) e.textContent = text;
  parent.append(e);
  return e;
}

const weekday = (d) => new Intl.DateTimeFormat("en-GB", { weekday: "long", day: "numeric", month: "long", timeZone: "UTC" }).format(new Date(`${d}T00:00Z`));
const daysSince = (d) => Math.floor((Date.now() - new Date(`${d}T00:00Z`)) / 864e5);
const score2 = (v) => (v === null || v === undefined ? "–" : v.toFixed(2));
const millimetres = (v) => (typeof v === "number" ? `${whole.format(v)} mm` : "–");
const percent = (v) => (v === null || v === undefined ? "–" : share(v));
const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
const NAMES = { "random forest, small leaves": "Random Forest (fine)", "random forest, large leaves": "Random Forest (coarse)", "xgboost, shallow": "XGBoost (shallow)", "xgboost, deep": "XGBoost (deep)" };
const called = (name) => NAMES[name] ?? `${name[0].toUpperCase()}${name.slice(1)}`;
const plural = (n, one, more = `${one}s`) => `${whole.format(n)} ${n === 1 ? one : more}`;

// A group of buttons of which one is chosen. The arrow keys move between them.
function choice(box, options, chosen, act) {
  box.replaceChildren();
  options.forEach(([value, label]) => {
    add(box, "button", { type: "button", role: "radio", "data-value": value }, label).addEventListener("click", () => act(value));
  });
  box.onkeydown = (e) => {
    const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key];
    if (!step) return;
    e.preventDefault();
    const all = [...box.children], next = all[(all.indexOf(document.activeElement) + step + all.length) % all.length];
    next.focus();
    next.click();
  };
  mark(box, chosen);
}
function mark(box, chosen) {
  for (const b of box.children) {
    const on = b.dataset.value === String(chosen);
    b.setAttribute("aria-checked", on);
    b.tabIndex = on ? 0 : -1;
  }
}

function counters(box, pairs) {
  box.replaceChildren();
  for (const [name, value] of pairs) {
    const group = add(box, "div");
    add(group, "dt", {}, name);
    add(group, "dd", {}, value);
  }
}

function bars(box, names, values, widest) {
  if (!box.children.length) {
    for (const name of names) {
      const li = add(box, "li");
      add(li, "span", {}, name);
      add(li, "i");
      add(li, "b");
    }
  }
  names.forEach((name, i) => {
    const n = values(name), li = box.children[i];
    li.children[1].style.width = `${widest ? (n / widest) * 100 : 0}%`;
    li.children[2].textContent = whole.format(n);
  });
}

// District borders and names over a map of this view.
function borders(svg, { width, height, districts }) {
  svg.replaceChildren();
  svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
  for (const d of districts) add(svg, "path", { d: d.path });
  const size = (width / (svg.parentNode.clientWidth || width)) * (NARROW.matches ? 11 : 14);
  for (const d of districts) {
    if (d.x > 0 && d.x < width && d.y > size && d.y < height - size) add(svg, "text", { x: d.x, y: d.y, "font-size": size }, d.name);
  }
}

function start(run) {
  const total = (districts, k) => Object.values(districts).reduce((a, d) => a + d[k], 0);
  const all = run.passes.map((p) => ({ ...p, buildings: total(p.districts, "buildings"), km: total(p.districts, "road_km"), flooded: p.hectares.flooded }));
  const passes = run.shown.map((day) => all.find((p) => p.day === day));
  const names = Object.keys(all[0].districts).map((d) => [d, Math.max(...all.map((p) => p.districts[d].buildings))])
    .sort((a, b) => b[1] - a[1]).slice(0, 6).map(([n]) => n);
  const views = Object.keys(run.views);
  let view = views[0];

  const labels = { north: "Northern plain", state: "All of Kelantan" };
  const drawn = []; // what has to be drawn again when the view or the width changes
  for (const box of document.querySelectorAll(".views")) {
    if (views.length > 1) choice(box, views.map((v) => [v, labels[v]]), view, look);
    else box.hidden = true;
  }
  function look(at) {
    view = at;
    document.querySelectorAll(".views").forEach((box) => mark(box, view));
    drawn.forEach((draw) => draw());
  }

  $("all").hidden = false;
  today(run, names, () => view, drawn);
  record(run);
  risk(run, () => view, drawn);
  replay(run, passes, all, names, () => view, drawn);
  models(run);
  rest(run, all);
  look(view);
  // The parts of the page were hidden until now, so a link to one of them has to be followed again.
  if (location.hash) document.querySelector(location.hash)?.scrollIntoView();
  let width = innerWidth;
  addEventListener("resize", () => { if (innerWidth !== width) { width = innerWidth; drawn.forEach((draw) => draw()); } });
}

function today(run, names, view, drawn) {
  const made = run.forecast;
  if (!made) {
    $("target").textContent = "No forecast has been saved yet";
    $("leads").hidden = $("likely").hidden = true;
    $("today").querySelectorAll("h4:not(#target)").forEach((h) => { h.hidden = true; });
    drawn.push(() => ground($("today"), run, view()));
    return;
  }
  const leads = Object.keys(made.leads);
  const widest = Math.max(1, ...leads.flatMap((n) => Object.values(made.leads[n].districts).map((d) => d.buildings)));
  let lead = leads[0];
  choice($("leads"), leads.map((n) => [n, n === "1" ? "1 day" : `${n} days`]), lead, (n) => { lead = n; mark($("leads"), n); draw(); });
  function draw() {
    const its = made.leads[lead];
    ground($("today"), run, view());
    $("chance").src = `data/${view()}/forecast-${lead}.webp`;
    $("chance").alt = `Map of how likely flooding is on ${longDay(its.day)}`;
    $("target").textContent = weekday(its.day);
    const add = (k) => Object.values(its.districts).reduce((a, d) => a + d[k], 0);
    counters($("likely"), [
      ["Buildings likely to be reached", whole.format(add("buildings"))],
      ["Road likely to be reached", `${whole.format(add("road_km"))} km`],
      ["Hectares likely under water", whole.format(its.hectares)],
      ["Rain expected until then", `${whole.format(its.rain_mm)} mm`],
    ]);
    bars($("likely-districts"), names, (d) => its.districts[d].buildings, widest);
  }
  drawn.push(draw);
  const old = daysSince(made.issue_day), ended = made.issue_day.endsWith("-03-28"); // its third day is the last of March
  $("made").textContent = `Made on ${longDay(made.issue_day)}, from the newest rain forecast, rain that fell up to ${longDay(made.rain_until)} and the satellite pass of ${made.last_pass ? longDay(made.last_pass) : "an earlier monsoon"}. "Likely" means a chance of ${percent(made.model.limit)} or more. That limit was set on earlier monsoons, where it gave the best balance of floods found and false alarms.`;
  if (old > 1) {
    $("stale").hidden = false;
    $("stale").textContent = ended ? "This was the last forecast of the monsoon, which ends in March." : `This forecast is ${old} days old. A newer one could not be made.`;
  }
}

function ground(section, run, view) {
  section.querySelector(".ground").src = `data/${view}/land.webp`;
  borders(section.querySelector(".borders"), run.views[view]);
}

function record(run) {
  const first = Object.keys(run.views)[0];
  const scored = run.record.flatMap((r) => r.forecasts.map((f) => ({ ...f, day: r.day }))).reverse();
  const body = document.querySelector("#record-table tbody");
  for (const f of scored) {
    const tr = add(body, "tr");
    const cell = add(tr, "td", {}, f.picture ? undefined : shortDay(f.day));
    if (f.picture) add(cell, "button", { type: "button", class: "see", "aria-label": `Show the maps of ${longDay(f.day)}, made ${plural(f.lead, "day")} before` }, shortDay(f.day)).addEventListener("click", () => { pair(f); $("pair-title").scrollIntoView({ block: "nearest", behavior: calm ? "auto" : "smooth" }); });
    add(tr, "td", {}, f.lead === 1 ? "1 day before" : `${f.lead} days before`);
    const rule = f.same_as_last_pass;
    for (const v of [percent(f.found), percent(f.false_alarms), score2(f.hit), score2(rule && rule.hit), `${whole.format(f.buildings[0])}, ${whole.format(f.buildings[1])}`]) add(tr, "td", { class: "n" }, v);
  }
  $("record-table").hidden = $("record-note").hidden = !scored.length;
  $("record-says").textContent = scored.length
    ? `Every forecast is saved before the day comes and never changed. ${scored.length === 1 ? "One has" : `${scored.length} have`} been checked by a satellite pass so far. All of them are here, good or bad.`
    : "Every forecast is saved before the day comes and never changed. None has been checked yet: that happens when the next satellite pass arrives.";
  if (run.missed.length) $("record-says").textContent += ` On ${plural(run.missed.length, "day")} no forecast was made, the last time on ${longDay(run.missed.at(-1))}.`;

  const shown = scored.find((f) => f.picture), back = run.look_back, f = shown || back;
  document.querySelector("#record .pair").hidden = $("pair-title").hidden = !f;
  if (!f) return;
  document.querySelectorAll("#record .ground").forEach((i) => { i.src = `data/${first}/land.webp`; });
  pair(f);
  function pair(f) {
    $("said").src = shown ? `data/${first}/said-${f.day}-${f.lead}.webp` : `data/${first}/look-back-1.webp`;
    $("saw").src = `data/${first}/${f.day}.webp`;
    $("pair-title").textContent = shown ? `${f === shown ? "The latest one: " : ""}${longDay(f.day)}` : `A look back: ${longDay(f.day)}`;
    const result = `It found ${percent(f.found)} of the flood, and ${percent(f.false_alarms)} of the ground it marked as likely stayed dry.`;
    $("pair-says").textContent = shown
      ? `Made ${f.lead === 1 ? "the day" : `${f.lead} days`} before. ${result}`
      : `This is not a real forecast. It shows what a model that knew only the monsoons before 2026 would have said the day before the largest flood of 2026 so far. ${result}`;
  }
}

const listed = (names) => (names.length > 1 ? `${names.slice(0, -1).join(", ")} and ${names.at(-1)}` : `${names[0]}`);
function risk(run, view, drawn) {
  const r = run.risk;
  if (!r || !r.tests.length) return;
  const test = r.tests.at(-1), rules = ["where it flooded before", "lower land floods first", "where other very wet weeks flooded"];
  $("risk-test").hidden = false;
  const upper = (its) => its.caught.high + its.caught.moderate, part = test.ground.high + test.ground.moderate;
  const before = test.ranking["where it flooded before"];
  $("risk-result").textContent = `${r.shown ? "" : "A flood risk map was made too, but it failed its test, so it is not shown. "}Tested on monsoons it had never seen, high and moderate risk held ${share(upper(test))} of the flooded area. At least ${share(test.marks.caught.needed)} was needed.${before > test.ranking.map ? ` But where radar has a record, a simple rule still does better: "where it flooded before" ranks places at ${score2(before)}, the map at ${score2(test.ranking.map)}.` : ""}`;
  $("risk-says").textContent = `The model learned from the monsoons of ${listed(test.learned_from)} and was then tested once on ${listed(test.monsoons)}, which it had never seen: ${test.passes.length} satellite passes, each after a very wet week. The pass marks were set before the test. High and moderate risk had to hold at least ${share(test.marks.caught.needed)} of the flooded area, on ${share(part)} of the ground that radar can check: they held ${share(upper(test))}. And the map had to rank places better than the rule "lower land floods first": it scored ${score2(test.ranking.map)}, the rule ${score2(test.marks.ranking.needed)}.`;
  const rows = [...Object.keys(r.tested).filter((n) => !rules.includes(n)), "lower land floods first", "where it flooded before"].sort((a, b) => r.tested[a] - r.tested[b]);
  for (const name of rows) {
    const mine = name === r.chosen, tr = add($("risk-scores").tBodies[0], "tr", mine ? { class: "chosen" } : {});
    add(tr, "td", {}, `${rules.includes(name) ? "Rule: " : ""}${called(name)}${mine ? ", chosen" : ""}`);
    add(tr, "td", { class: "n" }, score2(r.tested[name]));
    add(tr, "td", { class: "n" }, score2(mine ? test.ranking.map : test.ranking[name]));
  }
  $("risk-note").textContent = `The ranking score says how well the places that flooded are at the top of the list, and 1 is perfect. "While choosing" leaves out one monsoon at a time. ${Object.entries(test.by_monsoon).map(([m, its]) => `In ${m} the map scored ${score2(its.ranking.map)} and held ${share(upper(its))} of the flooded area.`).join(" ")} Counting only water that Copernicus also calls flood, it scored ${score2(test.confirmed.ranking.map)}, the rule ${score2(test.confirmed.ranking["lower land floods first"])}.`;
  $("risk-honest").textContent = `Beating the rule "where it flooded before" was the first pass mark. It was changed when the model lost to it while choosing, before the final test. The model is kept because it also gives an estimate where trees and buildings hide past floods. Those estimates cannot be checked.`;
  if (!r.shown) return;

  $("risk").hidden = false;
  const all = r.stands.at_least_moderate, high = r.stands.high, sum = (part, k) => Object.values(part.districts).reduce((a, d) => a + d[k], 0);
  counters($("risk-counts"), [
    ["Buildings at high risk", whole.format(sum(high.all, "buildings"))],
    ["At high or moderate risk", whole.format(sum(all.all, "buildings"))],
    ["Hectares at high risk", whole.format(r.hectares.checked.high + r.hectares.unchecked.high)],
    ["Road at high or moderate risk", `${whole.format(sum(all.all, "road_km"))} km`],
  ]);
  const names = Object.keys(all.all.districts).sort((a, b) => all.all.districts[b].buildings - all.all.districts[a].buildings);
  bars($("risk-districts"), names.slice(0, 7), (d) => all.all.districts[d].buildings, all.all.districts[names[0]].buildings);
  $("risk-counted").textContent = `Within 20 metres of such ground. Only ${whole.format(sum(all.checked, "buildings"))} of these ${whole.format(sum(all.all, "buildings"))} are near ground that radar can check. The rest is an estimate, and buildings elsewhere can flood too.`;
  $("risk-rice").textContent = `${share(r.hectares.high_on_rice_land / r.hectares.checked.high)} of the high risk ground that radar can check is cropland, mostly rice. These fields do flood, but farmers also fill them, so their risk may be rated too high. High is the riskiest 10% of the ground that radar can check, moderate the next 20%.`;
  for (const n of names) {
    const tr = add($("risk-table").tBodies[0], "tr");
    add(tr, "td", {}, n);
    for (const v of [high.all, high.checked, all.all, all.checked]) add(tr, "td", { class: "n" }, whole.format(v.districts[n].buildings));
    add(tr, "td", { class: "n" }, whole.format(all.all.districts[n].road_km));
  }
  $("show-fields").addEventListener("change", (e) => { $("fields").hidden = $("fields-key").hidden = !e.target.checked; });
  drawn.push(() => {
    ground($("risk-map"), run, view());
    $("levels").src = `data/${view()}/risk.webp`;
    $("fields").src = `data/${view()}/fields.webp`;
  });
}

function replay(run, passes, all, names, view, drawn) {
  const years = [...new Set(all.map((p) => p.monsoon))], latest = years.at(-1);
  const largest = Object.fromEntries(years.map((y) => [y, all.filter((p) => p.monsoon === y).reduce((a, b) => (b.flooded > a.flooded ? b : a)).day]));
  const widest = Math.max(1, ...passes.flatMap((p) => Object.values(p.districts).map((d) => d.buildings)));
  const last = passes.length - 1;
  const HOLD = 3.2, FADE = 0.4; // seconds a pass is shown, and spent fading to its flood map
  let images = [], at = calm ? passes.findIndex((p) => p.day === run.peak) : 0;
  let playing = false, clock = 0, drawnAt = -1, before = 0;

  counters($("headline"), [
    ["satellite passes mapped", whole.format(all.length)],
    ["map cells judged and matched", many(all.reduce((a, p) => a + (p.hectares.flooded + p.hectares.dry) * 100, 0))],
    ["data sources", whole.format(document.querySelectorAll("#sources td:first-child").length)],
    [`monsoons, ${years[0]} to ${latest}`, whole.format(years.length)],
  ]);
  const peak = all.find((p) => p.day === run.peak);
  $("peak").textContent = `Watch each satellite pass go through the pipeline and appear on the map. The largest flood, on ${longDay(run.peak)}, covered ${whole.format(peak.flooded)} hectares and reached ${whole.format(peak.buildings)} buildings.`;

  function show() {
    const box = $("replay").querySelector(".picture");
    $("frames").replaceChildren();
    add($("frames"), "img", { src: `data/${view()}/land.webp`, alt: "" });
    images = passes.map((p) => add($("frames"), "img", { src: `data/${view()}/${p.day}.webp`, alt: "", style: "opacity:0" }));
    borders(box.querySelector(".borders"), run.views[view()]);
    wires();
    strip();
    drawnAt = -1;
    draw();
  }

  function fade(part) {
    images.forEach((img, i) => { img.style.opacity = i === at ? part : i === at - 1 && part < 1 ? 1 - part : 0; });
  }

  // When each part of the pass's trip happens, as shares of the time it is shown.
  const FLOW = [
    ["radar", "map", 0, .2], ["rain", "sedona", 0, .34], ["ground", "sedona", 0, .34],
    ["map", "reached", .22, .36], ["map", "sedona", .22, .34],
    ["sedona", "dataset", .36, .48], ["reached", "checker", .4, .8],
    ["dataset", "train", .5, .6, "ml"], ["train", "keep", .62, .68, "ml"], ["keep", "forecast", .7, .76, "ml"], ["forecast", "checker", .78, .86, "ml"],
    ["checker", "page", .88, .96],
  ].filter(([, , , , ml]) => run.model || !ml);
  const lit = { radar: 0, rain: 0, ground: 0 };
  for (const [, to, , end] of FLOW) lit[to] = Math.max(lit[to] ?? 0, end);
  const MAPPED = lit.map;
  const node = (n) => document.querySelector(`.node[data-n="${n}"]`);
  let arrows = [];
  document.body.classList.toggle("no-model", !run.model);

  function wires() {
    const svg = $("arrows"), box = $("flow").getBoundingClientRect();
    svg.replaceChildren();
    svg.setAttribute("viewBox", `0 0 ${box.width} ${box.height}`);
    const narrow = NARROW.matches;
    arrows = FLOW.map(([from, to, start, end, ml]) => {
      const a = node(from).getBoundingClientRect(), b = node(to).getBoundingClientRect();
      const mid = (r) => [r.left + r.width / 2 - box.left, r.top + r.height / 2 - box.top];
      const [ax, ay] = mid(a), [bx, by] = mid(b);
      const apart = Math.max(b.top - a.bottom, a.top - b.bottom);
      let d;
      if (narrow && apart > 40) { // more than one row away: through the gap between the columns
        const gap = box.width / 2, side = (r, x) => (x < gap ? r.right : r.left) - box.left;
        d = `M${side(a, ax)} ${ay}H${gap}V${by}H${side(b, bx)}`;
      } else if (b.left >= a.right - 1 && !(narrow && apart > 0)) {
        const x1 = a.right - box.left, x2 = b.left - box.left, bend = (x1 + x2) / 2;
        d = `M${x1} ${ay}C${bend} ${ay} ${bend} ${by} ${x2} ${by}`;
      } else if (a.left >= b.right - 1 && apart < 0) {
        d = `M${a.left - box.left} ${ay}H${b.right - box.left}`;
      } else {
        const down = by > ay, y1 = (down ? a.bottom : a.top) - box.top, y2 = (down ? b.top : b.bottom) - box.top;
        d = `M${ax} ${y1}C${ax} ${(y1 + y2) / 2} ${bx} ${(y1 + y2) / 2} ${bx} ${y2}`;
      }
      const group = add(svg, "g", ml ? { class: "ml" } : {});
      const path = add(group, "path", { d });
      const dots = [0, 1, 2].map(() => add(group, "circle", { r: 3.5 }));
      return { path, dots, start, end, length: path.getTotalLength() };
    });
  }

  function flow(t) {
    for (const { path, dots, start, end, length } of arrows) {
      path.classList.toggle("done", t >= end);
      dots.forEach((dot, i) => {
        const part = (t - start) / (end - start) - i * .13;
        const moving = part > 0 && part < 1 && t < end;
        dot.style.opacity = moving ? 1 : 0;
        if (moving) {
          const spot = path.getPointAtLength(part * length);
          dot.setAttribute("cx", spot.x);
          dot.setAttribute("cy", spot.y);
        }
      });
    }
    for (const [name, when] of Object.entries(lit)) node(name).classList.toggle("on", t >= when);
  }

  function facts(p) {
    const learned = run.record.find((r) => r.day === p.day);
    const says = {
      radar: `${p.images} from this pass, ${p.dry_images} from the dry season`,
      rain: "30 days before, 3 days ahead",
      ground: "Height, land, water, roads",
      map: `${whole.format(p.flooded)} ha flooded, in ${spent(p.seconds.map)}`,
      reached: `${whole.format(p.buildings)} buildings, ${whole.format(p.km)} km of road`,
      sedona: `${many((p.hectares.flooded + p.hectares.dry) * 100)} cells`,
      dataset: `${many(run.dataset.rows)} rows from all passes`,
      checker: "Passed",
      page: `${longDay(p.day)} is on the map`,
      ...(run.model && {
        train: learned ? `Learned from passes up to ${shortDay(learned.waiting.trained_until)}` : p.monsoon < 2018 ? "Used as history only" : "One of the passes it learned from",
        keep: learned?.took_over ? "The new model took over" : `In use: ${called(run.model.in_use)}`,
        forecast: learned?.forecasts.length ? `${plural(learned.forecasts.length, "saved forecast")} scored` : "Made every day",
      }),
    };
    for (const [name, text] of Object.entries(says)) node(name).querySelector("span").textContent = text;
  }

  function strip() {
    const svg = $("strip"), W = svg.clientWidth || $("replay").clientWidth, H = 118, base = H - 40;
    svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
    svg.style.height = `${H}px`;
    svg.replaceChildren();
    const slot = W / passes.length, top = Math.max(...passes.map((p) => p.flooded));
    passes.forEach((p, i) => {
      const x = slot * i + 1, w = slot - 2, h = Math.max(2, (p.flooded / top) * (base - 8));
      add(svg, "rect", { class: "base", x, y: base, width: w, height: 1 });
      add(svg, "rect", { class: "bar", x, y: base - h, width: w, height: h, rx: Math.min(3, h / 2) });
      if (slot > 52) add(svg, "text", { x: x + w / 2, y: base + 17, "text-anchor": "middle" }, shortDay(p.day).slice(0, -5));
      const year = slot < 40 ? `'${String(p.monsoon).slice(-2)}` : p.monsoon; // narrow bars have no room for four digits
      if (i === 0 || p.monsoon !== passes[i - 1].monsoon) add(svg, "text", { class: "year", x, y: H - 4 }, p.monsoon === years.at(-1) ? `${year} so far` : year);
    });
    markBar();
  }

  const markBar = () => $("strip").querySelectorAll(".bar").forEach((b, i) => b.classList.toggle("now", i === at));

  function caption(p) {
    if (p.day === run.peak) return "The largest flood of the ten monsoons.";
    if (p.day === largest[p.monsoon]) return p.monsoon === latest ? `The largest flood of the ${latest} monsoon so far.` : `The largest flood of the ${p.monsoon} monsoon.`;
    const previous = passes[at - 1];
    if (!previous || previous.monsoon !== p.monsoon) return `The ${p.monsoon} monsoon begins.`;
    const change = p.flooded / Math.max(previous.flooded, 1);
    if (change > 1.25) return "The water is spreading.";
    if (change < 0.8) return "The water is draining away.";
    return "Little has changed since the last pass.";
  }

  // Clearly dry weather. Not a fitted limit, and wetter weeks can still have farm water.
  const DRY_WEEK = 20;
  const dryWeek = (p) => typeof p.rain_week === "number" && p.rain_week < DRY_WEEK;

  function draw() {
    if (drawnAt !== at) {
      drawnAt = at;
      const p = passes[at];
      $("day").textContent = longDay(p.day);
      $("says").textContent = `${caption(p)}${dryWeek(p) ? " Little rain fell in the week before, so much of this water may be farm water in rice fields, not a flood." : ""}`;
      counters($("counters"), [["Hectares flooded", whole.format(p.flooded)], ["Buildings reached", whole.format(p.buildings)], ["Road reached", `${whole.format(p.km)} km`], ["Rain in the week before", millimetres(p.rain_week)]]);
      bars($("districts"), names, (d) => p.districts[d].buildings, widest);
      $("seek").value = at;
      $("seek").setAttribute("aria-valuetext", `${longDay(p.day)}, ${whole.format(p.flooded)} hectares flooded`);
      facts(p);
      markBar();
    }
    const t = playing ? clock / HOLD : 1;
    fade(calm || !playing ? 1 : Math.min(1, Math.max(0, (clock - MAPPED * HOLD) / FADE)));
    flow(t);
    $("replay").classList.toggle("waiting", t < MAPPED); // the numbers belong to a map not made yet
    $("play").textContent = playing ? "Pause" : at === last ? "Play again" : "Play";
  }

  function tick(now) {
    if (!playing) return;
    clock += Math.min(Math.max(now - before, 0) / 1000, 0.1);
    before = now;
    if (clock >= (passes[at].day === run.peak ? HOLD * 1.6 : HOLD)) {
      if (at === last) playing = false;
      else { at += 1; clock = 0; }
    }
    draw();
    requestAnimationFrame(tick);
  }
  const play = () => {
    if (at === last) at = 0;
    playing = true;
    clock = 0;
    before = performance.now();
    draw();
    requestAnimationFrame(tick);
  };

  $("play").addEventListener("click", () => { started = true; if (playing) { playing = false; draw(); } else play(); });
  $("seek").max = last;
  $("seek").addEventListener("input", (e) => { started = true; playing = false; at = Number(e.target.value); draw(); });
  $("timing").textContent = `Times are from the recorded run.${run.seconds.forecast ? ` Today's forecast took ${spent(run.seconds.forecast)}.` : ""}`;
  drawn.push(show);
  // It starts by itself, once, when the diagram comes into view.
  let started = calm;
  new IntersectionObserver(([seen], watcher) => {
    if (!seen.isIntersecting || started) return;
    started = true;
    watcher.disconnect();
    Promise.all(images.map((i) => i.decode().catch(() => {}))).then(play);
  }, { threshold: .35 }).observe($("flow"));
}

function models(run) {
  const m = run.model;
  if (!m) { $("models").hidden = true; return; }
  const order = Object.entries(m.tested).sort((a, b) => a[1].ranking - b[1].ranking), aside = m.kept_aside.scores || {};
  for (const [name, t] of order) {
    const tr = add($("tested").tBodies[0], "tr", name === m.chosen ? { class: "chosen" } : {});
    add(tr, "td", {}, `${called(name)}${name === m.chosen ? ", chosen" : ""}`);
    for (const v of [score2(t.ranking), percent(t.all.found), percent(t.all.false_alarms), score2(aside[name]?.ranking)]) add(tr, "td", { class: "n" }, v);
  }
  const rules = ["same as the last pass", "where it flooded before"];
  const best = order.filter(([n]) => rules.includes(n)).at(-1), top = order.at(-1);
  $("models-says").textContent = `Random Forest, XGBoost and logistic regression were compared with two simple rules that need no model: "same as the last pass" and "where it flooded before". Each was trained on some monsoons and tested on a later one. ${rules.includes(top[0]) ? "No model did better than the best rule, so the rule is used." : `The best model scored ${score2(top[1].ranking)}, the best rule ${score2(best[1].ranking)}.`}`;
  const luck = top[1].all.share_flooded;
  $("models-note").textContent = `The ranking score says how well the places that flooded are at the top of the list. Pure luck gets ${score2(luck)}, because only ${(luck * 100).toFixed(1)}% of the ground that can be judged was flooded, and 1 is perfect. The choice was made on monsoons before ${m.kept_aside.monsoon}. That one played no part in it. It was scored twice: the first time showed an error in the training data, which was then fixed for every model.`;
  const its = m.tested[m.chosen], held = its.steady.filter((s) => s.said > 0.1), old = its.by_rain["stand-in"], real = its.by_rain.saved;
  if (old && real) $("models-rain").textContent = `Is the score real? Before February 2024 nobody kept what was forecast days ahead, so a forecast made closer to the day stands in. That could flatter the model. On the passes with the real forecasts it scored ${score2(real.ranking)} and found ${percent(real.found)} of the flood, on the others ${score2(old.ranking)} and ${percent(old.found)}.`;
  if (held.length) $("models-steady").textContent = `Do its chances hold? ${held.filter((_, i) => i % 2 === 0 || i === held.length - 1).map((s, i) => `${i ? "Of those given" : "Of the places given a chance of"} about ${percent(s.said)}, ${percent(s.flooded)} flooded`).join(". ")}.`;
  add($("decisions"), "li", {}, `In use now: ${called(m.in_use)}${m.trained_until ? `, trained on passes up to ${longDay(m.trained_until)}` : ""}.`);
  for (const r of run.record.slice(-5).reverse()) {
    const why = !r.compared ? `the models were not compared, because ${r.why}` : r.took_over ? "the new model did better over five passes and took over" : `the models were compared on ${r.passes_compared} of the 5 passes needed, and the one in use stays`;
    add($("decisions"), "li", {}, `${longDay(r.day)}: ${why}. A new model was trained.`);
  }
}

function rest(run, passes) {
  const peak = passes.find((p) => p.day === run.peak).hectares;
  const land = peak.dry + peak.flooded + peak.unknown;
  $("blind").textContent = `Trees and buildings hide the water beneath them. On the day of the largest flood, radar could judge only ${share((peak.dry + peak.flooded) / land)} of Kelantan, which is mostly forest. The rest is called unknown, not dry, so the real flood was larger than this. The forecast leaves that ground out too, so it says nothing about water under trees or between houses.`;

  const body = $("official").tBodies[0], compared = [];
  for (const p of passes) {
    const a = p.agreement, theirs = (a.both ?? 0) + (a.only_reference ?? 0);
    if (theirs < 100) continue;
    compared.push({ day: p.day, found: a.both / theirs });
    const tr = add(body, "tr");
    add(tr, "td", {}, shortDay(p.day));
    for (const v of [whole.format(theirs), share(a.both / theirs), whole.format(a.only_ours), millimetres(p.rain_week)]) add(tr, "td", { class: "n" }, v);
  }
  const top = compared.find((c) => c.day === run.peak), found = compared.map((c) => c.found);
  $("agrees").textContent = `${top ? `On ${longDay(run.peak)}, the largest flood, this pipeline found ${share(top.found)} of the flood on that map. ` : ""}Over the ${compared.length} dates that can be compared, it found from ${share(Math.min(...found))} to ${share(Math.max(...found))}. On most dates it also maps water that Copernicus does not. Where clear photos could be compared, that was mostly real water, but part of it is probably water that farmers keep in their rice fields.`;
  $("extra").textContent = `"Found" is how much of the Copernicus flood this pipeline also mapped. ${passes.length - compared.length} other dates are left out because Copernicus mapped under 100 hectares, or could not judge. The numbers cover only ground that both maps can judge, so they are smaller than the totals above.`;

  const d = run.dataset, monsoons = Object.keys(d.monsoons);
  $("dataset").textContent = `The training dataset has ${whole.format(d.rows)} rows from the monsoons of ${monsoons[0]} to ${monsoons.at(-1)} (version ${d.version}). It is a sample: every row says how many map cells it stands for, and what was known 1, 2 or 3 days before.`;
}

fetch("data/results.json")
  .then((r) => (r.ok ? r.json() : Promise.reject(new Error(`status ${r.status}`))))
  .then(start)
  .catch((e) => { $("error").textContent = `The results could not be loaded (${e.message}).`; $("error").hidden = false; $("all").hidden = true; });
