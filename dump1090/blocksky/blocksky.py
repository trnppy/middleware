#!/usr/bin/env python3
"""
BlockSky - a single-file, block world themed ADS-B tracker.
Stdlib only. Sits in front of your dump1090-fa container and serves
a pixel-art map limited to your local airspace.

Usage:
    python3 blocksky.py                 # expects dump1090 on 127.0.0.1:8080
    python3 blocksky.py --port 30080 --dump1090 http://127.0.0.1:8080
"""
import argparse
import json
import time
import urllib.request
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# ---------------------------------------------------------------- config ----
# Bounding box: Baltimore (SW) -> Newark (NE). Edit freely.
BBOX = {
    "lat_min": 38.75,
    "lat_max": 41.00,
    "lon_min": -77.10,
    "lon_max": -73.95,
}
# Center/radius handed to dump1090 so it only streams local traffic upstream.
CENTER_LAT = 39.87
CENTER_LON = -75.40
RADIUS_KM = 200

# Set these to your home coordinates to drop a "spawn point" (red bed) on the map.
HOME = None  # e.g. {"lat": 40.05, "lon": -75.10, "name": "HOME"}

AIRPORTS = [
    {"icao": "PHL", "name": "Philadelphia Intl",  "lat": 39.872, "lon": -75.243},
    {"icao": "EWR", "name": "Newark Liberty",     "lat": 40.692, "lon": -74.169},
    {"icao": "BWI", "name": "Baltimore/Wash",     "lat": 39.175, "lon": -76.668},
    {"icao": "TEB", "name": "Teterboro",          "lat": 40.850, "lon": -74.061},
    {"icao": "ILG", "name": "Wilmington",         "lat": 39.674, "lon": -75.606},
    {"icao": "ACY", "name": "Atlantic City",      "lat": 39.457, "lon": -74.577},
    {"icao": "DCA", "name": "Ronald Reagan",      "lat": 38.852, "lon": -77.038},
]

# Cities are labels only -- clean terrain, no building textures.
CITIES = [
    {"name": "PHILADELPHIA", "lat": 39.95, "lon": -75.16},
    {"name": "CAMDEN",       "lat": 39.92, "lon": -75.07},
    {"name": "WILMINGTON",   "lat": 39.76, "lon": -75.55},
    {"name": "NORRISTOWN",   "lat": 40.13, "lon": -75.34},
    {"name": "PRINCETON",    "lat": 40.36, "lon": -74.66},
    {"name": "READING",      "lat": 40.34, "lon": -75.92},
    {"name": "TRENTON",      "lat": 40.23, "lon": -74.76},
]

# Farmland zones: crop-field patchwork instead of endless forest.
FARMLANDS = [
    {"lat": 39.85, "lon": -75.75, "rx": 0.30, "ry": 0.20},  # Chester County PA
    {"lat": 39.35, "lon": -75.55, "rx": 0.28, "ry": 0.22},  # southern Delaware
    {"lat": 39.55, "lon": -75.95, "rx": 0.20, "ry": 0.15},  # rural Delaware
    {"lat": 40.05, "lon": -74.85, "rx": 0.20, "ry": 0.17},  # Bucks County PA
    {"lat": 40.45, "lon": -74.90, "rx": 0.18, "ry": 0.15},  # central NJ
    {"lat": 40.35, "lon": -76.20, "rx": 0.25, "ry": 0.18},  # toward Lancaster Co
]

# Stylized water shapes (pixel-map, not survey-grade).
# Each entry: list of (lat, lon, half_width_deg) polylines -> rivers/bays.
WATER_PATHS = [
    # Delaware River (Trenton -> Philly -> upper bay)
    [(40.25, -74.77, 0.020), (40.05, -74.90, 0.025), (39.90, -75.14, 0.030),
     (39.70, -75.42, 0.035), (39.60, -75.50, 0.040)],
    # Delaware Bay
    [(39.60, -75.48, 0.050), (39.40, -75.42, 0.070), (39.20, -75.30, 0.090),
     (39.05, -75.20, 0.120), (38.92, -75.08, 0.100)],
    # Cape May Inlet out to the ocean
    [(38.93, -75.02, 0.030), (38.92, -74.85, 0.030), (38.90, -74.65, 0.030)],
    # Chesapeake Bay (north end)
    [(39.60, -75.88, 0.040), (39.50, -76.16, 0.060), (39.30, -76.36, 0.070),
     (39.10, -76.48, 0.080), (38.95, -76.45, 0.080), (38.75, -76.35, 0.090)],
]
# Atlantic coastline: everything east of this line is ocean.
COAST = [
    (41.00, -73.70), (40.90, -73.90), (40.75, -73.95), (40.60, -74.03),
    (40.30, -74.04), (39.90, -74.07), (39.60, -74.22), (39.40, -74.36),
    (39.10, -74.62), (38.95, -74.90), (38.70, -75.10),
]

DUMP1090 = "http://127.0.0.1:8080"
PORT = 30080
CACHE_TTL = 0.35  # seconds; shields dump1090 from double-polling

CONFIG = {
    "bbox": BBOX,
    "airports": AIRPORTS,
    "cities": CITIES,
    "farmlands": FARMLANDS,
    "waterPaths": WATER_PATHS,
    "coast": COAST,
    "home": HOME,
}

