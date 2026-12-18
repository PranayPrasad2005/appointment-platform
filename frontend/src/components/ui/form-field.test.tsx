import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { FormField } from "./form-field";
import { Input } from "./input";

describe("FormField", () => {
  it("labels the control and describes it with the hint", () => {
    render(<FormField label="Email" hint="We send booking alerts here.">{(c) => <Input {...c} />}</FormField>);
    const input = screen.getByLabelText("Email");
    expect(input).toHaveAccessibleDescription("We send booking alerts here.");
    expect(input).not.toHaveAttribute("aria-invalid");
  });

  it("wires the error to the control: aria-invalid and part of its description", () => {
    render(
      <FormField label="Phone" hint="With the country code." error="Enter a valid phone number." required>
        {(c) => <Input {...c} />}
      </FormField>,
    );
    const input = screen.getByLabelText(/Phone/);
    expect(input).toHaveAttribute("aria-invalid", "true");
    expect(input).toHaveAttribute("aria-required", "true");
    // The ● is decorative (aria-hidden), so it is not read out.
    expect(input).toHaveAccessibleDescription("With the country code. Enter a valid phone number.");
  });
});
