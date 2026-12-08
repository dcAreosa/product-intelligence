import { describe, expect, it } from "vitest";
import type { IntelligencePropertyOption } from "../api/intelligence";
import type { ChannelCapabilityBindings } from "../domain/capabilities";
import {
  buildWindowEndingOn,
  evaluateProcessedWindowCoverage,
  intersectCoverageIntervals,
  resolveStoreReportingCoverage,
} from "../domain/reportingWindow";

function makeProp(
  overrides: Partial<IntelligencePropertyOption> & {
    property_code: string;
    source_kind: string;
  },
): IntelligencePropertyOption {
  return {
    display_name: overrides.property_code,
    eligible_source_codes: ["zoca_woocommerce"],
    is_preferred: true,
    ...overrides,
  };
}

function makeBindings(
  partial: Partial<ChannelCapabilityBindings>,
): ChannelCapabilityBindings {
  const gsc = partial.gsc ?? [];
  const ga4 = partial.ga4 ?? [];
  const ads = partial.ads ?? [];
  return {
    gsc,
    ga4,
    ads,
    defaultGsc: partial.defaultGsc ?? gsc[0] ?? null,
    defaultGa4: partial.defaultGa4 ?? ga4[0] ?? null,
    defaultAds: partial.defaultAds ?? ads[0] ?? null,
    hasGsc: gsc.length > 0,
    hasGa4: ga4.length > 0,
    hasAds: ads.length > 0,
    hasAnyTelemetry: gsc.length > 0 || ga4.length > 0 || ads.length > 0,
  };
}

