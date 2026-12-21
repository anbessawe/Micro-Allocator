import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ChangePasswordCard } from "@/components/layout/ChangePasswordCard";
import { api } from "@/lib/api";
import type { User } from "@/types";

vi.mock("@/lib/api", () => ({
  api: {
    get: vi.fn(),
    post: vi.fn(),
    put: vi.fn(),
    delete: vi.fn(),
    download: vi.fn(),
  },
  ApiError: class ApiError extends Error {
    status: number;
    constructor(message: string, status: number) {
      super(message);
      this.name = "ApiError";
      this.status = status;
    }
  },
}));

const USER: User = {
  authenticated: true,
  username: "owner",
  configured: true,
};

describe("ChangePasswordCard", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("renders the three password fields", () => {
    render(<ChangePasswordCard onDone={vi.fn()} />);
    expect(screen.getByLabelText("Current password")).toBeInTheDocument();
    expect(screen.getByLabelText("New password")).toBeInTheDocument();
    expect(screen.getByLabelText("Confirm new password")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /update password/i }),
    ).toBeInTheDocument();
  });

  it("guards an empty submit", () => {
    const onDone = vi.fn();
    render(<ChangePasswordCard onDone={onDone} />);
    fireEvent.click(screen.getByRole("button", { name: /update password/i }));
    expect(
      screen.getByText("All three fields are required."),
    ).toBeInTheDocument();
    expect(api.post).not.toHaveBeenCalled();
    expect(onDone).not.toHaveBeenCalled();
  });

  it("posts the three fields and calls onDone on success", async () => {
    const onDone = vi.fn();
    vi.mocked(api.post).mockResolvedValue(USER);
    render(<ChangePasswordCard onDone={onDone} />);
    fireEvent.change(screen.getByLabelText("Current password"), {
      target: { value: "old password here" },
    });
    fireEvent.change(screen.getByLabelText("New password"), {
      target: { value: "new password here" },
    });
    fireEvent.change(screen.getByLabelText("Confirm new password"), {
      target: { value: "new password here" },
    });
    fireEvent.click(screen.getByRole("button", { name: /update password/i }));
    expect(api.post).toHaveBeenCalledWith("/api/auth/password", {
      current_password: "old password here",
      new_password: "new password here",
      confirm_password: "new password here",
    });
    await vi.waitFor(() => {
      expect(onDone).toHaveBeenCalledWith(USER);
    });
  });

  it("renders the server error detail", async () => {
    vi.mocked(api.post).mockRejectedValue(
      new Error("Current password is incorrect."),
    );
    render(<ChangePasswordCard onDone={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("Current password"), {
      target: { value: "wrong" },
    });
    fireEvent.change(screen.getByLabelText("New password"), {
      target: { value: "new password here" },
    });
    fireEvent.change(screen.getByLabelText("Confirm new password"), {
      target: { value: "new password here" },
    });
    fireEvent.click(screen.getByRole("button", { name: /update password/i }));
    expect(
      await screen.findByText("Current password is incorrect."),
    ).toBeInTheDocument();
  });
});