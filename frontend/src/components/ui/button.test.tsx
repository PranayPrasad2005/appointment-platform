import { render, screen } from "@testing-library/react";
import { renderToString } from "react-dom/server";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { Button } from "./button";

describe("Button", () => {
  it("is a type=button by default, so it never submits a form by accident", () => {
    render(<Button>Save</Button>);
    expect(screen.getByRole("button", { name: "Save" })).toHaveAttribute("type", "button");
  });

  it("while loading: disabled, aria-busy, keeps its label for screen readers, ignores clicks", async () => {
    const onClick = vi.fn();
    render(
      <Button loading onClick={onClick}>
        Save booking
      </Button>,
    );
    const button = screen.getByRole("button", { name: "Save booking" });
    expect(button).toBeDisabled();
    expect(button).toHaveAttribute("aria-busy", "true");
    await userEvent.click(button);
    expect(onClick).not.toHaveBeenCalled();
  });

  it("disabled without loading is not busy", () => {
    render(<Button disabled>Save</Button>);
    const button = screen.getByRole("button", { name: "Save" });
    expect(button).toBeDisabled();
    expect(button).not.toHaveAttribute("aria-busy");
  });

  it("submit is disabled in the server's HTML and enabled in the browser; other buttons are not touched", () => {
    expect(renderToString(<Button type="submit">Log in</Button>)).toContain("disabled");
    expect(renderToString(<Button>Open</Button>)).not.toContain('disabled=""');
    render(<Button type="submit">Log in</Button>);
    expect(screen.getByRole("button", { name: "Log in" })).toBeEnabled();
  });

  it("renders its child with asChild", () => {
    render(
      <Button asChild>
        <a href="/signup">Create account</a>
      </Button>,
    );
    expect(screen.getByRole("link", { name: "Create account" })).toHaveAttribute("href", "/signup");
  });
});