describe("domain/reportingWindow", () => {
  const referenceDec7 = new Date(2026, 11, 7); // 2026-12-07

  it("derives common 28-day window from mixed-lag GSC/GA4/Ads coverage without false stale warnings", () => {
    const channels = makeBindings({
      gsc: [
        makeProp({
          property_code: "zoca-gsc",
          source_kind: "gsc",
          reporting_timezone: "America/Los_Angeles",
          coverage_start_date: "2026-09-01",
          coverage_end_date: "2026-12-03",
          coverage_intervals: [{ start: "2026-09-01", end: "2026-12-03" }],
          max_observed_fact_date: "2026-12-03",
        }),
      ],
      ga4: [
        makeProp({
          property_code: "zoca-ga4",
          source_kind: "ga4",
          reporting_timezone: "Europe/Madrid",
          coverage_start_date: "2026-09-01",
          coverage_end_date: "2026-12-05",
          coverage_intervals: [{ start: "2026-09-01", end: "2026-12-05" }],
          max_observed_fact_date: "2026-12-05",
        }),
      ],
      ads: [
        makeProp({
          property_code: "zoca-ads",
          source_kind: "google_ads",
          reporting_timezone: "Europe/Madrid",
          coverage_start_date: "2026-09-01",
          coverage_end_date: "2026-12-06",
          coverage_intervals: [{ start: "2026-09-01", end: "2026-12-06" }],
          max_observed_fact_date: "2026-12-06",
        }),
      ],
    });

    const summary = resolveStoreReportingCoverage({ channels });
    expect(summary.commonStartDate).toBe("2026-09-01");
    expect(summary.commonEndDate).toBe("2026-12-03");
    expect(summary.defaultWindow).toEqual({
      dateFrom: "2026-11-06",
      dateTo: "2026-12-03",
    });

    // Evaluating the coverage-aligned default yields full 28/28d coverage & no warning pill
    const cleanEval = evaluateProcessedWindowCoverage({
      summary,
      dateFrom: "2026-11-06",
      dateTo: "2026-12-03",
      referenceDate: referenceDec7,
    });
    expect(cleanEval.hasPartialCoverage).toBe(false);
    expect(cleanEval.hasStaleSources).toBe(false);
    expect(cleanEval.badgeLabel).toBeNull();
    expect(cleanEval.perSource.every((s) => s.coveredDays === 28)).toBe(true);

    // Extending the window to client "today" (Dec 7) surfaces exact partial coverage
    const partialEval = evaluateProcessedWindowCoverage({
      summary,
      dateFrom: "2026-11-10",
      dateTo: "2026-12-07",
      referenceDate: referenceDec7,
    });
    expect(partialEval.hasPartialCoverage).toBe(true);
    expect(partialEval.hasStaleSources).toBe(false);
    expect(partialEval.badgeLabel).toBe("Partial coverage");
    expect(partialEval.partialSourceLabels).toEqual(["GSC", "GA4", "Ads"]);
    expect(
      Object.fromEntries(
        partialEval.perSource.map((s) => [s.channel, s.coveredDays]),
      ),
    ).toEqual({ gsc: 24, ga4: 26, ads: 27 });
    expect(partialEval.summaryText).toContain("Uncovered dates are not zero");
  });

  it("flags stale sources distinctly and combines partial + stale labels when both apply", () => {
    const channels = makeBindings({
      gsc: [
        makeProp({
          property_code: "zoca-gsc",
          source_kind: "gsc",
          coverage_intervals: [{ start: "2026-09-01", end: "2026-12-03" }],
        }),
      ],
      ads: [
        makeProp({
          property_code: "zoca-ads",
          source_kind: "google_ads",
          coverage_intervals: [{ start: "2026-09-01", end: "2026-11-25" }],
        }),
      ],
    });

    const summary = resolveStoreReportingCoverage({ channels });
    expect(summary.commonEndDate).toBe("2026-11-25");

    const staleOnly = evaluateProcessedWindowCoverage({
      summary,
      dateFrom: "2026-10-29",
      dateTo: "2026-11-25",
      referenceDate: referenceDec7,
    });
    expect(staleOnly.hasPartialCoverage).toBe(false);
    expect(staleOnly.hasStaleSources).toBe(true);
    expect(staleOnly.staleSourceLabels).toEqual(["Ads"]);
    expect(staleOnly.badgeLabel).toBe("Stale source data");

    const partialAndStale = evaluateProcessedWindowCoverage({
      summary,
      dateFrom: "2026-11-06",
      dateTo: "2026-12-03",
      referenceDate: referenceDec7,
    });
    expect(partialAndStale.hasPartialCoverage).toBe(true);
    expect(partialAndStale.hasStaleSources).toBe(true);
    expect(partialAndStale.badgeLabel).toBe("Partial · stale source");
  });

  it("detects internal coverage gaps using actual coverage intervals", () => {
    const channels = makeBindings({
      gsc: [
        makeProp({
          property_code: "zoca-gsc",
          source_kind: "gsc",
          coverage_intervals: [
            { start: "2026-11-01", end: "2026-11-15" },
            { start: "2026-11-20", end: "2026-12-03" },
          ],
        }),
      ],
      ga4: [
        makeProp({
          property_code: "zoca-ga4",
          source_kind: "ga4",
          coverage_intervals: [{ start: "2026-11-01", end: "2026-12-05" }],
        }),
      ],
    });

    const summary = resolveStoreReportingCoverage({ channels });
    expect(summary.commonIntervals).toEqual([
      { start: "2026-11-01", end: "2026-11-15" },
      { start: "2026-11-20", end: "2026-12-03" },
    ]);
    expect(summary.commonEndDate).toBe("2026-12-03");

    const evalWithGap = evaluateProcessedWindowCoverage({
      summary,
      dateFrom: "2026-11-06",
      dateTo: "2026-12-03",
      referenceDate: referenceDec7,
    });
    expect(evalWithGap.hasPartialCoverage).toBe(true);
    expect(evalWithGap.partialSourceLabels).toEqual(["GSC"]);
    expect(
      evalWithGap.perSource.find((s) => s.channel === "gsc")?.coveredDays,
    ).toBe(24);
  });

  it("retains 28-day default duration on limited history and falls back cleanly on catalog-only or disjoint coverage", () => {
    // Limited history (<28d)
    const shortHistory = resolveStoreReportingCoverage({
      channels: makeBindings({
        gsc: [
          makeProp({
            property_code: "new-gsc",
            source_kind: "gsc",
            coverage_intervals: [{ start: "2026-11-24", end: "2026-12-03" }],
          }),
        ],
      }),
    });
    expect(shortHistory.defaultWindow).toEqual({
      dateFrom: "2026-11-06",
      dateTo: "2026-12-03",
    });
    const shortEval = evaluateProcessedWindowCoverage({
      summary: shortHistory,
      dateFrom: "2026-11-06",
      dateTo: "2026-12-03",
      referenceDate: referenceDec7,
    });
    expect(shortEval.hasPartialCoverage).toBe(true);
    expect(shortEval.perSource[0]?.coveredDays).toBe(10);

    // Catalog-only (no telemetry channels)
    const catalogOnly = resolveStoreReportingCoverage({
      channels: makeBindings({}),
    });
    expect(catalogOnly.commonEndDate).toBeNull();
    expect(catalogOnly.defaultWindow).toBeNull();
    expect(
      evaluateProcessedWindowCoverage({
        summary: catalogOnly,
        dateFrom: "2026-11-10",
        dateTo: "2026-12-07",
        referenceDate: referenceDec7,
      }).badgeLabel,
    ).toBeNull();

    // Disjoint source intervals -> transparent fallback (null defaultWindow)
    const disjoint = resolveStoreReportingCoverage({
      channels: makeBindings({
        gsc: [
          makeProp({
            property_code: "gsc-old",
            source_kind: "gsc",
            coverage_intervals: [{ start: "2026-08-01", end: "2026-08-31" }],
          }),
        ],
        ga4: [
          makeProp({
            property_code: "ga4-new",
            source_kind: "ga4",
            coverage_intervals: [{ start: "2026-11-01", end: "2026-12-05" }],
          }),
        ],
      }),
    });
    expect(disjoint.commonIntervals).toEqual([]);
    expect(disjoint.commonEndDate).toBeNull();
    expect(disjoint.defaultWindow).toBeNull();
  });

  it("respects property overrides and pure date/interval helpers", () => {
    const activeGa4 = makeProp({
      property_code: "zoca-ga4",
      source_kind: "ga4",
      is_preferred: true,
      coverage_intervals: [{ start: "2026-09-01", end: "2026-12-05" }],
    });
    const legacyGa4 = makeProp({
      property_code: "zoca-es",
      source_kind: "ga4",
      is_preferred: false,
      coverage_intervals: [{ start: "2026-09-01", end: "2026-11-20" }],
    });
    const summary = resolveStoreReportingCoverage({
      channels: makeBindings({
        ga4: [activeGa4, legacyGa4],
        defaultGa4: activeGa4,
      }),
      overrides: { ga4: "zoca-es" },
    });
    expect(summary.commonEndDate).toBe("2026-11-20");
    expect(buildWindowEndingOn("2026-12-03", 7)).toEqual({
      dateFrom: "2026-11-27",
      dateTo: "2026-12-03",
    });
    expect(
      intersectCoverageIntervals(
        [{ start: "2026-11-01", end: "2026-11-10" }],
        [{ start: "2026-11-05", end: "2026-11-15" }],
      ),
    ).toEqual([{ start: "2026-11-05", end: "2026-11-10" }]);
  });
});
