// Runs engines headless: cold start and idle, rev in neutral, a gear run, stop. node check.mjs [part] [parts]
import { Engine, Studio, GearRun } from '../engine-worklet.js';
import specs from '../engines.js';
const part = +(process.argv[2] ?? 0), parts = +(process.argv[3] ?? 1), only = process.argv[4];
const N = 128, L = new Float32Array(N), R = new Float32Array(N), dt = N / 48000;
let bad = 0;
Object.entries(specs).filter(([k], i) => only ? k.includes(only) : i % parts === part).forEach(([name, s]) => {
  const e = new Engine(s), st = new Studio(); e.start();
  let peak = 0, finite = true, stalls = 0, worst = 0;
  const go = (sec, f) => { let e2 = 0, n = 0, rp = 0, lo = 1e9, hi = 0; for (let t = 0; t < sec; t += dt) { f && f(t); st.render(e, L, R, N); for (let i = 0; i < N; i++) { const a = Math.abs(L[i]); if (!(a <= 1)) finite = false; peak = Math.max(peak, a); e2 += L[i] ** 2; } n++; rp += e.rpm; lo = Math.min(lo, e.rpm); hi = Math.max(hi, e.rpm); } return { rms: Math.sqrt(e2 / n / N), rpm: rp / n, lo, hi }; };
  const t0 = performance.now();
  go(8); const idle = go(2);
  e.gas = 1; let tRed = 0; const rev = go(2, t => { if (!tRed && e.rpm > s.redline * 0.97) tRed = t; });
  e.gas = 0; go(3); const back = go(1);
  const run = new GearRun(); let done = 0, top = 0, vmax = 0, tt = 0; const g = go(26, t => { if (!done && !run.drive(e, dt)) done = t; top = Math.max(top, e.gear); vmax = Math.max(vmax, e.vel * 3.6); });
  const cpu = (performance.now() - t0) / 42000;
  const ok = finite && Math.abs(idle.rpm - s.idle) < 0.12 * s.idle && idle.lo > s.idle * 0.6 && tRed > 0 && rev.hi < s.redline * 1.05 && Math.abs(back.rpm - s.idle) < 0.25 * s.idle && done > 0 && top >= 3 && done < 20 && rev.rms > 0.03 && e.gear === 0;
  if (!ok) bad++;
  console.log((ok ? 'ok   ' : 'FAIL ') + name.slice(0, 40).padEnd(41), `idle ${idle.rpm | 0}/${s.idle} (min ${idle.lo | 0})  redline in ${tRed.toFixed(2)}s max ${rev.hi | 0}/${s.redline}  back ${back.rpm | 0}  run ${done.toFixed(1)}s gear ${top} ${vmax | 0}km/h  rms ${idle.rms.toFixed(2)}/${rev.rms.toFixed(2)} peak ${peak.toFixed(2)}  cpu ${(cpu * 100).toFixed(0)}%`);
});
process.exitCode = bad ? 1 : 0;
