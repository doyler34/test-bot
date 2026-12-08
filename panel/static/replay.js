"use strict";
// A past game played back on the map: kills appear where they happened, and players sit where the last autosave
// before that moment had them (autosaves come every few minutes, so players jump while kills are exact).

const replayBox = document.getElementById("replay-map");
const SIDES = { US: "us", USSR: "ru", FIA: "fia" };
const COLOURS = { k: "#f47b20", t: "#e0443a", a: "#b18cff" };
// A kill stays on the map this long after it happens, fading out.
const KILL_FADE = 180;

async function startReplay(box) {
  const panel = box.closest(".replay");
  const [mapReply, gameReply] = await Promise.all([
    fetch("/control-map/map.json", { credentials: "same-origin" }),
    fetch(box.dataset.src, { credentials: "same-origin" })]);
  if (!mapReply.ok || !gameReply.ok) { box.textContent = "The replay isn't available."; return; }
  const MAP = (await mapReply.json()).map;
  const game = await gameReply.json();

  const corrected = (m, size) => (MAP.earthCorrection ? (m - MAP.correction / 2) / (1 - MAP.correction / size) : m);
  const toLatLng = (east, north) => L.latLng(
    corrected(north, MAP.size[1]) / MAP.transform.lat.cof - MAP.transform.lat.offset,
    corrected(east, MAP.size[0]) / MAP.transform.lng.cof - MAP.transform.lng.offset);
  const bounds = L.latLngBounds(L.latLng(0, 0), L.latLng(MAP.span[1], MAP.span[0]));
  const map = L.map(box, {
    crs: L.extend({}, L.CRS.Simple, { transformation: new L.Transformation(1, 0, 1, 0) }),
    minZoom: MAP.tiles ? MAP.tiles.minZoom : 0, maxZoom: MAP.maxZoom + 2,
    zoomSnap: .25, attributionControl: false, preferCanvas: true,
  });
  if (MAP.tiles) {
    L.tileLayer("/control-map/tiles/{z}/{x}/{y}", {
      tileSize: MAP.tiles.tileSize, minZoom: MAP.tiles.minZoom, maxNativeZoom: MAP.maxZoom,
      maxZoom: MAP.maxZoom + 2, bounds, noWrap: true,
    }).addTo(map);
  } else {
    L.imageOverlay("/control-map/picture", bounds).addTo(map);
  }
  map.fitBounds(bounds);
  map.setMaxBounds(bounds.pad(0.2));
  const kills = L.layerGroup().addTo(map);
  const people = L.layerGroup().addTo(map);

  const slider = panel.querySelector("[data-replay-time]");
  const clockOut = panel.querySelector("[data-replay-clock]");
  const playButton = panel.querySelector("[data-replay-play]");
  const speedPick = panel.querySelector("[data-replay-speed]");
  const recent = panel.querySelector("[data-replay-recent]");
  const note = panel.querySelector("[data-replay-note]");
  const text = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const clock = (at) => new Date(at * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });

  const start = game.started, end = Math.max(game.ended, start + 1);
  slider.min = 0;
  slider.max = end - start;
  slider.value = 0;
  if (!game.saves.length) note.textContent = "No autosaves are kept for this game any more (they go after a week), so only the kills show.";
  else note.textContent = `${game.kills.length} kills · ${game.saves.length} autosaves. Players move at each autosave; kills are exact.`;

  function draw() {
    const now = start + Number(slider.value);
    clockOut.textContent = clock(now);
    kills.clearLayers();
    people.clearLayers();
    const lines = [];
    for (const k of game.kills) {
      if (k.at > now || k.at < now - KILL_FADE) continue;
      const kind = k.teamkill ? "t" : (k.ai || !k.killer ? "a" : "k");
      const fade = 1 - (now - k.at) / KILL_FADE;
      const to = toLatLng(k.to[0], k.to[1]);
      if (k.from) L.polyline([toLatLng(k.from[0], k.from[1]), to], { color: COLOURS[kind], weight: 1.5, opacity: .8 * fade, interactive: false }).addTo(kills);
      L.circleMarker(to, { radius: 5, color: kind === "t" ? "#fff" : "#0d1013", weight: 1, fillColor: COLOURS[kind], fillOpacity: .3 + .65 * fade })
        .bindPopup(`<div class="kill-pop"><div><b>${text(k.killer || "AI or nobody")} → ${text(k.victim)}</b>`
          + `<p>${k.teamkill ? "Teamkill · " : ""}${text(k.how || "")}${k.distance ? ` · ${k.distance} m` : ""}</p><p class="muted">${clock(k.at)}</p></div></div>`)
        .addTo(kills);
      lines.push(k);
    }
    let save = null;
    for (const s of game.saves) { if (s.at <= now) save = s; else break; }
    for (const p of save ? save.people : []) {
      const side = SIDES[p.side] || "none";
      L.marker(toLatLng(p.x, p.z), { keyboard: false, icon: L.divIcon({
        className: `pin pin-${side}${p.dead ? " pin-dead" : ""}`, iconSize: [0, 0],
        html: `<i></i>${p.name ? `<b>${text(p.name)}</b>` : ""}` }) })
        .bindPopup(`<div class="kill-pop"><div><b><a href="/player/${encodeURIComponent(p.id)}">${text(p.name || "Unknown player")}</a></b>`
          + `<p>${text(p.side || "No side")}${p.dead ? " · dead" : ""}</p><p class="muted">At the ${clock(save.at)} autosave</p></div></div>`)
        .addTo(people);
    }
    recent.innerHTML = lines.slice(-6).reverse().map((k) => `<li class="${k.teamkill ? "tk" : ""}"><time>${clock(k.at)}</time>`
      + `${text(k.killer || "AI")} → ${text(k.victim)}${k.distance ? ` <em>${k.distance} m</em>` : ""}</li>`).join("")
      || '<li class="muted">No kills in the last 3 minutes.</li>';
  }

  let timer = null;
  function stop() { clearInterval(timer); timer = null; playButton.textContent = "Play"; }
  playButton.addEventListener("click", () => {
    if (timer) { stop(); return; }
    if (Number(slider.value) >= Number(slider.max)) slider.value = 0;
    playButton.textContent = "Pause";
    timer = setInterval(() => {
      slider.value = Math.min(Number(slider.max), Number(slider.value) + Number(speedPick.value) / 4);
      draw();
      if (Number(slider.value) >= Number(slider.max)) stop();
    }, 250);
  });
  slider.addEventListener("input", draw);
  for (const jump of panel.querySelectorAll("[data-replay-jump]")) {
    jump.addEventListener("click", () => {
      const now = start + Number(slider.value), forward = jump.dataset.replayJump === "next";
      const times = game.kills.map((k) => k.at);
      const next = forward ? times.find((t) => t > now + 1) : [...times].reverse().find((t) => t < now - 1);
      if (next !== undefined) { slider.value = next - start; draw(); }
    });
  }
  draw();
}

if (replayBox && window.L) startReplay(replayBox);
else if (replayBox) window.addEventListener("load", () => window.L && startReplay(replayBox));
