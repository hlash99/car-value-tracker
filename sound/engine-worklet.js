// Engine sound simulator for an AudioWorklet.
//
// A JavaScript port of the four-stroke core of "Firing Order" by Meenic
// (https://github.com/Meenic/firing-order), MIT licence, see LICENSE-firing-order.txt.
// Left out: diesel, two-stroke, rotary, propeller and flap engines, and the
// blow-off valve. Changed: controls arrive as messages, level calibration is
// precomputed (tools/calibrate.mjs), and gear ratios and flame curves are cached.
//
// No samples: every cylinder has a pressure, temperature and gas mass, valves let
// gas through by crank angle, and pressure waves travel along the exhaust pipes.
// It runs 96,000 steps a second (2x a 48 kHz output).

const PI = Math.PI, TAU = 2 * PI;
const SR_OUT = 48000, SR = SR_OUT * 2, DT = 1 / SR;
const PATM = 101325, RGAS = 287, GAM = 1.33;

const clamp = (x, lo, hi) => x < lo ? lo : (x > hi ? hi : x);
const smooth01 = x => { x = clamp(x, 0, 1); return x * x * (3 - 2 * x); };
const lpCoef = (fc, sr = SR) => 1 - Math.exp(-TAU * fc / sr);
const travel = (now, to, up, down) => now + clamp(to - now, -DT / down, DT / up);

class Rng {
  constructor() { this.s = 0x9E3779B9 | 0; }
  uni() { let s = this.s; s ^= s << 13; s ^= s >>> 17; s ^= s << 5; this.s = s; return (s >>> 0) / 4294967296; }
  bi() { return this.uni() * 2 - 1; }
  gauss() { return (this.uni() + this.uni() + this.uni() + this.uni() - 2) * 1.732; }
}
class OnePole {
  constructor(fc, sr = SR) { this.a = fc ? lpCoef(fc, sr) : 1; this.z = 0; }
  lp(x) { return this.z += this.a * (x - this.z); }
  hp(x) { this.z += this.a * (x - this.z); return x - this.z; }
}
class Biquad {
  constructor(type, f, q, sr) {
    const w = TAU * f / sr, al = Math.sin(w) / (2 * q), a0 = 1 + al, c = Math.cos(w);
    if (type === 'bp') { this.b0 = al / a0; this.b1 = 0; this.b2 = -this.b0; }
    else { this.b1 = (1 - c) / a0; this.b0 = this.b2 = this.b1 / 2; }
    this.a1 = -2 * c / a0; this.a2 = (1 - al) / a0; this.z1 = 0; this.z2 = 0;
  }
  run(x) {
    const y = this.b0 * x + this.z1;
    this.z1 = this.b1 * x - this.a1 * y + this.z2;
    this.z2 = this.b2 * x - this.a2 * y;
    return y;
  }
}
class Delay {
  constructor(max) { let n = 16; while (n < Math.floor(max) + 8) n <<= 1; this.buf = new Float32Array(n); this.mask = n - 1; this.w = 0; }
  write(x) { this.buf[this.w & this.mask] = x; this.w = (this.w + 1) | 0; }
  read(d) { const i = d | 0, f = d - i, b = this.buf, m = this.mask, w = this.w; return b[(w - i) & m] * (1 - f) + b[(w - i - 1) & m] * f; }
}

// One-dimensional pressure waves running both ways along a pipe.
class Pipe {
  constructor(len, area, c, rho, lossHz, gain, steep) {
    this.S = area; this.Z = rho * c / area; this.Y = 1 / this.Z;
    this.D = Math.max(3, len / c * SR);
    this.fwd = new Delay(this.D * 1.5 + 8); this.bwd = new Delay(this.D * 1.5 + 8);
    this.a = lpCoef(lossHz); this.zF = 0; this.zB = 0;
    this.g = gain; this.steep = steep; this.shF = 0; this.outF = 0; this.outB = 0;
  }
  arrive(speed) {
    const d = this.D / speed;
    // Loud crests travel faster than troughs and steepen into the exhaust's rasp.
    const k = clamp(this.outF * 8.9e-6 * this.steep, -0.14, 0.14);
    this.shF += 0.25 * (k - this.shF);
    this.zF += this.a * (this.fwd.read(Math.max(1, d * (1 - this.shF))) - this.zF);
    this.zB += this.a * (this.bwd.read(Math.max(1, d)) - this.zB);
    this.outF = this.zF * this.g; this.outB = this.zB * this.g;
  }
  send(f, b) { this.fwd.write(f); this.bwd.write(b); }
}

// Gas flow through a valve, solved implicitly so it is stable at any opening.
// Returns kg/s out of the volume; the flow entering the pipe is left in Upipe.
let Upipe = 0;
function valveFlow(Pc, Tc, V, Pp, Tp, Z, A) {
  if (Pp < 0.1 * PATM) Pp = 0.1 * PATM;
  const d = Pc - Pp, out = d >= 0;
  const Pu = out ? Pc : Pp, Pd = out ? Pp : Pc, Tu = out ? Tc : Tp;
  const rho = Pu / (RGAS * Tu);
  const rat = Math.min(6, Pu / Pd) * (out ? Tp / Tc : 1);
  const comp = GAM * Pc * DT / V;
  const Zt = out ? Z * rat + comp : Z + comp * rat;
  const k = 2 * A * A / rho;
  let U = 0.5 * (-k * Zt + Math.sqrt(k * k * Zt * Zt + 4 * k * Math.abs(d)));
  U = Math.min(U, 0.67 * A * Math.sqrt(RGAS * Tu));
  if (!out) { Upipe = -U; return -U * Math.max(0.1 * PATM, Pp - Z * U) / (RGAS * Tp); }
  Upipe = U * rat;
  return U * rho;
}

