/**
 * The moving sky behind the app, drawn on one canvas with no library.
 *
 * - Stars in three depth layers drift, twinkle and shift with the pointer and
 *   the page's scroll (near stars move more than far ones).
 * - Stars near the pointer link up with thin violet lines, like the knowledge
 *   graph, inside a soft glow that follows the pointer. A click sends out a ring.
 * - "full" (landing, sign in) adds a rare shooting star; "quiet" (pages people
 *   read and work on) has half the stars, dimmer.
 *
 * It costs little: about 30 frames a second when nobody is moving, none when
 * the tab is hidden, and a single still frame with reduced motion.
 */

export type SkyScene = "full" | "quiet";

export interface Star {
  /** Position as a share of the canvas (0–1). */
  x: number;
  y: number;
  /** 0–1: how near the star is. Near stars are bigger, brighter and move more. */
  depth: number;
  radius: number;
  alpha: number;
  /** Twinkle: where in the cycle it starts, and how fast it runs (radians/ms). */
  phase: number;
  speed: number;
  violet: boolean;
}

export interface Sky {
  setScene(scene: SkyScene): void;
  stop(): void;
}

const MAX_STARS = 240;
/** One star per this many square pixels in the full scene. */
const AREA_PER_STAR = 8500;
/** Room outside the canvas, so stars leave and enter out of sight. */
const PAD = 40;
/** Drift in pixels per millisecond at depth 1. */
const DRIFT = { x: 0.007, y: -0.0035 };
const POINTER_SHIFT = 26;
const SCROLL_SHIFT = 0.16;
const LINK_RADIUS = 175;
const LINK_LENGTH = 125;
const GLOW_RADIUS = 330;
const RING_MS = 700;
const COMET_MS = 1100;
/** How long after the last input the sky drops to about 30 frames a second. */
const BUSY_MS = 1500;
const IDLE_FRAME_MS = 32;

const SCENES: Record<SkyScene, { stars: number; brightness: number; links: number; glow: number }> = {
  full: { stars: 1, brightness: 1, links: 1, glow: 1 },
  quiet: { stars: 0.5, brightness: 0.6, links: 0.45, glow: 0.6 },
};

const THEMES = {
  dark: { star: "245,243,255", accent: "196,167,255", glow: "139,92,246", brightness: 1, links: 0.42, glowAlpha: 0.17 },
  light: { star: "91,33,182", accent: "139,92,246", glow: "139,92,246", brightness: 0.42, links: 0.3, glowAlpha: 0.1 },
};

