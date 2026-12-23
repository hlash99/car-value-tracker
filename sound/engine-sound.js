// Engine sound for the value table: one engine at a time, off until asked for.
import ENGINES from './engines.js?v=1';

const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 9h2l1.5-2h5l2 2.5H19V12h1.5v-1.5H22v7h-1.5V16H19l-2.5 3H9l-2-2.5H5V9z M2.5 10v6 M2.5 13H5 M10.5 4.5h5 M13 4.5V7"/></svg>';
const SPEAKER = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 9.5v5h3.5L12 18.5v-13L7.5 9.5z M15.5 9a4.2 4.2 0 0 1 0 6 M18 6.5a7.8 7.8 0 0 1 0 11"/></svg>';
const IDLE_LIMIT = 30000, HOLD_MS = 200, VOL_KEY = 'cv_engine_vol';
const table = document.getElementById('valTable');
const supported = 'AudioWorkletNode' in window && window.isSecureContext;

let ctx = null, node = null, loading = null;
let car = null;                       // the car whose engine is on
let session = 0, runId = 0;           // tag messages, so a late reply from the last engine or run is ignored
let running = false, inRun = false, lastTouch = 0, watch = 0;

// ---- table rows ----
function markRows() {
  table.querySelectorAll('tr[data-car]').forEach(tr => {
    const name = tr.dataset.car, td = tr.cells[0];
    if (!ENGINES[name] || !td) return;
    let b = td.querySelector('.eng');
    if (!b) {
      b = document.createElement('button');
      b.type = 'button'; b.className = 'eng'; b.dataset.eng = name;
      b.innerHTML = ICON + '<span class="lb"></span>';
      td.classList.add('has-eng'); td.append(b);
    }
    const on = name === car;
    b.classList.toggle('on', on);
    b.title = on ? 'Stop engine' : 'Hear the ' + ENGINES[name].label;
    b.setAttribute('aria-label', on ? `Stop ${name} engine` : `Start simulated engine for ${name}`);
    b.querySelector('.lb').textContent = on ? 'Stop' : 'Listen';
  });
}

// ---- the strip ----
const bar = document.createElement('section');
bar.className = 'engbar'; bar.setAttribute('aria-label', 'Engine sound');
bar.innerHTML = `
  <div class="who"><div class="nm"><span class="dot"></span><span class="n"></span></div><div class="sp"></div></div>
  <div class="dial" aria-hidden="true">
    <div class="read"><span class="rpm">0</span><span class="u">RPM</span><span class="lim">LIMIT</span><span class="gear">N</span></div>
    <div class="tach"><i></i></div>
  </div>
  <div class="act">
    <div class="pedals"><button type="button" class="rev" title="Tap for a blip, hold to rev" aria-label="Rev engine. Press for a blip, hold to accelerate.">Rev<span class="hold"> · hold</span></button>
    <button type="button" class="run">Run gears</button></div>
    <button type="button" class="stop">Stop</button>
  </div>
  <div class="foot"><span class="note"></span>
    <label class="vol">${SPEAKER}<span class="eng-sr">Engine volume</span><input type="range" min="0" max="100" step="1"></label></div>`;
const live = document.createElement('div');        // outside the strip, so "stopped" is still announced
live.className = 'eng-sr'; live.setAttribute('role', 'status');
const $ = s => bar.querySelector(s);
const ui = { n: $('.n'), dot: $('.dot'), sp: $('.sp'), rpm: $('.rpm'), lim: $('.lim'), gear: $('.gear'), tach: $('.tach i'), rev: $('.rev'), run: $('.run'), stop: $('.stop'), note: $('.note'), vol: $('.vol input') };
const ready = on => { ui.rev.disabled = ui.run.disabled = !on; };
const NOTE = 'Simulated from each engine’s layout. Not a recording.';
const say = t => { live.textContent = t; };

function setRun(on) {
  inRun = on; ui.run.textContent = on ? 'End run' : 'Run gears';
  ui.run.setAttribute('aria-label', on ? 'End the automatic run' : 'Run through gears automatically');
}
function readout(rpm, gear, limit) {
  const red = ENGINES[car].redline;
  ui.rpm.textContent = (Math.round(rpm / 10) * 10).toLocaleString('en-US');
  ui.tach.style.setProperty('--r', Math.min(100, rpm / red * 96).toFixed(1) + '%');
  ui.gear.textContent = gear || 'N';
  ui.lim.classList.toggle('on', limit);
}

// ---- audio ----
const phone = matchMedia('(max-width:560px) and (pointer:coarse)');   // no slider there: the phone's own volume buttons do it
const gainOf = v => Math.pow((phone.matches ? 70 : v) / 100, 1.5);
const send = m => node && node.port.postMessage(m);
function audioMode(type) { try { if (navigator.audioSession) navigator.audioSession.type = type; } catch { /* optional */ } }   // iPhone: play even with the ring switch off
function load() {
  return loading ||= (async () => {
    ctx = new AudioContext({ sampleRate: 48000, latencyHint: 'interactive' });
    const resumed = ctx.resume();                                  // must be asked for inside the click
    await ctx.audioWorklet.addModule(new URL('./engine-worklet.js?v=1', import.meta.url));
    await resumed;
    node = new AudioWorkletNode(ctx, 'engine-sound', { numberOfInputs: 0, outputChannelCount: [2] });
    node.connect(ctx.destination);
    node.port.onmessage = onMessage;
    node.onprocessorerror = () => { node = null; loading = null; ctx.close(); fail(); };
  })().catch(e => { loading = null; try { ctx && ctx.close(); } catch { /* already closed */ } throw e; });
}
function onMessage({ data: m }) {
  if (m.type === 'tick') {
    if (m.id !== session || !car) return;
    if (!running) { running = true; lastTouch = performance.now(); ready(true); }
    readout(m.rpm, m.gear, m.limit);
  } else if (m.type === 'rundone') {
    if (!inRun || m.run !== runId) return;
    setRun(false); lastTouch = performance.now(); if (!m.cancelled) say('Run finished');
  } else if (m.type === 'stopped' && !car) { ctx.suspend(); audioMode('auto'); }
}
function fail() { audioMode('auto'); if (!car) return; close(); alertLine('Engine sound could not start in this browser.'); }
function alertLine(t) { ui.note.textContent = t; say(t); bar.classList.add('open'); setTimeout(() => { if (!car) bar.classList.remove('open'); }, 4000); }