const DEFAULTS = {
  litres: 2, boreStroke: 1, compression: 10.5, rodRatio: 1.7, idle: 850, redline: 6500, inertia: 0.12, breath: 1,
  evo: 128, evc: 374, ivo: 346, ivc: 588, friction: 1, burnVar: 0.03, burnDur: 52, headerDia: 0.042,
  crossAfter: -1, crossMix: 0, steep: 1, exNoise: 1, airHz: 11000, runnerLen: 0.32, plenum: 3, ductLen: 0.45,
  blown: null, boostBar: 0, spool: 1, whistle: 1, crackle: 0, exLevel: 1, inLevel: 0.35, mechLevel: 0.18,
  block: [850, 1900, 3600], mass: 1400, vmax: 260, gears: 6, spread: 4.2, shiftTime: 0.22, grip: 0.9, squeal: 1, pedalTime: 0.2,
};

class Cylinder {
  constructor(fire, bank) {
    this.fire = fire; this.bank = bank; this.head = null;
    this.V = 0; this.P = PATM; this.T = 400; this.m = 0; this.mf = 0; this.back = 0;
    this.Q = 0; this.xb = 0; this.burnStart = 0; this.burnDur = 50; this.burning = false;
    this.Ux = 0; this.trim = 1; this.lastPh = 0; this.runner = null;
  }
}
class Header { constructor(pipe) { this.pipe = pipe; this.U = 0; this.Ulast = 0; } }
class Bank {
  constructor() {
    this.pipes = []; this.heads = []; this.fuel = 0; this.popEnv = 0; this.popTail = 0; this.popAmp = 0; this.popRise = 0; this.popTau = 0.002;
    this.panL = 0.7; this.panR = 0.7; this.pj = 0; this.fIn = 0;
  }
}

export class Engine {
  // spec.cyl is [[fireDeg, bank, headerLength], ...]; spec.exhaust is [[len, dia, lossHz, gain], ...] per bank.
  constructor(spec, muted = false) {
    const s = this.spec = { ...DEFAULTS, ...spec };
    this.mute = muted;
    this.rng = new Rng();
    this.oL = this.oR = this.oI = this.oM = this.road = 0;
    this.omega = 0; this.theta = 0; this.pedal = 0; this.thr = 0; this.thrLP = 0;
    this.idleTrim = 0.02; this.idleAir = 0; this.idleSpark = 1; this.rateLP = 0; this.lastRpm = 0; this.brake = 0;
    this.gas = 0; this.brakeTo = 0; this.want = 0; this.alpha = 0; this.lastOmega = 0;
    this.pPl = PATM; this.boost = 0; this.turbo = 0; this.exFlow = 0; this.heat = 0.4;
    this.ignition = false; this.catchT = 0; this.starter = 0; this.fuelCut = 0; this.limitHold = 0;
    this.limiting = false; this.overrun = false; this.cutSpark = false; this.spark = false; this.holdRpm = false;
    this.gear = 0; this.from = 0; this.to = 0; this.queued = 0; this.shifting = false; this.swapped = false; this.quick = false;
    this.locked = false; this.launch = false; this.shiftT = 0; this.bite = 1; this.twist = 0; this.shaftT = 0; this.matchedT = 0;
    this.vel = 0; this.wheel = 0; this.slip = 0; this.tcCut = 0; this.tcHeld = 0;
    this.phTurbo = 0; this.phBlower = 0; this.phStart = 0; this.wob = 0; this.sqEnv = 0; this.clunk = 0; this.tick = 0;
    this.build(s);
    const g = s.levels || (muted ? [1, 1, 1] : Engine.calibrate(spec));
    this.gEx = g[0] * (muted ? 1 : s.exLevel); this.gIn = g[1] * (muted ? 1 : s.inLevel); this.gMech = g[2] * (muted ? 1 : s.mechLevel);
  }

  build(s) {
    const n = s.cyl.length, r = this.rng;
    this.Vd = s.litres * 1e-3 / n;
    this.Vc = this.Vd / (s.compression - 1);
    const bore = Math.cbrt(4 * this.Vd * s.boreStroke / PI);
    this.area = PI * bore * bore / 4;
    this.crank = this.Vd / this.area / 2;
    this.rod = this.crank * 2 * s.rodRatio;
    this.Aex = 0.120 * this.area * s.breath;
    this.Ain = 0.155 * this.area * s.breath;
    this.Athr = 0.085 * this.area * n * s.breath * Math.pow(Math.max(1, 4 / n), 0.7);
    this.Vpl = s.plenum * 1e-3;
    const cEx = 575, rhoEx = 0.40, cIn = 345, rhoIn = 1.19;
    const nb = 1 + Math.max(...s.cyl.map(c => c[1]));
    this.banks = Array.from({ length: nb }, () => new Bank());
    this.headers = [];
    const Sh = PI * s.headerDia * s.headerDia / 4, Sr = 0.28 * this.area * s.breath;
    this.cyls = s.cyl.map(([deg, bank, len]) => {
      const c = new Cylinder(deg, bank);
      c.trim = 1 + 0.012 * r.bi();
      c.V = this.volume(0); c.m = PATM * c.V / (RGAS * 400);
      c.runner = new Pipe(s.runnerLen * (1 + 0.008 * r.bi()), Sr, cIn, rhoIn, 6500, 1, 0);
      const h = new Header(new Pipe(len * (1 + 0.004 * r.bi()), Sh, cEx * 1.06, rhoEx, 14000, 0.985, s.steep));
      this.headers.push(h); this.banks[bank].heads.push(h); c.head = h;
      return c;
    });
    this.banks.forEach((b, i) => {
      b.pipes = s.exhaust.map(([len, dia, loss, gain]) =>
        new Pipe(len * (1 + 0.035 * i / Math.max(1, nb)), PI * dia * dia / 4, cEx * 0.95, rhoEx, loss, gain, s.steep));
      const rTip = s.exhaust[s.exhaust.length - 1][1] / 2;
      b.tip = new OnePole(clamp(0.18 * cEx / rTip, 800, 9000));
      b.n1 = new OnePole(3200); b.n2 = new OnePole(260); b.air = new OnePole(s.airHz);
      const pan = nb === 1 ? 0 : (2 * i / (nb - 1) - 1) * 0.55;
      b.panL = Math.cos((pan + 1) * PI / 4); b.panR = Math.sin((pan + 1) * PI / 4);
    });
    this.duct = new Pipe(s.ductLen, this.Athr * 1.7, cIn, rhoIn, 7000, 0.97, 0);
    this.ductTip = new OnePole(clamp(0.18 * cIn / Math.sqrt(this.Athr * 1.7 / PI), 500, 6000));
    this.inNoise = new OnePole(3500);
    this.res = s.block.map((f, i) => new Biquad('bp', f, i === 0 ? 2.2 : 3, SR));
    this.tickLp = new OnePole(5500); this.knockHp = new OnePole(700); this.mechLp = new OnePole(9000);
    this.kOpen = lpCoef(25); this.kClose = lpCoef(s.shiftTime < 0.1 ? 18 : 11);
    this.whLp = new OnePole(9000); this.roadLp = new OnePole(260); this.windLp = new OnePole(900); this.windHp = new OnePole(250); this.scrubLp = new OnePole(2600);
    this.sq1 = new Biquad('bp', 815, 14, SR); this.sq2 = new Biquad('bp', 1240, 11, SR);
    this.peakT = 95 * s.litres * (1 + 0.8 * s.boostBar);
    this.exRef = s.litres * 1e-3 * 1.1 * s.redline / 120 * 0.42;
    this.gTop = s.redline * TAU / 60 / (s.vmax / 3.6);
    this.ratios = [0];
    for (let g = 1; g <= s.gears; g++) this.ratios.push(this.gTop * Math.pow(s.spread, Math.pow((s.gears - g) / (s.gears - 1), 1.12)));
    this.idleW = s.idle * TAU / 60; this.redW = s.redline * TAU / 60;
  }

