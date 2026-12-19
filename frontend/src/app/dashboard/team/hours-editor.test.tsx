import { fireEvent, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { json } from "@/test/fake-api";
import { renderDashboard } from "@/test/render-dashboard";

import { HoursEditor } from "./hours-editor";

const STAFF = "57af0000-0000-4000-8000-000000000001";

describe("HoursEditor", () => {
  it("shows an overlap on both intervals as you type and keeps Save disabled until it is fixed", async () => {
    const { calls } = renderDashboard(<HoursEditor staffId={STAFF} hours={[]} timezone="Asia/Kolkata" readOnly={false} />, {
      routes: { [`PUT /staff/${STAFF}/hours`]: (call) => json(200, (call.body as { intervals: unknown[] }).intervals) },
    });
    await userEvent.click(screen.getByRole("button", { name: "Add hours on Monday" })); // 09:00-17:00
    await userEvent.click(screen.getByRole("button", { name: "Add hours on Monday" })); // 18:00-22:00
    fireEvent.change(screen.getByLabelText("Monday, interval 2, From"), { target: { value: "12:00" } });

    await waitFor(() => expect(screen.getAllByText("Overlaps another interval on this day.")).toHaveLength(2));
    expect(screen.getByText("Fix 2 problems before saving.")).toBeInTheDocument();
    const save = screen.getByRole("button", { name: "Save hours" });
    expect(save).toBeDisabled();

    // A split shift: 09:00-11:00 and 12:00-22:00.
    fireEvent.change(screen.getByLabelText("Monday, interval 1, To"), { target: { value: "11:00" } });
    await waitFor(() => expect(screen.queryByText("Overlaps another interval on this day.")).not.toBeInTheDocument());
    expect(save).toBeEnabled();
    await userEvent.click(save);
    await waitFor(() =>
      expect(calls.find((call) => call.route === `PUT /staff/${STAFF}/hours`)?.body).toEqual({
        intervals: [
          { weekday: 1, start_time: "09:00:00", end_time: "11:00:00" },
          { weekday: 1, start_time: "12:00:00", end_time: "22:00:00" },
        ],
      }),
    );
  });

  it("flags an end before the start", async () => {
    renderDashboard(
      <HoursEditor staffId={STAFF} hours={[{ weekday: 3, start_time: "09:00:00", end_time: "17:00:00" }]} timezone="Asia/Kolkata" readOnly={false} />,
    );
    fireEvent.change(screen.getByLabelText("Wednesday, interval 1, To"), { target: { value: "08:00" } });
    expect(await screen.findByText("The end must be after the start.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save hours" })).toBeDisabled();
  });

  it("copies Monday to the other weekdays", async () => {
    renderDashboard(
      <HoursEditor staffId={STAFF} hours={[{ weekday: 1, start_time: "10:00:00", end_time: "18:00:00" }]} timezone="Asia/Kolkata" readOnly={false} />,
    );
    await userEvent.click(screen.getByRole("button", { name: "Copy Monday to Tue–Fri" }));
    expect(screen.getByLabelText("Friday, interval 1, From")).toHaveValue("10:00");
    expect(screen.queryByLabelText("Saturday, interval 1, From")).not.toBeInTheDocument();
  });

  it("is read-only for staff", () => {
    renderDashboard(
      <HoursEditor staffId={STAFF} hours={[{ weekday: 1, start_time: "10:00:00", end_time: "18:00:00" }]} timezone="Asia/Kolkata" readOnly />,
      { role: "staff" },
    );
    expect(screen.getByLabelText("Monday, interval 1, From")).toBeDisabled();
    expect(screen.queryByRole("button", { name: "Save hours" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Add hours/ })).not.toBeInTheDocument();
  });
});
