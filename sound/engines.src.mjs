// One engine per car, for engine-worklet.js. Edit this file, then run
//   node sound/tools/calibrate.mjs
// which writes engines.js (the same specs plus measured microphone levels).
//
// From published figures: cylinder layout, displacement, bore/stroke, compression,
// redline, gears, top speed. Shaped by ear-free estimate: pipe lengths, mufflers,
// crackle, inertia, idle, boost. It is a likeness, not a recording.
//
// Firing: [degrees, bank] around one 720 degree cycle.
const even = (n, banks = [0, 1]) => Array.from({ length: n }, (_, i) => [i * 720 / n, banks[i % banks.length]]);
// Ten cylinders on five shared crankpins: each throw fires bank 0 then bank 1 after `gap` degrees.
const sharedPinV10 = gap => Array.from({ length: 10 }, (_, i) => [(i >> 1) * 144 + (i & 1 ? gap : 0), i & 1]);
const headers = (fire, lens) => fire.map(([d, b], i) => [d, b, lens[i % lens.length]]);
const SPORT = (dia, muffler = 0.12) => [[0.95, dia, 10500, 0.98], [0.32, muffler, 5000, 0.95], [0.45, dia * 0.92, 10500, 0.98]];

// ---- Ferrari flat-plane V8: banks alternate, so it is two four-cylinders an octave apart from a muscle V8 ----
const flatV8 = {
  cyl: headers(even(8), [0.620, 0.624, 0.628, 0.618, 0.622, 0.630, 0.625, 0.619]),
  breath: 1.2, evo: 122, evc: 380, ivo: 340, ivc: 600, headerDia: 0.044, exhaust: SPORT(0.064),
  crossAfter: 0, crossMix: 0.25, steep: 1.15, crackle: 0.45, runnerLen: 0.24, inLevel: 0.42, pedalTime: 0.16, grip: 0.95,
};
const f458 = { ...flatV8, label: '4.5 L flat-plane V8', litres: 4.497, boreStroke: 94 / 81, compression: 12.5, idle: 950, redline: 9000, inertia: 0.17, mass: 1485, vmax: 325, gears: 7, shiftTime: 0.08 };
const f355 = { ...flatV8, label: '3.5 L flat-plane V8', litres: 3.496, boreStroke: 85 / 77, compression: 11, idle: 1000, redline: 8500, inertia: 0.14, headerDia: 0.040, exhaust: SPORT(0.058, 0.11), steep: 1.2, crackle: 0.3, inLevel: 0.5, mass: 1350, vmax: 295, gears: 6, shiftTime: 0.2 };

// ---- V12: evenly fired every 60 degrees ----
const v12 = {
  cyl: headers(even(12), [0.575, 0.580, 0.586, 0.572, 0.588, 0.581, 0.577, 0.585, 0.583, 0.574, 0.590, 0.579]),
  breath: 1.15, evo: 124, evc: 378, ivo: 344, ivc: 596, headerDia: 0.042, exhaust: SPORT(0.066, 0.13),
  crossAfter: 0, crossMix: 0.2, steep: 1.1, crackle: 0.4, inLevel: 0.45, pedalTime: 0.17, grip: 0.95,
};
const f812 = { ...v12, label: '6.5 L V12', litres: 6.496, boreStroke: 94 / 78, compression: 13.6, idle: 900, redline: 8900, inertia: 0.23, mass: 1630, vmax: 340, gears: 7, shiftTime: 0.075 };
const murci = { ...v12, cyl: headers(even(12), [0.50, 0.54, 0.58, 0.52, 0.56, 0.60, 0.51, 0.55, 0.57, 0.53, 0.59, 0.52]), exhaust: [[0.75, 0.070, 11000, 0.985], [0.28, 0.12, 6500, 0.96], [0.35, 0.070, 11000, 0.985]], crossMix: 0.3, steep: 1.25, exNoise: 1.15, burnVar: 0.045, idle: 950, inertia: 0.30, mass: 1650, gears: 6, grip: 1.15 };
const lambo62 = { ...murci, label: '6.2 L V12', litres: 6.192, boreStroke: 87 / 86.8, compression: 10.7, redline: 7600, crackle: 0.35, vmax: 330 };
const lambo640 = { ...murci, label: '6.5 L V12', litres: 6.496, boreStroke: 88 / 89, compression: 11, redline: 8000, crackle: 0.55, vmax: 340 };
const EGEAR = { shiftTime: 0.14 }, MANUAL = { shiftTime: 0.24 };

