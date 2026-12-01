import { apiGet } from "./client";

export type ProductStatus = "publish" | "draft" | "private" | "archived";
export type ProductType =
  "simple" | "variable" | "variation" | "grouped" | "external";
export type StockStatus = "instock" | "outofstock" | "onbackorder";

export interface SourceSummary {
  code: string;
  name: string;
  source_type: string;
}

export interface ProductItem {
  id: number;
  canonical_product_id: number;
  source_code: string;
  source_name: string;
  external_id: string;
  sku: string | null;
  title: string;
  status: ProductStatus;
  product_type: ProductType;
  price_amount: string | null;
  currency: string;
  stock_status: StockStatus;
  category_name: string | null;
  permalink: string | null;
  first_seen_at: string;
  last_seen_at: string;
  last_imported_at: string | null;
  primary_image_url?: string | null;
  primary_thumbnail_url?: string | null;
  primary_image_alt?: string | null;
  primary_image_external_id?: string | null;
}

export interface ProductListResponse {
  items: ProductItem[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
  sources: SourceSummary[];
}

export interface ProductQueryParams {
  page: number;
  pageSize: number;
  q: string;
  status: ProductStatus | "";
  sourceCode: string;
  stockStatus: StockStatus | "";
}

export async function fetchProducts(
  params: ProductQueryParams,
  signal?: AbortSignal,
): Promise<ProductListResponse> {
  const search = new URLSearchParams();
  search.set("page", String(params.page));
  search.set("page_size", String(params.pageSize));
  if (params.q.trim()) {
    search.set("q", params.q.trim());
  }
  if (params.status) {
    search.set("status", params.status);
  }
  if (params.sourceCode) {
    search.set("source_code", params.sourceCode);
  }
  if (params.stockStatus) {
    search.set("stock_status", params.stockStatus);
  }

  const { data } = await apiGet<ProductListResponse>(
    `/api/v1/products?${search.toString()}`,
    { signal },
  );
  return data;
}
