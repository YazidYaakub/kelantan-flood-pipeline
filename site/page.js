"use strict";
const $ = (id) => document.getElementById(id);
const whole = new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 });
const share = (v) => `${Math.round(v * 100)}%`;
const longDay = (d) => new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "long", year: "numeric", timeZone: "UTC" }).format(new Date(`${d}T00:00Z`));
const shortDay = (d) => new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" }).format(new Date(`${d}T00:00Z`));
const spent = (s) => (s < 60 ? `${Math.max(1, Math.round(s))} s` : `${Math.round(s / 60)} min`);
const many = (n) => (n >= 1e6 ? `${(n / 1e6).toFixed(1)} million` : whole.format(n));
const NARROW = matchMedia("(max-width: 820px)"); // as in style.css
const SVG = "http://www.w3.org/2000/svg";

function add(parent, tag, attributes = {}, text) {
  const e = parent.namespaceURI === SVG ? document.createElementNS(SVG, tag) : document.createElement(tag);
  for (const [k, v] of Object.entries(attributes)) e.setAttribute(k, v);
  if (text !== undefined) e.textContent = text;
  parent.append(e);
  return e;
}

function start(run) {
  const passes = run.passes.map((p) => {
    const districts = Object.entries(p.districts).map(([name, d]) => ({ name, ...d }));
    const sum = (k) => districts.reduce((a, d) => a + d[k], 0);
    return { ...p, list: districts, buildings: sum("buildings"), km: sum("road_km"), flooded: p.hectares.flooded };
  });
  const most = (list, key) => list.reduce((a, b) => (b[key] > a[key] ? b : a));
  const years = [...new Set(passes.map((p) => p.monsoon))];
  const peaks = Object.fromEntries(years.map((y) => [y, most(passes.filter((p) => p.monsoon === y), "flooded").day]));
  const names = passes[0].list.map((d) => [d.name, Math.max(...passes.map((p) => p.list.find((x) => x.name === d.name).buildings))])
    .sort((a, b) => b[1] - a[1]).slice(0, 6).map(([n]) => n);
  const widest = Math.max(...passes.flatMap((p) => p.list.map((d) => d.buildings)));
  const last = passes.length - 1;
  const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const HOLD = 3.2, FADE = 0.4; // seconds a pass is shown, and spent fading to its flood map

  let view = Object.keys(run.views)[0], images = [], at = calm ? passes.findIndex((p) => p.day === run.peak) : 0;
  let playing = false, clock = 0, drawn = -1, before = 0;

  for (const name of names) {
    const li = add($("districts"), "li");
    add(li, "span", {}, name);
    add(li, "i");
    add(li, "b");
  }

  function show(name) {
    view = name;
    const { width, height, districts } = run.views[view];
    $("frames").replaceChildren();
    add($("frames"), "img", { src: `data/${view}/land.webp`, alt: "" });
    images = passes.map((p) => add($("frames"), "img", { src: `data/${view}/${p.day}.webp`, alt: "", style: "opacity:0" }));
    const svg = $("borders");
    svg.replaceChildren();
    svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
    for (const d of districts) add(svg, "path", { d: d.path });
    const size = (width / $("map").clientWidth) * (NARROW.matches ? 11 : 14);
    for (const d of districts) {
      if (d.x > 0 && d.x < width && d.y > size && d.y < height - size) add(svg, "text", { x: d.x, y: d.y, "font-size": size }, d.name);
    }
    for (const b of $("views").children) b.setAttribute("aria-checked", b.dataset.view === view);
    fade(1);
  }

  function fade(part) {
    images.forEach((img, i) => { img.style.opacity = i === at ? part : i === at - 1 && part < 1 ? 1 - part : 0; });
  }

  // The model learns from the earlier Monsoons and is tested on the one its Guess is for.
  const tested = run.model && passes.find((p) => p.day === run.model.guess.day).monsoon;
  const usedFor = (p) => (p.monsoon === tested ? "test" : "train");
  document.body.classList.toggle("no-model", !run.model);
  if (run.model) $("flow").ariaLabel += ` In the machine learning part, a simple model is trained on the earlier monsoons and tested on ${tested}.`;

  // When each part of the pass's trip happens, as shares of the time it is shown.
  // The last word says which passes take that way. Without it, all do.
  const LEARNING = [
    ["dataset", "train", .6, .74, "train"],
    ["dataset", "test", .6, .7, "test"], ["train", "test", .6, .7, "test"], ["test", "checker", .72, .8, "test"],
  ];
  const FLOW = [
    ["radar", "map", 0, .22], ["facts", "sedona", 0, .4],
    ["map", "postgis", .24, .42], ["map", "duckdb", .24, .42], ["map", "sedona", .24, .4],
    ["sedona", "dataset", .42, .58],
    ["postgis", "checker", .6, .76], ["duckdb", "checker", .6, .76], ["dataset", "checker", .6, .76],
    ...(run.model ? LEARNING : []),
    ["checker", "page", .82, .94],
  ];
  const lit = { radar: 0, facts: 0 };
  for (const [, to, , end] of FLOW) lit[to] = Math.max(lit[to] ?? 0, end);
  const MAPPED = lit.map;
  const node = (n) => document.querySelector(`.node[data-n="${n}"]`);
  let arrows = [];

  function wires() {
    const svg = $("arrows"), box = $("flow").getBoundingClientRect();
    svg.replaceChildren();
    svg.setAttribute("viewBox", `0 0 ${box.width} ${box.height}`);
    const narrow = NARROW.matches;
    arrows = FLOW.map(([from, to, start, end, onlyFor]) => {
      const a = node(from).getBoundingClientRect(), b = node(to).getBoundingClientRect();
      const mid = (r) => [r.left + r.width / 2 - box.left, r.top + r.height / 2 - box.top];
      const [ax, ay] = mid(a), [bx, by] = mid(b);
      let d;
      if (narrow && onlyFor && from === "dataset") { // down between the two columns
        const gap = node("dataset").offsetLeft - 9, side = to === "train" ? b.right : b.left;
        d = `M${a.left - box.left} ${ay}H${gap}V${by}H${side - box.left}`;
      } else if (narrow && from === "test") { // up the outer edge
        const edge = a.right - box.left;
        d = `M${edge} ${ay}h7V${by}h-7`;
      } else if (b.left >= a.right - 1) {
        const x1 = a.right - box.left, x2 = b.left - box.left, bend = (x1 + x2) / 2;
        d = `M${x1} ${ay}C${bend} ${ay} ${bend} ${by} ${x2} ${by}`;
      } else {
        const down = by > ay, y1 = (down ? a.bottom : a.top) - box.top, y2 = (down ? b.top : b.bottom) - box.top;
        d = `M${ax} ${y1}C${ax} ${(y1 + y2) / 2} ${bx} ${(y1 + y2) / 2} ${bx} ${y2}`;
      }
      const group = add(svg, "g", onlyFor ? { class: "ml" } : {});
      const path = add(group, "path", { d });
      const dots = [0, 1, 2].map(() => add(group, "circle", { r: 3.5 }));
      return { path, dots, start, end, onlyFor, length: path.getTotalLength() };
    });
  }

  function flow(t) {
    const current = usedFor(passes[at]);
    for (const { path, dots, start, end, onlyFor, length } of arrows) {
      const taken = !onlyFor || onlyFor === current;
      path.classList.toggle("done", taken && t >= end);
      dots.forEach((dot, i) => {
        const part = (t - start) / (end - start) - i * .13;
        dot.style.opacity = taken && part > 0 && part < 1 && t < end ? 1 : 0;
        if (part > 0 && part < 1) {
          const at = path.getPointAtLength(part * length);
          dot.setAttribute("cx", at.x);
          dot.setAttribute("cy", at.y);
        }
      });
    }
    for (const [name, when] of Object.entries(lit)) node(name).classList.toggle("on", t >= when);
    if (!run.model) return;
    node("train").classList.toggle("on", current === "test" || t >= lit.train); // it has already learned by then
    node("test").classList.toggle("on", current === "test" && t >= lit.test);
  }

  function facts(p) {
    const cells = run.cells[p.day];
    const says = {
      radar: `${p.images} from this pass, ${p.dry_images} from the dry season`,
      map: `${whole.format(p.flooded)} ha flooded, in ${spent(p.seconds.map)}`,
      postgis: `${whole.format(p.buildings)} buildings, ${whole.format(p.km)} km of road`,
      duckdb: p.recount.buildings === p.buildings ? `${whole.format(p.recount.buildings)} buildings: the same` : `${whole.format(p.recount.buildings)} buildings: different`,
      facts: "Height, land cover, rivers, 30 days of rain",
      sedona: `${many(cells.rows)} cells`,
      dataset: `${many(run.dataset.rows)} rows from all passes`,
      checker: "Passed",
      page: `${longDay(p.day)} is on the map`,
      ...(run.model && {
        train: `${many(run.model.trained_on)} rows from ${years.filter((y) => y !== tested).join(" and ")}`,
        test: usedFor(p) === "test" ? `${share(run.model.model.accuracy)} correct over all ${tested} passes` : `Waits for the ${tested} passes`,
      }),
    };
    for (const [name, text] of Object.entries(says)) node(name).querySelector("span").textContent = text;
  }

  function strip() {
    const svg = $("strip"), W = svg.clientWidth || $("replay").clientWidth, H = 150, base = H - 40;
    svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
    svg.style.height = `${H}px`;
    svg.replaceChildren();
    const slot = W / passes.length, top = Math.max(...passes.map((p) => p.flooded));
    passes.forEach((p, i) => {
      const x = slot * i + 1, w = slot - 2, h = Math.max(2, (p.flooded / top) * (base - 42));
      add(svg, "rect", { class: "base", x, y: base, width: w, height: 1 });
      add(svg, "rect", { class: "bar", x, y: base - h, width: w, height: h, rx: Math.min(3, h / 2) });
      if (slot > 52) add(svg, "text", { x: x + w / 2, y: base + 17, "text-anchor": "middle" }, shortDay(p.day).slice(0, -5));
      if (i === 0 || p.monsoon !== passes[i - 1].monsoon) add(svg, "text", { class: "year", x, y: H - 4 }, p.monsoon === years.at(-1) ? `${p.monsoon} so far` : p.monsoon);
    });
    riverLine(svg, slot);
    mark();
  }
  // The river's flow on every day between the first and last pass of a Monsoon.
  function riverLine(svg, slot) {
    const most = Math.max(...Object.values(run.river)), at = (p) => slot * (passes.indexOf(p) + .5);
    const y = (v) => 34 - (v / most) * 30;
    for (const m of years) {
      const own = passes.filter((p) => p.monsoon === m);
      let d = "";
      for (let i = 1; i < own.length; i++) {
        const days = Object.keys(run.river).filter((k) => k >= own[i - 1].day && k <= own[i].day);
        days.forEach((k, j) => { d += `${d ? "L" : "M"}${(at(own[i - 1]) + (slot * j) / (days.length - 1)).toFixed(1)} ${y(run.river[k]).toFixed(1)}`; });
      }
      add(svg, "path", { class: "river", d });
    }
  }
  const mark = () => $("strip").querySelectorAll(".bar").forEach((b, i) => b.classList.toggle("now", i === at));

  function caption(p) {
    const y = p.monsoon, previous = passes[at - 1];
    if (p.day === run.peak) return "The largest flood of the three monsoons.";
    if (p.day === peaks[y]) return `The largest flood of the ${y} monsoon.`;
    if (!previous || previous.monsoon !== y) return `The ${y} monsoon begins.`;
    const change = p.flooded / Math.max(previous.flooded, 1);
    if (change > 1.25) return "The water is spreading.";
    if (change < 0.8) return "The water is draining away.";
    return "Little has changed since the last pass.";
  }

  function draw() {
    if (drawn !== at) {
      drawn = at;
      const p = passes[at];
      $("day").textContent = longDay(p.day);
      $("says").textContent = caption(p);
      $("counters").replaceChildren();
      for (const [name, value] of [["Hectares flooded", whole.format(p.flooded)], ["Buildings reached", whole.format(p.buildings)], ["Road reached", `${whole.format(p.km)} km`], ["River flow, simulated", run.river[p.day] === undefined ? "Not yet" : `${whole.format(run.river[p.day])} m³/s`]]) {
        const group = add($("counters"), "div");
        add(group, "dt", {}, name);
        add(group, "dd", {}, value);
      }
      names.forEach((name, i) => {
        const n = p.list.find((d) => d.name === name).buildings, li = $("districts").children[i];
        li.children[1].style.width = `${(n / widest) * 100}%`;
        li.children[2].textContent = whole.format(n);
      });
      $("seek").value = at;
      $("seek").setAttribute("aria-valuetext", `${longDay(p.day)}, ${whole.format(p.flooded)} hectares flooded`);
      facts(p);
      mark();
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
    const big = passes[at].day === peaks[passes[at].monsoon];
    if (clock >= (big ? HOLD * 1.6 : HOLD)) {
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

  $("play").addEventListener("click", () => { if (playing) { playing = false; draw(); } else play(); });
  $("seek").max = last;
  $("seek").addEventListener("input", (e) => { playing = false; at = Number(e.target.value); draw(); });
  const labels = { north: "Northern plain", state: "All of Kelantan" };
  if (Object.keys(run.views).length > 1) {
    for (const name of Object.keys(run.views)) {
      add($("views"), "button", { type: "button", role: "radio", "data-view": name }, labels[name]).addEventListener("click", () => { show(name); draw(); });
    }
  } else $("views").hidden = true;

  $("replay").hidden = false;
  show(view);
  wires();
  strip();
  draw();
  let width = innerWidth;
  addEventListener("resize", () => { if (innerWidth !== width) { width = innerWidth; show(view); wires(); strip(); draw(); } });
  const s = run.seconds;
  $("timing").textContent = `Times are from the recorded run. The replay shows one pass at a time; the real run matched all ${passes.length} passes together in ${spent(s.cells)}${run.model ? `, then trained and tested the model once in ${spent(s.model)}` : ""}.`;
  if (!calm) Promise.all(images.map((i) => i.decode().catch(() => {}))).then(play);
  rest(run, passes);
}

function rest(run, passes) {
  const peak = passes.find((p) => p.day === run.peak).hectares;
  const land = peak.dry + peak.flooded + peak.unknown;
  $("blind").textContent = `Trees and buildings hide the water beneath them. On the day of the largest flood, radar could judge only ${share((peak.dry + peak.flooded) / land)} of Kelantan, which is mostly forest. The rest is called unknown, not dry, so the real flood was larger than this.`;

  const body = $("official").tBodies[0], compared = [];
  for (const p of passes) {
    const a = p.agreement, theirs = (a.both ?? 0) + (a.only_reference ?? 0);
    if (theirs < 100) continue;
    compared.push({ day: p.day, found: a.both / theirs });
    const tr = add(body, "tr");
    add(tr, "td", {}, shortDay(p.day));
    for (const v of [whole.format(theirs), share(a.both / theirs), whole.format(a.only_ours)]) add(tr, "td", { class: "n" }, v);
  }
  const top = compared.find((c) => c.day === run.peak), found = compared.map((c) => c.found);
  $("agrees").textContent = `${top ? `On ${longDay(run.peak)}, the largest flood, this pipeline found ${share(top.found)} of the flood on that map. ` : ""}Over the ${compared.length} dates that can be compared, it found from ${share(Math.min(...found))} to ${share(Math.max(...found))}. On most dates it also maps water that Copernicus does not. Part of that is probably wet rice fields.`;
  $("extra").textContent = `"Found" is how much of the Copernicus flood this pipeline also mapped. ${passes.length - compared.length} other dates are left out because Copernicus mapped under 100 hectares, or could not judge. The numbers cover only ground that both maps can judge, so they are smaller than the totals above.`;

  const rows = Object.values(run.cells).reduce((a, c) => a + c.rows, 0), largest = passes.find((p) => p.day === run.peak);
  for (const [value, label] of [
    [whole.format(largest.flooded), `hectares under water in the largest flood, ${longDay(run.peak)}`],
    [whole.format(largest.buildings), "buildings reached that day"],
    ...(top ? [[share(top.found), "of the official Copernicus flood map that day also found here"]] : []),
    [`${Math.round(rows / 1e6)} million`, "rows matched with ground and rain"],
  ]) {
    const group = add($("headline"), "div");
    add(group, "dt", {}, label);
    add(group, "dd", {}, value);
  }

  if (run.model) {
    const { day } = run.model.guess, first = Object.keys(run.views)[0];
    document.querySelectorAll("#guess .ground").forEach((i) => { i.src = `data/${first}/land.webp`; });
    $("guess-map").src = `data/${first}/guess.webp`;
    $("seen-map").src = `data/${first}/${day}.webp`;
    $("guess-says").textContent = `These maps are for ${longDay(day)}, the largest flood of the 2026 monsoon so far. The more the bright areas on the left match the blue on the right, the better the guess.`;
    const { trained_on, tested_on, model } = run.model;
    $("model-says").textContent = `It learned from ${many(trained_on)} examples from the 2024 and 2025 monsoons. Then it was tested on ${many(tested_on)} examples from 2026, which it had never seen, half of them flooded and half dry. It was right ${Math.round(model.accuracy * 100)} times out of 100. A coin toss is right 50 times.`;
    for (const [name, key] of [["Tossing a coin", "guessing"], ["The rule “low ground floods”", "low_ground_rule"], ["The simple model (logistic regression)", "model"]]) {
      const tr = add($("model").tBodies[0], "tr");
      add(tr, "td", {}, name);
      add(tr, "td", { class: "n" }, Math.round(run.model[key].accuracy * 100));
      add(tr, "td", { class: "n" }, run.model[key].auc.toFixed(2));
    }
  } else $("guess").hidden = true;

  const late = run.dataset.days_without_rain, backup = run.dataset.days_with_backup_rain;
  $("dataset").textContent = `Every 10-metre cell that radar could judge was matched, for every date, with its height, slope, land cover, distance to a river and the rain before that day: ${whole.format(rows)} rows. A balanced sample of ${whole.format(run.dataset.rows)} is published as a training dataset (version ${run.dataset.version}).${late.length ? ` It leaves out ${late.map(longDay).join(" and ")}, because the rain figures are not published yet.` : ""}${backup.length ? ` The main rain source is late for ${backup.map(longDay).join(" and ")}, so a backup source fills the missing days, and those rows are marked.` : ""}`;
}

fetch("data/results.json")
  .then((r) => (r.ok ? r.json() : Promise.reject(new Error(`status ${r.status}`))))
  .then((run) => {
    start(run);
    $("rest").hidden = false;
    return fetch("data/checked.json").then((r) => (r.ok ? r.json() : {})).then(({ updatedAt }) => {
      const latest = `The latest satellite pass is from ${longDay(run.passes.at(-1).day)}.`;
      $("live").textContent = updatedAt ? `${latest} New passes are looked for every day, last on ${longDay(updatedAt.slice(0, 10))}.` : latest;
    });
  })
  .catch((e) => { $("error").textContent = `The results could not be loaded (${e.message}).`; $("error").hidden = false; $("headline").hidden = true; });