// ---- Audi/Lamborghini 5.2 V10: shared crankpins, so it fires 54 then 90 degrees apart ----
const v10 = {
  label: '5.2 L V10', cyl: headers(sharedPinV10(54), [0.600, 0.606, 0.612, 0.597, 0.609, 0.603, 0.598, 0.614, 0.607, 0.601]),
  litres: 5.204, boreStroke: 84.5 / 92.8, compression: 12.5, idle: 900, inertia: 0.19, breath: 1.2, evo: 122, evc: 380, ivo: 342, ivc: 600,
  headerDia: 0.042, exhaust: [[1.0, 0.066, 10000, 0.98], [0.35, 0.125, 4500, 0.94], [0.5, 0.060, 10000, 0.98]],
  crossAfter: 0, crossMix: 0.35, steep: 1.1, inLevel: 0.42, pedalTime: 0.16,
};
const huracan = { ...v10, compression: 12.7, redline: 8500, crackle: 0.75, steep: 1.2, mass: 1389, vmax: 325, gears: 7, shiftTime: 0.07, grip: 1.0 };

// ---- Porsche flat-sixes ----
const flat6 = {
  cyl: headers(even(6), [0.40, 0.44, 0.52, 0.42, 0.47, 0.50]), evo: 122, evc: 380, ivo: 342, ivc: 596, headerDia: 0.044,
  exhaust: [[0.55, 0.060, 9000, 0.97], [0.32, 0.130, 3600, 0.93], [0.35, 0.062, 9000, 0.97]], crossAfter: 1, crossMix: 0.6,
};

// ---- V6: evenly fired every 120 degrees ----
const v6 = { cyl: headers(even(6), [0.50, 0.52, 0.54, 0.51, 0.55, 0.53]), headerDia: 0.042, exhaust: SPORT(0.058), crossAfter: 0, crossMix: 0.5, inLevel: 0.5 };
const lotus = { ...v6, label: '3.5 L supercharged V6', litres: 3.456, boreStroke: 94 / 83, compression: 10.8, idle: 800, redline: 7000, inertia: 0.16, blown: 'roots', boostBar: 0.5, whistle: 0.5, crackle: 0.45, exhaust: [[1.1, 0.063, 9000, 0.97], [0.36, 0.13, 4200, 0.94], [0.35, 0.063, 9000, 0.98]], gears: 6, shiftTime: 0.2, grip: 1.0 };