# ------------------------------------------------------------------- html ----
HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>BlockSky - ADS-B Tracker</title>
<link href="https://fonts.googleapis.com/css2?family=Press+Start+2P&display=swap" rel="stylesheet">
<style>
  :root{
    --ui:#c6c6c6; --ui-dark:#555555; --ui-light:#ffffff;
    --dirt:#8b5a2b; --dirt-dark:#6b441f;
    --grass:#77b255; --panel-bg:#1d1d23;
    --text:#fff; --accent:#55ff55; --danger:#ff5555;
  }
  *{box-sizing:border-box; margin:0; padding:0;}
  html,body{height:100%;}
  body{
    background:var(--panel-bg);
    background-image:
      repeating-linear-gradient(0deg, rgba(255,255,255,.02) 0 2px, transparent 2px 24px),
      repeating-linear-gradient(90deg, rgba(0,0,0,.15) 0 2px, transparent 2px 24px);
    color:var(--text);
    font-family:"Press Start 2P","Courier New",monospace;
    font-size:10px;
    image-rendering:pixelated;
    padding:12px;
  }
  h1{
    font-size:18px; letter-spacing:2px; margin-bottom:12px;
    text-shadow:3px 3px 0 #3f3f3f;
    background:var(--dirt);
    background-image:
      repeating-linear-gradient(45deg, rgba(0,0,0,.12) 0 8px, transparent 8px 16px);
    border:4px solid; border-color:var(--ui-light) var(--ui-dark) var(--ui-dark) var(--ui-light);
    padding:12px;
    display:flex; align-items:center; gap:14px; flex-wrap:wrap;
  }
  h1 .pick{font-size:22px;}
  h1 .spacer{flex:1;}
  #status{font-size:10px;}
  #status.ok{color:var(--accent);}
  #status.bad{color:var(--danger);}
  .layout{display:flex; gap:12px; flex-wrap:wrap; align-items:flex-start;}
  /* inventory-style panel */
  .panel{
    background:var(--ui);
    color:#3f3f3f;
    border:4px solid;
    border-color:var(--ui-light) var(--ui-dark) var(--ui-dark) var(--ui-light);
    padding:8px;
  }
  .panel .title{
    color:#3f3f3f; font-size:10px; margin-bottom:8px; text-align:center;
  }
  #mapWrap{position:relative; line-height:0;}
  canvas{display:block; background:#000;}
  #tooltip{
    position:absolute; pointer-events:none; display:none; z-index:5;
    background:rgba(16,0,16,.94);
    border:2px solid #2d0a63; outline:2px solid #100010;
    color:#fff; padding:8px 10px; font-size:9px; line-height:1.7;
    max-width:240px; white-space:nowrap;
  }
  #tooltip .cs{color:#ffff55;}
  /* right column */
  #side{width:340px; display:flex; flex-direction:column; gap:12px;}
  .stats{display:grid; grid-template-columns:1fr 1fr; gap:8px;}
  .slot{
    background:var(--ui); color:#3f3f3f;
    border:3px solid; border-color:#373737 #fff #fff #373737;
    padding:8px; min-height:52px;
  }
  .slot .lbl{font-size:8px; color:#4c4c4c; margin-bottom:6px;}
  .slot .val{font-size:13px; color:#000;}
  .slot .val.small{font-size:10px;}
  #hearts{font-size:11px; letter-spacing:2px; color:var(--danger);
    text-shadow:1px 1px 0 #3f0000;}
  .btnrow{display:flex; gap:6px; flex-wrap:wrap; margin-top:8px;}
  button.mc{
    font-family:inherit; font-size:9px; cursor:pointer;
    background:#7d7d7d; color:#fff; text-shadow:2px 2px 0 #3f3f3f;
    border:3px solid; border-color:#fff #3a3a3a #3a3a3a #fff;
    padding:8px 10px;
  }
  button.mc:hover{background:#8b9fa9;}
  button.mc.on{background:#3aac3a; border-color:#c8ffc8 #145214 #145214 #c8ffc8;}
  #selected{min-height:96px;}
  #selected .grid{display:grid; grid-template-columns:auto 1fr; gap:4px 10px; font-size:9px;}
  #selected .k{color:#4c4c4c;}
  #listWrap{max-height:420px; overflow-y:auto;}
  .row{
    display:flex; align-items:center; gap:8px;
    background:var(--ui); color:#202020;
    border:3px solid; border-color:#fff #373737 #373737 #fff;
    padding:6px 8px; margin-bottom:5px; cursor:pointer; font-size:9px;
  }
  .row:hover{background:#b7b7c7;}
  .row.sel{background:#dfeec9; border-color:#145214 #c8ffc8 #c8ffc8 #145214;}
  .row .chip{width:14px; height:14px; flex:none; border:2px solid #000;}
  .row .cs{width:88px; overflow:hidden;}
  .row .alt{width:70px; text-align:right; color:#003c0f;}
  .row .gs{width:64px; text-align:right; color:#0c2c50;}
  .row.emg{background:#e6b1b1;}
  .row.emg .cs{color:#7a0000;}
  #listHead{display:flex; gap:8px; font-size:8px; color:#4c4c4c; padding:0 8px 5px;}
  #listHead .cs{width:88px;} #listHead .alt{width:70px; text-align:right;}
  #listHead .gs{width:64px; text-align:right;}
  #search{
    width:100%; font-family:inherit; font-size:9px; padding:7px 8px; margin-bottom:8px;
    background:#000; color:#e0e0e0; border:3px solid; border-color:#373737 #fff #fff #373737;
    outline:none;
  }
  #search::placeholder{color:#666;}
  .hint{font-size:8px; color:#9a9a9a; margin-top:10px; line-height:1.8;}
  ::-webkit-scrollbar{width:12px;} ::-webkit-scrollbar-track{background:#1d1d23;}
  ::-webkit-scrollbar-thumb{background:var(--ui); border:2px solid #000;}
</style>
</head>
<body>
<h1><span class="pick">&#x26CF;</span> BLOCKSKY <span style="font-size:9px;color:#ffd">ADS-B</span>
  <span class="spacer"></span><span id="status">connecting...</span></h1>

<div class="layout">
  <div class="panel" id="mapWrap">
    <canvas id="map" width="860" height="700"></canvas>
    <div id="tooltip"></div>
  </div>

  <div id="side">
    <div class="panel">
      <div class="title">--- SERVER STATUS ---</div>
      <div class="stats">
        <div class="slot"><div class="lbl">PLAYERS ONLINE</div><div class="val" id="stAircraft">0</div></div>
        <div class="slot"><div class="lbl">MSGS / SEC</div><div class="val" id="stMsgs">0</div></div>
        <div class="slot"><div class="lbl">RECEIVER</div><div class="val small" id="stRx">?</div></div>
        <div class="slot"><div class="lbl">SIGNAL</div><div id="hearts"></div></div>
        <div class="slot"><div class="lbl">NEAR HOME (&lt;20NM)</div><div class="val" id="stNear">--</div></div>
      </div>
      <div class="btnrow">
        <button class="mc" data-int="1000">1s</button>
        <button class="mc on" data-int="2000">2s</button>
        <button class="mc" data-int="5000">5s</button>
        <button class="mc" id="btnSort">sort: name</button>
        <button class="mc" id="btnClear">clear sel</button>
      </div>
    </div>

    <div class="panel" id="selected">
      <div class="title">--- SELECTED ---</div>
      <div id="selBody" class="grid"><span style="color:#4c4c4c">click a plane on the map</span></div>
    </div>

    <div class="panel">
      <div class="title">--- TRAFFIC (<span id="stCount">0</span>) ---</div>
      <input id="search" placeholder="search callsign / hex / type / sqwk" autocomplete="off">
      <div id="listHead"><span class="cs">CALLSIGN</span><span class="alt">ALT</span><span class="gs">SPD</span></div>
      <div id="listWrap"></div>
    </div>
  </div>
</div>

<div class="hint">
  green = normal &nbsp;|&nbsp; yellow = on the ground &nbsp;|&nbsp; red = emergency (7500/7600/7700)<br>
  hover a plane for info, click to select (yellow trail + a pulsing heading beam).
  search filters the traffic list. map covers philadelphia / newark / baltimore airspace.
</div>

<script>
"use strict";
const CFG = __CONFIG__;

// ------------------------------------------------------------- projection --
const B = CFG.bbox;
const LAT0 = 39.9;                       // reference latitude for x-scaling
const COS = Math.cos(LAT0 * Math.PI / 180);
const canvas = document.getElementById("map");
const ctx = canvas.getContext("2d");

function fit() {
  const dpr = window.devicePixelRatio || 1;
  const cssW = Math.min(860, window.innerWidth - 400);
  const spanX = (B.lon_max - B.lon_min) * COS;
  const spanY = (B.lat_max - B.lat_min);
  const cssH = Math.round(cssW * spanY / spanX);
  canvas.style.width = cssW + "px"; canvas.style.height = cssH + "px";
  canvas.width = Math.round(cssW * dpr); canvas.height = Math.round(cssH * dpr);
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  return {w: cssW, h: cssH};
}
let DIM = fit();
const PPD = DIM.w / ((B.lon_max - B.lon_min) * COS);
const px = (lon) => (lon - B.lon_min) * COS * PPD;
const py = (lat) => (B.lat_max - lat) * PPD;

// ------------------------------------------------------------- terrain -----
function hash(i, j) {  // deterministic pseudo-random per cell, uniform in [0,1)
  // NOTE: h ^ (h >> 16) always has a cleared sign bit (the sign cancels),
  // so we divide by 2^31 -- dividing by 2^32 would trap output in [0, 0.5).
  let h = (i * 374761393 + j * 668265263) ^ 0x5bf03635;
  h = (h ^ (h >> 13)) * 1274126177;
  return ((h ^ (h >> 16)) >>> 0) / 2147483648;
}
function vnoise(x, y) {  // smooth value noise in [0,1]: coherent blobs, not confetti
  const xi = Math.floor(x), yi = Math.floor(y);
  const xf = x - xi, yf = y - yi;
  const u = xf * xf * (3 - 2 * xf), v = yf * yf * (3 - 2 * yf);
  const a = hash(xi, yi), b = hash(xi + 1, yi), c = hash(xi, yi + 1), d = hash(xi + 1, yi + 1);
  return a + (b - a) * u + (c - a) * v + (a - b - c + d) * u * v;
}
function fbm(x, y) {     // a few octaves of value noise
  return 0.55 * vnoise(x, y) + 0.30 * vnoise(x * 2.1 + 31.7, y * 2.1 + 17.3)
       + 0.15 * vnoise(x * 4.3 + 7.1, y * 4.3 + 3.9);
}
function segDist(px_, py_, ax, ay, bx, by) {
  const dx = bx - ax, dy = by - ay;
  const L2 = dx * dx + dy * dy;
  let t = L2 ? ((px_ - ax) * dx + (py_ - ay) * dy) / L2 : 0;
  t = Math.max(0, Math.min(1, t));
  const cx = ax + t * dx, cy = ay + t * dy;
  return Math.hypot(px_ - cx, py_ - cy);
}
function inPaths(lat, lon) {  // scaled degree-space so bays look right
  const x = lon * COS, y = lat;
  for (const path of CFG.waterPaths) {
    for (let k = 0; k < path.length - 1; k++) {
      const [la1, lo1, w1] = path[k], [la2, lo2, w2] = path[k + 1];
      const w = (w1 + w2) / 2;
      if (segDist(x, y, lo1 * COS, la1, lo2 * COS, la2) < w) return true;
    }
  }
  return false;
}
function eastOfCoast(lat, lon) {
  const c = CFG.coast;
  if (lat >= c[0][0]) return lon > c[0][1];
  if (lat <= c[c.length - 1][0]) return lon > c[c.length - 1][1];
  for (let i = 0; i < c.length - 1; i++) {
    if (lat <= c[i][0] && lat >= c[i + 1][0]) {
      const t = (c[i][0] - lat) / (c[i][0] - c[i + 1][0]);
      return lon > c[i][1] + t * (c[i + 1][1] - c[i][1]);
    }
  }
  return false;
}
const GRASS = ["#77b255", "#6fa34b", "#7fba5e", "#6a9c46", "#82b45f", "#5d8f3d"];
const TREES = ["#3e7a28", "#356b22", "#2f5e1e"];
const WATER = ["#3b6fd1", "#3767c4", "#4076da"];
const CROPS = ["#c9b458", "#d3c46e", "#a8c66c", "#93b25a", "#8f6b3f", "#bfae62"];
const SAND = ["#d9c98f", "#d2c186"];

function ellipseLevel(lat, lon, e) {  // 1 = core, fades toward 0 at the edge
  const dx = (lon - e.lon) / e.rx, dy = (lat - e.lat) / e.ry;
  const d = dx * dx + dy * dy;
  if (d <= 0.65) return 1;
  if (d <= 1.30) return Math.max(0, (1.30 - d) / 0.65);
  return 0;
}
function waterAt(lat, lon) {
  return eastOfCoast(lat, lon) || inPaths(lat, lon);
}

const terrain = document.createElement("canvas");
function buildTerrain() {
  terrain.width = canvas.width; terrain.height = canvas.height;
  const tc = terrain.getContext("2d");
  tc.setTransform(canvas.width / DIM.w, 0, 0, canvas.height / DIM.h, 0, 0);
  const CELL = 0.02;                       // degrees per block
  const cw = CELL * COS * PPD + 1, ch = CELL * PPD + 1;
  let i = 0, j = 0;
  for (let lat = B.lat_max; lat > B.lat_min; lat -= CELL, j++) {
    i = 0;
    const clat = lat - CELL / 2;
    for (let lon = B.lon_min; lon < B.lon_max; lon += CELL, i++) {
      const clon = lon + CELL / 2;
      const x = px(lon), y = py(lat);
      if (waterAt(clat, clon)) {              // smooth depth tones, rare glints
        const w = vnoise(clon * 7, clat * 7);
        tc.fillStyle = w < 0.42 ? WATER[0] : (w < 0.85 ? WATER[1] : WATER[2]);
        tc.fillRect(x - 0.5, y - ch, cw, ch);
        continue;
      }
      let farm = false;
      for (const fm of CFG.farmlands)
        if (ellipseLevel(clat, clon, fm) >= 1) { farm = true; break; }
      const beach = !farm &&
        (waterAt(clat - CELL, clon) || waterAt(clat + CELL, clon) ||
         waterAt(clat, clon - CELL) || waterAt(clat, clon + CELL));
      const g = fbm(clon * 3, clat * 3);      // meadow shade, smooth ripples
      const grassCol = GRASS[Math.min(GRASS.length - 1, Math.floor(g * GRASS.length))];
      let col;
      if (beach) {
        col = SAND[vnoise(clon * 9, clat * 9) < 0.5 ? 0 : 1];
      } else if (farm) {
        const P = 0.13;                       // big coherent fields (~14 km)
        col = CROPS[Math.floor(hash(Math.floor(lon / P) * 31 + 7,
                                    Math.floor(lat / P) * 17 + 3) * CROPS.length)];
      } else {
        const f = fbm(clon * 2.2 + 100, clat * 2.2 + 100);
        if (f > 0.62) {                       // forest: one contiguous canopy
          const t = fbm(clon * 8 + 40, clat * 8 + 40);
          col = t < 0.38 ? TREES[0] : (t < 0.72 ? TREES[1] : TREES[2]);
        } else if (f > 0.55) {                // woodland fringe
          col = vnoise(clon * 16, clat * 16) < (f - 0.55) * 8 ? TREES[1] : grassCol;
        } else if (hash(i, j) < 0.004) {      // lone farmstead tree
          col = TREES[1];
        } else {
          col = grassCol;
        }
      }
      tc.fillStyle = col;
      tc.fillRect(x - 0.5, y - ch, cw, ch);
    }
  }
  // airports: runways + tags
  tc.textAlign = "center";
  for (const a of CFG.airports) {
    const x = px(a.lon), y = py(a.lat);
    tc.fillStyle = "#202020"; tc.fillRect(x - 11, y - 4, 22, 8);
    tc.fillStyle = "#8d8d8d"; tc.fillRect(x - 9, y - 2, 18, 4);
    tc.fillStyle = "#fff";
    for (let d = -7; d <= 5; d += 5) tc.fillRect(x + d, y - 0.5, 3, 1);
    tc.font = '8px "Press Start 2P", monospace';
    tc.fillStyle = "#000"; tc.fillText(a.icao, x + 1, y + 15);
    tc.fillStyle = "#ffff55"; tc.fillText(a.icao, x, y + 14);
  }
  // cities: clean labels, no graphics
  tc.textAlign = "center";
  tc.font = '7px "Press Start 2P", monospace';
  for (const c of CFG.cities) {
    const x = px(c.lon), y = py(c.lat);
    tc.fillStyle = "#000"; tc.fillText(c.name, x + 1, y + 4);
    tc.fillStyle = "#fff"; tc.fillText(c.name, x, y + 3);
  }
  if (CFG.home) {  // the spawn bed
    const x = px(CFG.home.lon), y = py(CFG.home.lat);
    tc.fillStyle = "#7a4a21"; tc.fillRect(x - 9, y - 7, 18, 14);
    tc.fillStyle = "#a83232"; tc.fillRect(x - 7, y - 5, 14, 8);
    tc.fillStyle = "#e8e8e8"; tc.fillRect(x - 7, y - 5, 14, 3);
    tc.font = '8px "Press Start 2P", monospace';
    tc.fillStyle = "#000"; tc.fillText(CFG.home.name || "HOME", x + 1, y + 18);
    tc.fillStyle = "#fff"; tc.fillText(CFG.home.name || "HOME", x, y + 17);
  }
}
buildTerrain();
window.addEventListener("resize", () => { DIM = fit(); buildTerrain(); });

// ------------------------------------------------------------- state -------
let aircraft = {};          // hex -> obj
const trails = {};          // hex -> [[lon,lat],...] recent positions
let selected = null;
let sortMode = "name";      // "name" or "dist"
let intervalMs = 2000;
let lastMsgs = null, lastMsgTime = 0, msgsPerSec = 0;
let connected = false, rxName = "?";
let mouse = null;

function sanitize(s) { return String(s || "").replace(/[^A-Za-z0-9 _-]/g, "").slice(0, 12); }
function isEmergency(a) {
  return a.squawk === "7700" || a.squawk === "7500" || a.squawk === "7600";
}
function colorOf(a) {
  if (isEmergency(a)) return "#ff5555";
  if (a.alt_baro === "ground" || a.alt_geom === "ground") return "#ffcc33";
  return "#e9e9e9";
}

async function fetchData() {
  try {
    const r = await fetch("/data/aircraft.json");
    if (!r.ok) throw new Error(r.status);
    const d = await r.json();
    connected = true;
    // receiver msg rate
    if (typeof d.messages === "number") {
      const now = performance.now() / 1000;
      if (lastMsgs !== null) {
        const dt = now - lastMsgTime;
        if (dt > 0) msgsPerSec = (d.messages - lastMsgs) / dt;
      }
      lastMsgs = d.messages; lastMsgTime = now;
    }
    const next = {};
    for (const a of d.aircraft || []) {
      if (typeof a.lat !== "number" || typeof a.lon !== "number") continue;
      if (a.seen !== undefined && a.seen > 60) continue;
      if (a.lat < B.lat_min || a.lat > B.lat_max) continue;
      if (a.lon < B.lon_min || a.lon > B.lon_max) continue;
      if (next[a.hex]) next[a.hex] = Object.assign(next[a.hex], a);
      else next[a.hex] = a;
    }
    aircraft = next;
    for (const h in next) {                     // movement history
      const a = next[h];
      const tr = trails[h] || (trails[h] = []);
      tr.push([a.lon, a.lat]);
      if (tr.length > 90) tr.shift();
    }
    for (const h in trails) if (!next[h]) delete trails[h];
    setStatus(true);
  } catch (e) {
    connected = false;
    setStatus(false);
  }
  renderSide();
}
function setStatus(ok) {
  const el = document.getElementById("status");
  el.textContent = ok ? "connected" : "sky network offline";
  el.className = ok ? "ok" : "bad";
}

// ------------------------------------------------------------- drawing -----
function drawBeam(a, t) {   // "dolphin spotlight": pulsing chevrons ahead + Rudolph nose
  const x = px(a.lon), y = py(a.lat);
  const rad = (a.track || 0) * Math.PI / 180;
  const fx = Math.sin(rad), fy = -Math.cos(rad);   // forward (canvas: north = -y)
  const vx = -fy, vy = fx;                         // perpendicular
  // Rudolph: red glowing nose, gently breathing
  const np = 0.5 + 0.5 * Math.sin(t / 220);
  ctx.fillStyle = "rgba(255,70,70," + (0.30 + 0.50 * np).toFixed(3) + ")";
  ctx.beginPath();
  ctx.arc(x + fx * 9, y + fy * 9, 2.5 + 1.6 * np, 0, Math.PI * 2);
  ctx.fill();
  // chevron beam: pulse travels outward, like light leaving the nose
  for (let k = 0; k < 3; k++) {
    const d = 20 + k * 11;
    const cx = x + fx * d, cy = y + fy * d;
    const alpha = 0.22 + 0.68 * Math.max(0, Math.sin(t / 180 - k * 0.9));
    const w = 6;
    const lx = cx - fx * w + vx * w, ly = cy - fy * w + vy * w;
    const rx = cx - fx * w - vx * w, ry = cy - fy * w - vy * w;
    ctx.lineCap = "round";
    ctx.strokeStyle = "rgba(0,0,0," + (alpha * 0.55).toFixed(3) + ")";
    ctx.lineWidth = 4.5;
    ctx.beginPath();
    ctx.moveTo(lx, ly); ctx.lineTo(cx, cy); ctx.lineTo(rx, ry);
    ctx.stroke();
    ctx.strokeStyle = "rgba(255,220,80," + alpha.toFixed(3) + ")";
    ctx.lineWidth = 2.5;
    ctx.beginPath();
    ctx.moveTo(lx, ly); ctx.lineTo(cx, cy); ctx.lineTo(rx, ry);
    ctx.stroke();
  }
}

function drawPlane(x, y, track, col, sel) {
  ctx.save();
  ctx.translate(x, y);
  if (sel) {  // selection box
    ctx.strokeStyle = "#fff"; ctx.lineWidth = 2;
    ctx.strokeRect(-11, -11, 22, 22);
    ctx.strokeStyle = "rgba(0,0,0,.5)"; ctx.strokeRect(-9, -9, 18, 18);
  }
  ctx.rotate((track || 0) * Math.PI / 180);
  ctx.fillStyle = "#000";                       // outline layer
  ctx.fillRect(-3.5, -7, 7, 14);                // fuselage outline
  ctx.fillRect(-8.5, -1.5, 17, 5);              // wing outline
  ctx.fillRect(-4.5, 4.5, 9, 3.5);              // tail outline
  ctx.fillStyle = col;
  ctx.fillRect(-2.5, -6, 5, 12);                // fuselage
  ctx.fillRect(-7.5, -0.5, 15, 3);              // wings
  ctx.fillRect(-3.5, 5.5, 7, 1.5);              // tailplane
  ctx.fillStyle = "#3399ff";
  ctx.fillRect(-1.5, -5, 3, 2.5);               // cockpit
  ctx.restore();
}

function renderMap(t) {
  ctx.drawImage(terrain, 0, 0, DIM.w, DIM.h);
  if (selected && trails[selected] && trails[selected].length > 1) {
    const pts = trails[selected], n = pts.length;   // fading yellow trail
    for (let k = 1; k < n; k++) {
      const x1 = px(pts[k - 1][0]), y1 = py(pts[k - 1][1]);
      const x2 = px(pts[k][0]), y2 = py(pts[k][1]);
      const steps = Math.max(1, Math.ceil(Math.hypot(x2 - x1, y2 - y1) / 7));
      for (let s = 0; s < steps; s++) {
        const f = s / steps;
        ctx.fillStyle = "rgba(255,255,120," + (0.10 + 0.55 * k / n).toFixed(3) + ")";
        ctx.fillRect(x1 + (x2 - x1) * f - 1, y1 + (y2 - y1) * f - 1, 2, 2);
      }
    }
  }
  let hovered = null, hdist = 12;
  const list = Object.values(aircraft).sort((a, b) =>
    (a.hex === selected ? 1 : 0) - (b.hex === selected ? 1 : 0));
  for (const a of list) {
    const x = px(a.lon), y = py(a.lat);
    const isSel = a.hex === selected;
    const pulse = isSel ? 1 + 0.15 * Math.sin(t / 150) : 1;
    ctx.globalAlpha = (a.seen !== undefined && a.seen > 8) ? 0.4 : 1;  // stale fade
    drawPlane(x, y, a.track, colorOf(a), isSel);
    ctx.globalAlpha = 1;
    if (isSel) {
      drawBeam(a, t);
      ctx.strokeStyle = "rgba(255,255,255," + (0.35 + 0.25 * Math.sin(t / 150)) + ")";
      ctx.lineWidth = 2;
      ctx.strokeRect(x - 13 * pulse, y - 13 * pulse, 26 * pulse, 26 * pulse);
    }
    if (mouse) {
      const d = Math.hypot(mouse.x - x, mouse.y - y);
      if (d < hdist) { hdist = d; hovered = a; }
    }
  }
  showTooltip(hovered);
  canvas.style.cursor = hovered ? "pointer" : "default";
}

const tip = document.getElementById("tooltip");
function showTooltip(a) {
  if (!a) { tip.style.display = "none"; return; }
  const alt = (a.alt_baro === "ground" || a.alt_geom === "ground") ? "GROUND"
            : (typeof a.alt_baro === "number" ? a.alt_baro : "?") + " ft";
  const cs = sanitize(a.flight) || ("N" + a.hex.slice(-4).toUpperCase());
  tip.innerHTML =
    '<span class="cs">' + cs + "</span>  " + (a.t || a.hex) + "<br>" +
    "ALT " + alt + " &nbsp; GS " + Math.round(a.gs || 0) + " kt<br>" +
    (a.squawk ? "SQWK " + a.squawk + (isEmergency(a) ? ' <span style="color:#ff5555">!!</span>' : "") : "");
  tip.style.display = "block";
  const w = tip.offsetWidth, wrap = document.getElementById("mapWrap");
  let tx = (mouse ? mouse.x : 0) + 16, ty = (mouse ? mouse.y : 0) + 16;
  if (tx + w > wrap.clientWidth - 8) tx -= w + 28;
  tip.style.left = tx + "px"; tip.style.top = ty + "px";
}

canvas.addEventListener("mousemove", (e) => {
  const r = canvas.getBoundingClientRect();
  mouse = {x: e.clientX - r.left, y: e.clientY - r.top};
});
canvas.addEventListener("mouseleave", () => { mouse = null; tip.style.display = "none"; });
canvas.addEventListener("click", () => {
  if (!mouse) return;
  let best = null, bd = 14;
  for (const a of Object.values(aircraft)) {
    const d = Math.hypot(mouse.x - px(a.lon), mouse.y - py(a.lat));
    if (d < bd) { bd = d; best = a; }
  }
  selected = best ? best.hex : null;
  renderSide();
});
document.getElementById("btnClear").addEventListener("click", () => {
  selected = null; renderSide();
});
document.getElementById("search").addEventListener("input", renderSide);
document.getElementById("btnSort").addEventListener("click", (e) => {
  sortMode = sortMode === "name" ? "dist" : "name";
  e.target.textContent = "sort: " + sortMode;
  renderSide();
});

// ------------------------------------------------------------- side panel --
function fmtAlt(a) {
  if (a.alt_baro === "ground" || a.alt_geom === "ground") return "GND";
  return a.alt_baro !== undefined ? String(a.alt_baro) : "?";
}
function distNm(lat1, lon1, lat2, lon2) {   // good enough for a 200 nm box
  const dx = (lon2 - lon1) * Math.cos((lat1 + lat2) / 2 * Math.PI / 180);
  const dy = lat2 - lat1;
  return 60 * Math.sqrt(dx * dx + dy * dy);
}
function bearingOf(lat1, lon1, lat2, lon2) {
  const dx = (lon2 - lon1) * Math.cos((lat1 + lat2) / 2 * Math.PI / 180);
  const dy = lat2 - lat1;
  return (Math.atan2(dx, dy) * 180 / Math.PI + 360) % 360;
}
function renderSide() {
  const list = Object.values(aircraft);
  document.getElementById("stAircraft").textContent = list.length;
  document.getElementById("stCount").textContent = list.length;
  document.getElementById("stMsgs").textContent = msgsPerSec ? Math.round(msgsPerSec) : 0;
  document.getElementById("stRx").textContent = rxName;
  const hearts = Math.max(0, Math.min(10, Math.round(msgsPerSec / 40)));
  document.getElementById("hearts").textContent =
    "\u2764".repeat(hearts) + "\u25A1".repeat(10 - hearts);
  if (CFG.home) {
    const near = list.filter(a =>
      distNm(CFG.home.lat, CFG.home.lon, a.lat, a.lon) <= 20).length;
    document.getElementById("stNear").textContent = near;
  }

  // selected detail
  const sel = selected && aircraft[selected];
  const sb = document.getElementById("selBody");
  if (!sel) {
    sb.innerHTML = '<span style="color:#4c4c4c">click a plane on the map</span>';
  } else {
    const cs = sanitize(sel.flight) || ("N" + sel.hex.slice(-4).toUpperCase());
    const vr = sel.baro_rate !== undefined ? sel.baro_rate : "?";
    sb.innerHTML =
      '<span class="k">id</span><span>' + cs + " / " + sel.hex.toUpperCase() + "</span>" +
      '<span class="k">alt</span><span>' + fmtAlt(sel) + " ft</span>" +
      '<span class="k">spd</span><span>' + Math.round(sel.gs || 0) + " kt</span>" +
      '<span class="k">hdg</span><span>' + Math.round(sel.track || 0) + "&deg;</span>" +
      '<span class="k">vrate</span><span>' + vr + " ft/min</span>" +
      (sel.squawk ? '<span class="k">sqwk</span><span>' + sel.squawk +
        (isEmergency(sel) ? ' <b style="color:#a00">EMERGENCY</b>' : "") + "</span>" : "") +
      (sel.t ? '<span class="k">type</span><span>' + sel.t + "</span>" : "") +
      (CFG.home ? '<span class="k">dist</span><span>' +
        distNm(CFG.home.lat, CFG.home.lon, sel.lat, sel.lon).toFixed(1) + " nm / " +
        Math.round(bearingOf(CFG.home.lat, CFG.home.lon, sel.lat, sel.lon)) + "&deg;</span>" : "");
  }

  // traffic list (search-filtered, sortable)
  const wrap = document.getElementById("listWrap");
  const q = document.getElementById("search").value.trim().toUpperCase();
  const shown = list.filter(a => !q ||
    sanitize(a.flight).toUpperCase().indexOf(q) >= 0 ||
    a.hex.toUpperCase().indexOf(q) >= 0 ||
    String(a.t || "").toUpperCase().indexOf(q) >= 0 ||
    String(a.squawk || "").indexOf(q) >= 0);
  document.getElementById("stCount").textContent =
    q ? shown.length + "/" + list.length : String(list.length);
  const ref = CFG.home || {lat: 39.87, lon: -75.4};
  const sorted = shown.sort((a, b) => {
    if (sortMode === "dist")
      return distNm(ref.lat, ref.lon, a.lat, a.lon) - distNm(ref.lat, ref.lon, b.lat, b.lon);
    const ca = sanitize(a.flight) || "n" + a.hex, cb = sanitize(b.flight) || "n" + b.hex;
    return ca.localeCompare(cb);
  });
  wrap.innerHTML = sorted.map(a => {
    const cs = sanitize(a.flight) || ("N" + a.hex.slice(-4).toUpperCase());
    const emg = isEmergency(a) ? " emg" : "";
    const selc = a.hex === selected ? " sel" : "";
    return '<div class="row' + emg + selc + '" data-hex="' + a.hex + '">' +
      '<span class="chip" style="background:' + colorOf(a) + '"></span>' +
      '<span class="cs">' + cs + "</span>" +
      '<span class="alt">' + fmtAlt(a) + "</span>" +
      '<span class="gs">' + Math.round(a.gs || 0) + " kt</span></div>";
  }).join("");
  for (const row of wrap.children) {
    row.addEventListener("click", () => { selected = row.dataset.hex; renderSide(); });
  }
}

// refresh-interval buttons
for (const b of document.querySelectorAll("button[data-int]")) {
  b.addEventListener("click", () => {
    document.querySelectorAll("button[data-int]").forEach(x => x.classList.remove("on"));
    b.classList.add("on");
    intervalMs = parseInt(b.dataset.int, 10);
    clearInterval(timer); timer = setInterval(fetchData, intervalMs);
  });
}

// receiver name (best-effort)
fetch("/data/receiver.json").then(r => r.json()).then(d => {
  rxName = sanitize(d.name || d.receiver_name || "?").toUpperCase() || "?";
}).catch(() => {});

function loop(t) { renderMap(t || 0); requestAnimationFrame(loop); }
let timer = setInterval(fetchData, intervalMs);
// sleep the poller while the tab is hidden; wake + refresh on focus
document.addEventListener("visibilitychange", () => {
  if (document.hidden) { clearInterval(timer); timer = null; }
  else if (!timer) { fetchData(); timer = setInterval(fetchData, intervalMs); }
});
fetchData();
requestAnimationFrame(loop);
</script>
</body>
</html>
"""

# ---------------------------------------------------------------- server ----
class Handler(BaseHTTPRequestHandler):
    dump1090 = DUMP1090
    _cache = {}
    _cache_lock = __import__("threading").Lock()

    def log_message(self, *args):  # quiet
        pass

    def _send(self, body: bytes, ctype: str, code: int = 200):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def upstream(self, path: str, params: str = ""):
        """Fetch from dump1090 with a short shared cache."""
        key = path + params
        now = time.monotonic()
        with self._cache_lock:
            hit = self._cache.get(key)
            if hit and now - hit[0] < CACHE_TTL:
                return hit[1]
        url = self.dump1090 + path + params
        try:
            with urllib.request.urlopen(url, timeout=3) as r:
                body = r.read()
            with self._cache_lock:
                self._cache[key] = (now, body)
            return body
        except Exception:
            if hit:
                return hit[1]  # stale is better than nothing
            raise

    def do_GET(self):
        try:
            if self.path in ("/", "/index.html"):
                page = HTML.replace("__CONFIG__", json.dumps(CONFIG))
                self._send(page.encode(), "text/html; charset=utf-8")
            elif self.path.startswith("/data/aircraft.json"):
                params = ("?lat=%s&lon=%s&radius=%s" %
                          (CENTER_LAT, CENTER_LON, RADIUS_KM))
                body = self.upstream("/data/aircraft.json", params)
                self._send(body, "application/json")
            elif self.path.startswith("/data/receiver.json"):
                body = self.upstream("/data/receiver.json")
                self._send(body, "application/json")
            else:
                self._send(b'{"error":"not found"}', "application/json", 404)
        except Exception:
            self._send(b'{"error":"dump1090 unreachable"}',
                       "application/json", 502)

def main():
    global DUMP1090, PORT, CONFIG
    ap = argparse.ArgumentParser(description="BlockSky ADS-B tracker")
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--dump1090", default=DUMP1090,
                    help="URL of the dump1090-fa webserver")
    ap.add_argument("--home", help="home marker as LAT,LON (e.g. 40.05,-75.10)")
    args = ap.parse_args()

    DUMP1090 = args.dump1090.rstrip("/")
    Handler.dump1090 = DUMP1090
    if args.home:
        lat, lon = (float(x) for x in args.home.split(","))
        CONFIG["home"] = {"lat": lat, "lon": lon, "name": "HOME"}

    srv = ThreadingHTTPServer(("0.0.0.0", args.port), Handler)
    print(f"BlockSky running:  http://localhost:{args.port}")
    print(f"dump1090 upstream: {DUMP1090}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass

if __name__ == "__main__":
    main()
