"use strict";

const CANVAS_MS = 2000;
const STATUS_MS = 3000;
const PENDING_MS = 20000; // how long to show your own click while the worker catches up
const FRAME_MS = 150;

const $ = (id) => document.getElementById(id);
const canvas = $("canvas");
const brush = canvas.getContext("2d");

let size = 64;
let palette = [];
let pixels = "";
let etag = "";
let colour = 5;
let cursor = { x: 0, y: 0 };
let replaying = false;
let playTimer = null;
let frames = [];
let frameRequest = 0;
const pending = new Map(); // "x,y" -> { colour, until }

function stored(name, fallback) {
  try { return localStorage.getItem(name) ?? fallback; } catch { return fallback; }
}
function store(name, value) {
  try { localStorage.setItem(name, value); } catch { /* private browsing: keep it for this visit only */ }
}

let key = stored("pixel-wall-key", "");
// randomUUID only exists on HTTPS and localhost, so build the ID from random bytes.
const newId = () => Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) => b.toString(16).padStart(2, "0")).join("");
const browserId = stored("pixel-wall-browser", "") || newId();
store("pixel-wall-browser", browserId);

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function say(text, bad = false) {
  $("message").textContent = text;
  $("message").classList.toggle("bad", bad);
}

const time = (iso) => new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });

// Canvas

function draw() {
  if (replaying || !pixels) return;
  for (let i = 0; i < pixels.length; i++) {
    brush.fillStyle = palette[parseInt(pixels[i], 16)];
    brush.fillRect(i % size, Math.floor(i / size), 1, 1);
  }
  for (const [spot, click] of pending) {
    const [x, y] = spot.split(",").map(Number);
    const saved = parseInt(pixels[y * size + x], 16) === click.colour;
    if (saved || Date.now() > click.until) {
      pending.delete(spot);
      continue;
    }
    brush.fillStyle = palette[click.colour];
    brush.fillRect(x, y, 1, 1);
  }
}

async function loadCanvas() {
  const response = await fetch("/api/canvas", { headers: etag ? { "If-None-Match": etag } : {}, cache: "no-store" });
  if (response.status === 304) return draw();
  const data = await response.json();
  if (!response.ok) throw new Error(data.detail);
  const first = !pixels;
  if (data.size !== canvas.width) canvas.width = canvas.height = data.size;
  size = data.size;
  palette = data.palette;
  pixels = data.pixels;
  etag = response.headers.get("ETag") ?? "";
  if (first) {
    buildPalette();
    say("Pick a colour, then a square.");
  }
  draw();
}

function buildPalette() {
  $("palette").replaceChildren(...palette.map((value, index) => {
    const button = element("button");
    button.type = "button";
    button.style.background = value;
    button.setAttribute("role", "radio");
    button.setAttribute("aria-label", `Colour ${index + 1}, ${value}`);
    button.addEventListener("click", () => pick(index));
    return button;
  }));
  pick(colour);
}

function pick(index) {
  colour = index;
  [...$("palette").children].forEach((button, i) => {
    button.setAttribute("aria-checked", String(i === index));
    button.tabIndex = i === index ? 0 : -1;
  });
}

$("palette").addEventListener("keydown", (event) => {
  const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[event.key];
  if (!step) return;
  event.preventDefault();
  pick((colour + step + palette.length) % palette.length);
  $("palette").children[colour].focus();
});

async function post(path, body) {
  const response = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Draw-Key": key, "X-Browser-Id": browserId },
    body: JSON.stringify(body),
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(typeof data.detail === "string" ? data.detail : `The app answered with error ${response.status}`);
  }
  return data;
}

async function paint(x, y) {
  if (replaying || !pixels) return;
  if (!key) {
    say("Add the drawing key first.", true);
    $("key").focus();
    return;
  }
  const spot = `${x},${y}`;
  const click = { colour, until: Date.now() + PENDING_MS };
  pending.set(spot, click);
  draw();
  try {
    await post("/api/clicks", { x, y, colour: click.colour });
    say(`Sent ${x}, ${y} to the queue.`);
  } catch (error) {
    if (pending.get(spot) === click) pending.delete(spot);
    draw();
    say(error.message, true);
  }
}