  // Virtual dyno: how loud each microphone is at 70% of redline, so the levels mean the same for every engine.
  static calibrate(spec) {
    const t = new Engine({ ...spec, levels: null }, true);
    t.ignition = true; t.holdRpm = true; t.gas = t.pedal = 1; t.heat = 1; t.turbo = 1; t.omega = t.redW * 0.7;
    const hL = new OnePole(35), hR = new OnePole(35), hI = new OnePole(35);
    const warm = Math.floor(SR * 0.45), total = Math.floor(SR * 0.85);
    let e = 0, i = 0, m = 0, k = 0;
    for (let s = 0; s < total; s++) {
      t.step();
      const a = hL.hp(t.oL), b = hR.hp(t.oR), c = hI.hp(t.oI);
      if (s > warm) { e += a * a + b * b; i += c * c; m += t.oM * t.oM; k++; }
    }
    return [e, i, m].map(x => 1 / Math.sqrt(x / k + 1e-12));
  }

  get rpm() { return this.omega * 60 / TAU; }
  start() { this.ignition = true; this.starter = 5; this.catchT = 0.45 + 0.5 * this.rng.uni(); }
  gearRpm(g) { return this.wheel * this.ratios[g] * 60 / TAU; }
  shift(dir) {
    const from = this.shifting ? this.to : this.gear, to = clamp(from + dir, 0, this.spec.gears);
    if (to === from) return;
    if (dir < 0 && to > 0 && this.gearRpm(to) > this.spec.redline * 1.02) return;
    if (this.shifting && this.swapped) { this.queued = dir; return; }
    if (this.shifting) { this.to = to; return; }
    this.beginShift(to);
  }
  neutral() { if (this.gear || this.shifting) { this.queued = 0; this.beginShift(0); } }

  step() {
    const s = this.spec;
    this.pedal = travel(this.pedal, this.gas, s.pedalTime, s.pedalTime * 0.55);
    this.brake = travel(this.brake, this.brakeTo, 0.25, 0.12);
    this.gearbox();
    this.controls();
    const dTheta = this.omega * DT;
    this.theta += dTheta * (180 / PI);
    if (this.theta >= 720) this.theta -= 720;
    const speed = 0.86 + 0.18 * this.heat, hs = this.headers, bs = this.banks;
    for (let i = 0; i < hs.length; i++) { hs[i].pipe.arrive(speed); hs[i].U = 0; }
    for (let i = 0; i < bs.length; i++) { const p = bs[i].pipes; for (let j = 0; j < p.length; j++) p[j].arrive(speed); }
    this.torque = 0; this.knock = 0; this.runnerFlow = 0;
    const cs = this.cyls;
    for (let i = 0; i < cs.length; i++) this.stepCyl(cs[i], dTheta);
    this.stepIntake();
    this.stepExhaust();
    this.stepCrank();
    this.stepMech();
    this.road = this.roadSound();
    this.oL *= this.gEx; this.oR *= this.gEx;
    this.oI = this.oI * this.gIn + this.blower();
  }

