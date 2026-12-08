import { describe, expect, it } from "vitest";
import {
  type CategoryOption,
  findDuplicateCategoryNames,
  formatCategoryOptionLabel,
} from "../api/intelligence";
import { formatCurrencyAmount } from "../api/intelligenceFormat";
import type { StoreCapabilities } from "../domain/capabilities";
import {
  EXPLORER_SORT_OPTIONS,
  EXPLORER_WORKFLOW_PRESETS,
  formatMissingChannelsTooltip,
  formatSortDirectionLabel,
  formatSortFieldLabel,
  getGroupedSortOptions,
  getMissingChannelsForPreset,
  matchesWorkflowPreset,
} from "../domain/explorerWorkflows";

function makeCapabilities(flags: {
  hasGsc: boolean;
  hasGa4: boolean;
  hasAds: boolean;
}): StoreCapabilities {
  return {
    status: "ready",
    mode:
      flags.hasGsc || flags.hasGa4 || flags.hasAds
        ? "multi_channel"
        : "catalog_only",
    selectedSource: {
      code: "zoca_woocommerce",
      name: "Zoca WooCommerce",
      source_type: "woocommerce",
      product_count: 100,
      last_import_at: null,
    },
    authorizedSources: [],
    reconciledStoreFrom: null,
    reconciledStoreReason: null,
    channels: {
      gsc: [],
      ga4: [],
      ads: [],
      defaultGsc: null,
      defaultGa4: null,
      defaultAds: null,
      hasGsc: flags.hasGsc,
      hasGa4: flags.hasGa4,
      hasAds: flags.hasAds,
      hasAnyTelemetry: flags.hasGsc || flags.hasGa4 || flags.hasAds,
    },
  };
}

