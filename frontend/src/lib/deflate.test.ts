import { describe, expect, it, vi } from "vitest";

import { deflateMoneyCurve } from "./deflate";
import { api } from "@/lib/api";

vi.mock("@/lib/api", () => ({
  api: {
    post: vi.fn(),
  },
}));

const post = vi.mocked(api.post);

describe("deflateMoneyCurve", () => {
  it("posts the curve and rate to /api/deflate and returns the values", async () => {
    post.mockResolvedValueOnce({
      values: ["100.00", "100.00", "100.00"],
    });
    const result = await deflateMoneyCurve(
      ["100.00", "102.00", "104.04"],
      "2.00",
    );
    expect(post).toHaveBeenCalledWith("/api/deflate", {
      values: ["100.00", "102.00", "104.04"],
      monthly_rate_percent: "2.00",
    });
    expect(result).toEqual(["100.00", "100.00", "100.00"]);
  });

  it("propagates the backend error so the caller can keep nominal values", async () => {
    post.mockRejectedValueOnce(new Error("Deflation rate must be greater than -100%"));
    await expect(
      deflateMoneyCurve(["100.00"], "-100.00"),
    ).rejects.toThrow("greater than -100%");
  });
});