async function start(name) {
  const spec = ENGINES[name];
  release(); car = name; running = false; setRun(false); ready(false);
  const mine = ++session;
  const row = [...table.querySelectorAll('tr[data-car]')].find(tr => tr.dataset.car === name), dot = row && row.querySelector('.dot');
  ui.n.textContent = name; ui.dot.style.background = dot ? dot.style.background : ''; ui.sp.textContent = spec.label; ui.note.textContent = NOTE;
  readout(0, 0, false); markRows();
  bar.classList.add('open'); document.body.classList.add('eng-open');
  lastTouch = performance.now(); clearInterval(watch);
  watch = setInterval(() => { if (!inRun && held === null && performance.now() - lastTouch > IDLE_LIMIT) stop(); }, 1000);
  audioMode('playback');
  try {
    const loaded = load(), awake = ctx.state === 'running' ? null : ctx.resume();
    await loaded; await awake;
  } catch (e) { console.warn('engine sound', e); if (mine === session) fail(); return; }
  if (mine !== session || !car) { if (!car) { ctx.suspend(); audioMode('auto'); } return; }   // changed or stopped while loading
  send({ type: 'volume', value: gainOf(ui.vol.value) });
  send({ type: 'start', id: mine, spec });
  say(`${name} engine started`);
}
function close() {
  clearInterval(watch); release(); setRun(false); ready(false);
  const was = car, focused = bar.contains(document.activeElement);
  car = null; running = false;
  bar.classList.remove('open'); document.body.classList.remove('eng-open'); markRows();
  if (focused && was) { const b = [...table.querySelectorAll('.eng')].find(x => x.dataset.eng === was); if (b) b.focus({ preventScroll: true }); }
  return was;
}
function stop() { if (!car) return; const was = close(); send({ type: 'stop' }); say(`${was} engine stopped`); }

// ---- the gas pedal: a tap is a blip, holding keeps it open ----
let held = null, open = false, holdTimer = 0;       // held: which finger or key is on the pedal
function press(by) {
  if (held !== null || !running) return;
  held = by; ui.rev.classList.add('down'); lastTouch = performance.now(); setRun(false);
  send({ type: 'blip' });
  holdTimer = setTimeout(() => { open = true; send({ type: 'gas', value: 1 }); }, HOLD_MS - 20);     // before the blip lets go
}
function release(by) {                              // no argument: whoever holds it
  if (held === null || (by !== undefined && by !== held)) return;
  held = null; clearTimeout(holdTimer); ui.rev.classList.remove('down'); lastTouch = performance.now();
  if (open) { open = false; send({ type: 'gas', value: 0 }); }
}
const isPedalKey = e => e.key === ' ' || e.key === 'Enter';
ui.rev.addEventListener('pointerdown', e => { if (e.button) return; press(e.pointerId); if (held === e.pointerId) ui.rev.setPointerCapture(e.pointerId); });
for (const t of ['pointerup', 'pointercancel', 'lostpointercapture']) ui.rev.addEventListener(t, e => release(e.pointerId));
ui.rev.addEventListener('blur', () => release());
ui.rev.addEventListener('contextmenu', e => e.preventDefault());
ui.rev.addEventListener('keydown', e => { if (!isPedalKey(e)) return; e.preventDefault(); if (!e.repeat) press(e.key); });
ui.rev.addEventListener('keyup', e => { if (isPedalKey(e)) { e.preventDefault(); release(e.key); } });
ui.rev.addEventListener('click', e => { if (e.detail === 0 && held === null && running && performance.now() - lastTouch > 400) { lastTouch = performance.now(); setRun(false); send({ type: 'blip' }); } });   // screen readers

ui.run.onclick = () => { lastTouch = performance.now(); if (inRun) { setRun(false); send({ type: 'endrun' }); } else { setRun(true); send({ type: 'run', run: ++runId }); } };
ui.stop.onclick = stop;
ui.vol.oninput = () => { lastTouch = performance.now(); send({ type: 'volume', value: gainOf(ui.vol.value) }); try { localStorage.setItem(VOL_KEY, ui.vol.value); } catch { /* private mode */ } };
{ let v = null; try { v = localStorage.getItem(VOL_KEY); } catch { /* private mode */ } ui.vol.value = v === null || !isFinite(v) ? 35 : v; }

if (supported && table) {
  document.body.append(bar, live); ready(false);
  table.addEventListener('click', e => { const b = e.target.closest('.eng'); if (!b) return; b.dataset.eng === car ? stop() : start(b.dataset.eng); });
  new MutationObserver(markRows).observe(table, { childList: true });
  markRows();
  addEventListener('keydown', e => { if (e.key === 'Escape' && car) stop(); });
  addEventListener('blur', () => release());
  addEventListener('pagehide', stop);
  document.addEventListener('visibilitychange', () => { if (document.hidden && car) { stop(); if (ctx) ctx.suspend(); audioMode('auto'); } });
}
