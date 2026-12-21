// The loud Done celebration's geometry (TT-25, iterated in TT-26B), pure: no
// DOM, no Vue, so tests/js can pin the variant weights, the launch pad and
// the timing. The look itself is app.css (`.tt-fly*`); store.js launches it.
//
// The launch pad (UX round 1, F8): the flight starts at the LEFT EDGE of the
// viewport at the finished row's y (the row is the launch pad) and rises to
// the TOP-RIGHT corner, so the glow never lies on another row. Every
// variant flies that line; they differ in what the Q does on the way:
// `diagonal` (the owner's pick, 2026-09-24, Asana's crossing) tilts gently,
// `streak` stays upright, `spin` tumbles twice. The diagonal plays most.
export const FLY_VARIANTS = ['diagonal', 'streak', 'spin'];
export const FLY_WEIGHTS = { diagonal: 4, streak: 1, spin: 1 };
export const FLY_PRIMARY = 'diagonal';

// A variant drawn by weight from a number in [0, 1).
export function pickVariant(random = Math.random()) {
  const total = FLY_VARIANTS.reduce((sum, name) => sum + FLY_WEIGHTS[name], 0);
  let point = Math.min(Math.max(random, 0), 0.999999) * total;
  for (const name of FLY_VARIANTS) {
    point -= FLY_WEIGHTS[name];
    if (point < 0) return name;
  }
  return FLY_PRIMARY;
}

// `?fly=<name>` or `?fly=<1..3>` (1 = the primary) forces a variant for the
// smoke and the recordings; anything else means "pick at random" (null).
export function parseFlyParam(value) {
  if (value === null || value === undefined) return null;
  const text = String(value).trim().toLowerCase();
  if (FLY_VARIANTS.includes(text)) return text;
  const n = Number(text);
  if (Number.isInteger(n) && n >= 1 && n <= FLY_VARIANTS.length) return FLY_VARIANTS[n - 1];
  return null;
}

// Asana's crossing easing (cubic-bezier(0.36, 0.6, 0.6, 0.26)): in fast, a
// hang around the middle of the run, out fast. The sparks are timed with
// it, so they leave the Q where the Q is.
export const FLY_EASING = [0.36, 0.6, 0.6, 0.26];

function bezier(p1, p2, t) {
  const u = 1 - t;
  return 3 * u * u * t * p1 + 3 * u * t * t * p2 + t * t * t;
}

// The eased progress (0..1) at the time fraction `x` (0..1), as CSS computes it.
export function easeAt(x, [x1, y1, x2, y2] = FLY_EASING) {
  if (x <= 0) return 0;
  if (x >= 1) return 1;
  let lo = 0;
  let hi = 1;
  for (let i = 0; i < 40; i += 1) {
    const mid = (lo + hi) / 2;
    if (bezier(x1, x2, mid) < x) lo = mid;
    else hi = mid;
  }
  const t = (lo + hi) / 2;
  return bezier(y1, y2, t);
}

// The time fraction at which the eased progress reaches `progress` (the inverse of easeAt).
export function timeOf(progress, easing = FLY_EASING) {
  if (progress <= 0) return 0;
  if (progress >= 1) return 1;
  let lo = 0;
  let hi = 1;
  for (let i = 0; i < 40; i += 1) {
    const mid = (lo + hi) / 2;
    if (easeAt(mid, easing) < progress) lo = mid;
    else hi = mid;
  }
  return (lo + hi) / 2;
}

// How far off-screen the Q starts and ends, as a share of the larger side.
export const FLY_MARGIN = 0.35;

// The line of the flight: from (0, rowY) on the left edge to the top-right
// corner (width, 0), extended by the margin at both ends so the Q enters and
// leaves fully. `angle` is in radians (negative = rising), `angleDeg` is what
// the stylesheet rotates the path by; `start` / `end` are px along the line.
export function flightGeometry(width, height, rowY) {
  const y = Math.min(Math.max(Number(rowY) || 0, 0), height);
  const length = Math.hypot(width, y);
  const angle = -Math.atan2(y, width);
  const margin = FLY_MARGIN * Math.max(width, height);
  return { width, height, y, angle, angleDeg: (angle * 180) / Math.PI, length, start: -margin, end: length + margin };
}

// A point of the flight at `progress` (0 = the start off the left edge,
// 1 = the end off the top-right), in viewport px.
export function flyPoint(progress, geo) {
  const along = geo.start + progress * (geo.end - geo.start);
  return { x: along * Math.cos(geo.angle), y: geo.y + along * Math.sin(geo.angle) };
}

// The custom properties the overlay carries so the keyframes know the line.
export function flyStyle(geo) {
  return {
    '--fly-y': `${geo.y.toFixed(1)}px`,
    '--fly-angle': `${geo.angleDeg.toFixed(2)}deg`,
    '--fly-start': `${geo.start.toFixed(1)}px`,
    '--fly-end': `${geo.end.toFixed(1)}px`,
  };
}

// The sparks the Q sheds on its way: each starts where the Q is at its
// moment (a little spread across the tail), drifts back and sideways, sinks,
// and dies within its `--life`. `random` is injectable for tests.
export function pathSparks(count, geo, { duration, life, random = Math.random }) {
  const tones = ['from', 'to', 'brand', 'text'];
  const back = { x: -Math.cos(geo.angle), y: -Math.sin(geo.angle) };
  const side = { x: -Math.sin(geo.angle), y: Math.cos(geo.angle) };
  const vh = geo.height / 100;
  return Array.from({ length: count }, (_, i) => {
    const progress = 0.1 + (0.8 * (i + random())) / count; // spread along the crossing
    const at = flyPoint(progress, geo);
    const spread = (random() - 0.5) * 5 * vh;
    const drift = (2 + random() * 12) * vh;
    const sway = (random() - 0.5) * 16 * vh;
    const fall = (4 + random() * 8) * vh;
    return {
      i,
      tone: tones[i % tones.length],
      style: {
        '--sx': `${(at.x + side.x * spread).toFixed(1)}px`,
        '--sy': `${(at.y + side.y * spread).toFixed(1)}px`,
        '--dx': `${(back.x * drift + side.x * sway).toFixed(1)}px`,
        '--dy': `${(back.y * drift + side.y * sway + fall).toFixed(1)}px`,
        '--delay': `${Math.round(timeOf(progress) * duration)}ms`,
        '--life': `${Math.round(life * (0.8 + random() * 0.4))}ms`,
        '--size': `${Math.round(8 + random() * 14)}px`,
      },
    };
  });
}
