import { describe, expect, it } from "vitest";
import {
  decodeHtmlEntities,
  deriveChannelMetricStatus,
} from "../domain/analyticalFormat";
import {
  buildDateSpine,
  buildGapHonestAdsSeries,
  buildGapHonestGa4Series,
  buildGapHonestGscSeries,
} from "../domain/trendSeries";
import {
  applyAnalyticalStateInvariants,
  parseAnalyticalSearchParams,
  serializeAnalyticalSearchParams,
} from "../routing/urlState";

describe("decodeHtmlEntities (API-03)", () => {
  it("decodes common named and numeric HTML entities safely without raw tags", () => {
    expect(
      decodeHtmlEntities("Rack &amp; Tower &#039;Pro&#039; &quot;14&quot;"),
    ).toBe(`Rack & Tower 'Pro' "14"`);
    expect(
      decodeHtmlEntities("100&nbsp;&euro; &mdash; A&nbsp;&amp;&nbsp;B"),
    ).toBe("100 € — A & B");
    expect(decodeHtmlEntities("Hex &#x26; Dec &#38;")).toBe("Hex & Dec &");
    expect(decodeHtmlEntities(null)).toBe("");
    expect(decodeHtmlEntities("Plain text unchanged")).toBe(
      "Plain text unchanged",
    );
  });
});

describe("deriveChannelMetricStatus (F04 fail-closed precedence)", () => {
  it("distinguishes observed, observed_zero, not_observed, ambiguous_identity, and withheld", () => {
    expect(
      deriveChannelMetricStatus({
        value: 90,
        availabilityState: "matched_available",
      }).status,
    ).toBe("observed");

    expect(
      deriveChannelMetricStatus({
        value: 0,
        availabilityState: "matched_available",
      }).status,
    ).toBe("observed_zero");

    expect(
      deriveChannelMetricStatus({
        value: "0.00",
        availabilityState: "matched_available",
      }).status,
    ).toBe("observed_zero");

    expect(
      deriveChannelMetricStatus({
        value: null,
        availabilityState: "no_observations_in_window",
      }).status,
    ).toBe("not_observed");

    expect(
      deriveChannelMetricStatus({
        value: null,
        availabilityState: "observations_unmatched",
      }).status,
    ).toBe("ambiguous_identity");

    expect(
      deriveChannelMetricStatus({
        value: null,
        availabilityState: "matched_available",
        isCurrencyWithheld: true,
      }).status,
    ).toBe("withheld");

    expect(
      deriveChannelMetricStatus({
        value: null,
        availabilityState: "import_failed_or_incomplete",
      }).status,
    ).toBe("withheld");
  });

  it("fails closed on incompatible monetary metrics even when API unexpectedly sends a non-null value", () => {
    expect(
      deriveChannelMetricStatus({
        value: "888.88",
        availabilityState: "matched_available",
        isCurrencyWithheld: true,
      }).status,
    ).toBe("withheld");

    expect(
      deriveChannelMetricStatus({
        value: 45.5,
        availabilityState: "no_observations_in_window",
        isCurrencyWithheld: true,
      }).status,
    ).toBe("withheld");

    // Precedence: ambiguity takes priority over currency withholding even with non-null numbers
    expect(
      deriveChannelMetricStatus({
        value: "123.45",
        availabilityState: "observations_unmatched",
        isAmbiguousSku: true,
        isCurrencyWithheld: true,
      }).status,
    ).toBe("ambiguous_identity");

    // Missing observation (null) under no_observations_in_window remains not_observed
    expect(
      deriveChannelMetricStatus({
        value: null,
        availabilityState: "no_observations_in_window",
        isCurrencyWithheld: true,
      }).status,
    ).toBe("not_observed");
  });
});

