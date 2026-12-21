import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ToastProvider } from "@/components/ui/toast";

import { BookingLink, whatsappShareUrl } from "./booking-link";

describe("BookingLink", () => {
  it("builds a wa.me link with the ready-made message", () => {
    const url = whatsappShareUrl("Asha & Co", "http://localhost:3000/book/asha");
    expect(url.startsWith("https://wa.me/?text=")).toBe(true);
    expect(decodeURIComponent(url.slice("https://wa.me/?text=".length))).toBe(
      "Book your appointment at Asha & Co: http://localhost:3000/book/asha",
    );
  });

  it("opens WhatsApp in a new tab without opener or referrer", () => {
    render(
      <ToastProvider>
        <BookingLink slug="asha-salon-1a2b3c" name="Asha Salon" enabled />
      </ToastProvider>,
    );
    const link = screen.getByRole("link", { name: "Share on WhatsApp" });
    expect(link).toHaveAttribute("target", "_blank");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
    expect(link.getAttribute("href")).toContain(encodeURIComponent(`${window.location.origin}/book/asha-salon-1a2b3c`));
  });
});
