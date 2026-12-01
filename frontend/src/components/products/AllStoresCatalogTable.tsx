import {
  Anchor,
  Box,
  Button,
  Group,
  Paper,
  Stack,
  Table,
  Text,
  useComputedColorScheme,
} from "@mantine/core";
import {
  type ColumnDef,
  flexRender,
  getCoreRowModel,
  useReactTable,
} from "@tanstack/react-table";
import { ExternalLink } from "lucide-react";
import { useMemo } from "react";
import { Link } from "react-router";
import type { ProductItem } from "../../api/products";
import {
  decodeHtmlEntities,
  formatAnalyticalValue,
  formatIngestionTimestamp,
  formatProductStatusLabel,
  formatStockStatusLabel,
  getStockStatusTone,
} from "../../domain/analyticalFormat";
import { SemanticPill } from "../analytical/SemanticPill";
import { ProductThumbnail } from "./ProductThumbnail";

export interface AllStoresCatalogTableProps {
  items: ProductItem[];
  buildDetailHrefForStore: (
    canonicalProductId: number,
    sourceCode: string,
  ) => string;
  returnTo: string;
}

export function AllStoresCatalogTable({
  items,
  buildDetailHrefForStore,
  returnTo,
}: AllStoresCatalogTableProps) {
  const scheme = useComputedColorScheme("light", {
    getInitialValueInEffect: false,
  });
  const dark = scheme === "dark";
  const linkColor = dark ? "#93c5fd" : "#1d4ed8";

  const columns = useMemo<ColumnDef<ProductItem>[]>(
    () => [
      {
        id: "store",
        header: () => (
          <Text span size="xs" fw={700}>
            Store
          </Text>
        ),
        cell: ({ row }) => (
          <Stack gap={2}>
            <SemanticPill tone="accent">
              {row.original.source_code}
            </SemanticPill>
            <Text size="xs" c="dimmed" lineClamp={1} maw={180}>
              {row.original.source_name}
            </Text>
          </Stack>
        ),
      },
      {
        id: "product",
        header: () => (
          <Text span size="xs" fw={700}>
            Product / Identity
          </Text>
        ),
        cell: ({ row }) => {
          const item = row.original;
          const decodedTitle = decodeHtmlEntities(item.title);
          const href = buildDetailHrefForStore(
            item.canonical_product_id,
            item.source_code,
          );
          return (
            <Group gap="xs" wrap="nowrap" align="flex-start" miw={250}>
              <ProductThumbnail
                src={item.primary_thumbnail_url}
                size={40}
                decorative
                testId={`all-stores-thumb-${item.id}`}
              />
              <Stack gap={2} style={{ minWidth: 0, flex: 1 }}>
                <Anchor
                  component={Link}
                  to={href}
                  state={{ returnTo, returnLabel: "All Stores Catalog" }}
                  size="xs"
                  fw={600}
                  style={{ color: linkColor, lineHeight: 1.3 }}
                >
                  {decodedTitle}
                </Anchor>
                <Text size="xs" ff="monospace" c="dimmed">
                  {item.sku ?? "NO-SKU"} · #{item.external_id} · Canonical #
                  {item.canonical_product_id}
                </Text>
              </Stack>
            </Group>
          );
        },
      },
      {
        id: "category",
        header: () => (
          <Text span size="xs" fw={700}>
            Category
          </Text>
        ),
        cell: ({ row }) => (
          <Text size="xs" c="dimmed">
            {row.original.category_name
              ? decodeHtmlEntities(row.original.category_name)
              : "Uncategorized"}
          </Text>
        ),
      },
      {
        id: "price",
        header: () => (
          <Text span size="xs" fw={700} ta="right" display="block">
            Snapshot Price (Row Currency)
          </Text>
        ),
        cell: ({ row }) => (
          <Text
            size="xs"
            fw={600}
            ta="right"
            className="pip-tabular"
            style={{ whiteSpace: "nowrap" }}
          >
            {formatAnalyticalValue(
              row.original.price_amount,
              "currency",
              row.original.currency,
            )}
          </Text>
        ),
      },
      {
        id: "stock",
        header: () => (
          <Text span size="xs" fw={700}>
            Snapshot Stock
          </Text>
        ),
        cell: ({ row }) => (
          <Stack gap={2}>
            <SemanticPill tone={getStockStatusTone(row.original.stock_status)}>
              {formatStockStatusLabel(row.original.stock_status)}
            </SemanticPill>
            <Text size="xs" c="dimmed">
              {formatProductStatusLabel(row.original.status)}
            </Text>
          </Stack>
        ),
      },
      {
        id: "last_imported",
        header: () => (
          <Text span size="xs" fw={700}>
            Last Imported
          </Text>
        ),
        cell: ({ row }) => (
          <Text
            size="xs"
            c="dimmed"
            className="pip-tabular"
            style={{ whiteSpace: "nowrap" }}
          >
            {formatIngestionTimestamp(row.original.last_imported_at)}
          </Text>
        ),
      },
      {
        id: "actions",
        header: () => (
          <Text span size="xs" fw={700} ta="right" display="block">
            Inspect
          </Text>
        ),
        cell: ({ row }) => {
          const item = row.original;
          const href = buildDetailHrefForStore(
            item.canonical_product_id,
            item.source_code,
          );
          return (
            <Box ta="right">
              <Button
                component={Link}
                to={href}
                state={{ returnTo, returnLabel: "All Stores Catalog" }}
                size="compact-xs"
                variant="default"
                rightSection={<ExternalLink size={12} />}
                aria-label={`Inspect ${decodeHtmlEntities(item.title)} in ${item.source_code}`}
              >
                Detail
              </Button>
            </Box>
          );
        },
      },
    ],
    [buildDetailHrefForStore, returnTo, linkColor],
  );

  const table = useReactTable({
    data: items,
    columns,
    manualPagination: true,
    getCoreRowModel: getCoreRowModel(),
  });

  return (
    <>
      <Box
        visibleFrom="sm"
        tabIndex={0}
        role="region"
        aria-label="All stores catalog table"
        style={{ overflowX: "auto" }}
      >
        <Table
          striped
          highlightOnHover
          verticalSpacing="xs"
          horizontalSpacing="sm"
        >
          <Table.Thead>
            {table.getHeaderGroups().map((hg) => (
              <Table.Tr key={hg.id}>
                {hg.headers.map((header) => (
                  <Table.Th key={header.id} style={{ whiteSpace: "nowrap" }}>
                    {header.isPlaceholder
                      ? null
                      : flexRender(
                          header.column.columnDef.header,
                          header.getContext(),
                        )}
                  </Table.Th>
                ))}
              </Table.Tr>
            ))}
          </Table.Thead>
          <Table.Tbody>
            {table.getRowModel().rows.map((row) => (
              <Table.Tr key={row.id}>
                {row.getVisibleCells().map((cell) => (
                  <Table.Td key={cell.id}>
                    {flexRender(cell.column.columnDef.cell, cell.getContext())}
                  </Table.Td>
                ))}
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      </Box>

      {/* Mobile All-Stores Cards (< 768px) */}
      <Stack gap="xs" hiddenFrom="sm" aria-label="All stores catalog list">
        {items.map((item) => {
          const decodedTitle = decodeHtmlEntities(item.title);
          const href = buildDetailHrefForStore(
            item.canonical_product_id,
            item.source_code,
          );
          return (
            <Paper key={`${item.source_code}-${item.id}`} withBorder p="xs">
              <Stack gap={6}>
                <Group
                  justify="space-between"
                  align="flex-start"
                  wrap="nowrap"
                  gap="xs"
                >
                  <Group
                    gap="xs"
                    wrap="nowrap"
                    align="flex-start"
                    style={{ minWidth: 0, flex: 1 }}
                  >
                    <ProductThumbnail
                      src={item.primary_thumbnail_url}
                      size={44}
                      decorative
                      testId={`all-stores-mobile-thumb-${item.id}`}
                    />
                    <Stack gap={2} style={{ minWidth: 0 }}>
                      <Anchor
                        component={Link}
                        to={href}
                        state={{ returnTo, returnLabel: "All Stores Catalog" }}
                        size="sm"
                        fw={600}
                        style={{ color: linkColor, lineHeight: 1.25 }}
                      >
                        {decodedTitle}
                      </Anchor>
                      <Text size="xs" ff="monospace" c="dimmed">
                        {item.sku ?? "NO-SKU"} · #{item.external_id}
                      </Text>
                    </Stack>
                  </Group>
                  <Text
                    size="xs"
                    fw={700}
                    className="pip-tabular"
                    style={{ whiteSpace: "nowrap" }}
                  >
                    {formatAnalyticalValue(
                      item.price_amount,
                      "currency",
                      item.currency,
                    )}
                  </Text>
                </Group>

                <Group gap={6} wrap="wrap">
                  <SemanticPill tone="accent">{item.source_code}</SemanticPill>
                  <SemanticPill tone={getStockStatusTone(item.stock_status)}>
                    {formatStockStatusLabel(item.stock_status)}
                  </SemanticPill>
                </Group>

                <Group justify="flex-end">
                  <Button
                    component={Link}
                    to={href}
                    state={{ returnTo, returnLabel: "All Stores Catalog" }}
                    size="compact-xs"
                    variant="default"
                    rightSection={<ExternalLink size={12} />}
                  >
                    Inspect in {item.source_code}
                  </Button>
                </Group>
              </Stack>
            </Paper>
          );
        })}
      </Stack>
    </>
  );
}