  // ---- gearbox ----
  beginShift(to) {
    this.from = this.gear; this.to = to; this.shifting = true; this.swapped = false; this.shiftT = this.matchedT = 0;
    this.quick = this.spec.shiftTime < 0.1 && this.gear > 0 && to > this.gear;
    if (this.gear === 0) { this.bite = 0; this.locked = false; }
  }
  swapGear() {
    this.gear = this.to; this.swapped = true; this.twist = 0;
    this.clunk = 6 + 9 * clamp(Math.abs(this.shaftT) / this.peakT, 0, 1);
  }
  finishShift() { this.shifting = false; if (this.queued) { const q = this.queued; this.queued = 0; this.shift(q); } }
  gearbox() {
    const s = this.spec;
    this.alpha += ((this.omega - this.lastOmega) / DT - this.alpha) * DT * 70; this.lastOmega = this.omega;
    this.want = this.pedal; this.cutSpark = false;
    let biteTo = 1, open = 0.045, close = 0.12;
    this.launch = s.crackle >= 0.3 && this.ignition && this.gear === 1 && !this.shifting && this.brake > 0.35 && this.pedal > 0.75 && this.vel < 0.7;
    if (this.shifting) {
      this.shiftT += DT;
      const S = s.shiftTime, idleW = this.idleW, redW = this.redW, wt = Math.max(this.wheel * this.ratios[this.to], idleW);
      if (this.to === 0) {
        biteTo = 0; open = 0.025;
        if (this.bite < 0.05 || this.gear === 0) { this.swapGear(); this.bite = 1; this.locked = false; this.finishShift(); }
      } else if (this.quick) {                                    // dual clutch: the foot stays down, the spark is cut
        this.cutSpark = !(this.swapped && this.omega < wt * 1.05) && this.shiftT < S * 1.2 + 0.15;
        open = S * 0.3; close = S * 0.6; biteTo = this.swapped ? 1 : 0;
        if (!this.swapped && this.bite < 0.1 && this.shiftT > S * 0.5) { this.swapGear(); this.locked = true; }
        if (this.swapped && this.bite > 0.99 && !this.cutSpark) this.finishShift();
      } else if (this.to > this.from && this.from > 0) {          // manual up: lift, clutch, lever, clutch, foot down
        this.want = this.swapped ? this.pedal * smooth01((this.bite - 0.25) / 0.6) : 0;
        biteTo = this.swapped || this.shiftT < 0.03 ? 1 : 0; close = S * 0.8;
        if (!this.swapped && this.bite < 0.05 && this.shiftT > S * 0.6) { this.swapGear(); this.locked = wt > idleW * 1.1; }
        if (this.swapped && this.bite > 0.99) this.finishShift();
      } else {                                                    // down: blip to match revs
        if (!this.swapped && this.bite < 0.05 && this.shiftT > S * 0.5) { this.swapGear(); this.locked = wt > idleW * 1.1; this.bite = 0; }
        const ahead = this.omega + this.alpha * 0.05;
        if (Math.abs(this.omega - wt) < 0.03 * redW) this.matchedT += DT;
        const ready = this.swapped && (this.matchedT > 0.012 || this.shiftT > S + 0.5);
        biteTo = ready ? 1 : 0; close = 0.10;
        const blip = clamp(9 * (wt * 1.01 - ahead) / redW + 0.05, 0, 0.95);
        this.want = ready ? Math.max(this.pedal * smooth01((this.bite - 0.2) / 0.6), blip * (1 - this.bite) * 0.4) : blip;
        if (ready && this.bite > 0.99) this.finishShift();
      }
    }
    this.bite = travel(this.bite, biteTo, close, open);
    if (this.gear > 0 && !this.launch && this.pedal > 0.03) {     // traction control
      const over = this.slip - 0.17;
      this.tcHeld = clamp(this.tcHeld + over * DT * (over > 0 ? 9 : 14), 0, 0.8);
      this.tcCut = this.tcHeld > 0 ? clamp(this.tcHeld + 0.6 * over, 0, 0.9) : 0;
    } else this.tcHeld = this.tcCut = 0;
    this.want *= 1 - 0.8 * this.tcCut;
  }

  // ---- idle control, limiter, forced induction ----
  controls() {
    const s = this.spec, r = this.rpm, red = s.redline;
    this.thrLP += (this.want > this.thrLP ? this.kOpen : this.kClose) * (this.want - this.thrLP);
    const err = clamp((s.idle - r) / s.idle, -1, 1);
    this.rateLP += ((r - this.lastRpm) / (DT * s.idle) - this.rateLP) * DT * 12; this.lastRpm = r;
    if (this.ignition && !this.holdRpm && r < s.idle * 2.2 && this.thrLP < 0.03 && this.catchT <= 0 && !(this.gear > 0 && this.locked))
      this.idleTrim = clamp(this.idleTrim + clamp(err, -0.3, 0.4) * DT * 0.014, 0.0005, 0.08);
    this.thr = clamp(this.thrLP, 0, 1);
    this.idleAir = clamp(this.idleTrim + 0.012 * err - 0.002 * this.rateLP, 0, 0.12);
    this.idleSpark = r < s.idle * 1.5 && this.thr < 0.05 ? clamp(1 + 2.5 * err, 0.45, 1.25) : 1;
    if (!this.ignition) this.thr = this.idleAir = 0;

    const lim = this.launch ? s.idle + 0.42 * (red - s.idle) : red;
    if (this.limiting) { this.limitHold -= DT; if (this.limitHold <= 0 && r < lim * 0.978) this.limiting = false; }
    else if (r > lim && !this.holdRpm) { this.limiting = true; this.limitHold = 0.012; }

    this.overrun = this.want < 0.02 && this.thrLP < 0.08 && r > s.idle * (this.overrun ? 1.5 : 2);
    this.fuelCut = clamp(this.fuelCut + DT * (this.overrun ? 7 : (this.want > 0.02 ? -40 : -4)), 0, 1);
    if (this.catchT > 0) this.catchT -= DT;
    this.spark = this.ignition && !this.cutSpark && !this.limiting && this.catchT <= 0;
    if (this.starter > 0) { this.starter -= DT; if (r > s.idle * 0.7) this.starter = 0; }
    else if (this.ignition && !this.holdRpm && r < s.idle * 0.35) this.starter = 2;

    if (s.blown === 'turbo') {
      const drive = clamp(this.exFlow / this.exRef, 0, 1.6);
      const target = Math.min(1, Math.pow(drive, 0.8) * (0.25 + 0.75 * this.thr));
      this.turbo += (target - this.turbo) * DT / ((target > this.turbo ? 0.55 : 0.85) * s.spool);
      this.boost = s.boostBar * 1e5 * this.turbo * this.turbo;
    } else if (s.blown === 'roots') {
      this.boost = s.boostBar * 1e5 * smooth01(this.thr * 1.3) * clamp(r / red * 1.8, 0, 1);
    }
    this.heat += (clamp(this.exFlow / this.exRef, 0, 1) - this.heat) * DT * 1.2;
  }