describe("Iteration 2H.2 Explorer workflows, sort catalog & category disambiguation", () => {
  it("defines 6 commercial workflow presets and gates channel availability dynamically", () => {
    expect(EXPLORER_WORKFLOW_PRESETS).toHaveLength(6);

    const fullCaps = makeCapabilities({
      hasGsc: true,
      hasGa4: true,
      hasAds: true,
    });
    const catalogOnlyCaps = makeCapabilities({
      hasGsc: false,
      hasGa4: false,
      hasAds: false,
    });

    for (const preset of EXPLORER_WORKFLOW_PRESETS) {
      expect(getMissingChannelsForPreset(preset, fullCaps)).toEqual([]);
      const missingCatalogOnly = getMissingChannelsForPreset(
        preset,
        catalogOnlyCaps,
      );
      expect(missingCatalogOnly.length).toBeGreaterThan(0);
      expect(formatMissingChannelsTooltip(missingCatalogOnly)).toContain(
        "Requires",
      );
    }

    expect(EXPLORER_WORKFLOW_PRESETS.map((p) => p.label)).toEqual([
      "Organic CTR opportunities",
      "Low reported advertising returns",
      "High interest, few purchases",
      "Cart activity, few purchases",
      "Organic traction, limited paid spend",
      "Out-of-stock products with historical spend",
    ]);

    const organicTraction = EXPLORER_WORKFLOW_PRESETS.find(
      (p) => p.id === "organic_traction_limited_paid_spend",
    );
    expect(organicTraction?.metricFilters).toEqual([
      "gsc_clicks:gte:5",
      "ads_cost:lte:15",
    ]);
    expect(organicTraction?.columnPreset).toBe("all");

    const atcPreset = EXPLORER_WORKFLOW_PRESETS.find(
      (p) => p.id === "cart_activity_few_purchases",
    );
    expect(atcPreset).toBeDefined();
    if (atcPreset) {
      expect(
        matchesWorkflowPreset(atcPreset, {
          assortment: "in_stock_now",
          stock: null,
          metricFilters: [
            "ga4_items_purchased:lte:1",
            "ga4_items_added_to_cart:gte:3",
          ],
          sortBy: "ga4_items_added_to_cart",
          sortDir: "desc",
        }),
      ).toBe(true);

      // Editing any condition clears active match cleanly
      expect(
        matchesWorkflowPreset(atcPreset, {
          assortment: "in_stock_now",
          stock: null,
          metricFilters: [
            "ga4_items_purchased:lte:2",
            "ga4_items_added_to_cart:gte:3",
          ],
          sortBy: "ga4_items_added_to_cart",
          sortDir: "desc",
        }),
      ).toBe(false);
    }
  });

  it("exposes all 19 server-supported sort fields with human-readable labels and channel gating", () => {
    expect(EXPLORER_SORT_OPTIONS).toHaveLength(19);

    const fullCaps = makeCapabilities({
      hasGsc: true,
      hasGa4: true,
      hasAds: true,
    });
    const fullGroups = getGroupedSortOptions(fullCaps);
    const totalFullOptions = fullGroups.reduce(
      (acc, g) => acc + g.items.length,
      0,
    );
    expect(totalFullOptions).toBe(19);

    // Previously undiscoverable sort fields are now present
    const allValues = fullGroups.flatMap((g) => g.items.map((i) => i.value));
    expect(allValues).toContain("ads_impressions");
    expect(allValues).toContain("ads_conversions");
    expect(allValues).toContain("ads_ctr");

    const catalogOnlyGroups = getGroupedSortOptions(
      makeCapabilities({ hasGsc: false, hasGa4: false, hasAds: false }),
    );
    expect(catalogOnlyGroups).toHaveLength(1);
    expect(catalogOnlyGroups[0]?.items.map((i) => i.value)).toEqual([
      "title",
      "price",
      "stock_quantity",
    ]);

    expect(formatSortFieldLabel("gsc_clicks")).toBe("GSC Clicks");
    expect(formatSortFieldLabel("ga4_items_added_to_cart")).toBe(
      "GA4 Add to Cart",
    );
    expect(formatSortDirectionLabel("title", "asc")).toBe("A to Z");
    expect(formatSortDirectionLabel("gsc_position", "asc")).toBe(
      "best rank first",
    );
    expect(formatSortDirectionLabel("ads_cost", "desc")).toBe("high to low");
  });

  it("disambiguates category labels only when names collide", () => {
    const options: CategoryOption[] = [
      {
        external_category_id: "2300",
        name: "Tablets",
        slug: "tablets-es",
        product_count: 578,
        is_authoritative_id: true,
      },
      {
        external_category_id: "2301",
        name: "Tablets",
        slug: "tablets-en",
        product_count: 12,
        is_authoritative_id: true,
      },
      {
        external_category_id: "2400",
        name: "Portátiles Gaming",
        slug: "portatiles-gaming",
        product_count: 42,
        is_authoritative_id: true,
      },
    ];

    const dupNames = findDuplicateCategoryNames(options);
    expect(dupNames.has("tablets")).toBe(true);
    expect(dupNames.has("portátiles gaming")).toBe(false);

    const [first, , third] = options;
    expect(first).toBeDefined();
    expect(third).toBeDefined();
    if (first && third) {
      expect(formatCategoryOptionLabel(first, dupNames)).toBe(
        "Tablets (tablets-es · #2300 · 578)",
      );
      expect(formatCategoryOptionLabel(third, dupNames)).toBe(
        "Portátiles Gaming (42)",
      );
    }
  });

  it("formats currency values with consistent en-US thousands grouping while preserving zero/sub-cent/null semantics", () => {
    expect(formatCurrencyAmount("16575.73", "EUR", true)).toBe("16,575.73 EUR");
    expect(formatCurrencyAmount(3494.02, "EUR")).toBe("3,494.02 EUR");
    expect(formatCurrencyAmount(-0.0001, "EUR")).toBe("0.00 EUR");
    expect(formatCurrencyAmount(0.004, "EUR", true)).toBe("<0.01 EUR");
    expect(formatCurrencyAmount(null, "EUR")).toBe("—");
  });
});
