import { z } from "zod";
import type {
  AssortmentScope,
  IntelligenceSortField,
  SortDirection,
} from "../api/intelligence";

export const MAX_GENERAL_WINDOW_DAYS = 366;
export const MAX_COMPARISON_WINDOW_DAYS = 180;
export const DEFAULT_WINDOW_DAYS = 28;
export const MAX_COMPARE_PRODUCTS = 5;

export const PRODUCTS_SCOPES = ["selected_store", "all_stores"] as const;
export type ProductsScope = (typeof PRODUCTS_SCOPES)[number];

export const ASSORTMENT_SCOPES = [
  "all_catalogue",
  "in_stock_now",
  "observed_in_period",
] as const;

export const COMPARE_MODES = ["products", "periods", "cohort"] as const;
export type CompareMode = (typeof COMPARE_MODES)[number];

export const COHORT_TYPES = ["same_category", "filtered_catalog"] as const;
export type UrlCohortType = (typeof COHORT_TYPES)[number];

export const CHANNEL_TABS = ["gsc", "ga4", "ads"] as const;
export type ChannelTab = (typeof CHANNEL_TABS)[number];

export const CHANNEL_VIEWS = ["products", "observations"] as const;
export type ChannelView = (typeof CHANNEL_VIEWS)[number];

export const CANDIDATE_STATUSES = [
  "pending",
  "accepted",
  "rejected",
  "superseded",
] as const;
export type UrlCandidateStatus = (typeof CANDIDATE_STATUSES)[number];

const INTELLIGENCE_SORT_FIELDS: readonly [
  IntelligenceSortField,
  ...IntelligenceSortField[],
] = [
  "gsc_clicks",
  "gsc_impressions",
  "gsc_ctr",
  "gsc_position",
  "ga4_items_viewed",
  "ga4_items_added_to_cart",
  "ga4_items_purchased",
  "ga4_item_revenue",
  "ads_impressions",
  "ads_cost",
  "ads_clicks",
  "ads_conversions",
  "ads_conversion_value",
  "ads_roas",
  "ads_cpc",
  "ads_ctr",
  "stock_quantity",
  "title",
  "price",
];

const METRIC_FILTER_TOKEN_RE =
  /^[a-z0-9_]+:(?:(?:gte|lte):\d+(?:\.\d+)?|has_value|no_value)$/;

const ISO_DATE_RE = /^\d{4}-\d{2}-\d{2}$/;

