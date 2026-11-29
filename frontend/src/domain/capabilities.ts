import type {
  IntelligenceContext,
  IntelligencePropertyOption,
  IntelligenceSourceOption,
} from "../api/intelligence";

export type CapabilityResolutionStatus =
  "loading" | "error" | "unauthorized" | "no_sources" | "ready";

export type StoreOperatingMode = "multi_channel" | "catalog_only";

export interface ChannelCapabilityBindings {
  gsc: IntelligencePropertyOption[];
  ga4: IntelligencePropertyOption[];
  ads: IntelligencePropertyOption[];
  defaultGsc: IntelligencePropertyOption | null;
  defaultGa4: IntelligencePropertyOption | null;
  defaultAds: IntelligencePropertyOption | null;
  hasGsc: boolean;
  hasGa4: boolean;
  hasAds: boolean;
  hasAnyTelemetry: boolean;
}

export interface StoreCapabilities {
  status: CapabilityResolutionStatus;
  authorizedSources: IntelligenceSourceOption[];
  selectedSource: IntelligenceSourceOption | null;
  mode: StoreOperatingMode | null;
  channels: ChannelCapabilityBindings;
  reconciledStoreFrom: string | null;
  reconciledStoreReason: string | null;
}

const EMPTY_CHANNELS: ChannelCapabilityBindings = {
  gsc: [],
  ga4: [],
  ads: [],
  defaultGsc: null,
  defaultGa4: null,
  defaultAds: null,
  hasGsc: false,
  hasGa4: false,
  hasAds: false,
  hasAnyTelemetry: false,
};

function selectDefaultProperty(
  properties: IntelligencePropertyOption[],
): IntelligencePropertyOption | null {
  if (properties.length === 0) return null;
  const preferredNonLegacy = properties.find(
    (p) => p.is_preferred && p.lifecycle_status !== "legacy",
  );
  if (preferredNonLegacy) return preferredNonLegacy;
  const nonLegacy = properties.find((p) => p.lifecycle_status !== "legacy");
  if (nonLegacy) return nonLegacy;
  return properties[0] ?? null;
}

function isPropertyEligibleForSource(
  property: IntelligencePropertyOption,
  sourceCode: string,
): boolean {
  return property.eligible_source_codes.includes(sourceCode);
}

/**
 * Derives store and channel capabilities purely from GET /api/v1/intelligence/context.
 * Never hardcodes store names (e.g. digalco_woocommerce) and never assumes a failed
 * context request means catalog-only mode.
 */
export function deriveStoreCapabilities(input: {
  context: IntelligenceContext | undefined;
  requestedSourceCode: string | null;
  isLoading: boolean;
  errorKind?: "unauthorized" | "forbidden" | "other" | null;
}): StoreCapabilities {
  if (input.errorKind === "unauthorized" || input.errorKind === "forbidden") {
    return {
      status: "unauthorized",
      authorizedSources: [],
      selectedSource: null,
      mode: null,
      channels: EMPTY_CHANNELS,
      reconciledStoreFrom: null,
      reconciledStoreReason: null,
    };
  }

  if (input.errorKind === "other") {
    return {
      status: "error",
      authorizedSources: [],
      selectedSource: null,
      mode: null,
      channels: EMPTY_CHANNELS,
      reconciledStoreFrom: null,
      reconciledStoreReason: null,
    };
  }

  if (input.isLoading || !input.context) {
    return {
      status: "loading",
      authorizedSources: [],
      selectedSource: null,
      mode: null,
      channels: EMPTY_CHANNELS,
      reconciledStoreFrom: null,
      reconciledStoreReason: null,
    };
  }

  const authorizedSources = input.context.sources;
  if (authorizedSources.length === 0) {
    return {
      status: "no_sources",
      authorizedSources: [],
      selectedSource: null,
      mode: null,
      channels: EMPTY_CHANNELS,
      reconciledStoreFrom: input.requestedSourceCode,
      reconciledStoreReason: input.requestedSourceCode
        ? `Requested store '${input.requestedSourceCode}' is unavailable; no authorized stores were returned.`
        : null,
    };
  }

  let selectedSource: IntelligenceSourceOption | null = null;
  let reconciledStoreFrom: string | null = null;
  let reconciledStoreReason: string | null = null;

  if (input.requestedSourceCode) {
    const exact = authorizedSources.find(
      (s) => s.code === input.requestedSourceCode,
    );
    if (exact) {
      selectedSource = exact;
    } else {
      selectedSource = authorizedSources[0] ?? null;
      reconciledStoreFrom = input.requestedSourceCode;
      reconciledStoreReason = selectedSource
        ? `Store '${input.requestedSourceCode}' is unavailable or unauthorized in your current scope; switched to '${selectedSource.name}'.`
        : null;
    }
  } else {
    selectedSource = authorizedSources[0] ?? null;
  }

  if (!selectedSource) {
    return {
      status: "no_sources",
      authorizedSources,
      selectedSource: null,
      mode: null,
      channels: EMPTY_CHANNELS,
      reconciledStoreFrom,
      reconciledStoreReason,
    };
  }

  const gsc = input.context.gsc_properties.filter((p) =>
    isPropertyEligibleForSource(p, selectedSource.code),
  );
  const ga4 = input.context.ga4_properties.filter((p) =>
    isPropertyEligibleForSource(p, selectedSource.code),
  );
  const ads = (input.context.ads_accounts ?? []).filter((p) =>
    isPropertyEligibleForSource(p, selectedSource.code),
  );

  const hasGsc = gsc.length > 0;
  const hasGa4 = ga4.length > 0;
  const hasAds = ads.length > 0;
  const hasAnyTelemetry = hasGsc || hasGa4 || hasAds;

  return {
    status: "ready",
    authorizedSources,
    selectedSource,
    mode: hasAnyTelemetry ? "multi_channel" : "catalog_only",
    channels: {
      gsc,
      ga4,
      ads,
      defaultGsc: selectDefaultProperty(gsc),
      defaultGa4: selectDefaultProperty(ga4),
      defaultAds: selectDefaultProperty(ads),
      hasGsc,
      hasGa4,
      hasAds,
      hasAnyTelemetry,
    },
    reconciledStoreFrom,
    reconciledStoreReason,
  };
}

export function resolveBoundProperty(
  eligibleProperties: IntelligencePropertyOption[],
  requestedCode: string | null,
): {
  active: IntelligencePropertyOption | null;
  wasReconciled: boolean;
} {
  if (eligibleProperties.length === 0) {
    return { active: null, wasReconciled: Boolean(requestedCode) };
  }
  if (requestedCode) {
    const matched = eligibleProperties.find(
      (p) => p.property_code === requestedCode,
    );
    if (matched) {
      return { active: matched, wasReconciled: false };
    }
    return {
      active: selectDefaultProperty(eligibleProperties),
      wasReconciled: true,
    };
  }
  return {
    active: selectDefaultProperty(eligibleProperties),
    wasReconciled: false,
  };
}
