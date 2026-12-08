import { Group, Pagination, Select, Text } from "@mantine/core";

export interface ProductPaginationBarProps {
  page: number;
  pageSize: number;
  total: number;
  totalPages: number;
  onPageChange: (nextPage: number) => void;
  onPageSizeChange: (nextSize: number) => void;
  disabled?: boolean;
  itemLabel?: string;
}

const PAGE_SIZE_OPTIONS = [
  { value: "10", label: "10 / page" },
  { value: "25", label: "25 / page" },
  { value: "50", label: "50 / page" },
  { value: "100", label: "100 / page" },
];

export function ProductPaginationBar({
  page,
  pageSize,
  total,
  totalPages,
  onPageChange,
  onPageSizeChange,
  disabled = false,
  itemLabel = "products",
}: ProductPaginationBarProps) {
  const safeTotalPages = Math.max(1, totalPages);
  const start = total === 0 ? 0 : (page - 1) * pageSize + 1;
  const end = Math.min(total, page * pageSize);

  return (
    <Group
      justify="space-between"
      align="center"
      wrap="wrap"
      gap="sm"
      pt="xs"
      aria-label="Table pagination"
    >
      <Text size="xs" c="dimmed" className="pip-tabular">
        {total === 0
          ? `Showing 0 ${itemLabel}`
          : `Showing ${start.toLocaleString("en-US")}–${end.toLocaleString("en-US")} of ${total.toLocaleString("en-US")} ${itemLabel}`}
      </Text>

      <Group gap="sm" wrap="wrap" align="center">
        <Select
          aria-label="Rows per page"
          size="xs"
          w={112}
          disabled={disabled}
          value={String(pageSize)}
          onChange={(val) => {
            if (!val) return;
            const parsed = Number(val);
            if (Number.isInteger(parsed) && parsed > 0) {
              onPageSizeChange(parsed);
            }
          }}
          data={PAGE_SIZE_OPTIONS}
        />
        <Pagination
          size="xs"
          value={Math.min(page, safeTotalPages)}
          total={safeTotalPages}
          onChange={onPageChange}
          disabled={disabled || safeTotalPages <= 1}
          getControlProps={(control) => {
            if (control === "previous") {
              return { "aria-label": "Previous page" };
            }
            if (control === "next") {
              return { "aria-label": "Next page" };
            }
            return {};
          }}
          getItemProps={(itemPage) => ({
            "aria-label": `Page ${itemPage}`,
          })}
        />
      </Group>
    </Group>
  );
}
