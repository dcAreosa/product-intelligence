import { describe, expect, it } from "vitest";
import type { IntelligenceContext } from "../api/intelligence";
import {
  deriveStoreCapabilities,
  resolveBoundProperty,
} from "../domain/capabilities";

const SAMPLE_CONTEXT: IntelligenceContext = {
  sources: [
    {
      code: "demo_store_eu",
      name: "Demo EU Store",
      source_type: "woocommerce",
      product_count: 120,
      last_import_at: "2026-11-20T08:00:00Z",
    },
    {
      code: "digalco_woocommerce",
      name: "Digalco",
      source_type: "woocommerce",
      product_count: 3379,
      last_import_at: "2026-11-21T09:00:00Z",
    },
  ],
  gsc_properties: [
    {
      property_code: "demo-gsc-eu",
      display_name: "Demo EU GSC",
      source_kind: "gsc",
      eligible_source_codes: ["demo_store_eu"],
      is_preferred: true,
    },
  ],
  ga4_properties: [
    {
      property_code: "demo-ga4-legacy",
      display_name: "Legacy GA4",
      source_kind: "ga4_legacy",
      eligible_source_codes: ["demo_store_eu"],
      lifecycle_status: "legacy",
      is_preferred: false,
    },
    {
      property_code: "demo-ga4-eu",
      display_name: "Preferred GA4",
      source_kind: "ga4",
      eligible_source_codes: ["demo_store_eu"],
      lifecycle_status: "active",
      is_preferred: true,
    },
  ],
  ads_accounts: [
    {
      property_code: "demo-ads-eu",
      display_name: "Demo EU Ads",
      source_kind: "google_ads",
      eligible_source_codes: ["demo_store_eu"],
      currency_code: "EUR",
      is_preferred: true,
    },
  ],
  categories: [],
  category_options: [],
};

describe("domain/capabilities", () => {
  it("derives multi-channel capabilities and selects preferred non-legacy GA4 property", () => {
    const caps = deriveStoreCapabilities({
      context: SAMPLE_CONTEXT,
      requestedSourceCode: "demo_store_eu",
      isLoading: false,
    });

    expect(caps.status).toBe("ready");
    expect(caps.mode).toBe("multi_channel");
    expect(caps.channels.hasGsc).toBe(true);
    expect(caps.channels.hasGa4).toBe(true);
    expect(caps.channels.hasAds).toBe(true);
    expect(caps.channels.defaultGa4?.property_code).toBe("demo-ga4-eu");
    expect(caps.reconciledStoreFrom).toBeNull();
  });

  it("derives catalog-only mode dynamically and adapts immediately if telemetry is added", () => {
    const catalogOnly = deriveStoreCapabilities({
      context: SAMPLE_CONTEXT,
      requestedSourceCode: "digalco_woocommerce",
      isLoading: false,
    });
    expect(catalogOnly.status).toBe("ready");
    expect(catalogOnly.mode).toBe("catalog_only");
    expect(catalogOnly.channels.hasAnyTelemetry).toBe(false);

    // Proof that digalco_woocommerce is NOT hardcoded as catalog-only:
    const contextWithDigalcoGsc: IntelligenceContext = {
      ...SAMPLE_CONTEXT,
      gsc_properties: [
        ...SAMPLE_CONTEXT.gsc_properties,
        {
          property_code: "digalco-gsc",
          display_name: "Digalco GSC",
          source_kind: "gsc",
          eligible_source_codes: ["digalco_woocommerce"],
          is_preferred: true,
        },
      ],
    };

    const upgraded = deriveStoreCapabilities({
      context: contextWithDigalcoGsc,
      requestedSourceCode: "digalco_woocommerce",
      isLoading: false,
    });
    expect(upgraded.mode).toBe("multi_channel");
    expect(upgraded.channels.hasGsc).toBe(true);
    expect(upgraded.channels.hasGa4).toBe(false);
    expect(upgraded.channels.hasAds).toBe(false);
  });

  it("reconciles unavailable or unauthorized requested store to first authorized store", () => {
    const caps = deriveStoreCapabilities({
      context: SAMPLE_CONTEXT,
      requestedSourceCode: "secret_other_store",
      isLoading: false,
    });

    expect(caps.status).toBe("ready");
    expect(caps.selectedSource?.code).toBe("demo_store_eu");
    expect(caps.reconciledStoreFrom).toBe("secret_other_store");
    expect(caps.reconciledStoreReason).toContain("secret_other_store");
  });

  it("never misclassifies API failures or authorization denials as catalog-only", () => {
    const failed = deriveStoreCapabilities({
      context: undefined,
      requestedSourceCode: "demo_store_eu",
      isLoading: false,
      errorKind: "other",
    });
    expect(failed.status).toBe("error");
    expect(failed.mode).toBeNull();

    const denied = deriveStoreCapabilities({
      context: undefined,
      requestedSourceCode: "demo_store_eu",
      isLoading: false,
      errorKind: "unauthorized",
    });
    expect(denied.status).toBe("unauthorized");
    expect(denied.mode).toBeNull();
  });

  it("resolves eligible properties and flags reconciliation on invalid code", () => {
    const valid = resolveBoundProperty(
      SAMPLE_CONTEXT.ga4_properties,
      "demo-ga4-legacy",
    );
    expect(valid.active?.property_code).toBe("demo-ga4-legacy");
    expect(valid.wasReconciled).toBe(false);

    const invalid = resolveBoundProperty(
      SAMPLE_CONTEXT.ga4_properties,
      "unknown-prop",
    );
    expect(invalid.active?.property_code).toBe("demo-ga4-eu");
    expect(invalid.wasReconciled).toBe(true);
  });
});