function showCursor() {
  const box = $("cursor");
  box.hidden = replaying;
  const share = 100 / size;
  Object.assign(box.style, { left: `${cursor.x * share}%`, top: `${cursor.y * share}%`, width: `${share}%`, height: `${share}%` });
}

function squareAt(event) {
  const area = canvas.getBoundingClientRect();
  const place = (offset, length) => Math.min(size - 1, Math.max(0, Math.floor((offset / length) * size)));
  return { x: place(event.clientX - area.left, area.width), y: place(event.clientY - area.top, area.height) };
}

canvas.addEventListener("pointermove", (event) => { cursor = squareAt(event); showCursor(); });
canvas.addEventListener("pointerleave", () => { $("cursor").hidden = true; });
canvas.addEventListener("blur", () => { $("cursor").hidden = true; });
canvas.addEventListener("click", (event) => { cursor = squareAt(event); paint(cursor.x, cursor.y); });
canvas.addEventListener("keydown", (event) => {
  const move = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[event.key];
  if (move) {
    event.preventDefault();
    cursor.x = Math.min(size - 1, Math.max(0, cursor.x + move[0]));
    cursor.y = Math.min(size - 1, Math.max(0, cursor.y + move[1]));
    showCursor();
  } else if (event.key === "Enter" || event.key === " ") {
    event.preventDefault();
    if (!event.repeat) paint(cursor.x, cursor.y);
  }
});

// Drawing key

function showKey() {
  $("key-state").textContent = key ? "A key is saved in this browser." : "You can watch without a key.";
}
$("key-form").addEventListener("submit", (event) => {
  event.preventDefault();
  key = $("key").value.trim();
  store("pixel-wall-key", key);
  $("key").value = "";
  showKey();
  say(key ? "Key saved. Pick a square." : "Key removed.");
});

// Status panel

function resourceRow(name, label, result, details) {
  const item = element("li");
  const row = element("div", "row");
  const state = result.ok === null ? "Checking" : result.ok ? "Working" : "Failing";
  row.append(element("span", "", label), element("span", result.ok === null ? "quiet" : result.ok ? "good" : "bad", state));
  item.append(row);
  for (const text of [result.error, ...details]) if (text) item.append(element("p", "detail", text));
  return item;
}

function failedRow(message, queue) {
  const item = element("li");
  const most = queue.max_tries;
  const finished = most && message.tries >= most;
  item.append(element("div", "", `${message.id.slice(0, 8)}: try ${message.tries}${most ? ` of ${most}` : ""}`));
  let text = message.error ?? "Waiting for the worker";
  if (finished) text = `All tries failed. It should now be in ${queue.dead_letter_queue}. The app cannot look there, so check in AWS.`;
  item.append(element("p", "detail", text));
  return item;
}

function clickRow(click) {
  const item = element("li");
  const swatch = element("span", "swatch");
  swatch.style.background = palette[click.colour] ?? "transparent";
  item.append(swatch, element("span", "", `${click.x}, ${click.y}`), element("time", "", time(click.clicked_at)));
  return item;
}

async function loadStatus() {
  const response = await fetch("/api/status", { cache: "no-store" });
  if (!response.ok) throw new Error();
  const data = await response.json();
  const { queue } = data;
  $("environment").textContent = data.environment;
  if (!data.drawing) $("key-state").textContent = "Drawing is off because no drawing key is set on the server.";
  $("resources").replaceChildren(
    resourceRow("queue", "Queue", data.resources.queue, [
      data.worker_paused && "The worker is paused until the database is back.",
      data.resources.queue.ok && `${queue.waiting} waiting`,
      data.resources.queue.ok && !queue.max_tries && "No dead letter queue is set up.",
    ]),
    resourceRow("database", "Database", data.resources.database, []),
    resourceRow("bucket", "Bucket", data.resources.bucket, []),
  );
  $("failed").replaceChildren(...data.failed_messages.map((message) => failedRow(message, queue)));
  $("recent").replaceChildren(...(data.recent_clicks.length
    ? data.recent_clicks.map(clickRow)
    : [element("li", "quiet", "None yet")]));
}

