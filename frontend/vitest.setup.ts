import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";

// Run every test as if the device were in Los Angeles. Nothing should depend
// on the device's zone: dates are shown in the business's timezone. With a
// zone far from both UTC and India, a function that leaks the device's zone
// gives a visibly wrong answer instead of passing by luck.
process.env.TZ = "America/Los_Angeles";

// jsdom lacks the layout APIs Radix measures with; these stand-ins do nothing.
// (Suites marked @vitest-environment node have no DOM at all.)
if (typeof Element !== "undefined") {
  globalThis.ResizeObserver ??= class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
  Element.prototype.scrollIntoView ??= function () {};
  Element.prototype.hasPointerCapture ??= () => false;
  Element.prototype.releasePointerCapture ??= function () {};
}

afterEach(() => cleanup());
