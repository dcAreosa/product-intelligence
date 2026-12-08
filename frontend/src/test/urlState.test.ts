import { describe, expect, it } from "vitest";
import {
  MAX_COMPARISON_WINDOW_DAYS,
  applyAnalyticalStateInvariants,
  buildSharedContextSearch,
  parseAnalyticalSearchParams,
  parseChannelParam,
  parsePositiveIdParam,
  serializeAnalyticalSearchParams,
  validateDateWindow,
} from "../routing/urlState";

describe("routing/urlState", () => {
  const refDate = new Date(2026, 10, 27); // 2026-11-27

  it("parses valid URL search parameters cleanly without recovery issues", () => {
    const qs = new URLSearchParams(
      "store=demo_store_eu&scope=selected_store&from=2026-10-01&to=2026-10-28&q=SSD&stock=instock&sort=ads_cost&dir=asc&page=2&pageSize=50&mode=periods&ids=101,102,103&target=101",
    );
    const parsed = parseAnalyticalSearchParams(qs, { referenceDate: refDate });

    expect(parsed.hadInvalidParams).toBe(false);
    expect(parsed.issues).toEqual([]);
    expect(parsed.state).toMatchObject({
      store: "demo_store_eu",
      scope: "selected_store",
      dateFrom: "2026-10-01",
      dateTo: "2026-10-28",
      q: "SSD",
      category: null,
      stock: "instock",
      sortBy: "ads_cost",
      sortDir: "asc",
      page: 2,
      pageSize: 50,
      compareMode: "periods",
      compareIds: [101, 102, 103],
      compareTarget: 101,
    });
  });

  it("recovers gracefully from invalid dates, window limits, sorts, and IDs", () => {
    const qs = new URLSearchParams(
      "store=bad store!&scope=unknown&from=2026-11-20&to=2026-11-01&sort=invalid_sort&dir=sideways&page=-4&pageSize=500&mode=magic&ids=abc,10,10,20,30,40,50,60&target=0",
    );
    const parsed = parseAnalyticalSearchParams(qs, { referenceDate: refDate });

    expect(parsed.hadInvalidParams).toBe(true);
    expect(parsed.issues.length).toBeGreaterThanOrEqual(8);
    expect(parsed.state.store).toBeNull();
    expect(parsed.state.scope).toBe("selected_store");
    expect(parsed.state.dateFrom).toBe("2026-10-31");
    expect(parsed.state.dateTo).toBe("2026-11-27");
    expect(parsed.state.sortBy).toBe("gsc_clicks");
    expect(parsed.state.sortDir).toBe("desc");
    expect(parsed.state.page).toBe(1);
    expect(parsed.state.pageSize).toBe(25);
    expect(parsed.state.compareMode).toBe("products");
    expect(parsed.state.compareIds).toEqual([10, 20, 30, 40, 50]);
    expect(parsed.state.compareTarget).toBeNull();
  });

  it("enforces comparison 180-day window ceiling while allowing 366 days generally", () => {
    const wide = validateDateWindow("2026-01-01", "2026-09-01");
    expect(wide.valid).toBe(true);

    const compareBlocked = validateDateWindow(
      "2026-01-01",
      "2026-09-01",
      MAX_COMPARISON_WINDOW_DAYS,
    );
    expect(compareBlocked.valid).toBe(false);

    const parsed = parseAnalyticalSearchParams(
      new URLSearchParams("from=2026-01-01&to=2026-09-01"),
      { maxWindowDays: MAX_COMPARISON_WINDOW_DAYS, referenceDate: refDate },
    );
    expect(parsed.hadInvalidParams).toBe(true);
    expect(parsed.issues[0]?.message).toContain("180-day");
  });

  it("rejects impossible calendar dates such as 2026-02-31", () => {
    expect(validateDateWindow("2026-02-01", "2026-02-31").valid).toBe(false);
  });

  it("serializes minimal canonical URL parameters and preserves shared context", () => {
    const serialized = serializeAnalyticalSearchParams({
      store: "zoca_woocommerce",
      scope: "selected_store",
      dateFrom: "2026-10-26",
      dateTo: "2026-11-22",
      sortBy: "gsc_clicks",
      sortDir: "desc",
      page: 1,
      pageSize: 25,
      compareIds: [12, 15],
    });
    expect(serialized.toString()).toBe(
      "store=zoca_woocommerce&from=2026-10-26&to=2026-11-22&ids=12%2C15",
    );

    const shared = buildSharedContextSearch(
      {
        store: "zoca_woocommerce",
        dateFrom: "2026-10-26",
        dateTo: "2026-11-22",
        gscProperty: "zoca-gsc",
        ga4Property: null,
        adsAccount: "zoca-ads",
      },
      { compareMode: "cohort", compareTarget: 42 },
    );
    expect(shared).toBe(
      "?store=zoca_woocommerce&from=2026-10-26&to=2026-11-22&gsc=zoca-gsc&ads=zoca-ads&mode=cohort&target=42",
    );
  });

  it("validates channel and positive integer route parameters", () => {
    expect(parseChannelParam("gsc")).toBe("gsc");
    expect(parseChannelParam("ads")).toBe("ads");
    expect(parseChannelParam("unknown")).toBeNull();
    expect(parsePositiveIdParam("42")).toBe(42);
    expect(parsePositiveIdParam("0")).toBeNull();
    expect(parsePositiveIdParam("abc")).toBeNull();
  });

  it("clears store-bound comparison IDs, target, properties, and category on store switch (F03)", () => {
    const base = parseAnalyticalSearchParams(
      new URLSearchParams(
        "store=demo_store_eu&from=2026-10-01&to=2026-10-28&category=id:10&gsc=g1&ga4=ga1&ads=ad1&ids=101,102&target=101&mode=cohort&page=3",
      ),
      { referenceDate: refDate },
    ).state;

    const switched = applyAnalyticalStateInvariants(base, {
      store: "demo_store_us",
    });

    expect(switched.store).toBe("demo_store_us");
    expect(switched.category).toBeNull();
    expect(switched.gscProperty).toBeNull();
    expect(switched.ga4Property).toBeNull();
    expect(switched.adsAccount).toBeNull();
    expect(switched.compareIds).toEqual([]);
    expect(switched.compareTarget).toBeNull();
    expect(switched.page).toBe(1);
    expect(serializeAnalyticalSearchParams(switched).toString()).toBe(
      "store=demo_store_us&from=2026-10-01&to=2026-10-28&mode=cohort",
    );
  });

  it("clears incompatible comparison and property state in All Stores Catalog scope (F03)", () => {
    const base = parseAnalyticalSearchParams(
      new URLSearchParams(
        "store=demo_store_eu&from=2026-10-01&to=2026-10-28&category=id:10&gsc=g1&ga4=ga1&ads=ad1&ids=101,102&target=101&mode=periods&page=2",
      ),
      { referenceDate: refDate },
    ).state;

    const allStores = applyAnalyticalStateInvariants(base, {
      scope: "all_stores",
    });
    expect(allStores.scope).toBe("all_stores");
    expect(allStores.category).toBeNull();
    expect(allStores.gscProperty).toBeNull();
    expect(allStores.ga4Property).toBeNull();
    expect(allStores.adsAccount).toBeNull();
    expect(allStores.compareIds).toEqual([]);
    expect(allStores.compareTarget).toBeNull();
    expect(allStores.compareMode).toBe("products");
    expect(allStores.page).toBe(1);
    expect(serializeAnalyticalSearchParams(allStores).toString()).toBe(
      "store=demo_store_eu&scope=all_stores&from=2026-10-01&to=2026-10-28",
    );

    // Direct URL parsing also strips incompatible params and flags recovery
    const parsedDirect = parseAnalyticalSearchParams(
      new URLSearchParams(
        "store=demo_store_eu&scope=all_stores&from=2026-10-01&to=2026-10-28&gsc=g1&ids=101,102&target=101&mode=cohort",
      ),
      { referenceDate: refDate },
    );
    expect(parsedDirect.hadInvalidParams).toBe(true);
    expect(parsedDirect.state.compareIds).toEqual([]);
    expect(parsedDirect.state.compareTarget).toBeNull();
    expect(parsedDirect.state.gscProperty).toBeNull();
    expect(parsedDirect.canonicalSearch).toBe(
      "store=demo_store_eu&scope=all_stores&from=2026-10-01&to=2026-10-28",
    );
  });

  it("round-trips cohort-defining URL parameters and recovers invalid values cleanly (A3)", () => {
    const parsed = parseAnalyticalSearchParams(
      new URLSearchParams(
        "store=demo_store_eu&from=2026-10-01&to=2026-10-28&mode=cohort&target=1&cohort=filtered_catalog&cohortCat=id%3Acat-eu-laptops&excludeTarget=false",
      ),
      { referenceDate: refDate, maxWindowDays: 180 },
    );
    expect(parsed.hadInvalidParams).toBe(false);
    expect(parsed.state.cohortType).toBe("filtered_catalog");
    expect(parsed.state.cohortCategory).toBe("id:cat-eu-laptops");
    expect(parsed.state.excludeTarget).toBe(false);
    expect(parsed.canonicalSearch).toBe(
      "store=demo_store_eu&from=2026-10-01&to=2026-10-28&mode=cohort&target=1&cohort=filtered_catalog&cohortCat=id%3Acat-eu-laptops&excludeTarget=false",
    );

    const invalid = parseAnalyticalSearchParams(
      new URLSearchParams(
        "store=demo_store_eu&from=2026-10-01&to=2026-10-28&mode=cohort&target=1&cohort=bogus&excludeTarget=maybe",
      ),
      { referenceDate: refDate, maxWindowDays: 180 },
    );
    expect(invalid.hadInvalidParams).toBe(true);
    expect(invalid.state.cohortType).toBe("same_category");
    expect(invalid.state.excludeTarget).toBe(true);

    const switched = applyAnalyticalStateInvariants(parsed.state, {
      store: "demo_store_us",
    });
    expect(switched.cohortType).toBe("same_category");
    expect(switched.cohortCategory).toBeNull();
    expect(switched.excludeTarget).toBe(true);
  });

  it("round-trips channel investigation URL params and clears store-bound filters on store switch (8B.4)", () => {
    const parsed = parseAnalyticalSearchParams(
      new URLSearchParams(
        "store=demo_store_eu&from=2026-10-01&to=2026-11-29&view=observations&match=ambiguous&csort=roas&dir=asc&lang=es&feed=ES",
      ),
      { referenceDate: refDate },
    );
    expect(parsed.hadInvalidParams).toBe(false);
    expect(parsed.state.channelView).toBe("observations");
    expect(parsed.state.matchStatus).toBe("ambiguous");
    expect(parsed.state.channelSort).toBe("roas");
    expect(parsed.state.feedLang).toBe("es");
    expect(parsed.state.feedLabel).toBe("ES");
    expect(parsed.canonicalSearch).toBe(
      "store=demo_store_eu&from=2026-10-01&to=2026-11-29&dir=asc&view=observations&match=ambiguous&csort=roas&lang=es&feed=ES",
    );

    const switched = applyAnalyticalStateInvariants(parsed.state, {
      store: "demo_store_us",
    });
    expect(switched.matchStatus).toBeNull();
    expect(switched.feedLang).toBeNull();
    expect(switched.feedLabel).toBeNull();
  });

  it("round-trips and validates Phase 8B.5 stewardship candidate URL parameters", () => {
    const parsed = parseAnalyticalSearchParams(
      new URLSearchParams(
        "store=demo_store_eu&from=2026-10-01&to=2026-11-29&cstatus=pending&pair=demo_store_eu:demo_store_us&rule=exact_sku_gtin&minConf=0.80&maxConf=0.99",
      ),
      { referenceDate: refDate },
    );
    expect(parsed.hadInvalidParams).toBe(false);
    expect(parsed.state.candStatus).toBe("pending");
    expect(parsed.state.sourcePair).toBe("demo_store_eu:demo_store_us");
    expect(parsed.state.ruleName).toBe("exact_sku_gtin");
    expect(parsed.state.minConfidence).toBe("0.80");
    expect(parsed.state.maxConfidence).toBe("0.99");

    // Inverted confidence bounds recover safely
    const inverted = parseAnalyticalSearchParams(
      new URLSearchParams(
        "store=demo_store_eu&from=2026-10-01&to=2026-11-29&cstatus=bogus&minConf=0.95&maxConf=0.50",
      ),
      { referenceDate: refDate },
    );
    expect(inverted.hadInvalidParams).toBe(true);
    expect(inverted.state.candStatus).toBeNull();
    expect(inverted.state.minConfidence).toBeNull();
    expect(inverted.state.maxConfidence).toBeNull();
  });

  it("round-trips 2H.1 assortment scope, GA4/Ads sort fields, and repeatable metric filters (mf)", () => {
    const parsed = parseAnalyticalSearchParams(
      new URLSearchParams(
        "store=demo_store_eu&from=2026-10-01&to=2026-11-29&assortment=in_stock_now&mf=ads_cost:gte:50&mf=ads_roas:lte:2.5&mf=gsc_impressions:no_value&mf=ads_cpc:has_value&sort=ads_roas&dir=asc",
      ),
      { referenceDate: refDate },
    );
    expect(parsed.hadInvalidParams).toBe(false);
    expect(parsed.state.assortment).toBe("in_stock_now");
    expect(parsed.state.metricFilters).toEqual([
      "ads_cost:gte:50",
      "ads_roas:lte:2.5",
      "gsc_impressions:no_value",
      "ads_cpc:has_value",
    ]);
    expect(parsed.state.sortBy).toBe("ads_roas");
    expect(parsed.state.sortDir).toBe("asc");

    // Invalid assortment and malformed/legacy mf tokens recover safely
    const invalid = parseAnalyticalSearchParams(
      new URLSearchParams(
        "store=demo_store_eu&from=2026-10-01&to=2026-11-29&assortment=bogus&mf=bad_token&mf=gsc_clicks:observed&mf=woo_price:gte:10",
      ),
      { referenceDate: refDate },
    );
    expect(invalid.hadInvalidParams).toBe(true);
    expect(invalid.state.assortment).toBe("all_catalogue");
    expect(invalid.state.metricFilters).toEqual(["woo_price:gte:10"]);
  });

  it("tracks hasExplicitDates and applies coverage-aware defaultDateWindow only when URL dates are absent or invalid", () => {
    const coverageDefault = {
      dateFrom: "2026-11-06",
      dateTo: "2026-12-03",
    };

    // Absent dates -> uses coverage default, hasExplicitDates = false
    const omitted = parseAnalyticalSearchParams(
      new URLSearchParams("store=zoca_woocommerce"),
      { referenceDate: refDate, defaultDateWindow: coverageDefault },
    );
    expect(omitted.hasExplicitDates).toBe(false);
    expect(omitted.hadInvalidParams).toBe(false);
    expect(omitted.state.dateFrom).toBe("2026-11-06");
    expect(omitted.state.dateTo).toBe("2026-12-03");

    // Valid explicit dates -> always preserved over coverage default
    const explicit = parseAnalyticalSearchParams(
      new URLSearchParams(
        "store=zoca_woocommerce&from=2026-10-01&to=2026-10-15",
      ),
      { referenceDate: refDate, defaultDateWindow: coverageDefault },
    );
    expect(explicit.hasExplicitDates).toBe(true);
    expect(explicit.hadInvalidParams).toBe(false);
    expect(explicit.state.dateFrom).toBe("2026-10-01");
    expect(explicit.state.dateTo).toBe("2026-10-15");

    // Invalid dates -> recovers to coverage default, hasExplicitDates = false
    const invalidDates = parseAnalyticalSearchParams(
      new URLSearchParams(
        "store=zoca_woocommerce&from=2026-11-20&to=2026-11-01",
      ),
      { referenceDate: refDate, defaultDateWindow: coverageDefault },
    );
    expect(invalidDates.hasExplicitDates).toBe(false);
    expect(invalidDates.hadInvalidParams).toBe(true);
    expect(invalidDates.state.dateFrom).toBe("2026-11-06");
    expect(invalidDates.state.dateTo).toBe("2026-12-03");
  });
});