$("broken").addEventListener("click", async () => {
  if (!key) {
    say("Add the drawing key first.", true);
    $("key").focus();
    return;
  }
  $("broken").disabled = true;
  try {
    await post("/api/broken", {});
    say("Broken message sent. Watch its tries under Dead letter test.");
    await loadStatus();
  } catch (error) {
    say(error.message, true);
  } finally {
    $("broken").disabled = false;
  }
});

// Timelapse

function frameTime(name) {
  const [, y, mo, d, h, mi, s] = name.match(/^(\d{4})(\d\d)(\d\d)T(\d\d)(\d\d)(\d\d)Z/) ?? [];
  return y ? new Date(Date.UTC(y, mo - 1, d, h, mi, s)).toLocaleString([], { dateStyle: "medium", timeStyle: "medium" }) : name;
}

async function loadFrames() {
  if (replaying) return;
  const response = await fetch("/api/snapshots", { cache: "no-store" });
  if (!response.ok) return;
  frames = (await response.json()).names;
  if (replaying) return;
  $("play").disabled = $("frame").disabled = frames.length === 0;
  $("frame").max = Math.max(0, frames.length - 1);
  $("frame").value = $("frame").max;
  $("when").textContent = frames.length === 1 ? "1 picture" : frames.length ? `${frames.length} pictures` : "No pictures yet";
}

async function showFrame(index) {
  const request = ++frameRequest;
  const response = await fetch(`/api/snapshots/${encodeURIComponent(frames[index])}`);
  if (response.status === 404) return; // removed from the bucket, so skip it
  if (!response.ok) throw new Error((await response.json()).detail);
  const image = await createImageBitmap(await response.blob());
  if (request !== frameRequest || !replaying) return; // a newer frame was asked for
  brush.fillStyle = "#fff";
  brush.fillRect(0, 0, size, size);
  brush.drawImage(image, 0, 0);
  $("frame").value = index;
  $("when").textContent = frameTime(frames[index]);
}

function startReplay() {
  replaying = true;
  document.body.classList.add("replaying");
  $("live").hidden = false;
  $("cursor").hidden = true;
}

function pause() {
  clearTimeout(playTimer);
  playTimer = null;
  $("play").textContent = "Play timelapse";
}

function backToLive() {
  pause();
  replaying = false;
  frameRequest++;
  document.body.classList.remove("replaying");
  $("live").hidden = true;
  draw();
  loadFrames().catch(() => {});
}

function replayFailed(error) {
  say(error.message, true);
  backToLive();
}

$("play").addEventListener("click", () => {
  if (playTimer !== null) return pause();
  let index = replaying && Number($("frame").value) < frames.length - 1 ? Number($("frame").value) : 0;
  startReplay();
  $("play").textContent = "Pause";
  const next = async () => {
    const mine = playTimer;
    try { await showFrame(index); } catch (error) { return replayFailed(error); }
    if (playTimer !== mine) return; // paused while the picture loaded
    if (++index >= frames.length) return pause();
    playTimer = setTimeout(next, FRAME_MS);
  };
  playTimer = setTimeout(next, 0);
});
$("frame").addEventListener("input", () => {
  pause();
  startReplay();
  showFrame(Number($("frame").value)).catch(replayFailed);
});
$("live").addEventListener("click", backToLive);

// Keep asking. Each request waits for the one before it, and hidden tabs rest.

let canvasFailed = false;
function repeat(work, wait, failed) {
  const run = async () => {
    if (!document.hidden) {
      try { await work(); } catch (error) { failed(error); }
    }
    setTimeout(run, wait);
  };
  run();
}

repeat(async () => {
  await loadCanvas();
  if (canvasFailed) say("The canvas is up to date again.");
  canvasFailed = false;
}, CANVAS_MS, (error) => {
  canvasFailed = true;
  say(error instanceof TypeError ? "Cannot reach the app. Trying again." : error.message, true);
});
repeat(loadStatus, STATUS_MS, () => {});
repeat(loadFrames, 10000, () => {});
showKey();
