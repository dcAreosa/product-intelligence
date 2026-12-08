/**
 * Pure presentation helpers for verified WooCommerce catalogue price tax basis.
 *
 * Strictly applies to WooCommerce point-in-time catalogue snapshot prices only;
 * never attaches WooCommerce tax semantics to GA4 item revenue or Google Ads
 * conversion value.
 */

export type PriceTaxBasis =
  | "tax_inclusive"
  | "tax_exclusive"
  | "unspecified"
  | "uncertain_pending_reconciliation";

export interface PriceTaxBasisPresentation {
  shortLabel: string;
  compactTag: string;
  tone: "ok" | "accent" | "warn" | "neutral";
  tooltip: string;
}

export function formatPriceTaxBasis(
  basis: PriceTaxBasis | null | undefined,
  provenance?: string | null,
): PriceTaxBasisPresentation {
  const effective: PriceTaxBasis = basis ?? "unspecified";
  const provSuffix = provenance ? ` Source: ${provenance}.` : "";

  if (effective === "tax_exclusive") {
    return {
      shortLabel: "Excl. tax",
      compactTag: "excl. tax",
      tone: "accent",
      tooltip:
        "Verified WooCommerce catalogue snapshot price is tax-exclusive (before VAT). " +
        "Public storefront display and historical GA4/Ads revenue may differ." +
        provSuffix,
    };
  }
  if (effective === "tax_inclusive") {
    return {
      shortLabel: "Incl. tax",
      compactTag: "incl. tax",
      tone: "ok",
      tooltip:
        "Verified WooCommerce catalogue snapshot price is tax-inclusive. " +
        "Historical GA4 item revenue and Ads conversion value are reported independently." +
        provSuffix,
    };
  }
  if (effective === "uncertain_pending_reconciliation") {
    return {
      shortLabel: "Tax pending sync",
      compactTag: "tax pending sync",
      tone: "warn",
      tooltip:
        "Upstream WooCommerce price tax setting changed since the last complete catalogue " +
        "refresh. Existing snapshot prices are awaiting coordinated reconciliation." +
        provSuffix,
    };
  }
  return {
    shortLabel: "Tax unspecified",
    compactTag: "tax unspecified",
    tone: "neutral",
    tooltip:
      "WooCommerce catalogue price tax basis has not been verified for this source." +
      provSuffix,
  };
}