/** A repeatable random sequence (mulberry32), so the sky looks the same on every visit. */
export function seededRandom(seed: number): () => number {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

export function makeStars(count: number, seed = 20): Star[] {
  const random = seededRandom(seed);
  return Array.from({ length: count }, () => {
    const roll = random();
    const depth = roll < 0.55 ? 0.3 : roll < 0.87 ? 0.6 : 1;
    return {
      x: random(),
      y: random(),
      depth,
      radius: 0.45 + depth * 0.95 * (0.7 + random() * 0.5),
      alpha: 0.25 + depth * 0.4 + random() * 0.15,
      phase: random() * Math.PI * 2,
      speed: 0.0006 + random() * 0.0012,
      violet: random() < 0.18,
    };
  });
}

/** How many stars a canvas of this size shows. */
export function starCount(width: number, height: number, scene: SkyScene): number {
  const full = Math.min(MAX_STARS, Math.max(36, Math.round((width * height) / AREA_PER_STAR)));
  return Math.round(full * SCENES[scene].stars);
}

/** Wraps a position around, so a star leaving on one side returns on the other. */
export function wrap(value: number, size: number): number {
  const span = size + PAD * 2;
  return (((value % span) + span) % span) - PAD;
}

const noSky: Sky = { setScene: () => {}, stop: () => {} };

export function startSky(
  canvas: HTMLCanvasElement,
  { scene: firstScene, animate }: { scene: SkyScene; animate: boolean },
): Sky {
  const ctx = canvas.getContext("2d");
  if (!ctx) return noSky;

  const stars = makeStars(MAX_STARS);
  const random = seededRandom(99);
  const root = document.documentElement;
  /** Large shapes that shift with the pointer too (the planet). A live list. */
  const shapes = document.getElementsByClassName("sky-shift") as HTMLCollectionOf<HTMLElement>;

  let scene = firstScene;
  let theme = root.classList.contains("dark") ? THEMES.dark : THEMES.light;
  let width = 0;
  let height = 0;
  let time = 0;
  let last = 0;
  let lastInput = -Infinity;
  let frame = 0;

  const pointer = { x: 0, y: 0, inside: false };
  // What is drawn follows the pointer and the scroll with a short delay.
  const eased = { x: 0, y: 0, presence: 0, shiftX: 0, shiftY: 0, scroll: 0 };
  let scrollTop = document.getElementById("main")?.scrollTop ?? 0;
  eased.scroll = scrollTop;
  let rings: { x: number; y: number; start: number }[] = [];
  let comet: { x: number; y: number; start: number } | null = null;
  let nextComet = 5000;

  function resize() {
    const box = canvas.getBoundingClientRect();
    const ratio = Math.min(window.devicePixelRatio || 1, 1.5);
    width = box.width;
    height = box.height;
    canvas.width = Math.round(width * ratio);
    canvas.height = Math.round(height * ratio);
    ctx!.setTransform(ratio, 0, 0, ratio, 0, 0);
  }

  function draw() {
    const c = ctx!;
    const look = SCENES[scene];
    c.clearRect(0, 0, width, height);

    if (eased.presence > 0.01) {
      const glow = c.createRadialGradient(eased.x, eased.y, 0, eased.x, eased.y, GLOW_RADIUS);
      glow.addColorStop(0, `rgba(${theme.glow},${theme.glowAlpha * look.glow * eased.presence})`);
      glow.addColorStop(1, `rgba(${theme.glow},0)`);
      c.fillStyle = glow;
      c.fillRect(eased.x - GLOW_RADIUS, eased.y - GLOW_RADIUS, GLOW_RADIUS * 2, GLOW_RADIUS * 2);
    }

    const near: { x: number; y: number; pull: number }[] = [];
    const count = starCount(width, height, scene);
    for (let i = 0; i < count; i++) {
      const s = stars[i];
      const x = wrap(s.x * (width + PAD * 2) + (time * DRIFT.x + eased.shiftX) * s.depth, width);
      const y = wrap(
        s.y * (height + PAD * 2) +
          (time * DRIFT.y + eased.shiftY - eased.scroll * SCROLL_SHIFT) * s.depth,
        height,
      );
      const distance = Math.hypot(x - eased.x, y - eased.y);
      const pull = distance < LINK_RADIUS ? (1 - distance / LINK_RADIUS) * eased.presence : 0;
      if (pull > 0.02) near.push({ x, y, pull });

      const twinkle = 0.72 + 0.28 * Math.sin(s.phase + time * s.speed);
      const alpha = Math.min(1, s.alpha * twinkle * theme.brightness * look.brightness * (1 + pull));
      c.fillStyle = `rgba(${s.violet ? theme.accent : theme.star},${alpha})`;
      c.beginPath();
      c.arc(x, y, s.radius * (1 + pull * 0.5), 0, Math.PI * 2);
      c.fill();
    }

    c.lineWidth = 1;
    for (let i = 0; i < near.length; i++) {
      for (let j = i + 1; j < near.length; j++) {
        const a = near[i];
        const b = near[j];
        const length = Math.hypot(a.x - b.x, a.y - b.y);
        if (length > LINK_LENGTH) continue;
        const alpha =
          (1 - length / LINK_LENGTH) * Math.min(1, (a.pull + b.pull) * 1.3) * theme.links * look.links;
        c.strokeStyle = `rgba(${theme.accent},${alpha})`;
        c.beginPath();
        c.moveTo(a.x, a.y);
        c.lineTo(b.x, b.y);
        c.stroke();
      }
    }

    for (const ring of rings) {
      const p = Math.min(1, (time - ring.start) / RING_MS);
      const grown = 1 - (1 - p) ** 3;
      c.strokeStyle = `rgba(${theme.accent},${(1 - p) * 0.55 * look.brightness})`;
      c.beginPath();
      c.arc(ring.x, ring.y, 6 + grown * 64, 0, Math.PI * 2);
      c.stroke();
    }

    if (comet) {
      const p = Math.min(1, (time - comet.start) / COMET_MS);
      const x = comet.x + p * 420;
      const y = comet.y + p * 190;
      const tail = c.createLinearGradient(x, y, x - 130, y - 59);
      const alpha = Math.sin(p * Math.PI) * 0.8;
      tail.addColorStop(0, `rgba(${theme.star},${alpha})`);
      tail.addColorStop(1, `rgba(${theme.accent},0)`);
      c.strokeStyle = tail;
      c.lineWidth = 1.4;
      c.beginPath();
      c.moveTo(x, y);
      c.lineTo(x - 130, y - 59);
      c.stroke();
    }
  }

  function advance(ms: number) {
    time += ms;
    const follow = 1 - Math.exp(-ms / 110);
    const settle = 1 - Math.exp(-ms / 420);
    eased.x += (pointer.x - eased.x) * follow;
    eased.y += (pointer.y - eased.y) * follow;
    eased.presence += ((pointer.inside ? 1 : 0) - eased.presence) * (1 - Math.exp(-ms / 260));
    // Away from the pointer: up to POINTER_SHIFT pixels at the screen's edge.
    const targetX = pointer.inside ? (0.5 - pointer.x / width) * 2 * POINTER_SHIFT : 0;
    const targetY = pointer.inside ? (0.5 - pointer.y / height) * 2 * POINTER_SHIFT : 0;
    eased.shiftX += (targetX - eased.shiftX) * settle;
    eased.shiftY += (targetY - eased.shiftY) * settle;
    eased.scroll += (scrollTop - eased.scroll) * follow;
    for (const shape of shapes) {
      shape.style.translate = `${(eased.shiftX * 0.7).toFixed(1)}px ${(eased.shiftY * 0.7).toFixed(1)}px`;
    }

    rings = rings.filter((r) => time - r.start < RING_MS);
    if (comet && time - comet.start >= COMET_MS) comet = null;
    if (time >= nextComet) {
      nextComet = time + 8000 + random() * 9000;
      if (scene === "full" && theme === THEMES.dark) {
        comet = { x: random() * width * 0.6, y: random() * height * 0.35, start: time };
      }
    }
  }

  function tick(now: number) {
    frame = requestAnimationFrame(tick);
    const busy = now - lastInput < BUSY_MS || rings.length > 0 || comet !== null;
    const elapsed = now - last;
    if (!busy && elapsed < IDLE_FRAME_MS) return;
    last = now;
    advance(Math.min(elapsed, 100));
    draw();
  }

  function run() {
    cancelAnimationFrame(frame);
    if (!animate) draw();
    else if (!document.hidden) {
      last = performance.now();
      frame = requestAnimationFrame(tick);
    }
  }

  const controller = new AbortController();
  const listen = { signal: controller.signal, passive: true } as const;

  const sizes = new ResizeObserver(() => {
    resize();
    draw();
  });
  sizes.observe(canvas);
  const themes = new MutationObserver(() => {
    theme = root.classList.contains("dark") ? THEMES.dark : THEMES.light;
    draw();
  });
  themes.observe(root, { attributes: true, attributeFilter: ["class"] });

  if (animate) {
    window.addEventListener(
      "pointermove",
      (e) => {
        // A finger has no hover: only a mouse or pen lights the sky.
        if (e.pointerType === "touch") return;
        const box = canvas.getBoundingClientRect();
        pointer.x = e.clientX - box.left;
        pointer.y = e.clientY - box.top;
        if (!pointer.inside && eased.presence < 0.05) {
          // Coming back: light up where the pointer is, don't fly across the page.
          eased.x = pointer.x;
          eased.y = pointer.y;
        }
        pointer.inside = true;
        lastInput = performance.now();

        const card = e.target instanceof Element ? e.target.closest<HTMLElement>("[data-spotlight]") : null;
        if (card) {
          const edge = card.getBoundingClientRect();
          card.style.setProperty("--mx", `${Math.round(e.clientX - edge.left)}px`);
          card.style.setProperty("--my", `${Math.round(e.clientY - edge.top)}px`);
        }
      },
      listen,
    );
    window.addEventListener(
      "pointerdown",
      (e) => {
        const box = canvas.getBoundingClientRect();
        rings = [...rings.slice(-3), { x: e.clientX - box.left, y: e.clientY - box.top, start: time }];
        lastInput = performance.now();
      },
      listen,
    );
    root.addEventListener("pointerleave", () => (pointer.inside = false), listen);
    // Scroll events don't bubble; capture hears the page's own scroller.
    document.addEventListener(
      "scroll",
      (e) => {
        if (!(e.target instanceof HTMLElement) || e.target.id !== "main") return;
        scrollTop = e.target.scrollTop;
        lastInput = performance.now();
      },
      { ...listen, capture: true },
    );
    document.addEventListener("visibilitychange", run, listen);
  }

  resize();
  run();

  return {
    setScene(next) {
      scene = next;
      // A new page starts at its top; don't sweep the sky to get there.
      scrollTop = document.getElementById("main")?.scrollTop ?? 0;
      eased.scroll = scrollTop;
      draw();
    },
    stop() {
      cancelAnimationFrame(frame);
      controller.abort();
      sizes.disconnect();
      themes.disconnect();
      for (const shape of shapes) shape.style.translate = "";
    },
  };
}
