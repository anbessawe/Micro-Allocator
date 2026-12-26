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

// Radix Select calls ``scrollIntoView`` on the hovered item; jsdom does not
// implement it. The cleanup slice (2026-12-25) moved this stub OUT of the
// ten test files that each copy-pasted it into the shared setup — one
// definition, every suite covered.
if (typeof Element.prototype.scrollIntoView !== "function") {
  Element.prototype.scrollIntoView = function scrollIntoView() {};
}