  // ---- combustion ----
  volume(deg) {
    const a = deg * PI / 180, k = this.crank, sn = k * Math.sin(a);
    return this.Vc + this.area * (k + this.rod - k * Math.cos(a) - Math.sqrt(this.rod * this.rod - sn * sn));
  }
  arm(c) {
    const s = this.spec, r = this.rng, n = clamp(this.rpm / s.redline, 0, 1);
    const residual = 1 - clamp(c.mf / Math.max(c.m, 1e-9), 0, 1), map = clamp(this.pPl / PATM, 0, 1);
    c.burning = false;
    const dil = clamp((residual - 0.16) / 0.40, 0, 1), steady = 1 - 0.65 * map;     // leftover exhaust gas makes the idle lumpy
    let eff = 1 - 0.45 * dil + (s.burnVar * steady * 1.4 + 0.16 * dil) * r.gauss(), late = 0;
    const fire = this.spark && !(r.uni() < (dil - 0.62) * 0.9) && !(r.uni() < this.tcCut * 0.5);
    const bank = this.banks[c.bank];
    if (fire && this.fuelCut > 0) {
      if (r.uni() < s.crackle * 0.45 * this.fuelCut) { late = 48 + 25 * r.uni(); eff *= 0.95; }
      else if (r.uni() < this.fuelCut) { bank.fuel += c.mf * s.crackle * 0.6; return; }
    }
    if (!fire) { if (this.catchT <= 0) bank.fuel += c.mf * (0.25 + s.crackle); return; }
    c.Q = c.mf * 2.55e6 * clamp(eff, 0.1, 1.25) * c.trim * this.idleSpark;
    let adv = 9 + 17 * n + 6 * (1 - map) - 6 * dil;
    if (s.boostBar > 0) adv -= 5 * this.boost / (s.boostBar * 1e5);
    c.burnStart = -adv + late;
    c.burnDur = s.burnDur * (1 + 0.55 * dil) * (1 + 0.08 * steady * r.gauss());
    c.burning = true; c.xb = 0; c.mf *= 0.02;
  }
  moveMass(c, md, Tin, fresh) {
    const dm = md * DT;
    if (dm >= 0) {
      const f = Math.min(0.5, dm / c.m);
      c.P -= GAM * RGAS * c.T * dm / c.V;
      c.m *= 1 - f; c.mf = Math.min(c.mf * (1 - f), c.m * 0.97);
    } else {
      c.P -= GAM * RGAS * Tin * dm / c.V;
      c.m -= dm; c.mf -= dm * fresh;
    }
    if (c.P < 3000) c.P = 3000;
    c.T = c.P * c.V / (c.m * RGAS);
  }
  stepCyl(c, dTheta) {
    const s = this.spec;
    let a = this.theta - c.fire; if (a < 0) a += 720;              // 0 = firing top dead centre
    const ph = a > 360 ? a - 720 : a;
    if (c.lastPh < -75 && ph >= -75) this.arm(c);
    const prev = c.lastPh < 0 ? c.lastPh + 720 : c.lastPh;         // valves landing on their seats
    if (prev < s.ivc && a >= s.ivc) { const n = 0.25 + this.rpm / s.redline; this.tick += n * n * (0.7 + 0.5 * this.rng.uni()); }
    if (prev < s.evc && a >= s.evc && prev > 90) { const n = 0.25 + this.rpm / s.redline; this.tick += n * n * (0.5 + 0.5 * this.rng.uni()); }
    c.lastPh = ph;

    // compression, burning, heat loss, torque
    const Vn = this.volume(a), P0 = c.P, r = (Vn - c.V) / Vn;
    c.P *= 1 - GAM * r + 0.5 * GAM * (GAM - 1) * r * r;
    let dq = 0;
    if (c.burning && ph >= c.burnStart) {
      const u = (ph - c.burnStart) / c.burnDur; let x = 1;
      if (u >= 1) c.burning = false; else x = 1 - Math.exp(-6 * u * u * u);
      if (x > c.xb) { dq = c.Q * (x - c.xb); c.xb = x; }
    }
    c.T = c.P * Vn / (c.m * RGAS);
    dq -= 1500 * this.area * (0.25 + c.P * 4e-7) * (0.4 + this.omega * 2.2e-3) * (c.T - 460) * DT * 2.2;
    c.P += (GAM - 1) * dq / Vn;
    if (c.P < 3000) c.P = 3000;
    if (dTheta > 1e-7) this.torque += (0.5 * (P0 + c.P) - PATM) * (Vn - c.V) / dTheta;
    this.knock += c.P - P0;
    c.V = Vn;

    // exhaust valve
    if (a > s.evo && a < s.evc) {
      const q = Math.sin(PI * (a - s.evo) / (s.evc - s.evo)), A = this.Aex * q * q * (1.35 - 0.35 * q * q);
      if (A > 1e-9) {
        const h = c.head, p = h.pipe;
        const md = valveFlow(c.P, c.T, c.V, PATM + 2 * p.outB + p.Z * (h.Ulast - c.Ux), 850, p.Z, A);
        const U = Upipe * (1 + 0.04 * s.exNoise * this.rng.bi());
        this.moveMass(c, md, 850, 0);
        c.Ux = U; h.U += U;
        if (md > 0) this.exFlow += md * DT * 6;
      } else c.Ux = 0;
    } else c.Ux = 0;

    // intake valve and runner
    const run = c.runner; run.arrive(1);
    let Up = 0;
    if (a > s.ivo && a < s.ivc) {
      const q = Math.sin(PI * (a - s.ivo) / (s.ivc - s.ivo)), A = this.Ain * q * q * (1.35 - 0.35 * q * q);
      if (A > 1e-9) {
        const md = valveFlow(c.P, c.T, c.V, PATM + 2 * run.outB, 315, run.Z, A);
        Up = Upipe;
        if (md >= 0) { c.back += md * DT * (1 - c.mf / c.m); this.moveMass(c, md, 315, 1); }
        else {
          const inn = -md * DT, burnt = Math.min(c.back, inn), f = burnt / Math.max(1e-12, inn);
          c.back -= burnt; this.moveMass(c, md, 315 + 250 * f, 1 - f);
        }
      }
    }
    const inB = this.pPl - PATM - run.outF;
    this.runnerFlow += (run.outF - inB) * run.Y;
    run.send(run.outB + run.Z * Up, inB);
  }

  stepIntake() {
    const d = this.duct; d.arrive(1);
    const open = Math.min(1, 0.0004 + this.idleAir + (this.thr > 0 ? Math.pow(this.thr, 1.7) : 0));
    const Pd = PATM + this.boost + 2 * d.outB;
    const md = valveFlow(this.pPl, 320, this.Vpl, Pd, 310, d.Z, this.Athr * open), Ud = Upipe;
    const Pup = md >= 0 ? this.pPl : Pd;
    this.pPl += 1.4 * DT / this.Vpl * (this.runnerFlow * this.pPl - md / Math.max(1e-3, Pup) * RGAS * 312 * Pup);
    if (this.omega < 5) this.pPl += (PATM - this.pPl) * DT * 3;
    this.pPl = clamp(this.pPl, 0.12 * PATM, 6 * PATM);
    const hiss = this.inNoise.lp(this.rng.bi()) * Math.abs(Ud) * d.Z * 0.05;
    const back = -this.ductTip.lp(d.outF) * 0.96;
    this.oI = d.outF + back + hiss;
    d.send(d.outB + d.Z * Ud, back);
  }

