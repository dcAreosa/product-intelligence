import { describe, expect, it } from "vitest";
import {
  type CategoryOption,
  type MetricRegistryEntry,
  findDuplicateCategoryNames,
  formatCategoryDisplayLabel,
  formatCategoryOptionLabel,
} from "../api/intelligence";
import { formatMetricRowUnitLabel } from "../domain/comparisonPresentation";
import { formatPriceTaxBasis } from "../domain/priceTaxBasis";

describe("category hierarchy display formatting", () => {
  it("prefers readable hierarchy_path over technical slug/id disambiguation", () => {
    const opts: CategoryOption[] = [
      {
        external_category_id: "101",
        name: "Accesorios",
        slug: "accesorios-tpv",
        product_count: 14,
        is_authoritative_id: true,
        parent_external_category_id: "60",
        hierarchy_path: "TPV > Accesorios",
        hierarchy_status: "resolved",
        depth: 1,
      },
      {
        external_category_id: "202",
        name: "Accesorios",
        slug: "accesorios-pc",
        product_count: 22,
        is_authoritative_id: true,
        parent_external_category_id: "70",
        hierarchy_path: "Informática &amp; PC > Accesorios",
        hierarchy_status: "resolved",
        depth: 1,
      },
    ];

    const [opt0, opt1] = opts;
    if (!opt0 || !opt1) throw new Error("expected options");
    const dups = findDuplicateCategoryNames(opts);
    expect(dups.size).toBe(0);
    expect(formatCategoryOptionLabel(opt0, dups)).toBe(
      "TPV > Accesorios (14)",
    );
    expect(formatCategoryOptionLabel(opt1, dups)).toBe(
      "Informática & PC > Accesorios (22)",
    );
    expect(formatCategoryDisplayLabel(opt0, dups)).toBe("TPV > Accesorios");
  });

  it("retains technical slug/id disambiguation when hierarchy paths are still duplicated or unknown", () => {
    const opts: CategoryOption[] = [
      {
        external_category_id: "301",
        name: "Otros",
        slug: "otros-a",
        product_count: 5,
        is_authoritative_id: true,
        hierarchy_path: null,
        hierarchy_status: "unknown",
      },
      {
        external_category_id: "302",
        name: "Otros",
        slug: "otros-b",
        product_count: 3,
        is_authoritative_id: true,
        hierarchy_path: null,
        hierarchy_status: "unknown",
      },
    ];

    const [opt0, opt1] = opts;
    if (!opt0 || !opt1) throw new Error("expected options");
    const dups = findDuplicateCategoryNames(opts);
    expect(dups.has("otros")).toBe(true);
    expect(formatCategoryOptionLabel(opt0, dups)).toBe(
      "Otros (otros-a · #301 · 5)",
    );
    expect(formatCategoryDisplayLabel(opt1, dups)).toBe(
      "Otros (otros-b · #302)",
    );
  });
});

describe("catalogue price tax basis presentation", () => {
  it("distinguishes tax_exclusive, tax_inclusive, and unspecified states with provenance", () => {
    const excl = formatPriceTaxBasis(
      "tax_exclusive",
      "woocommerce_rest:settings/tax (woocommerce_prices_include_tax=no)",
    );
    expect(excl.shortLabel).toBe("Excl. tax");
    expect(excl.tooltip).toContain("tax-exclusive");
    expect(excl.tooltip).toContain("woocommerce_prices_include_tax=no");

    const incl = formatPriceTaxBasis("tax_inclusive");
    expect(incl.shortLabel).toBe("Incl. tax");
    expect(incl.tooltip).toContain("tax-inclusive");

    const unspec = formatPriceTaxBasis("unspecified");
    expect(unspec.shortLabel).toBe("Tax unspecified");
    expect(unspec.tooltip).toContain("not been verified");

    const pending = formatPriceTaxBasis(
      "uncertain_pending_reconciliation",
      "tax_basis_flip_detected:tax_exclusive->tax_inclusive",
    );
    expect(pending.shortLabel).toBe("Tax pending sync");
    expect(pending.tone).toBe("warn");
    expect(pending.tooltip).toContain("coordinated reconciliation");
  });

  it("applies tax-basis label only to woo_price and never to GA4 or Ads revenue", () => {
    const wooPriceDef: MetricRegistryEntry = {
      metric_id: "woo_price",
      display_name: "Snapshot Price",
      source_system: "woocommerce",
      unit: "currency",
      aggregation_kind: "point_in_time",
      zero_vs_missing_rule: "missing_not_zero",
      notes: "",
    };
    const ga4RevDef: MetricRegistryEntry = {
      metric_id: "ga4_item_revenue",
      display_name: "GA4 Revenue",
      source_system: "ga4",
      unit: "currency",
      aggregation_kind: "additive",
      zero_vs_missing_rule: "missing_not_zero",
      notes: "",
    };

    expect(formatMetricRowUnitLabel(wooPriceDef, "EUR", "tax_exclusive")).toBe(
      "EUR (snapshot · excl. tax)",
    );
    expect(formatMetricRowUnitLabel(wooPriceDef, "EUR", "tax_inclusive")).toBe(
      "EUR (snapshot · incl. tax)",
    );
    expect(formatMetricRowUnitLabel(ga4RevDef, "EUR", "tax_exclusive")).toBe(
      "EUR (GA4 events)",
    );
  });
});
