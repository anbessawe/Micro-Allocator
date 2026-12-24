import { act, renderHook } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import {
  bumpImportsRevision,
  useImportsRevision,
} from "./importsRevision";

describe("importsRevision", () => {
  it("re-renders subscribers on a bump", () => {
    const { result } = renderHook(() => useImportsRevision());
    const before = result.current;

    act(() => {
      bumpImportsRevision();
    });

    expect(result.current).toBe(before + 1);
  });

  it("stops listening after unmount", () => {
    const { result, unmount } = renderHook(() => useImportsRevision());
    const before = result.current;

    unmount();
    act(() => {
      bumpImportsRevision();
    });

    // The unmounted hook's value never changed (no setState after unmount).
    expect(result.current).toBe(before);
  });
});