  stepExhaust() {
    const bs = this.banks, s = this.spec, nb = bs.length, np = bs[0].pipes.length;
    this.oL = this.oR = 0;
    this.exFlow -= this.exFlow * DT * 6;
    for (let i = 0; i < nb; i++) {                                 // headers meet at the collector
      const b = bs[i], p0 = b.pipes[0]; let num = p0.Y * p0.outB, den = p0.Y;
      for (let j = 0; j < b.heads.length; j++) { const p = b.heads[j].pipe; num += p.Y * p.outF; den += p.Y; }
      b.pj = (2 * num + this.afterfire(b)) / den;
      for (let j = 0; j < b.heads.length; j++) {
        const H = b.heads[j], p = H.pipe;
        p.send(p.outB + p.Z * H.U, b.pj - p.outF); H.Ulast = H.U;
      }
      b.fIn = b.pj - p0.outB;
    }
    for (let k = 0; k < np; k++) {
      if (k + 1 < np) {
        let avg = 0;
        for (let i = 0; i < nb; i++) { const b = bs[i], p = b.pipes[k], q = b.pipes[k + 1]; b.pj = 2 * (p.Y * p.outF + q.Y * q.outB) / (p.Y + q.Y); avg += b.pj; }
        avg /= nb;
        const mix = k === s.crossAfter ? s.crossMix : 0;
        for (let i = 0; i < nb; i++) {
          const b = bs[i], p = b.pipes[k], q = b.pipes[k + 1], pj = b.pj + mix * (avg - b.pj);
          p.send(b.fIn, pj - p.outF); b.fIn = pj - q.outB;
        }
      } else for (let i = 0; i < nb; i++) {                        // the tailpipe tip
        const b = bs[i], p = b.pipes[k], back = -b.tip.lp(p.outF) * 0.88;
        let rad = p.outF + back, nz = b.n1.lp(this.rng.bi()); nz -= b.n2.lp(nz);
        rad += nz * Math.abs(p.outF - back) * 0.022 * s.exNoise;
        p.send(b.fIn, back);
        rad = b.air.lp(rad);
        this.oL += rad * b.panL; this.oR += rad * b.panR;
      }
    }
  }
  afterfire(b) {                                                   // pops and bangs on the overrun
    b.fuel -= b.fuel * DT * 1.6;
    const r = this.rng;
    if (b.popEnv < 0.02) {
      const unit = this.Vd * 1.2, f = b.fuel / unit;
      if (f > 0.15 && this.heat > 0.12 && r.uni() < DT * Math.min(f, 6) * 7 * (0.15 + this.spec.crackle)) {
        b.popAmp = Math.min(f, 4) * (0.25 + r.uni()) * unit * 55000;
        b.popEnv = b.popTail = 1; b.popRise = 0; b.popTau = 0.0010 + 0.0022 * r.uni(); b.fuel *= 0.35;
      }
    }
    if (b.popTail <= 1e-4) return 0;
    b.popEnv -= b.popEnv * DT / b.popTau;
    b.popTail -= b.popTail * DT / (b.popTau * 4);
    b.popRise += (1 - b.popRise) * DT / 0.00012;
    return clamp(b.popAmp * 1.25 * (b.popEnv - 0.25 * b.popTail) * b.popRise, -0.25, 0.60) * (1 + 0.5 * r.bi());
  }

  // ---- crankshaft, clutch, car ----
  stepCrank() {
    const s = this.spec, n = this.rpm / s.redline, vol = s.litres * 1e-3;
    let drag = (0.55 + 0.45 * n + 0.75 * n * n) * 1e5 * s.friction * vol / (4 * PI);
    if (s.blown === 'roots') drag += 0.10 * this.boost * vol / PI;
    let T = this.torque - (this.omega > 0.5 ? drag : drag * this.omega * 2);
    if (this.starter > 0) T += Math.max(0, 27 * 1.25 - this.omega) * this.peakT * 0.09;
    const load = this.clutch();
    this.car(load * this.ratios[this.gear] * 0.94);
    if (!this.holdRpm) this.omega = Math.max(0, this.omega + (T - load) / s.inertia * DT);
  }
  clutch() {
    if (this.gear === 0) { this.twist = this.shaftT = 0; this.locked = false; return 0; }
    const s = this.spec, idleW = this.idleW, redW = this.redW, wg = this.wheel * this.ratios[this.gear], d = this.omega - wg;
    let engage = this.bite;
    if (this.locked && !this.shifting && (wg < idleW * 0.90 || (this.pedal < 0.03 && wg < idleW * 1.12))) this.locked = false;
    if (!this.locked) {
      const lift = Math.pow(this.pedal, 1.3), bp = idleW * 1.42 * (1 - lift) + (idleW + 0.34 * (redW - idleW)) * lift;
      engage *= this.launch ? 0 : smooth01((this.omega - 0.82 * bp) / (0.55 * bp));
      if (Math.abs(d) < 0.012 * redW && wg > idleW * 1.15 && this.bite > 0.9) this.locked = true;
    }
    const cap = this.peakT * 2.3 * engage * Math.sqrt(engage);
    if (cap < 1e-6) { this.twist = this.shaftT = 0; return 0; }
    const wn = TAU * (3.6 + 0.9 * this.gear), K = s.inertia * wn * wn, C = 2 * 0.24 * s.inertia * wn;
    this.twist += d * DT;
    let Ts = K * this.twist + C * d;
    if (Math.abs(Ts) > cap) { Ts = Ts > 0 ? cap : -cap; this.twist = (Ts - C * d) / K; }
    return this.shaftT = Ts;
  }
  car(drive) {
    if (this.gear === 0 && this.vel === 0 && this.wheel === 0) { this.slip = 0; return; }
    const s = this.spec, m = s.mass;
    this.slip = (this.wheel - this.vel) / Math.max(1.5, this.wheel, this.vel);
    const tyre = m * 9.81 * s.grip * Math.sin(1.5 * Math.atan(8.5 * this.slip));
    const stop = this.brake * Math.min(9, s.grip * 10.5) * m, top = s.vmax / 3.6, dragK = this.peakT * 0.85 * this.gTop / (top * top);
    this.wheel += DT / (m * 0.05) * (drive - tyre - 0.35 * stop * clamp(this.wheel * 8, 0, 1));
    this.vel += DT / m * (tyre - 0.65 * stop * clamp(this.vel * 8, 0, 1) - 0.12 * m * clamp(this.vel * 4, 0, 1) - dragK * this.vel * this.vel);
    if (this.wheel < 0) this.wheel = 0;
    if (this.vel < 0) this.vel = 0;
  }

