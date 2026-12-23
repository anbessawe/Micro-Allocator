import "@testing-library/jest-dom/vitest";

// jsdom lacks ResizeObserver; Radix Popover/Select components mount it
// eagerly (react-use-size), so every suite that renders one needs the stub.
if (typeof globalThis.ResizeObserver === "undefined") {
  globalThis.ResizeObserver = class ResizeObserver {
    observe() {}
    unobserve() {}
    disconnect() {}
  } as unknown as typeof ResizeObserver;
}
