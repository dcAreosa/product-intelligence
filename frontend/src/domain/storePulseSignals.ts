import type { AdsProductObservationPage, AdsSummary } from "../api/ads";
import type { AnalyticsSummary, ProductPerformanceRow } from "../api/analytics";
import type { GscSummary } from "../api/gsc";
import type {
  AnalyticalQuality,
  UnifiedProductListItem,
} from "../api/intelligence";
import type {
  ReconciliationSummary,
  SourceOverviewItem,
} from "../api/observability";
import type { SemanticTone } from "../theme/pipTheme";
import { decodeHtmlEntities, formatAnalyticalValue } from "./analyticalFormat";

export type StorePulseSignalCategory =
  | "paid_ads"
  | "organic_search"
  | "behavioral_ga4"
  | "identity_stewardship"
  | "coverage_freshness";

export interface StorePulseAction {
  label: string;
  target:
    | { kind: "product_detail"; canonicalId: number }
    | { kind: "products_search"; q: string }
    | {
        kind: "channel";
        channel: "gsc" | "ga4" | "ads";
        view?: "products" | "observations";
        matchStatus?: string | null;
        sortBy?: string | null;
      }
    | {
        kind: "stewardship";
        candStatus?: "pending" | "accepted" | "rejected" | "superseded" | null;
        q?: string;
      }
    | { kind: "provenance" };
}

export interface StorePulseSignal {
  id: string;
  category: StorePulseSignalCategory;
  categoryLabel: string;
  tone: SemanticTone;
  title: string;
  summary: string;
  criterion: string;
  limitation?: string;
  primaryAction: StorePulseAction;
  secondaryAction?: StorePulseAction;
}

export interface StorePulseSignalInput {
  catalogCurrency: string;
  dateFrom?: string;
  dateTo?: string;
  hasGsc: boolean;
  hasGa4: boolean;
  hasAds: boolean;
  gscSummary?: GscSummary | null;
  ga4Summary?: AnalyticsSummary | null;
  adsSummary?: AdsSummary | null;
  topOrganicProducts?: UnifiedProductListItem[];
  topGa4Products?: Array<ProductPerformanceRow | UnifiedProductListItem>;
  topAdsProducts?: UnifiedProductListItem[];
  topAdsOffers?: AdsProductObservationPage | null;
  quality?: AnalyticalQuality | null;
  reconciliationSummary?: ReconciliationSummary | null;
  activeStoreSource?: SourceOverviewItem | null;
  failedSourcesCount?: number;
}

function parseNumeric(
  value: string | number | null | undefined,
): number | null {
  if (value === null || value === undefined || value === "") return null;
  const n = typeof value === "number" ? value : Number(value);
  return Number.isFinite(n) ? n : null;
}

export function resolveResidualAdsSpend(ads: AdsSummary): number {
  if (ads.residual_campaign_cost_eur !== undefined) {
    return Math.max(0, parseNumeric(ads.residual_campaign_cost_eur) ?? 0);
  }
  const campaign = parseNumeric(ads.campaign_cost_eur) ?? 0;
  const shopping = parseNumeric(ads.product_cost_eur) ?? 0;
  return Math.max(0, campaign - shopping);
}

/**
 * Pure, deterministic derivation of evidence-backed Store Pulse signals.
 * - Never invents composite/opportunity scores or causal attribution.
 * - Never sums GA4 event revenue and Ads attributed conversion value.
 * - Explicitly discloses currency mismatches, partial coverage, and missing evidence.
 */
