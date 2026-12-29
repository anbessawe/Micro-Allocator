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

// §12.7zzz6: jsdom lacks ``localStorage`` in this environment; the
// in-memory stub keeps the persisted-choice code paths (the Group-by
// control reads/writes it) testable.
if (typeof globalThis.localStorage === "undefined") {
  const store = new Map<string, string>();
  globalThis.localStorage = {
    getItem: (key: string) => store.get(key) ?? null,
    setItem: (key: string, value: string) => {
      store.set(key, value);
    },
    removeItem: (key: string) => {
      store.delete(key);
    },
    clear: () => {
      store.clear();
    },
    key: (index: number) => [...store.keys()][index] ?? null,
    get length() {
      return store.size;
    },
  } as Storage;
}
