import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, apiGet, apiPost } from "../api/client";

describe("api/client error contract parsing", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("extracts FastAPI detail, machine code, request_id, and validation errors", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(
        JSON.stringify({
          detail: "page_size: Input should be less than or equal to 100",
          code: "validation_error",
          request_id: "req-abc-123",
          errors: [
            {
              loc: ["query", "page_size"],
              message: "Input should be less than or equal to 100",
              type: "less_than_equal",
            },
          ],
        }),
        {
          status: 422,
          headers: {
            "Content-Type": "application/json",
            "X-Request-ID": "req-abc-123",
          },
        },
      ),
    );

    let caught: unknown = null;
    try {
      await apiGet("/api/v1/products?page_size=999");
    } catch (err) {
      caught = err;
    }

    expect(caught).toBeInstanceOf(ApiError);
    const apiErr = caught as ApiError;
    expect(apiErr.status).toBe(422);
    expect(apiErr.code).toBe("validation_error");
    expect(apiErr.requestId).toBe("req-abc-123");
    expect(apiErr.detail).toBe(
      "page_size: Input should be less than or equal to 100",
    );
    expect(apiErr.validationErrors).toHaveLength(1);
    expect(apiErr.message).toContain(
      "Request to /api/v1/products?page_size=999 failed with status 422",
    );
    expect(apiErr.message).toContain(
      "page_size: Input should be less than or equal to 100",
    );
  });

  it("parses raw Pydantic detail arrays and falls back gracefully on non-JSON responses", async () => {
    vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            detail: [
              {
                loc: ["body", "targets"],
                msg: "List should have at least 2 items after validation",
                type: "too_short",
              },
            ],
          }),
          {
            status: 422,
            headers: {
              "Content-Type": "application/json",
              "X-Request-ID": "req-raw-422",
            },
          },
        ),
      )
      .mockResolvedValueOnce(
        new Response("Bad Gateway", {
          status: 502,
          headers: { "X-Request-ID": "req-gw-502" },
        }),
      );

    await expect(
      apiPost("/api/v1/intelligence/comparisons/products", {}),
    ).rejects.toMatchObject({
      status: 422,
      requestId: "req-raw-422",
      detail: "targets: List should have at least 2 items after validation",
    });

    await expect(apiGet("/api/v1/health/ready")).rejects.toMatchObject({
      status: 502,
      requestId: "req-gw-502",
      message: "Request to /api/v1/health/ready failed with status 502",
    });
  });
});
