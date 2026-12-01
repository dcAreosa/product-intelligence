import { Box, useComputedColorScheme } from "@mantine/core";
import { Package } from "lucide-react";
import { useState } from "react";

export interface ProductThumbnailProps {
  /** Resolved image URL to render. Pass null/undefined to show the neutral fallback. */
  src: string | null | undefined;
  /** Accessible description when decorative is false (falls back to productTitle). */
  alt?: string | null;
  /** Product title used as accessible fallback when decorative is false and alt is empty. */
  productTitle?: string;
  /** Fixed square pixel dimension (e.g., 40, 44, 72, 128). */
  size: number;
  /** When true (default for inline table rows), renders decorative alt="" and aria-hidden. */
  decorative?: boolean;
  /** Optional loading strategy override (defaults to "lazy"). */
  loading?: "lazy" | "eager";
  /** Optional test identifier for automated verification. */
  testId?: string;
}

export function ProductThumbnail({
  src,
  alt,
  productTitle,
  size,
  decorative = true,
  loading = "lazy",
  testId,
}: ProductThumbnailProps) {
  const scheme = useComputedColorScheme("light", {
    getInitialValueInEffect: false,
  });
  const dark = scheme === "dark";

  // Track the exact failed src so error state resets automatically when src changes.
  const [failedSrc, setFailedSrc] = useState<string | null>(null);
  const cleanedSrc = src?.trim() ? src.trim() : null;
  const showImage = cleanedSrc !== null && failedSrc !== cleanedSrc;

  const borderColor = dark ? "#334155" : "#e2e8f0";
  const surfaceBg = dark ? "#1e293b" : "#f8fafc";
  const iconColor = dark ? "#94a3b8" : "#64748b";
  const radius = size >= 96 ? 8 : 6;
  const padding = size >= 96 ? 6 : 3;
  const iconSize = Math.max(16, Math.round(size * 0.42));

  const resolvedAlt = decorative
    ? ""
    : alt?.trim() || productTitle?.trim() || "Product image";

  return (
    <Box
      data-testid={testId}
      data-image-state={showImage ? "loaded-or-loading" : "fallback"}
      role={!showImage && !decorative ? "img" : undefined}
      aria-label={
        !showImage && !decorative
          ? `No image available for ${productTitle?.trim() || "product"}`
          : undefined
      }
      aria-hidden={decorative ? true : undefined}
      style={{
        width: size,
        height: size,
        minWidth: size,
        minHeight: size,
        flexShrink: 0,
        borderRadius: radius,
        border: `1px solid ${borderColor}`,
        backgroundColor: surfaceBg,
        display: "inline-flex",
        alignItems: "center",
        justifyContent: "center",
        overflow: "hidden",
        padding,
        boxSizing: "border-box",
      }}
    >
      {showImage ? (
        <img
          src={cleanedSrc}
          alt={resolvedAlt}
          width={size - padding * 2}
          height={size - padding * 2}
          loading={loading}
          decoding="async"
          referrerPolicy="no-referrer"
          onError={() => setFailedSrc(cleanedSrc)}
          style={{
            width: "100%",
            height: "100%",
            objectFit: "contain",
            display: "block",
          }}
        />
      ) : (
        <Package size={iconSize} color={iconColor} aria-hidden="true" />
      )}
    </Box>
  );
}
