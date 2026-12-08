import { MantineProvider } from "@mantine/core";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ReportingWindowControl } from "../components/layout/ReportingWindowControl";
import { pipCssVariablesResolver, pipTheme } from "../theme/pipTheme";

function renderControl(
  props: React.ComponentProps<typeof ReportingWindowControl>,
) {
  return render(
    <MantineProvider
      theme={pipTheme}
      cssVariablesResolver={pipCssVariablesResolver}
      forceColorScheme="light"
    >
      <ReportingWindowControl {...props} />
    </MantineProvider>,
  );
}

describe("ReportingWindowControl transactional draft behavior (F02)", () => {
  it("keeps custom edits as local drafts until Apply is clicked and allows Cancel", () => {
    const onChangeWindow = vi.fn();
    renderControl({
      dateFrom: "2026-10-01",
      dateTo: "2026-10-28",
      maxDays: 366,
      onChangeWindow,
    });

    const fromInput = screen.getByLabelText("Reporting window start date");
    const toInput = screen.getByLabelText("Reporting window end date");

    // Editing individual date fields must NOT commit immediately
    fireEvent.change(fromInput, { target: { value: "2026-10-05" } });
    expect(onChangeWindow).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Apply" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "Cancel" })).toBeEnabled();

    fireEvent.change(toInput, { target: { value: "2026-10-20" } });
    expect(onChangeWindow).not.toHaveBeenCalled();

    // Clicking Apply commits once with complete validated range
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    expect(onChangeWindow).toHaveBeenCalledTimes(1);
    expect(onChangeWindow).toHaveBeenCalledWith("2026-10-05", "2026-10-20");

    // Cancel discards draft changes
    fireEvent.change(fromInput, { target: { value: "2026-10-10" } });
    expect(fromInput).toHaveValue("2026-10-10");
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(fromInput).toHaveValue("2026-10-01");
    expect(onChangeWindow).toHaveBeenCalledTimes(1);
  });

  it("blocks Apply and keeps invalid drafts visible when range exceeds limit or is inverted", () => {
    const onChangeWindow = vi.fn();
    renderControl({
      dateFrom: "2026-10-01",
      dateTo: "2026-10-28",
      maxDays: 180,
      onChangeWindow,
    });

    const fromInput = screen.getByLabelText("Reporting window start date");
    const toInput = screen.getByLabelText("Reporting window end date");

    // Inverted range
    fireEvent.change(fromInput, { target: { value: "2026-11-10" } });
    expect(fromInput).toHaveValue("2026-11-10");
    expect(screen.getByRole("alert")).toHaveTextContent(
      /Start date must be on or before end date/i,
    );
    expect(screen.getByRole("button", { name: "Apply" })).toBeDisabled();
    expect(onChangeWindow).not.toHaveBeenCalled();

    // Exceeds 180-day comparison limit
    fireEvent.change(fromInput, { target: { value: "2026-01-01" } });
    fireEvent.change(toInput, { target: { value: "2026-09-01" } });
    expect(screen.getByRole("alert")).toHaveTextContent(/180-day/i);
    expect(screen.getByRole("button", { name: "Apply" })).toBeDisabled();
    expect(onChangeWindow).not.toHaveBeenCalled();
  });

  it("synchronizes drafts automatically when authoritative URL props change externally", () => {
    const onChangeWindow = vi.fn();
    const { rerender } = renderControl({
      dateFrom: "2026-10-01",
      dateTo: "2026-10-28",
      maxDays: 366,
      onChangeWindow,
    });

    const fromInput = screen.getByLabelText("Reporting window start date");
    fireEvent.change(fromInput, { target: { value: "2026-10-12" } });
    expect(fromInput).toHaveValue("2026-10-12");

    // External navigation / Back-Forward updates props
    rerender(
      <MantineProvider
        theme={pipTheme}
        cssVariablesResolver={pipCssVariablesResolver}
        forceColorScheme="light"
      >
        <ReportingWindowControl
          dateFrom="2026-09-01"
          dateTo="2026-09-30"
          maxDays={366}
          onChangeWindow={onChangeWindow}
        />
      </MantineProvider>,
    );

    expect(fromInput).toHaveValue("2026-09-01");
    expect(screen.getByLabelText("Reporting window end date")).toHaveValue(
      "2026-09-30",
    );
    expect(
      screen.queryByRole("button", { name: "Apply" }),
    ).not.toBeInTheDocument();
  });

  it("commits valid draft range on Enter key and ignores Enter on invalid range", () => {
    const onChangeWindow = vi.fn();
    renderControl({
      dateFrom: "2026-10-01",
      dateTo: "2026-10-28",
      maxDays: 366,
      onChangeWindow,
    });

    const fromInput = screen.getByLabelText("Reporting window start date");
    const toInput = screen.getByLabelText("Reporting window end date");

    // Valid edit + Enter commits
    fireEvent.change(fromInput, { target: { value: "2026-10-05" } });
    fireEvent.keyDown(toInput, { key: "Enter" });
    expect(onChangeWindow).toHaveBeenCalledTimes(1);
    expect(onChangeWindow).toHaveBeenCalledWith("2026-10-05", "2026-10-28");

    // Invalid (inverted) edit + Enter does NOT commit
    fireEvent.change(fromInput, { target: { value: "2026-11-15" } });
    fireEvent.keyDown(fromInput, { key: "Enter" });
    expect(onChangeWindow).toHaveBeenCalledTimes(1);
  });

  it("aligns relative presets to coverage-aware defaultEndDate and preserves custom ranges", () => {
    const onChangeWindow = vi.fn();
    renderControl({
      dateFrom: "2026-11-06",
      dateTo: "2026-12-03",
      maxDays: 366,
      defaultEndDate: "2026-12-03",
      onChangeWindow,
    });

    // Coverage-aligned 28-day window is recognized as "Last 28 days"
    const presetInput = screen.getByRole("textbox", {
      name: "Reporting window preset",
    });
    expect(presetInput).toHaveValue("Last 28 days");

    // Selecting "Last 7 days" anchors to defaultEndDate (2026-12-03), not browser today
    fireEvent.click(presetInput);
    fireEvent.click(screen.getByRole("option", { name: "Last 7 days" }));
    expect(onChangeWindow).toHaveBeenCalledTimes(1);
    expect(onChangeWindow).toHaveBeenCalledWith("2026-11-27", "2026-12-03");

    // Custom ranges outside defaultEndDate remain unrestricted
    const toInput = screen.getByLabelText("Reporting window end date");
    fireEvent.change(toInput, { target: { value: "2026-12-07" } });
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    expect(onChangeWindow).toHaveBeenCalledTimes(2);
    expect(onChangeWindow).toHaveBeenLastCalledWith("2026-11-06", "2026-12-07");
  });
});