describe("gap-honest daily trend series builders", () => {
  it("preserves missing dates as null rather than coercing to 0", () => {
    const spine = buildDateSpine("2026-11-09", "2026-11-12");
    expect(spine).toEqual([
      "2026-11-09",
      "2026-11-10",
      "2026-11-11",
      "2026-11-12",
    ]);

    const gsc = buildGapHonestGscSeries(
      [
        {
          report_date: "2026-11-10",
          clicks: 65,
          impressions: 1300,
          ctr: 0.05,
          avg_position: 4.2,
        },
        {
          report_date: "2026-11-12",
          clicks: 0,
          impressions: 20,
          ctr: 0,
          avg_position: 9.1,
        },
      ],
      "2026-11-09",
      "2026-11-12",
    );

    expect(gsc[0]?.clicks).toBeNull();
    expect(gsc[1]?.clicks).toBe(65);
    expect(gsc[2]?.clicks).toBeNull();
    expect(gsc[3]?.clicks).toBe(0);
  });

  it("withholds GA4 itemRevenue and Ads monetary series when currencyCompatible is false", () => {
    const ga4 = buildGapHonestGa4Series(
      [
        {
          report_date: "2026-11-10",
          items_viewed: 50,
          items_added_to_cart: 5,
          items_purchased: 1,
          item_revenue: "199.00",
        },
      ],
      "2026-11-10",
      "2026-11-11",
      false,
    );
    expect(ga4[0]?.itemsViewed).toBe(50);
    expect(ga4[0]?.itemRevenue).toBeNull();
    expect(ga4[1]?.itemsViewed).toBeNull();

    const adsWithheld = buildGapHonestAdsSeries(
      [
        {
          report_date: "2026-11-10",
          impressions: 1500,
          clicks: 90,
          cost: "45.000000",
          conversions: "1.000000",
          conversion_value: "399.000000",
        },
      ],
      "2026-11-10",
      "2026-11-11",
      false,
    );
    expect(adsWithheld[0]?.clicks).toBe(90);
    expect(adsWithheld[0]?.cost).toBeNull();
    expect(adsWithheld[0]?.conversionValue).toBeNull();
  });

  it("parses Google Ads decimal strings cleanly while keeping missing days null", () => {
    const ads = buildGapHonestAdsSeries(
      [
        {
          report_date: "2026-11-10",
          impressions: 1500,
          clicks: 90,
          cost: "45.000000",
          conversions: "1.000000",
          conversion_value: "399.000000",
        },
      ],
      "2026-11-10",
      "2026-11-11",
    );
    expect(ads[0]?.cost).toBe(45);
    expect(ads[0]?.conversionValue).toBe(399);
    expect(ads[1]?.cost).toBeNull();
  });
});

describe("URL state sourceProductId (?sourceProductId= & legacy ?member=)", () => {
  it("parses canonical sourceProductId, preserves backward-compatible ?member=, and serializes canonical param", () => {
    const canonical = parseAnalyticalSearchParams(
      new URLSearchParams("store=demo_store_eu&sourceProductId=42"),
    );
    expect(canonical.state.sourceProductId).toBe(42);
    expect(canonical.hadInvalidParams).toBe(false);
    expect(
      serializeAnalyticalSearchParams(canonical.state).get("sourceProductId"),
    ).toBe("42");

    const legacy = parseAnalyticalSearchParams(
      new URLSearchParams("store=demo_store_eu&member=42"),
    );
    expect(legacy.state.sourceProductId).toBe(42);
    expect(legacy.hadInvalidParams).toBe(false);
    expect(
      serializeAnalyticalSearchParams(legacy.state).get("sourceProductId"),
    ).toBe("42");
    expect(serializeAnalyticalSearchParams(legacy.state).get("member")).toBe(
      null,
    );

    const invalid = parseAnalyticalSearchParams(
      new URLSearchParams("store=demo_store_eu&sourceProductId=abc"),
    );
    expect(invalid.state.sourceProductId).toBeNull();
    expect(invalid.hadInvalidParams).toBe(true);

    const switchedStore = applyAnalyticalStateInvariants(canonical.state, {
      store: "demo_store_us",
    });
    expect(switchedStore.sourceProductId).toBeNull();

    const switchedAllStores = applyAnalyticalStateInvariants(canonical.state, {
      scope: "all_stores",
    });
    expect(switchedAllStores.sourceProductId).toBeNull();
  });
});
