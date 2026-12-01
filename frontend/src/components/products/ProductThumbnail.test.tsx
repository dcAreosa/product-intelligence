import { MantineProvider } from "@mantine/core";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { pipTheme } from "../../theme/pipTheme";
import { ProductThumbnail } from "./ProductThumbnail";

function renderWithMantine(ui: React.ReactElement) {
  return render(<MantineProvider theme={pipTheme}>{ui}</MantineProvider>);
}

describe("ProductThumbnail", () => {
  it("renders decorative thumbnail with alt='' and lazy/no-referrer attributes", () => {
    renderWithMantine(
      <ProductThumbnail
        src="/demo-media/laptop-thumb.svg"
        size={40}
        decorative
        testId="thumb-box"
      />,
    );

    const box = screen.getByTestId("thumb-box");
    expect(box).toHaveAttribute("aria-hidden", "true");
    expect(box).toHaveAttribute("data-image-state", "loaded-or-loading");

    const img = box.querySelector("img");
    expect(img).not.toBeNull();
    expect(img).toHaveAttribute("alt", "");
    expect(img).toHaveAttribute("loading", "lazy");
    expect(img).toHaveAttribute("decoding", "async");
    expect(img).toHaveAttribute("referrerpolicy", "no-referrer");
  });

  it("renders meaningful alt text when decorative is false", () => {
    renderWithMantine(
      <ProductThumbnail
        src="/demo-media/laptop.svg"
        alt={null}
        productTitle="Demo Pro Workstation 14"
        size={128}
        decorative={false}
        loading="eager"
        testId="detail-img"
      />,
    );

    const img = screen.getByRole("img", { name: "Demo Pro Workstation 14" });
    expect(img).toHaveAttribute("src", "/demo-media/laptop.svg");
    expect(img).toHaveAttribute("loading", "eager");
  });

  it("renders fallback on null src, handles onError, and resets when src changes", () => {
    const { rerender } = renderWithMantine(
      <ProductThumbnail src={null} size={40} testId="fallback-box" />,
    );
    expect(screen.getByTestId("fallback-box")).toHaveAttribute(
      "data-image-state",
      "fallback",
    );

    rerender(
      <MantineProvider theme={pipTheme}>
        <ProductThumbnail
          src="/demo-media/broken.svg"
          size={40}
          testId="fallback-box"
        />
      </MantineProvider>,
    );
    const brokenImg = screen.getByTestId("fallback-box").querySelector("img");
    expect(brokenImg).not.toBeNull();
    if (brokenImg) {
      fireEvent.error(brokenImg);
    }
    expect(screen.getByTestId("fallback-box")).toHaveAttribute(
      "data-image-state",
      "fallback",
    );

    // Changing src resets error state automatically
    rerender(
      <MantineProvider theme={pipTheme}>
        <ProductThumbnail
          src="/demo-media/laptop-thumb.svg"
          size={40}
          testId="fallback-box"
        />
      </MantineProvider>,
    );
    expect(screen.getByTestId("fallback-box")).toHaveAttribute(
      "data-image-state",
      "loaded-or-loading",
    );
    expect(
      screen.getByTestId("fallback-box").querySelector("img"),
    ).toHaveAttribute("src", "/demo-media/laptop-thumb.svg");
  });
});