export function deriveStorePulseSignals(
  input: StorePulseSignalInput,
): StorePulseSignal[] {
  const signals: StorePulseSignal[] = [];

  // 1. Paid Ads spend concentration, residual split & SKU attribution exceptions
  if (input.hasAds && input.adsSummary) {
    const ads = input.adsSummary;
    const currency = ads.currency_code || input.catalogCurrency;
    const campaignSpend = parseNumeric(ads.campaign_cost_eur) ?? 0;
    const shoppingSpend = parseNumeric(ads.product_cost_eur) ?? 0;
    const residualSpend = resolveResidualAdsSpend(ads);
    const cov = ads.identity_coverage;
    const topProduct =
      (input.topAdsProducts ?? []).find(
        (p) => p.ads_cost !== null && p.ads_cost !== undefined,
      ) ?? null;
    const topOffer = topProduct ? null : (input.topAdsOffers?.items[0] ?? null);
    const unmatchedOrAmbiguous = cov.unmatched_ids + cov.ambiguous_ids;

    if (campaignSpend > 0 || topProduct || topOffer) {
      const topProductCost = topProduct
        ? formatAnalyticalValue(topProduct.ads_cost, "currency", currency, true)
        : null;
      const topProductRoas =
        topProduct &&
        topProduct.ads_roas !== null &&
        topProduct.ads_roas !== undefined
          ? `${formatAnalyticalValue(topProduct.ads_roas, "roas")} ROAS`
          : null;
      const topOfferCost = topOffer
        ? formatAnalyticalValue(topOffer.cost_eur, "currency", currency, true)
        : null;
      const topOfferRoas =
        topOffer && topOffer.roas !== null
          ? `${formatAnalyticalValue(topOffer.roas, "roas")} ROAS`
          : null;
      const residualShare =
        campaignSpend > 0
          ? `${((residualSpend / campaignSpend) * 100).toFixed(1)}%`
          : null;

      const summaryParts: string[] = [];
      if (topProduct && topProductCost) {
        const label = topProduct.sku
          ? `${decodeHtmlEntities(topProduct.canonical_title)} (${topProduct.sku})`
          : decodeHtmlEntities(topProduct.canonical_title);
        summaryParts.push(
          `Highest Shopping product spend (all feeds): ${label} (${topProductCost}${topProductRoas ? `, ${topProductRoas}` : ""}).`,
        );
      } else if (topOffer && topOfferCost) {
        summaryParts.push(
          `Highest Shopping offer spend: ${topOffer.product_item_id} (${topOfferCost}${topOfferRoas ? `, ${topOfferRoas}` : ""}).`,
        );
      }
      if (residualSpend > 0 && residualShare) {
        summaryParts.push(
          `${formatAnalyticalValue(residualSpend.toFixed(2), "currency", currency, true)} (${residualShare} of campaign spend) is residual campaign spend outside Shopping offer facts.`,
        );
      }
      if (unmatchedOrAmbiguous > 0) {
        summaryParts.push(
          `${cov.unmatched_ids} unmatched and ${cov.ambiguous_ids} ambiguous Shopping SKU${unmatchedOrAmbiguous === 1 ? "" : "s"} out of ${cov.distinct_product_item_ids} distinct SKUs.`,
        );
      }

      const primaryAction: StorePulseAction =
        cov.unmatched_ids > 0
          ? {
              label: `Review Unmatched Shopping SKUs (${cov.unmatched_ids})`,
              target: {
                kind: "channel",
                channel: "ads",
                view: "products",
                matchStatus: "unmatched",
                sortBy: "cost",
              },
            }
          : topProduct
            ? {
                label: `Inspect ${topProduct.sku ?? `#${topProduct.canonical_product_id}`}`,
                target: {
                  kind: "product_detail",
                  canonicalId: topProduct.canonical_product_id,
                },
              }
            : topOffer?.canonical_product_id
              ? {
                  label: `Inspect ${topOffer.product_item_id}`,
                  target: {
                    kind: "product_detail",
                    canonicalId: topOffer.canonical_product_id,
                  },
                }
              : {
                  label: "Open Paid Ads Offers",
                  target: {
                    kind: "channel",
                    channel: "ads",
                    view: "products",
                    sortBy: "cost",
                  },
                };

      const secondaryAction: StorePulseAction =
        residualSpend > 0
          ? {
              label: "Inspect Campaigns & Residual Spend",
              target: {
                kind: "channel",
                channel: "ads",
                view: "observations",
              },
            }
          : {
              label: "Open Paid Ads Workspace",
              target: { kind: "channel", channel: "ads", view: "products" },
            };

      signals.push({
        id: "ads-spend-and-attribution",
        category: "paid_ads",
        categoryLabel: "Paid Ads",
        tone: unmatchedOrAmbiguous > 0 ? "warn" : "accent",
        title:
          unmatchedOrAmbiguous > 0
            ? `Shopping spend concentration & ${unmatchedOrAmbiguous} unattributed SKU${unmatchedOrAmbiguous === 1 ? "" : "s"}`
            : "Paid Ads spend concentration & campaign split",
        summary:
          summaryParts.join(" ") ||
          `Campaign spend ${formatAnalyticalValue(ads.campaign_cost_eur, "currency", currency, true)} vs Shopping spend ${formatAnalyticalValue(ads.product_cost_eur, "currency", currency, true)}.`,
        criterion:
          "Server-ranked canonical Shopping products (all feeds) + campaign-vs-Shopping reconciliation",
        limitation:
          "Google Ads conversion value uses platform attribution and is not WooCommerce order revenue.",
        primaryAction,
        secondaryAction,
      });
    } else if (shoppingSpend === 0 && campaignSpend === 0) {
      signals.push({
        id: "ads-no-spend-in-window",
        category: "paid_ads",
        categoryLabel: "Paid Ads",
        tone: "neutral",
        title: "No observed Google Ads spend in reporting window",
        summary: `Account ${ads.display_name} recorded 0 observed spend in this window.`,
        criterion:
          "Observed Ads campaign & Shopping totals for selected window",
        limitation: ads.available_campaign_date_max
          ? `Latest imported Ads date: ${ads.available_campaign_date_max}.`
          : "No Ads observations imported for this account.",
        primaryAction: {
          label: "Inspect Ads Account",
          target: { kind: "channel", channel: "ads", view: "products" },
        },
      });
    }
  }

  // 2. Organic Search (GSC) visibility & URL attribution
  if (input.hasGsc && input.gscSummary) {
    const gsc = input.gscSummary;
    const topOrganic = input.topOrganicProducts?.[0] ?? null;
    const unmatchedBucket = gsc.classification_breakdown.find(
      (b) => b.classification === "unmatched_potential_product",
    );
    const unmatchedProductUrls = unmatchedBucket?.distinct_urls ?? 0;
    const unmatchedProductClicks = unmatchedBucket?.clicks ?? 0;
    const highImprZeroClick = (input.topOrganicProducts ?? []).find((row) => {
      const impr = parseNumeric(row.gsc_impressions) ?? 0;
      const clicks = parseNumeric(row.gsc_clicks);
      return impr > 0 && clicks === 0;
    });

    if (gsc.total_clicks > 0 || gsc.total_impressions > 0) {
      const parts: string[] = [];
      if (topOrganic) {
        parts.push(
          `Top organic product: ${decodeHtmlEntities(topOrganic.canonical_title)} (${formatAnalyticalValue(topOrganic.gsc_clicks, "count")} clicks, ${formatAnalyticalValue(topOrganic.gsc_impressions, "count")} impr).`,
        );
      }
      if (unmatchedProductUrls > 0) {
        parts.push(
          `${unmatchedProductUrls} product-like URL${unmatchedProductUrls === 1 ? "" : "s"} (${formatAnalyticalValue(unmatchedProductClicks, "count")} clicks) did not match a catalog listing.`,
        );
      } else {
        parts.push(
          `${formatAnalyticalValue(gsc.matched_clicks, "count")} of ${formatAnalyticalValue(gsc.total_clicks, "count")} sitewide clicks matched canonical catalog URLs.`,
        );
      }
      if (highImprZeroClick) {
        parts.push(
          `${decodeHtmlEntities(highImprZeroClick.canonical_title)} recorded ${formatAnalyticalValue(highImprZeroClick.gsc_impressions, "count")} impressions with 0 verified clicks.`,
        );
      }

      signals.push({
        id: "gsc-visibility-and-attribution",
        category: "organic_search",
        categoryLabel: "Organic Search",
        tone: unmatchedProductUrls > 0 ? "warn" : "ok",
        title:
          unmatchedProductUrls > 0
            ? `${unmatchedProductUrls} unmatched product-like organic URL${unmatchedProductUrls === 1 ? "" : "s"}`
            : "Organic search visibility concentrated in matched catalog URLs",
        summary: parts.join(" "),
        criterion:
          "Server-ranked store products by GSC clicks + sitewide URL attribution summary (page/day grain)",
        limitation:
          "GSC observations are page/day URL grain only; search query strings are not ingested.",
        primaryAction:
          unmatchedProductUrls > 0
            ? {
                label: `Audit Unmatched URLs (${unmatchedProductUrls})`,
                target: {
                  kind: "channel",
                  channel: "gsc",
                  view: "observations",
                  matchStatus: "unmatched_potential_product",
                },
              }
            : topOrganic
              ? {
                  label: `Inspect ${topOrganic.sku || `#${topOrganic.canonical_product_id}`}`,
                  target: {
                    kind: "product_detail",
                    canonicalId: topOrganic.canonical_product_id,
                  },
                }
              : {
                  label: "Open GSC Workspace",
                  target: { kind: "channel", channel: "gsc", view: "products" },
                },
        secondaryAction: {
          label: "Investigate GSC Pages",
          target: { kind: "channel", channel: "gsc", view: "observations" },
        },
      });
    } else {
      signals.push({
        id: "gsc-no-observations",
        category: "organic_search",
        categoryLabel: "Organic Search",
        tone: "neutral",
        title: "No GSC observations in reporting window",
        summary: `Property ${gsc.display_name} has no observed clicks or impressions for this date range.`,
        criterion: "Observed GSC property totals for selected window",
        limitation: gsc.quality.latest_data_date
          ? `Latest imported GSC date: ${gsc.quality.latest_data_date}.`
          : "No GSC daily rows imported yet.",
        primaryAction: {
          label: "Open GSC Workspace",
          target: { kind: "channel", channel: "gsc", view: "products" },
        },
      });
    }
  }

  // 3. Behavioral GA4 engagement, currency isolation & item attribution
  if (input.hasGa4 && input.ga4Summary) {
    const ga4 = input.ga4Summary;
    const topGa4 = input.topGa4Products?.[0] ?? null;
    const currencyMismatch =
      ga4.currency_code.toUpperCase() !== input.catalogCurrency.toUpperCase();
    const hasUnattributed =
      ga4.ambiguous_fact_rows > 0 || ga4.unmatched_fact_rows > 0;
    const isLegacy = ga4.lifecycle_status === "legacy";

    const parts: string[] = [];
    if (currencyMismatch || isLegacy) {
      parts.push(
        `Active GA4 property ${ga4.display_name} is ${ga4.lifecycle_status ?? "active"} (${ga4.currency_code} vs ${input.catalogCurrency} catalog); monetary GA4 metrics are withheld from cross-source catalog views.`,
      );
    }
    if (topGa4) {
      const topViews =
        "ga4_items_viewed" in topGa4
          ? topGa4.ga4_items_viewed
          : topGa4.items_viewed;
      const topPurchased =
        "ga4_items_purchased" in topGa4
          ? topGa4.ga4_items_purchased
          : topGa4.items_purchased;
      const topRevenue =
        "ga4_item_revenue" in topGa4
          ? topGa4.ga4_item_revenue
          : topGa4.item_revenue;
      const revText = currencyMismatch
        ? "monetary revenue withheld"
        : `${formatAnalyticalValue(topRevenue, "currency", ga4.currency_code, true)} GA4 item revenue`;
      parts.push(
        `Top viewed product: ${decodeHtmlEntities(topGa4.canonical_title)} (${formatAnalyticalValue(topViews, "count")} views, ${formatAnalyticalValue(topPurchased, "count")} purchased, ${revText}).`,
      );
    }
    if (hasUnattributed) {
      parts.push(
        `${ga4.ambiguous_fact_rows} ambiguous and ${ga4.unmatched_fact_rows} unmatched GA4 item rows out of ${ga4.total_fact_rows} observed rows.`,
      );
    }

    if (parts.length > 0) {
      const unattributedTotal =
        ga4.ambiguous_fact_rows + ga4.unmatched_fact_rows;
      signals.push({
        id: "ga4-engagement-and-attribution",
        category: "behavioral_ga4",
        categoryLabel: "Behavioral (GA4)",
        tone: currencyMismatch || isLegacy || hasUnattributed ? "warn" : "ok",
        title:
          currencyMismatch || isLegacy
            ? `GA4 property caveat (${ga4.lifecycle_status ?? "active"}, ${ga4.currency_code})`
            : hasUnattributed
              ? `GA4 item engagement & ${unattributedTotal} unattributed item row${unattributedTotal === 1 ? "" : "s"}`
              : "GA4 item engagement & attributed purchasing",
        summary: parts.join(" "),
        criterion:
          "Server-ranked GA4 products by items viewed + item attribution coverage",
        limitation:
          "GA4 item revenue is event-based telemetry, not authoritative WooCommerce order revenue.",
        primaryAction:
          ga4.ambiguous_fact_rows > 0
            ? {
                label: `Review Ambiguous GA4 Items (${ga4.ambiguous_fact_rows})`,
                target: {
                  kind: "channel",
                  channel: "ga4",
                  view: "observations",
                  matchStatus: "ambiguous",
                },
              }
            : topGa4
              ? {
                  label: `Inspect ${("sku" in topGa4 ? topGa4.sku : topGa4.matched_skus[0]) || `#${topGa4.canonical_product_id}`}`,
                  target: {
                    kind: "product_detail",
                    canonicalId: topGa4.canonical_product_id,
                  },
                }
              : {
                  label: "Open GA4 Workspace",
                  target: { kind: "channel", channel: "ga4", view: "products" },
                },
        secondaryAction: {
          label: "Rank Products by GA4",
          target: { kind: "channel", channel: "ga4", view: "products" },
        },
      });
    }
  }

  // 4. Identity collisions (duplicate SKUs) & pending reconciliation candidates
  const adsAmbiguousSkus =
    input.adsSummary?.identity_coverage.ambiguous_skus ?? [];
  const hasAmbiguousIdentities =
    adsAmbiguousSkus.length > 0 ||
    Boolean(input.quality?.ambiguous_identities_present) ||
    (input.quality?.identity_coverage.ga4_ambiguous_item_count ?? 0) > 0;
  const pendingCandidates =
    input.reconciliationSummary?.pending_candidates ?? 0;

  if (hasAmbiguousIdentities || pendingCandidates > 0) {
    const firstAmbiguousSku = adsAmbiguousSkus[0];
    const parts: string[] = [];
    if (adsAmbiguousSkus.length > 0) {
      parts.push(
        `${adsAmbiguousSkus.length} colliding SKU${adsAmbiguousSkus.length === 1 ? "" : "s"} (${adsAmbiguousSkus.slice(0, 3).join(", ")}) withhold GA4/Ads item attribution for affected listings rather than guessing.`,
      );
    } else if (input.quality?.ambiguous_identity_notes[0]) {
      parts.push(input.quality.ambiguous_identity_notes[0]);
    }
    if (pendingCandidates > 0) {
      parts.push(
        `${pendingCandidates} cross-store reconciliation candidate${pendingCandidates === 1 ? "" : "s"} awaiting CLI operator triage.`,
      );
    }

    signals.push({
      id: "identity-and-reconciliation",
      category: "identity_stewardship",
      categoryLabel: "Identity & Stewardship",
      tone: "warn",
      title:
        firstAmbiguousSku && pendingCandidates > 0
          ? `Duplicate SKU collision (${firstAmbiguousSku}) & ${pendingCandidates} pending match candidate${pendingCandidates === 1 ? "" : "s"}`
          : firstAmbiguousSku
            ? `Duplicate SKU collision detected (${firstAmbiguousSku})`
            : hasAmbiguousIdentities && pendingCandidates > 0
              ? `Ambiguous product identities & ${pendingCandidates} pending match candidate${pendingCandidates === 1 ? "" : "s"}`
              : hasAmbiguousIdentities
                ? "Ambiguous product identities detected"
                : `${pendingCandidates} pending cross-store match candidate${pendingCandidates === 1 ? "" : "s"}`,
      summary: parts.join(" "),
      criterion:
        "Catalog duplicate-SKU collision check + reconciliation queue count",
      limitation:
        "Duplicate SKU withholding affects only colliding listings; non-colliding products remain unaffected.",
      primaryAction: firstAmbiguousSku
        ? {
            label: `Filter Products by '${firstAmbiguousSku}'`,
            target: { kind: "products_search", q: firstAmbiguousSku },
          }
        : {
            label: `Review Pending Candidates (${pendingCandidates})`,
            target: { kind: "stewardship", candStatus: "pending" },
          },
      secondaryAction:
        pendingCandidates > 0 && firstAmbiguousSku
          ? {
              label: `Review Pending Candidates (${pendingCandidates})`,
              target: { kind: "stewardship", candStatus: "pending" },
            }
          : {
              label: "Open Data Stewardship",
              target: { kind: "stewardship" },
            },
    });
  }

  // 5. Coverage / freshness caveats (only surfaced as a signal when material!)
  const freshness = input.quality?.freshness;
  const laggingSources: string[] = [];
  if (freshness && input.dateTo) {
    if (
      input.hasGsc &&
      freshness.gsc_latest_data_date &&
      freshness.gsc_latest_data_date < input.dateTo
    ) {
      laggingSources.push(`GSC (latest ${freshness.gsc_latest_data_date})`);
    }
    if (
      input.hasGa4 &&
      freshness.ga4_latest_data_date &&
      freshness.ga4_latest_data_date < input.dateTo
    ) {
      laggingSources.push(`GA4 (latest ${freshness.ga4_latest_data_date})`);
    }
    if (
      input.hasAds &&
      freshness.ads_latest_data_date &&
      freshness.ads_latest_data_date < input.dateTo
    ) {
      laggingSources.push(`Ads (latest ${freshness.ads_latest_data_date})`);
    }
  }
  const hasFailedSource =
    (input.failedSourcesCount ?? 0) > 0 ||
    input.activeStoreSource?.last_run_status === "failed";

  if (laggingSources.length > 0 || hasFailedSource) {
    const parts: string[] = [];
    if (hasFailedSource) {
      parts.push(
        "One or more registered catalog sources reported a failed latest ingestion run.",
      );
    }
    if (laggingSources.length > 0) {
      parts.push(
        `Requested window ends ${input.dateTo}, beyond latest imported observations in: ${laggingSources.join(", ")}.`,
      );
    }
    signals.push({
      id: "coverage-and-freshness-caveat",
      category: "coverage_freshness",
      categoryLabel: "Coverage & Freshness",
      tone: hasFailedSource ? "danger" : "warn",
      title: hasFailedSource
        ? "Catalog ingestion failure requires stewardship review"
        : `Reporting window extends past latest imported data (${laggingSources.length} source${laggingSources.length === 1 ? "" : "s"})`,
      summary: parts.join(" "),
      criterion:
        "Requested window end date vs latest imported channel observation date + latest catalog ingestion status",
      limitation:
        "Missing days past the latest import reflect import freshness and do not imply zero demand on uncovered dates.",
      primaryAction: hasFailedSource
        ? {
            label: "Inspect Failed Runs in Stewardship",
            target: { kind: "stewardship" },
          }
        : {
            label: "Open Provenance & Freshness",
            target: { kind: "provenance" },
          },
      secondaryAction: hasFailedSource
        ? { label: "Open Provenance", target: { kind: "provenance" } }
        : { label: "Open Data Stewardship", target: { kind: "stewardship" } },
    });
  }

  return signals;
}