  // ---- valve train, block, starter, road, blowers ----
  stepMech() {
    const r = this.rng;
    this.clunk -= this.clunk * DT * 420;
    const ex = this.knockHp.hp(this.knock) * 2.2e-4 + this.tickLp.lp(this.tick * (0.6 + r.bi())) * 2 + this.clunk * (0.7 + 0.6 * r.bi());
    this.tick -= this.tick * DT * 2600;
    this.oM = this.mechLp.lp(this.res[0].run(ex) * 1.2 + this.res[1].run(ex) + this.res[2].run(ex) * 0.8) * this.gMech;
    if (this.mute || this.starter <= 0) return;
    this.phStart += this.omega * 11.5 * DT; if (this.phStart > TAU) this.phStart -= TAU;
    const p = this.phStart;
    this.oM += (Math.sin(p) + 0.6 * Math.sin(p * 2 + 0.4) + 0.35 * Math.sin(p * 5) + 0.25 * r.bi()) * 0.05 * clamp(this.omega / 20, 0, 1);
  }
  roadSound() {
    if (this.mute || (this.vel === 0 && this.wheel === 0)) return 0;
    const n = this.rng.bi(), sp = this.vel / 40;
    let y = this.roadLp.lp(n) * 3 * Math.min(1.5, sp) + this.windHp.hp(this.windLp.lp(n)) * 0.95 * sp * sp;
    const over = clamp((Math.abs(this.slip) - 0.16) * 4, 0, 1) * clamp(Math.abs(this.wheel - this.vel) / 2, 0, 1);
    this.sqEnv += (over - this.sqEnv) * DT * (over > this.sqEnv ? 25 : 12);
    if (this.sqEnv > 0.002) y += this.sqEnv * ((this.sq1.run(n) * 17 + this.sq2.run(n) * 9) * this.spec.squeal + this.scrubLp.lp(n) * 1.3);
    return y;
  }
  blower() {
    const s = this.spec;
    if (this.mute || !s.blown) return 0;
    this.wob += 0.0006 * (this.rng.bi() - this.wob);
    if (s.blown === 'turbo') {
      this.phTurbo += (250 + 2150 * this.turbo) / Math.sqrt(s.spool) * (1 + 0.05 * this.wob) * DT; this.phTurbo -= Math.floor(this.phTurbo);
      const p = TAU * this.phTurbo, lvl = Math.pow(this.turbo, 1.6) * (0.35 + 0.65 * this.thr);
      return (Math.sin(p) * 0.55 + 0.30 * Math.sin(2 * p)) * lvl * 0.075 * s.whistle + this.whLp.lp(this.rng.bi()) * lvl * this.turbo * 0.045 * s.whistle;
    }
    this.phBlower += this.omega / TAU * 2.15 * 6 * (1 + 0.004 * this.wob) * DT; this.phBlower -= Math.floor(this.phBlower);
    const p = TAU * this.phBlower, lvl = (0.10 + 0.9 * this.boost / (s.boostBar * 1e5)) * clamp(this.rpm / s.redline * 1.5, 0, 1);
    return (Math.sin(p) + 0.55 * Math.sin(2 * p + 0.7) + 0.32 * Math.sin(3 * p + 1.9) + 0.15 * Math.sin(4 * p)) * lvl * 0.13 * s.whistle;
  }
}

// ---- microphone outside the car, a little space, and a recorder's level control ----
const TAPS = 47;
export class Studio {
  constructor() {
    const len = [0.0297, 0.0371, 0.0411, 0.0437];
    this.fdn = len.map(l => new Delay(l * SR_OUT)); this.fl = len.map(l => l * SR_OUT); this.fdLp = len.map(() => new OnePole(2600, SR_OUT));
    this.g0 = new Delay(400); this.g1 = new Delay(400);
    this.dc0 = new OnePole(30, SR_OUT); this.dc1 = new OnePole(30, SR_OUT);
    this.fir = new Float64Array(TAPS); let sum = 0;
    for (let i = 0; i < TAPS; i++) {
      const x = i - (TAPS - 1) / 2; let h = x === 0 ? 0.46 : Math.sin(PI * 0.46 * x) / (PI * x);
      h *= 0.42 - 0.5 * Math.cos(TAU * i / (TAPS - 1)) + 0.08 * Math.cos(2 * TAU * i / (TAPS - 1));
      this.fir[i] = h; sum += h;
    }
    for (let i = 0; i < TAPS; i++) this.fir[i] /= sum;
    this.hL = new Float64Array(TAPS * 2); this.hR = new Float64Array(TAPS * 2); this.pos = 0;
    this.env = 0; this.gain = 0.3; this.f = new Float64Array(4);
  }
  render(e, outL, outR, frames) {
    const { fir, hL, hR, f, fdn, fl, fdLp } = this;
    for (let n = 0; n < frames; n++) {
      for (let k = 0; k < 2; k++) {
        e.step();
        const x = 0.55 * e.oI + 0.8 * e.oM + 0.6 * e.road, p = this.pos;   // mixed before the filter: it is linear
        hL[p] = hL[p + TAPS] = e.oL + x; hR[p] = hR[p + TAPS] = e.oR + x;
        this.pos = p + 1 === TAPS ? 0 : p + 1;
      }
      let L = 0, R = 0;
      for (let i = 0, p = this.pos; i < TAPS; i++, p++) { L += fir[i] * hL[p]; R += fir[i] * hR[p]; }
      this.g0.write(L); this.g1.write(R);
      L += 0.30 * this.g0.read(173); R += 0.30 * this.g1.read(191);
      let sum = 0;
      for (let i = 0; i < 4; i++) sum += f[i] = fdLp[i].lp(fdn[i].read(fl[i])) * 0.80;
      for (let i = 0; i < 4; i++) fdn[i].write((i & 1 ? R : L) * 0.5 + f[i] - 0.5 * sum);
      L += 0.224 * (f[0] + f[2] - f[3]); R += 0.224 * (f[1] + f[3] - f[2]);
      L = this.dc0.hp(L); R = this.dc1.hp(R);
      const pk = 0.5 * (L * L + R * R);
      this.env += (pk > this.env ? 0.0009 : 0.0001) * (pk - this.env);
      const g = Math.pow((Math.sqrt(this.env) + 1e-4) / 0.9, -0.55) * 0.24;
      this.gain += 0.002 * (Math.min(g, 1.6) - this.gain);
      outL[n] = limit(L * this.gain * 1.15); outR[n] = limit(R * this.gain * 1.15);
    }
  }
}
function limit(x) {
  const a = Math.abs(x);
  if (a <= 0.6) return x;
  const y = 0.6 + 0.38 * Math.tanh((a - 0.6) / 0.38);
  return x < 0 ? -y : y;
}