export default {
  'Ferrari 458 Italia': f458,
  'Ferrari 458 Spider': { ...f458, mass: 1535, vmax: 320 },
  'Ferrari F12 Berlinetta': { ...f812, label: '6.3 L V12', litres: 6.262, boreStroke: 94 / 75.2, compression: 13.5, redline: 8700 },
  'Ferrari 812 Superfast': f812,
  'Ferrari 812 GTS': { ...f812, mass: 1700 },
  'Ferrari 550 Maranello': { ...v12, label: '5.5 L V12', litres: 5.474, boreStroke: 88 / 75, compression: 10.8, idle: 900, redline: 7700, inertia: 0.27, exhaust: [[1.3, 0.062, 8500, 0.97], [0.45, 0.14, 3800, 0.94], [0.55, 0.056, 9000, 0.97]], steep: 0.95, crackle: 0.25, mass: 1690, vmax: 320, gears: 6, shiftTime: 0.23 },
  'Ferrari 360 (gated manual)': { ...f355, label: '3.6 L flat-plane V8', litres: 3.586, boreStroke: 85 / 79, idle: 950, mass: 1390 },
  'Ferrari F355 Berlinetta (gated manual)': f355,
  'Ferrari F355 GTS (gated manual)': f355,
  'Ferrari 328 GTS/GTB': { ...f355, label: '3.2 L flat-plane V8', litres: 3.185, boreStroke: 83 / 73.6, compression: 9.2, breath: 1.0, idle: 1000, redline: 7700, steep: 1.0, crackle: 0.2, exhaust: SPORT(0.052, 0.13), mechLevel: 0.26, mass: 1270, vmax: 260, gears: 5, spread: 3.8, shiftTime: 0.24 },
  'Ferrari Dino 246 GT/GTS': { ...v6, label: '2.4 L V6', litres: 2.419, boreStroke: 92.5 / 60, compression: 9, breath: 1.1, idle: 1000, redline: 7800, inertia: 0.11, headerDia: 0.038, exhaust: SPORT(0.048, 0.11), burnVar: 0.055, steep: 1.1, crackle: 0.2, inLevel: 0.65, mechLevel: 0.28, mass: 1080, vmax: 235, gears: 5, spread: 3.8, shiftTime: 0.24 },
  'Porsche 997.2 Turbo S': { ...flat6, label: '3.8 L twin-turbo flat-six', litres: 3.8, boreStroke: 102 / 77.5, compression: 9.8, idle: 780, redline: 7000, inertia: 0.17, exhaust: [[0.16, 0.055, 3800, 0.84], [0.55, 0.066, 8000, 0.97], [0.34, 0.140, 3400, 0.94], [0.30, 0.066, 8500, 0.97]], crossAfter: 2, crossMix: 0.6, crackle: 0.35, blown: 'turbo', boostBar: 1.1, spool: 0.75, whistle: 0.9, inLevel: 0.38, mechLevel: 0.24, mass: 1585, vmax: 315, gears: 7, shiftTime: 0.08, grip: 1.25 },
  'Porsche Singer 911': { ...flat6, label: '4.0 L air-cooled flat-six', litres: 4.0, boreStroke: 1.31, compression: 11.3, idle: 900, redline: 7200, inertia: 0.14, burnVar: 0.05, steep: 1.2, crackle: 0.4, inLevel: 0.55, mechLevel: 0.32, block: [1100, 2400, 4300], mass: 1250, vmax: 275, gears: 6, shiftTime: 0.2, grip: 1.0 },
  // 68 degree vee; assumes shared crankpins, which would make it fire 68 then 76 degrees apart.
  'Porsche Carrera GT': { ...v10, label: '5.7 L V10', cyl: headers(sharedPinV10(68), [0.520, 0.524, 0.528, 0.518, 0.526, 0.522, 0.519, 0.529, 0.525, 0.521]), litres: 5.733, boreStroke: 98 / 76, compression: 12, idle: 950, redline: 8400, inertia: 0.11, headerDia: 0.046, exhaust: [[0.60, 0.068, 13000, 0.985], [0.26, 0.11, 7500, 0.96], [0.30, 0.068, 13000, 0.985]], steep: 1.3, crackle: 0.4, inLevel: 0.5, mass: 1380, vmax: 330, gears: 6, shiftTime: 0.2, grip: 1.05 },
  'Acura NSX (NA2 manual)': { ...v6, label: '3.2 L V6', litres: 3.179, boreStroke: 93 / 78, compression: 10.2, breath: 1.15, idle: 800, redline: 8000, inertia: 0.13, exhaust: [[1.0, 0.055, 8500, 0.97], [0.40, 0.13, 3600, 0.93], [0.35, 0.052, 9000, 0.97]], crackle: 0.2, inLevel: 0.75, mass: 1410, vmax: 275, gears: 6, shiftTime: 0.2 },
  'Audi R8 gen1 V10 (gated)': { ...v10, redline: 8700, crackle: 0.35, mass: 1620, vmax: 316, gears: 6, shiftTime: 0.22, grip: 1.15 },
  'Lamborghini Huracan EVO RWD Coupe': huracan,
  'Lamborghini Huracan EVO RWD Spyder': { ...huracan, mass: 1509 },
  'Lamborghini Murcielago 6.2 Coupe (6-speed)': { ...lambo62, ...MANUAL },
  'Lamborghini Murcielago 6.2 Coupe (e-gear)': { ...lambo62, ...EGEAR },
  'Lamborghini Murcielago Roadster 6.2 (e-gear)': { ...lambo62, ...EGEAR, mass: 1665 },
  'Lamborghini Murcielago LP640 Coupe (e-gear)': { ...lambo640, ...EGEAR },
  'Lamborghini Murcielago LP640 Roadster (e-gear)': { ...lambo640, ...EGEAR, mass: 1690 },
  'Alfa Romeo GTV 1750/2000': { label: '2.0 L inline-four', cyl: headers(even(4, [0]), [0.620, 0.635, 0.625, 0.640]), litres: 1.962, boreStroke: 84 / 88.5, compression: 9, idle: 850, redline: 6000, inertia: 0.12, burnVar: 0.055, headerDia: 0.038, exhaust: [[1.15, 0.048, 8000, 0.97], [0.40, 0.12, 3600, 0.94], [0.5, 0.046, 8500, 0.98]], steep: 1.0, crackle: 0.3, inLevel: 0.75, mechLevel: 0.28, mass: 1040, vmax: 195, gears: 5, spread: 3.8, shiftTime: 0.24, grip: 0.75 },
  'Lotus Evora GT (2020-21)': { ...lotus, boostBar: 0.55, crackle: 0.55, mass: 1408, vmax: 302 },
  'Lotus Emira V6 (2024-25)': { ...lotus, crackle: 0.35, mass: 1440, vmax: 290 },
  // Cross-plane: 1-3-7-2-6-5-4-8, so each bank fires unevenly. That is the burble.
  'Ford GT (2005-2006)': { label: '5.4 L supercharged V8', cyl: headers(even(8, [0, 0, 1, 0, 1, 1, 0, 1]), [0.55, 0.60, 0.58, 0.63, 0.56, 0.61, 0.59, 0.62]), litres: 5.409, boreStroke: 90.2 / 105.8, compression: 8.4, idle: 780, redline: 6500, inertia: 0.28, evo: 120, evc: 382, ivo: 340, ivc: 596, burnVar: 0.045, headerDia: 0.046, exhaust: [[0.80, 0.070, 9000, 0.98], [0.40, 0.14, 4000, 0.94], [0.30, 0.072, 9500, 0.98]], crossAfter: 0, crossMix: 0.35, crackle: 0.4, blown: 'roots', boostBar: 0.8, whistle: 0.7, mass: 1580, vmax: 330, gears: 6, shiftTime: 0.22, grip: 1.05 },
  // 90 degree vee on shared crankpins: 54 then 90 degrees apart, each bank out of its own side pipe.
  'Dodge Viper GTS/GT (Gen 5)': { label: '8.4 L V10', cyl: headers(sharedPinV10(54), [0.62, 0.70, 0.66, 0.74, 0.60, 0.68, 0.72, 0.64, 0.69, 0.63]), litres: 8.382, boreStroke: 103 / 100.6, compression: 10.2, idle: 750, redline: 6400, inertia: 0.36, evo: 120, evc: 382, ivo: 340, ivc: 596, burnVar: 0.05, headerDia: 0.048, exhaust: [[0.70, 0.070, 9000, 0.98], [0.60, 0.13, 4000, 0.94], [0.20, 0.070, 9500, 0.98]], crackle: 0.35, steep: 1.0, mass: 1530, vmax: 330, gears: 6, shiftTime: 0.22, grip: 1.05 },
  'Chevrolet Corvette C8 Z06 (no Z07/wing)': { ...flatV8, label: '5.5 L flat-plane V8', cyl: headers(even(8), [0.55, 0.57, 0.56, 0.58, 0.555, 0.575, 0.565, 0.585]), litres: 5.463, boreStroke: 104.25 / 80, compression: 12.5, idle: 850, redline: 8600, inertia: 0.18, headerDia: 0.048, exhaust: [[0.90, 0.070, 11000, 0.98], [0.32, 0.13, 5500, 0.95], [0.35, 0.070, 11000, 0.98]], crackle: 0.55, mass: 1560, vmax: 315, gears: 8, spread: 4.8, shiftTime: 0.08, grip: 1.1 },
};
