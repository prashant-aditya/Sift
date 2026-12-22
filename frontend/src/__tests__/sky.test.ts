import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { makeStars, starCount, startSky, wrap, type Sky } from "@/components/cosmic/sky";

describe("the star field", () => {
  it("is the same on every visit", () => {
    expect(makeStars(50)).toEqual(makeStars(50));
    expect(makeStars(50)).not.toEqual(makeStars(50, 21));
  });

  it("has fewer stars on small screens and on quiet pages, and a ceiling", () => {
    expect(starCount(390, 844, "full")).toBeLessThan(starCount(1440, 900, "full"));
    expect(starCount(1440, 900, "quiet")).toBeLessThan(starCount(1440, 900, "full"));
    expect(starCount(7680, 4320, "full")).toBe(240);
  });

  it("brings a star that leaves on one side back on the other", () => {
    expect(wrap(140, 1000)).toBe(100);
    expect(wrap(-1, 1000)).toBe(1039);
    expect(wrap(1080, 1000)).toBe(-40);
    for (const v of [-5000, -41, 0, 999, 123456]) {
      expect(wrap(v, 1000)).toBeGreaterThanOrEqual(-40);
      expect(wrap(v, 1000)).toBeLessThan(1040);
    }
  });
});

describe("startSky", () => {
  let frames: FrameRequestCallback[];
  let hidden: boolean;
  let sky: Sky | undefined;
  const clearRect = vi.fn();
  const gradient = { addColorStop: vi.fn() };

  function makeCanvas() {
    const canvas = document.createElement("canvas");
    const ctx = {
      clearRect, setTransform: vi.fn(), fillRect: vi.fn(), beginPath: vi.fn(), arc: vi.fn(),
      fill: vi.fn(), moveTo: vi.fn(), lineTo: vi.fn(), stroke: vi.fn(),
      createRadialGradient: () => gradient, createLinearGradient: () => gradient,
    };
    canvas.getContext = (() => ctx) as unknown as typeof canvas.getContext;
    canvas.getBoundingClientRect = () => new DOMRect(0, 0, 1000, 800);
    return canvas;
  }
  const setHidden = (value: boolean) => {
    hidden = value;
    document.dispatchEvent(new Event("visibilitychange"));
  };

  beforeEach(() => {
    frames = [];
    hidden = false;
    clearRect.mockClear();
    vi.stubGlobal("requestAnimationFrame", (cb: FrameRequestCallback) => frames.push(cb));
    vi.stubGlobal("cancelAnimationFrame", () => (frames = []));
    vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} });
    vi.spyOn(document, "hidden", "get").mockImplementation(() => hidden);
  });
  afterEach(() => {
    sky?.stop();
    sky = undefined;
    document.body.innerHTML = "";
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("draws one still frame and nothing more with reduced motion", () => {
    sky = startSky(makeCanvas(), { scene: "full", animate: false });
    expect(clearRect).toHaveBeenCalledTimes(1);
    expect(frames).toHaveLength(0);
    window.dispatchEvent(new MouseEvent("pointermove", { clientX: 10, clientY: 10 }));
    expect(frames).toHaveLength(0);
  });

  it("stops while the tab is hidden and goes on when it is back", () => {
    sky = startSky(makeCanvas(), { scene: "full", animate: true });
    expect(frames).toHaveLength(1);
    setHidden(true);
    expect(frames).toHaveLength(0);
    setHidden(false);
    expect(frames).toHaveLength(1);
  });

  it("moves a card's light to the pointer", () => {
    document.body.innerHTML = '<div data-spotlight><p id="inside">text</p></div>';
    const card = document.querySelector<HTMLElement>("[data-spotlight]")!;
    card.getBoundingClientRect = () => new DOMRect(100, 50, 300, 200);
    sky = startSky(makeCanvas(), { scene: "quiet", animate: true });
    document
      .getElementById("inside")!
      .dispatchEvent(new MouseEvent("pointermove", { clientX: 160, clientY: 90, bubbles: true }));
    expect(card.style.getPropertyValue("--mx")).toBe("60px");
    expect(card.style.getPropertyValue("--my")).toBe("40px");
  });

  it("leaves nothing running or listening once stopped", () => {
    startSky(makeCanvas(), { scene: "full", animate: true }).stop();
    expect(frames).toHaveLength(0);
    setHidden(false);
    expect(frames).toHaveLength(0);
  });

  it("does nothing where canvas isn't supported", () => {
    const canvas = document.createElement("canvas");
    canvas.getContext = (() => null) as typeof canvas.getContext;
    expect(() => startSky(canvas, { scene: "full", animate: true }).stop()).not.toThrow();
  });
});