export function formatLocalIsoDate(date: Date): string {
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

export function isValidIsoDate(value: string): boolean {
  if (!ISO_DATE_RE.test(value)) return false;
  const parts = value.split("-").map(Number);
  const year = parts[0];
  const month = parts[1];
  const day = parts[2];
  if (year === undefined || month === undefined || day === undefined) {
    return false;
  }
  const utc = new Date(Date.UTC(year, month - 1, day));
  return (
    utc.getUTCFullYear() === year &&
    utc.getUTCMonth() === month - 1 &&
    utc.getUTCDate() === day
  );
}

export function computeInclusiveDays(dateFrom: string, dateTo: string): number {
  const [fy, fm, fd] = dateFrom.split("-").map(Number);
  const [ty, tm, td] = dateTo.split("-").map(Number);
  if (
    fy === undefined ||
    fm === undefined ||
    fd === undefined ||
    ty === undefined ||
    tm === undefined ||
    td === undefined
  ) {
    return Number.NaN;
  }
  const startMs = Date.UTC(fy, fm - 1, fd);
  const endMs = Date.UTC(ty, tm - 1, td);
  return Math.floor((endMs - startMs) / 86_400_000) + 1;
}

export function getDefaultDateWindow(
  days = DEFAULT_WINDOW_DAYS,
  referenceDate = new Date(),
): { dateFrom: string; dateTo: string } {
  const end = new Date(
    referenceDate.getFullYear(),
    referenceDate.getMonth(),
    referenceDate.getDate(),
  );
  const start = new Date(end);
  start.setDate(start.getDate() - Math.max(1, days) + 1);
  return {
    dateFrom: formatLocalIsoDate(start),
    dateTo: formatLocalIsoDate(end),
  };
}

export function validateDateWindow(
  dateFrom: string,
  dateTo: string,
  maxDays = MAX_GENERAL_WINDOW_DAYS,
): { valid: true; days: number } | { valid: false; reason: string } {
  if (!isValidIsoDate(dateFrom) || !isValidIsoDate(dateTo)) {
    return {
      valid: false,
      reason: "Dates must use valid YYYY-MM-DD calendar format.",
    };
  }
  if (dateFrom > dateTo) {
    return {
      valid: false,
      reason: "Start date must be on or before end date.",
    };
  }
  const days = computeInclusiveDays(dateFrom, dateTo);
  if (!Number.isFinite(days) || days < 1) {
    return {
      valid: false,
      reason: "Reporting window must span at least 1 day.",
    };
  }
  if (days > maxDays) {
    return {
      valid: false,
      reason: `Reporting window (${days} days) exceeds the ${maxDays}-day analytical limit.`,
    };
  }
  return { valid: true, days };
}

const sourceCodeSchema = z
  .string()
  .trim()
  .min(1)
  .max(80)
  .regex(/^[A-Za-z0-9_.-]+$/);

const propertyCodeSchema = z
  .string()
  .trim()
  .min(1)
  .max(120)
  .regex(/^[A-Za-z0-9_.:/-]+$/);

const scopeSchema = z.enum(PRODUCTS_SCOPES);
const assortmentSchema = z.enum(ASSORTMENT_SCOPES);
const compareModeSchema = z.enum(COMPARE_MODES);
const cohortTypeSchema = z.enum(COHORT_TYPES);
const channelViewSchema = z.enum(CHANNEL_VIEWS);
const candidateStatusSchema = z.enum(CANDIDATE_STATUSES);
const sourcePairSchema = z
  .string()
  .trim()
  .regex(/^[A-Za-z0-9_.-]+:[A-Za-z0-9_.-]+$/);
const confidenceSchema = z
  .string()
  .trim()
  .regex(/^(?:0(?:\.\d{1,4})?|1(?:\.0{1,4})?)$/);
const sortFieldSchema = z.enum(INTELLIGENCE_SORT_FIELDS);
const sortDirSchema = z.enum(["asc", "desc"]);
const positiveIntSchema = z.coerce.number().int().positive();

export interface AnalyticalUrlState {
  store: string | null;
  scope: ProductsScope;
  dateFrom: string;
  dateTo: string;
  gscProperty: string | null;
  ga4Property: string | null;
  adsAccount: string | null;
  q: string;
  category: string | null;
  stock: string | null;
  status: string | null;
  assortment: AssortmentScope;
  metricFilters: string[];
  sortBy: IntelligenceSortField;
  sortDir: SortDirection;
  page: number;
  pageSize: number;
  compareMode: CompareMode;
  compareIds: number[];
  compareTarget: number | null;
  sourceProductId: number | null;
  cohortType: UrlCohortType;
  cohortCategory: string | null;
  excludeTarget: boolean;
  channelView: ChannelView;
  matchStatus: string | null;
  channelSort: string | null;
  feedLang: string | null;
  feedLabel: string | null;
  candStatus: UrlCandidateStatus | null;
  sourcePair: string | null;
  ruleName: string | null;
  minConfidence: string | null;
  maxConfidence: string | null;
}

export interface UrlRecoveryIssue {
  param: string;
  rawValue: string;
  message: string;
}

export interface ParsedUrlStateResult {
  state: AnalyticalUrlState;
  issues: UrlRecoveryIssue[];
  hadInvalidParams: boolean;
  hasExplicitDates: boolean;
  canonicalSearch: string;
}

export interface ParseUrlOptions {
  maxWindowDays?: number;
  referenceDate?: Date;
  defaultDateWindow?: { dateFrom: string; dateTo: string } | null;
}

/**
 * Enforces cross-field analytical URL state invariants on store or scope changes (F03).
 * Never silently substitutes unrelated comparison products.
 */
export function applyAnalyticalStateInvariants(
  prev: AnalyticalUrlState,
  patch: Partial<AnalyticalUrlState>,
): AnalyticalUrlState {
  const next: AnalyticalUrlState = {
    ...prev,
    ...patch,
  };

  if (patch.store !== undefined && patch.store !== prev.store) {
    next.category = null;
    next.gscProperty = null;
    next.ga4Property = null;
    next.adsAccount = null;
    next.compareIds = [];
    next.compareTarget = null;
    next.sourceProductId = null;
    next.cohortType = "same_category";
    next.cohortCategory = null;
    next.excludeTarget = true;
    next.matchStatus = null;
    next.feedLang = null;
    next.feedLabel = null;
    next.page = 1;
  }

  if (next.scope === "all_stores") {
    next.category = null;
    next.assortment = "all_catalogue";
    next.metricFilters = [];
    next.gscProperty = null;
    next.ga4Property = null;
    next.adsAccount = null;
    next.compareIds = [];
    next.compareTarget = null;
    next.sourceProductId = null;
    next.compareMode = "products";
    next.cohortType = "same_category";
    next.cohortCategory = null;
    next.excludeTarget = true;
    next.channelView = "products";
    next.matchStatus = null;
    next.channelSort = null;
    next.feedLang = null;
    next.feedLabel = null;
    if (patch.scope === "all_stores" && prev.scope !== "all_stores") {
      next.page = 1;
    }
  }

  return next;
}

export function parseAnalyticalSearchParams(
  params: URLSearchParams,
  options?: ParseUrlOptions,
): ParsedUrlStateResult {
  const maxDays = options?.maxWindowDays ?? MAX_GENERAL_WINDOW_DAYS;
  const candidateDefault = options?.defaultDateWindow;
  const fallbackWindow =
    candidateDefault &&
    validateDateWindow(
      candidateDefault.dateFrom,
      candidateDefault.dateTo,
      maxDays,
    ).valid
      ? candidateDefault
      : getDefaultDateWindow(DEFAULT_WINDOW_DAYS, options?.referenceDate);
  const issues: UrlRecoveryIssue[] = [];

  // Store
  let store: string | null = null;
  const rawStore = params.get("store");
  if (rawStore !== null && rawStore.trim() !== "") {
    const parsed = sourceCodeSchema.safeParse(rawStore);
    if (parsed.success) {
      store = parsed.data;
    } else {
      issues.push({
        param: "store",
        rawValue: rawStore,
        message: "Ignored invalid store code in URL.",
      });
    }
  }

  // Scope
  let scope: ProductsScope = "selected_store";
  const rawScope = params.get("scope");
  if (rawScope !== null && rawScope.trim() !== "") {
    const parsed = scopeSchema.safeParse(rawScope);
    if (parsed.success) {
      scope = parsed.data;
    } else {
      issues.push({
        param: "scope",
        rawValue: rawScope,
        message: "Invalid products scope recovered to Selected Store.",
      });
    }
  }

  // Date window
  let dateFrom = fallbackWindow.dateFrom;
  let dateTo = fallbackWindow.dateTo;
  let hasExplicitDates = false;
  const rawFrom = params.get("from");
  const rawTo = params.get("to");
  if (rawFrom !== null || rawTo !== null) {
    if (rawFrom && rawTo) {
      const check = validateDateWindow(rawFrom, rawTo, maxDays);
      if (check.valid) {
        dateFrom = rawFrom;
        dateTo = rawTo;
        hasExplicitDates = true;
      } else {
        issues.push({
          param: "from/to",
          rawValue: `${rawFrom}..${rawTo}`,
          message: `${check.reason} Recovered to default ${DEFAULT_WINDOW_DAYS}-day window.`,
        });
      }
    } else {
      issues.push({
        param: "from/to",
        rawValue: `${rawFrom ?? ""}..${rawTo ?? ""}`,
        message: `Incomplete date range in URL; recovered to default ${DEFAULT_WINDOW_DAYS}-day window.`,
      });
    }
  }

  // Optional channel property/account overrides
  const parseOptionalProp = (key: "gsc" | "ga4" | "ads"): string | null => {
    const raw = params.get(key);
    if (raw === null || raw.trim() === "") return null;
    const parsed = propertyCodeSchema.safeParse(raw);
    if (parsed.success) return parsed.data;
    issues.push({
      param: key,
      rawValue: raw,
      message: `Ignored invalid ${key.toUpperCase()} property code in URL.`,
    });
    return null;
  };

  let gscProperty = parseOptionalProp("gsc");
  let ga4Property = parseOptionalProp("ga4");
  let adsAccount = parseOptionalProp("ads");

  // Search & filters (foundation contracts for Stage 8B.2)
  const rawQ = params.get("q") ?? "";
  const q = rawQ.trim().slice(0, 120);
  if (rawQ.trim().length > 120) {
    issues.push({
      param: "q",
      rawValue: rawQ,
      message: "Search query truncated to 120 characters.",
    });
  }

  const rawCategory = params.get("category");
  let category: string | null =
    rawCategory && rawCategory.trim() ? rawCategory.trim().slice(0, 120) : null;

  const rawStock = params.get("stock");
  const stock =
    rawStock && rawStock.trim() ? rawStock.trim().slice(0, 40) : null;

  const rawStatus = params.get("status");
  const status =
    rawStatus && rawStatus.trim() ? rawStatus.trim().slice(0, 40) : null;

  // Sort
  let sortBy: IntelligenceSortField = "gsc_clicks";
  const rawSort = params.get("sort");
  if (rawSort !== null && rawSort.trim() !== "") {
    const parsed = sortFieldSchema.safeParse(rawSort);
    if (parsed.success) {
      sortBy = parsed.data;
    } else {
      issues.push({
        param: "sort",
        rawValue: rawSort,
        message: "Unsupported sort field recovered to default.",
      });
    }
  }

  let sortDir: SortDirection = "desc";
  const rawDir = params.get("dir");
  if (rawDir !== null && rawDir.trim() !== "") {
    const parsed = sortDirSchema.safeParse(rawDir);
    if (parsed.success) {
      sortDir = parsed.data;
    } else {
      issues.push({
        param: "dir",
        rawValue: rawDir,
        message: "Invalid sort direction recovered to descending.",
      });
    }
  }

  // Pagination
  let page = 1;
  const rawPage = params.get("page");
  if (rawPage !== null && rawPage.trim() !== "") {
    const parsed = positiveIntSchema.safeParse(rawPage);
    if (parsed.success) {
      page = parsed.data;
    } else {
      issues.push({
        param: "page",
        rawValue: rawPage,
        message: "Invalid page number recovered to page 1.",
      });
    }
  }

  let pageSize = 25;
  const rawPageSize = params.get("pageSize");
  if (rawPageSize !== null && rawPageSize.trim() !== "") {
    const parsed = positiveIntSchema.safeParse(rawPageSize);
    if (parsed.success && parsed.data <= 100) {
      pageSize = parsed.data;
    } else {
      issues.push({
        param: "pageSize",
        rawValue: rawPageSize,
        message: "Invalid page size recovered to 25 (max 100).",
      });
    }
  }

  // Comparison state (foundation contracts for Stage 8B.3)
  let compareMode: CompareMode = "products";
  const rawMode = params.get("mode");
  if (rawMode !== null && rawMode.trim() !== "") {
    const parsed = compareModeSchema.safeParse(rawMode);
    if (parsed.success) {
      compareMode = parsed.data;
    } else {
      issues.push({
        param: "mode",
        rawValue: rawMode,
        message: "Invalid comparison mode recovered to products.",
      });
    }
  }

  let compareIds: number[] = [];
  const rawIds = params.get("ids");
  if (rawIds !== null && rawIds.trim() !== "") {
    const tokens = rawIds.split(",").map((t) => t.trim());
    const seen = new Set<number>();
    let dropped = false;
    for (const token of tokens) {
      if (!token) continue;
      const parsed = positiveIntSchema.safeParse(token);
      if (!parsed.success) {
        dropped = true;
        continue;
      }
      if (!seen.has(parsed.data) && compareIds.length < MAX_COMPARE_PRODUCTS) {
        seen.add(parsed.data);
        compareIds.push(parsed.data);
      } else if (compareIds.length >= MAX_COMPARE_PRODUCTS) {
        dropped = true;
      }
    }
    if (dropped) {
      issues.push({
        param: "ids",
        rawValue: rawIds,
        message: `Removed invalid or excess comparison product IDs (max ${MAX_COMPARE_PRODUCTS}).`,
      });
    }
  }

  let compareTarget: number | null = null;
  const rawTarget = params.get("target");
  if (rawTarget !== null && rawTarget.trim() !== "") {
    const parsed = positiveIntSchema.safeParse(rawTarget);
    if (parsed.success) {
      compareTarget = parsed.data;
    } else {
      issues.push({
        param: "target",
        rawValue: rawTarget,
        message: "Ignored invalid comparison target ID in URL.",
      });
    }
  }

  // Canonical spec param is ?sourceProductId=<id>; preserve backward compatibility with ?member=<id>
  let sourceProductId: number | null = null;
  const rawSourceProductId = params.get("sourceProductId");
  const rawLegacyMember = params.get("member");
  const rawMemberParam =
    rawSourceProductId !== null && rawSourceProductId.trim() !== ""
      ? rawSourceProductId
      : rawLegacyMember;
  if (rawMemberParam !== null && rawMemberParam.trim() !== "") {
    const parsed = positiveIntSchema.safeParse(rawMemberParam);
    if (parsed.success) {
      sourceProductId = parsed.data;
    } else {
      issues.push({
        param: "sourceProductId",
        rawValue: rawMemberParam,
        message: "Ignored invalid source product member ID in URL.",
      });
    }
  }

  let cohortType: UrlCohortType = "same_category";
  const rawCohort = params.get("cohort");
  if (rawCohort !== null && rawCohort.trim() !== "") {
    const parsed = cohortTypeSchema.safeParse(rawCohort.trim());
    if (parsed.success) {
      cohortType = parsed.data;
    } else {
      issues.push({
        param: "cohort",
        rawValue: rawCohort,
        message: "Invalid cohort definition recovered to Same Category.",
      });
    }
  }

  let cohortCategory: string | null = null;
  const rawCohortCat = params.get("cohortCat");
  if (rawCohortCat !== null && rawCohortCat.trim() !== "") {
    const trimmed = rawCohortCat.trim();
    if (trimmed.length <= 120) {
      cohortCategory = trimmed;
    } else {
      issues.push({
        param: "cohortCat",
        rawValue: rawCohortCat.slice(0, 32),
        message: "Ignored overly long cohort category filter in URL.",
      });
    }
  }

  let excludeTarget = true;
  const rawExcludeTarget = params.get("excludeTarget");
  if (rawExcludeTarget !== null && rawExcludeTarget.trim() !== "") {
    const normalized = rawExcludeTarget.trim().toLowerCase();
    if (normalized === "true") {
      excludeTarget = true;
    } else if (normalized === "false") {
      excludeTarget = false;
    } else {
      issues.push({
        param: "excludeTarget",
        rawValue: rawExcludeTarget,
        message: "Invalid excludeTarget value recovered to true.",
      });
    }
  }

  let channelView: ChannelView = "products";
  const rawChannelView = params.get("view");
  if (rawChannelView !== null && rawChannelView.trim() !== "") {
    const parsed = channelViewSchema.safeParse(rawChannelView.trim());
    if (parsed.success) {
      channelView = parsed.data;
    } else {
      issues.push({
        param: "view",
        rawValue: rawChannelView,
        message: "Invalid channel sub-view recovered to default.",
      });
    }
  }

  let matchStatus: string | null = null;
  const rawMatchStatus = params.get("match");
  if (rawMatchStatus !== null && rawMatchStatus.trim() !== "") {
    const trimmed = rawMatchStatus.trim();
    if (/^[a-z_]{1,40}$/.test(trimmed)) {
      matchStatus = trimmed;
    } else {
      issues.push({
        param: "match",
        rawValue: rawMatchStatus,
        message: "Ignored invalid attribution status filter in URL.",
      });
    }
  }

  let channelSort: string | null = null;
  const rawChannelSort = params.get("csort");
  if (rawChannelSort !== null && rawChannelSort.trim() !== "") {
    const trimmed = rawChannelSort.trim();
    if (/^[a-z_]{1,40}$/.test(trimmed)) {
      channelSort = trimmed;
    } else {
      issues.push({
        param: "csort",
        rawValue: rawChannelSort,
        message: "Ignored invalid channel sort field in URL.",
      });
    }
  }

  let feedLang: string | null = null;
  const rawFeedLang = params.get("lang");
  if (rawFeedLang !== null && rawFeedLang.trim() !== "") {
    const trimmed = rawFeedLang.trim();
    if (trimmed.length <= 64) {
      feedLang = trimmed;
    }
  }

  let feedLabel: string | null = null;
  const rawFeedLabel = params.get("feed");
  if (rawFeedLabel !== null && rawFeedLabel.trim() !== "") {
    const trimmed = rawFeedLabel.trim();
    if (trimmed.length <= 64) {
      feedLabel = trimmed;
    }
  }

  let candStatus: UrlCandidateStatus | null = null;
  const rawCandStatus = params.get("cstatus");
  if (rawCandStatus !== null && rawCandStatus.trim() !== "") {
    const parsed = candidateStatusSchema.safeParse(rawCandStatus.trim());
    if (parsed.success) {
      candStatus = parsed.data;
    } else {
      issues.push({
        param: "cstatus",
        rawValue: rawCandStatus,
        message: "Ignored invalid reconciliation candidate status in URL.",
      });
    }
  }

  let sourcePair: string | null = null;
  const rawSourcePair = params.get("pair");
  if (rawSourcePair !== null && rawSourcePair.trim() !== "") {
    const parsed = sourcePairSchema.safeParse(rawSourcePair.trim());
    if (parsed.success) {
      sourcePair = parsed.data;
    } else {
      issues.push({
        param: "pair",
        rawValue: rawSourcePair,
        message: "Ignored invalid source_pair filter in URL.",
      });
    }
  }

  let ruleName: string | null = null;
  const rawRuleName = params.get("rule");
  if (rawRuleName !== null && rawRuleName.trim() !== "") {
    const trimmed = rawRuleName.trim();
    if (trimmed.length <= 80 && /^[A-Za-z0-9_.-]+$/.test(trimmed)) {
      ruleName = trimmed;
    } else {
      issues.push({
        param: "rule",
        rawValue: rawRuleName,
        message: "Ignored invalid reconciliation rule filter in URL.",
      });
    }
  }

  let minConfidence: string | null = null;
  const rawMinConf = params.get("minConf");
  if (rawMinConf !== null && rawMinConf.trim() !== "") {
    const parsed = confidenceSchema.safeParse(rawMinConf.trim());
    if (parsed.success) {
      minConfidence = parsed.data;
    } else {
      issues.push({
        param: "minConf",
        rawValue: rawMinConf,
        message: "Ignored invalid minimum confidence bound (must be 0..1).",
      });
    }
  }

  let maxConfidence: string | null = null;
  const rawMaxConf = params.get("maxConf");
  if (rawMaxConf !== null && rawMaxConf.trim() !== "") {
    const parsed = confidenceSchema.safeParse(rawMaxConf.trim());
    if (parsed.success) {
      maxConfidence = parsed.data;
    } else {
      issues.push({
        param: "maxConf",
        rawValue: rawMaxConf,
        message: "Ignored invalid maximum confidence bound (must be 0..1).",
      });
    }
  }

  if (
    minConfidence !== null &&
    maxConfidence !== null &&
    Number(minConfidence) > Number(maxConfidence)
  ) {
    issues.push({
      param: "minConf",
      rawValue: `${minConfidence}..${maxConfidence}`,
      message:
        "Cleared confidence range because minimum confidence exceeded maximum confidence.",
    });
    minConfidence = null;
    maxConfidence = null;
  }

  // Enforce All Stores Catalog cross-field invariants (F03)
  if (scope === "all_stores") {
    const clearedSingleStoreParams: string[] = [];
    if (category) {
      category = null;
      clearedSingleStoreParams.push("category");
    }
    if (gscProperty) {
      gscProperty = null;
      clearedSingleStoreParams.push("gsc");
    }
    if (ga4Property) {
      ga4Property = null;
      clearedSingleStoreParams.push("ga4");
    }
    if (adsAccount) {
      adsAccount = null;
      clearedSingleStoreParams.push("ads");
    }
    if (compareIds.length > 0) {
      compareIds = [];
      clearedSingleStoreParams.push("ids");
    }
    if (compareTarget !== null) {
      compareTarget = null;
      clearedSingleStoreParams.push("target");
    }
    if (sourceProductId !== null) {
      sourceProductId = null;
      clearedSingleStoreParams.push("sourceProductId");
    }
    if (compareMode !== "products") {
      compareMode = "products";
      clearedSingleStoreParams.push("mode");
    }
    if (cohortType !== "same_category") {
      cohortType = "same_category";
      clearedSingleStoreParams.push("cohort");
    }
    if (cohortCategory !== null) {
      cohortCategory = null;
      clearedSingleStoreParams.push("cohortCat");
    }
    if (!excludeTarget) {
      excludeTarget = true;
      clearedSingleStoreParams.push("excludeTarget");
    }
    if (clearedSingleStoreParams.length > 0) {
      issues.push({
        param: "scope",
        rawValue: clearedSingleStoreParams.join(","),
        message: `Cleared single-store parameters (${clearedSingleStoreParams.join(", ")}) incompatible with All Stores Catalog scope.`,
      });
    }
  }

  // Assortment scope
  let assortment: AssortmentScope = "all_catalogue";
  const rawAssortment = params.get("assortment");
  if (rawAssortment !== null && rawAssortment.trim() !== "") {
    const parsedAssortment = assortmentSchema.safeParse(rawAssortment.trim());
    if (parsedAssortment.success) {
      assortment = parsedAssortment.data;
    } else {
      issues.push({
        param: "assortment",
        rawValue: rawAssortment,
        message: "Invalid assortment scope recovered to All Catalogue.",
      });
    }
  }

  // Composable metric filters (repeatable `mf` param)
  const metricFilters: string[] = [];
  const rawMetricFilters = params.getAll("mf");
  for (const rawToken of rawMetricFilters) {
    const trimmed = rawToken.trim();
    if (!trimmed) continue;
    if (
      METRIC_FILTER_TOKEN_RE.test(trimmed) &&
      metricFilters.length < 24 &&
      !metricFilters.includes(trimmed)
    ) {
      metricFilters.push(trimmed);
    } else {
      issues.push({
        param: "mf",
        rawValue: rawToken,
        message: `Ignored invalid metric filter '${trimmed}' in URL.`,
      });
    }
  }

  if (scope === "all_stores") {
    if (assortment !== "all_catalogue") {
      assortment = "all_catalogue";
    }
    if (metricFilters.length > 0) {
      metricFilters.length = 0;
    }
  }

  const state: AnalyticalUrlState = {
    store,
    scope,
    dateFrom,
    dateTo,
    gscProperty,
    ga4Property,
    adsAccount,
    q,
    category,
    stock,
    status,
    assortment,
    metricFilters,
    sortBy,
    sortDir,
    page,
    pageSize,
    compareMode,
    compareIds,
    compareTarget,
    sourceProductId,
    cohortType,
    cohortCategory,
    excludeTarget,
    channelView,
    matchStatus,
    channelSort,
    feedLang,
    feedLabel,
    candStatus,
    sourcePair,
    ruleName,
    minConfidence,
    maxConfidence,
  };

  return {
    state,
    issues,
    hadInvalidParams: issues.length > 0,
    hasExplicitDates,
    canonicalSearch: serializeAnalyticalSearchParams(state).toString(),
  };
}

export function serializeAnalyticalSearchParams(
  state: Partial<AnalyticalUrlState>,
): URLSearchParams {
  const params = new URLSearchParams();
  const isAllStores = state.scope === "all_stores";

  if (state.store) params.set("store", state.store);
  if (isAllStores) {
    params.set("scope", "all_stores");
  }
  if (state.dateFrom && state.dateTo) {
    params.set("from", state.dateFrom);
    params.set("to", state.dateTo);
  }
  if (!isAllStores) {
    if (state.gscProperty) params.set("gsc", state.gscProperty);
    if (state.ga4Property) params.set("ga4", state.ga4Property);
    if (state.adsAccount) params.set("ads", state.adsAccount);
  }
  if (state.q && state.q.trim()) params.set("q", state.q.trim());
  if (!isAllStores && state.category) {
    params.set("category", state.category);
  }
  if (state.stock) params.set("stock", state.stock);
  if (state.status) params.set("status", state.status);
  if (!isAllStores) {
    if (state.assortment && state.assortment !== "all_catalogue") {
      params.set("assortment", state.assortment);
    }
    if (state.metricFilters && state.metricFilters.length > 0) {
      for (const token of state.metricFilters) {
        if (token.trim()) params.append("mf", token.trim());
      }
    }
  }
  if (state.sortBy && state.sortBy !== "gsc_clicks") {
    params.set("sort", state.sortBy);
  }
  if (state.sortDir && state.sortDir !== "desc") {
    params.set("dir", state.sortDir);
  }
  if (state.page && state.page > 1) params.set("page", String(state.page));
  if (state.pageSize && state.pageSize !== 25) {
    params.set("pageSize", String(state.pageSize));
  }
  if (!isAllStores) {
    if (state.compareMode && state.compareMode !== "products") {
      params.set("mode", state.compareMode);
    }
    if (state.compareIds && state.compareIds.length > 0) {
      params.set(
        "ids",
        state.compareIds.slice(0, MAX_COMPARE_PRODUCTS).join(","),
      );
    }
    if (state.compareTarget) {
      params.set("target", String(state.compareTarget));
    }
    if (state.sourceProductId) {
      params.set("sourceProductId", String(state.sourceProductId));
    }
    if (state.cohortType && state.cohortType !== "same_category") {
      params.set("cohort", state.cohortType);
    }
    if (state.cohortCategory) {
      params.set("cohortCat", state.cohortCategory);
    }
    if (state.excludeTarget === false) {
      params.set("excludeTarget", "false");
    }
    if (state.channelView && state.channelView !== "products") {
      params.set("view", state.channelView);
    }
    if (state.matchStatus) {
      params.set("match", state.matchStatus);
    }
    if (state.channelSort) {
      params.set("csort", state.channelSort);
    }
    if (state.feedLang) {
      params.set("lang", state.feedLang);
    }
    if (state.feedLabel) {
      params.set("feed", state.feedLabel);
    }
  }
  if (state.candStatus) {
    params.set("cstatus", state.candStatus);
  }
  if (state.sourcePair) {
    params.set("pair", state.sourcePair);
  }
  if (state.ruleName) {
    params.set("rule", state.ruleName);
  }
  if (state.minConfidence) {
    params.set("minConf", state.minConfidence);
  }
  if (state.maxConfidence) {
    params.set("maxConf", state.maxConfidence);
  }

  return params;
}

/**
 * Preserves shared analytical context (store, reporting window, compatible property overrides)
 * when navigating between top-level areas or supporting workspaces.
 */
export function buildSharedContextSearch(
  state: Pick<
    AnalyticalUrlState,
    | "store"
    | "dateFrom"
    | "dateTo"
    | "gscProperty"
    | "ga4Property"
    | "adsAccount"
  >,
  extra?: Partial<AnalyticalUrlState>,
): string {
  const qs = serializeAnalyticalSearchParams({
    store: state.store,
    dateFrom: state.dateFrom,
    dateTo: state.dateTo,
    gscProperty: state.gscProperty,
    ga4Property: state.ga4Property,
    adsAccount: state.adsAccount,
    ...extra,
  });
  const encoded = qs.toString();
  return encoded ? `?${encoded}` : "";
}

export function parseChannelParam(raw: string | undefined): ChannelTab | null {
  if (raw === "gsc" || raw === "ga4" || raw === "ads") {
    return raw;
  }
  return null;
}

export function parsePositiveIdParam(raw: string | undefined): number | null {
  if (!raw) return null;
  const parsed = positiveIntSchema.safeParse(raw);
  return parsed.success ? parsed.data : null;
}