// ---- one automatic run: launch, up through three or four gears, lift, brake back down ----
export class GearRun {
  constructor() { this.phase = 0; this.t = 0; this.pull = 0; }
  // Returns false when finished.
  drive(e, dt) {
    const s = e.spec, last = Math.min(4, s.gears), next = () => { this.phase++; this.t = 0; };
    this.t += dt;
    let gas = 0, brk = 0;
    const canShift = !e.shifting && this.t > 0.35;
    switch (this.phase) {
      case 0: brk = 1; if (e.gear === 0 && !e.shifting) e.shift(1); if (this.t > 0.4) next(); break;
      case 1: gas = 1; brk = 1; if (this.t > (e.launch ? 1.1 : 0.55)) next(); break;
      case 2: gas = 1; this.pull += dt;                            // slower cars lift in third instead of dragging it out
        if (canShift && e.gear > 0 && e.rpm > s.redline * 0.975 && Math.abs(e.slip) < 0.3) { if (e.gear < last && this.pull < 6) { e.shift(1); this.t = 0.3; } else next(); }
        if (this.pull > 11) next();
        break;
      case 3: if (this.t > 0.9) next(); break;
      case 4: brk = 0.85;
        if (canShift && e.gear > 1 && e.gearRpm(e.gear - 1) < s.redline * 0.8) { e.shift(-1); this.t = 0.01; }
        if (e.vel < 0.6 || this.t > 10) { e.neutral(); next(); }
        break;
      default: brk = 1; if (this.t > 0.5) { e.gas = 0; e.brakeTo = 0; return false; }
    }
    e.gas = gas; e.brakeTo = brk;
    return true;
  }
}

// ---- the audio processor ----
if (typeof registerProcessor === 'function') {
  const FADE_OUT = 1 / (0.12 * SR_OUT), FADE_IN = 1 / (0.03 * SR_OUT);
  registerProcessor('engine-sound', class extends AudioWorkletProcessor {
    constructor() {
      super();
      this.engine = null; this.next = null; this.fade = 0; this.to = 0; this.vol = 0; this.volTo = 0.1; this.n = 0; this.run = null; this.blipT = 0;
      this.port.onmessage = ({ data: m }) => {
        const e = this.engine;
        if (m.type === 'start') { this.next = m; this.to = 0; }
        else if (m.type === 'stop') { this.next = null; this.to = 0; if (!e) this.port.postMessage({ type: 'stopped' }); }
        else if (m.type === 'volume') this.volTo = m.value;
        else if (!e || this.to === 0) return;
        else if (m.type === 'gas') { this.endRun(); this.blipT = 0; e.gas = m.value; }
        else if (m.type === 'blip') { this.endRun(); e.gas = 0.75; this.blipT = 0.2; }
        else if (m.type === 'run') { if (!this.run) { this.blipT = 0; this.run = new GearRun(); this.runId = m.run; } }
        else if (m.type === 'endrun') this.endRun();
      };
    }
    endRun() {
      if (!this.run) return;
      this.run = null; this.engine.gas = 0; this.engine.brakeTo = 1; this.engine.neutral();
      this.port.postMessage({ type: 'rundone', run: this.runId, cancelled: true });
    }
    process(_, [out]) {
      const L = out[0], R = out[1] || out[0], N = L.length;
      if (!this.engine || (this.to === 0 && this.fade <= 0)) {
        if (this.engine && !this.next) { this.engine = null; this.port.postMessage({ type: 'stopped' }); }
        this.run = null;
        if (this.next) {
          this.engine = new Engine(this.next.spec); this.id = this.next.id; this.next = null;
          this.studio = new Studio(); this.engine.start(); this.fade = 0; this.to = 1; this.blipT = 0;
        } else return true;
      }
      const e = this.engine, dt = N / SR_OUT;
      if (this.blipT > 0 && (this.blipT -= dt) <= 0) e.gas = 0;
      if (this.run && !this.run.drive(e, dt)) { this.run = null; this.port.postMessage({ type: 'rundone', run: this.runId }); }
      if (!this.run && e.vel === 0 && e.gear === 0) e.brakeTo = 0;
      this.studio.render(e, L, R, N);
      for (let i = 0; i < N; i++) {
        this.fade = this.to ? Math.min(1, this.fade + FADE_IN) : Math.max(0, this.fade - FADE_OUT);
        this.vol += 0.001 * (this.volTo - this.vol);
        const g = this.fade * this.vol; L[i] *= g; if (R !== L) R[i] *= g;
      }
      if (++this.n % 12 === 0)
        this.port.postMessage({ type: 'tick', id: this.id, rpm: e.rpm, gear: e.shifting && e.swapped ? e.to : e.gear, limit: e.limiting && e.rpm > 0.9 * e.spec.redline });
      return true;
    }
  });
}
