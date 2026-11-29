import { MantineProvider } from "@mantine/core";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { AnalyticalState } from "../components/analytical/AnalyticalState";
import { CoverageIndicator } from "../components/analytical/CoverageIndicator";
import { MetricValue } from "../components/analytical/MetricValue";
import { ProvenanceDrawer } from "../components/analytical/ProvenanceDrawer";
import {
  deriveCoverageStatus,
  formatIngestionTimestamp,
} from "../domain/analyticalFormat";
import { deriveStoreCapabilities } from "../domain/capabilities";
import { pipCssVariablesResolver, pipTheme } from "../theme/pipTheme";

function renderWithMantine(ui: React.ReactNode) {
  return render(
    <MantineProvider
      theme={pipTheme}
      cssVariablesResolver={pipCssVariablesResolver}
      forceColorScheme="light"
    >
      {ui}
    </MantineProvider>,
  );
}

describe("analytical presentation primitives", () => {
  it("renders observed_zero as clean numeric 0 without (0 obs) and not_observed as —", () => {
    renderWithMantine(
      <div>
        <MetricValue value={0} status="observed_zero" unit="count" />
        <MetricValue value={null} status="not_observed" unit="count" />
        {/* Guard: null with observed_zero must still never coerce to 0 */}
        <MetricValue value={null} status="observed_zero" unit="currency" />
      </div>,
    );

    const zeroEl = screen.getByLabelText("0 — Verified zero observation");
    expect(zeroEl).toHaveTextContent("0");
    expect(screen.queryByText(/\(0 obs\)/i)).not.toBeInTheDocument();

    const missingEls = screen.getAllByLabelText(
      "Not observed in reporting window (not zero)",
    );
    expect(missingEls).toHaveLength(2);
    expect(missingEls[0]).toHaveTextContent("—");
  });

  it("renders interactive provenance triggers for ambiguous_identity and withheld states", () => {
    const onInspect = vi.fn();
    renderWithMantine(
      <div>
        <MetricValue
          value={null}
          status="ambiguous_identity"
          unit="count"
          metricLabel="GA4 Views"
          reason="Duplicate SKU 'SSD' across #9005 and #9006"
          onInspectProvenance={onInspect}
        />
        <MetricValue
          value={null}
          status="withheld"
          unit="currency"
          metricLabel="GA4 Item Revenue"
          reason="Currency mismatch"
          onInspectProvenance={onInspect}
        />
        <MetricValue
          value={null}
          status="incompatible"
          unit="currency"
          metricLabel="Snapshot Price"
        />
        <MetricValue
          value={null}
          status="insufficient_evidence"
          unit="roas"
          metricLabel="Cohort ROAS"
        />
      </div>,
    );

    fireEvent.click(
      screen.getByRole("button", {
        name: /Inspect why GA4 Views is Ambiguous SKU/i,
      }),
    );
    expect(onInspect).toHaveBeenCalledWith({
      status: "ambiguous_identity",
      title: "GA4 Views: Ambiguous SKU",
      reason: "Duplicate SKU 'SSD' across #9005 and #9006",
    });

    expect(screen.getByText(/Not comparable/i)).toBeInTheDocument();
    expect(screen.getByText(/Insufficient/i)).toBeInTheDocument();
  });

  it("derives coverage statuses accurately and labels store/property scope explicitly", () => {
    expect(deriveCoverageStatus({ covered_days: 28, requested_days: 28 })).toBe(
      "complete",
    );
    expect(deriveCoverageStatus({ covered_days: 21, requested_days: 28 })).toBe(
      "partial",
    );
    expect(deriveCoverageStatus({ covered_days: 0, requested_days: 28 })).toBe(
      "outside_coverage",
    );

    renderWithMantine(
      <CoverageIndicator
        sourceLabel="GSC"
        status="partial"
        scope="store_property"
        coveredDays={21}
        requestedDays={28}
        timeZone="America/Los_Angeles"
      />,
    );

    expect(
      screen.getByLabelText("GSC Partial coverage (Store/property coverage)"),
    ).toBeInTheDocument();
    expect(screen.getByText("America/Los_Angeles")).toBeInTheDocument();
  });

  it("renders four-way freshness and focused metric reason inside ProvenanceDrawer", () => {
    const caps = deriveStoreCapabilities({
      context: {
        sources: [
          {
            code: "demo_store_eu",
            name: "Demo EU Store",
            source_type: "woocommerce",
            product_count: 8,
            last_import_at: "2026-11-20T10:15:00Z",
          },
        ],
        gsc_properties: [],
        ga4_properties: [],
        ads_accounts: [],
        categories: [],
      },
      requestedSourceCode: "demo_store_eu",
      isLoading: false,
    });

    renderWithMantine(
      <ProvenanceDrawer
        opened
        onClose={() => undefined}
        focusedMetric={{
          status: "ambiguous_identity",
          title: "GA4 Views: Ambiguous SKU",
          reason: "Duplicate SKU 'SSD' withheld.",
        }}
        capabilities={caps}
        freshness={{
          cacheState: "fresh",
          lastApiFetchAt: Date.UTC(2026, 10, 27, 12, 0, 0),
          lastSourceIngestionAt: "2026-11-20T10:15:00Z",
          requestedDateFrom: "2026-10-26",
          requestedDateTo: "2026-11-22",
        }}
      />,
    );

    expect(screen.getByText("GA4 Views: Ambiguous SKU")).toBeInTheDocument();
    expect(
      screen.getByText("Duplicate SKU 'SSD' withheld."),
    ).toBeInTheDocument();
    expect(screen.getByText("1. Browser cache state")).toBeInTheDocument();
    expect(screen.getByText("2. Last API fetch")).toBeInTheDocument();
    expect(screen.getByText("3. Last catalog ingestion")).toBeInTheDocument();
    expect(screen.getByText("4. Reporting window")).toBeInTheDocument();
    expect(
      screen.getByText(/does not trigger external WooCommerce/i),
    ).toBeInTheDocument();
  });

  it("renders loading, error with Request ID, and unauthorized AnalyticalState variants", () => {
    const onRetry = vi.fn();
    renderWithMantine(
      <div>
        <AnalyticalState kind="loading" title="Loading context" />
        <AnalyticalState
          kind="error"
          title="Load failed"
          error={{
            kind: "unavailable",
            title: "PIP API temporarily unavailable",
            detail: "Database unreachable",
            requestId: "req-xyz-789",
            retryable: true,
          }}
          onAction={onRetry}
        />
        <AnalyticalState
          kind="unauthorized"
          title="Auth required"
          description="Token missing"
        />
      </div>,
    );

    expect(screen.getByText("Loading context")).toBeInTheDocument();
    expect(screen.getByText("req-xyz-789")).toBeInTheDocument();
    expect(screen.getByText("Auth required")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(onRetry).toHaveBeenCalledTimes(1);
  });

  it("converts timezone-aware timestamps accurately to UTC and rejects malformed values (F06)", () => {
    expect(formatIngestionTimestamp("2026-11-20T09:05:00Z")).toBe(
      "2026-11-20 09:05 UTC",
    );
    expect(formatIngestionTimestamp("2026-11-20T10:15:00+02:00")).toBe(
      "2026-11-20 08:15 UTC",
    );
    expect(formatIngestionTimestamp("2026-11-20T23:30:00-05:00")).toBe(
      "2026-11-21 04:30 UTC",
    );
    expect(formatIngestionTimestamp("2026-11-20")).toBe("2026-11-20");
    expect(formatIngestionTimestamp(null)).toBe("Not recorded");
    expect(formatIngestionTimestamp(undefined)).toBe("Not recorded");
    expect(formatIngestionTimestamp("   ")).toBe("Not recorded");
    expect(formatIngestionTimestamp("not-a-timestamp")).toBe(
      "Invalid timestamp",
    );
    expect(formatIngestionTimestamp("2026-02-31T10:00:00Z")).toBe(
      "Invalid timestamp",
    );
    expect(formatIngestionTimestamp("2026-11-20T10:15:00")).toBe(
      "Invalid timestamp",
    );
  });
});
