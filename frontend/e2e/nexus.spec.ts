import { existsSync, readFileSync } from "node:fs";
import path from "node:path";
import { expect, test, type Page } from "@playwright/test";

const ALL_28_ROUTES = [
  "/",
  "/terminal",
  "/scanner/market",
  "/scanner/ict-smc",
  "/office",
  "/command",
  "/agents/studio",
  "/agents/inspector",
  "/agents/comms",
  "/agents/tasks",
  "/workflows",
  "/strategies",
  "/backtesting",
  "/optimization",
  "/ml",
  "/calendar",
  "/intelligence",
  "/risk",
  "/accounts",
  "/positions",
  "/journal",
  "/analytics",
  "/emergency",
  "/llm",
  "/health",
  "/qa",
  "/notifications",
  "/settings",
] as const;

const OVERFLOW_ROUTES = ["/", "/terminal", "/office", "/workflows", "/backtesting"] as const;

function resolveE2EToken(): string {
  const fromEnv = process.env.NEXUS_E2E_TOKEN?.trim();
  if (fromEnv) return fromEnv;
  const tokenFile = path.resolve(__dirname, "../../backend/data/.api_token");
  if (existsSync(tokenFile)) {
    const fileTok = readFileSync(tokenFile, "utf8").trim();
    if (fileTok) return fileTok;
  }
  return "";
}

const E2E_TOKEN = resolveE2EToken();

function attachErrorCollectors(page: Page): {
  pageErrors: string[];
  consoleErrors: string[];
  httpErrors: string[];
} {
  const pageErrors: string[] = [];
  const consoleErrors: string[] = [];
  const httpErrors: string[] = [];
  page.on("pageerror", (err) => {
    pageErrors.push(`${err.name}: ${err.message}`);
  });
  page.on("console", (msg) => {
    if (msg.type() === "error") {
      const loc = msg.location()?.url;
      consoleErrors.push(loc ? `${msg.text()} @ ${loc}` : msg.text());
    }
  });
  page.on("response", (res) => {
    if (res.status() >= 400) {
      httpErrors.push(`${res.status()} ${res.url()}`);
    }
  });
  return { pageErrors, consoleErrors, httpErrors };
}

test.describe("NEXUS E2E — All 28 Routes Smoke", () => {
  for (const route of ALL_28_ROUTES) {
    test(`route ${route} returns HTTP 200 with non-empty content and zero errors`, async ({
      page,
    }) => {
      const { pageErrors, consoleErrors, httpErrors } = attachErrorCollectors(page);
      const response = await page.goto(route, { waitUntil: "domcontentloaded" });
      expect(response, `No HTTP response for ${route}`).not.toBeNull();
      expect(response!.status(), `Unexpected status for ${route}`).toBe(200);

      // Give client queries / dynamic imports time to hydrate
      await page.waitForTimeout(800);

      const mainText = await page.locator("main, body").first().innerText();
      expect(mainText.trim().length, `Empty content on ${route}`).toBeGreaterThan(20);

      expect(pageErrors, `Uncaught pageerrors on ${route}: ${pageErrors.join(" | ")}`).toEqual([]);
      expect(
        consoleErrors,
        `console.error on ${route}: ${consoleErrors.join(" | ")} | httpErrors=${httpErrors.join(" | ")}`
      ).toEqual([]);
    });
  }
});

test.describe("NEXUS E2E — Interactive Flows", () => {
  test("/terminal renders TradingChart canvas, SYNTHETIC_SEED_DATA badge, and supports symbol/TF switch", async ({
    page,
  }) => {
    const { pageErrors, consoleErrors, httpErrors } = attachErrorCollectors(page);
    await page.goto("/terminal", { waitUntil: "domcontentloaded" });

    // Wait for TradingView Lightweight Charts canvas
    const canvas = page.locator("canvas").first();
    await expect(canvas).toBeVisible({ timeout: 15_000 });
    const box = await canvas.boundingBox();
    expect(box?.width ?? 0).toBeGreaterThan(100);
    expect(box?.height ?? 0).toBeGreaterThan(100);

    // SYNTHETIC_SEED_DATA badge visible
    await expect(page.getByText("SYNTHETIC_SEED_DATA").first()).toBeVisible({ timeout: 15_000 });

    // Switch symbol & timeframe
    await page.getByRole("button", { name: "GBPUSD", exact: true }).click();
    await page.getByRole("button", { name: "H1", exact: true }).click();
    await expect(page).toHaveURL(/symbol=GBPUSD/);
    await expect(page).toHaveURL(/timeframe=H1/);
    await expect(canvas).toBeVisible();

    expect(pageErrors).toEqual([]);
    expect(
      consoleErrors,
      `httpErrors=${httpErrors.join(" | ")}`
    ).toEqual([]);
  });

  test("/backtesting executes real compact backtest against backend API and renders metrics/limitations", async ({
    page,
  }) => {
    test.setTimeout(60_000);
    if (E2E_TOKEN) {
      await page.addInitScript((tok: string) => {
        window.localStorage.setItem("nexus_api_token", tok);
      }, E2E_TOKEN);
    }

    const { pageErrors, consoleErrors, httpErrors } = attachErrorCollectors(page);
    await page.goto("/backtesting", { waitUntil: "domcontentloaded" });

    // Wait for strategy selector to populate from live backend
    const strategySelect = page.locator("form select").first();
    await expect(strategySelect).toBeEnabled({ timeout: 15_000 });

    // Enable compact bar windowing. Note: input uses min="60" step="50", so 160 satisfies HTML5 step constraint.
    await page.getByLabel("Enable bar limit slicing").check();
    const barLimitInput = page.locator('input[min="50"][max="5000"]');
    await barLimitInput.fill("150");

    const responsePromise = page.waitForResponse(
      (res) => res.url().includes("/api/v1/backtest/run") && res.request().method() === "POST",
      { timeout: 45_000 }
    );
    await page.getByRole("button", { name: /Execute Backtest/i }).click();

    const apiResponse = await responsePromise;
    expect(apiResponse.status()).toBe(200);
    const body = (await apiResponse.json()) as {
      run_id?: string;
      dataset_source?: string;
      metrics?: Record<string, unknown>;
    };
    expect(body.run_id).toBeTruthy();
    expect(body.metrics).toBeTruthy();

    // Assert actual response renders in UI + limitations banner
    await expect(page.getByText(body.run_id!).first()).toBeVisible({ timeout: 15_000 });
    await expect(page.getByText(/Replay Precision:/i).first()).toBeVisible();
    await expect(page.getByText(/Data Provenance:/i).first()).toBeVisible();
    await expect(page.getByText("Net Profit").first()).toBeVisible();
    await expect(page.getByText("Win Rate").first()).toBeVisible();
    await expect(page.getByText("Max Drawdown").first()).toBeVisible();

    expect(pageErrors).toEqual([]);
    expect(
      consoleErrors,
      `httpErrors=${httpErrors.join(" | ")}`
    ).toEqual([]);
  });

  test("/office renders canvas, 31-agent count, roster fallback on Low-Perf/Canvas Off, and read-only Replay banner", async ({
    page,
  }) => {
    const { pageErrors, consoleErrors, httpErrors } = attachErrorCollectors(page);
    await page.goto("/office", { waitUntil: "domcontentloaded" });

    await expect(page.getByText(/31 roster agents/i)).toBeVisible({ timeout: 15_000 });

    const canvas = page.locator("canvas").first();
    await expect(canvas).toBeVisible({ timeout: 15_000 });
    const box = await canvas.boundingBox();
    expect(box?.width ?? 0).toBeGreaterThan(100);
    expect(box?.height ?? 0).toBeGreaterThan(100);

    // Canvas Off toggles roster fallback panel
    await page.getByRole("button", { name: /Canvas On/i }).click();
    await expect(page.getByText(/Panel Mode Active/i)).toBeVisible({ timeout: 10_000 });
    await expect(page.getByText(/All 31 agents remain live and inspectable/i)).toBeVisible();

    // Toggle back on, then verify Low-Perf button in Office toolbar also triggers roster fallback
    await page.getByRole("button", { name: /Canvas Off/i }).click();
    await expect(page.locator("canvas").first()).toBeVisible({ timeout: 10_000 });

    await page.locator("main").getByRole("button", { name: /^Low-Perf$/i }).click();
    await expect(page.locator("main").getByRole("button", { name: /Low-Perf ON/i })).toBeVisible();
    await expect(page.getByText(/Panel Mode Active/i)).toBeVisible();

    // Restore canvas and open Historical Replay
    await page.locator("main").getByRole("button", { name: /Low-Perf ON/i }).click();
    await page.getByRole("button", { name: /^Replay$/i }).click();
    await expect(page.getByText(/HISTORICAL PLAYBACK — READ ONLY/i)).toBeVisible({
      timeout: 10_000,
    });

    await page.locator("main header").getByRole("button", { name: /Exit Replay/i }).click();
    await expect(page.getByText(/HISTORICAL PLAYBACK — READ ONLY/i)).toBeHidden();

    expect(pageErrors).toEqual([]);
    expect(
      consoleErrors,
      `httpErrors=${httpErrors.join(" | ")}`
    ).toEqual([]);
  });

  test("/workflows Test Bypass + Validate renders RISK_GATE_BYPASS red alert", async ({ page }) => {
    if (E2E_TOKEN) {
      await page.addInitScript((tok: string) => {
        window.localStorage.setItem("nexus_api_token", tok);
      }, E2E_TOKEN);
    }

    const { pageErrors, consoleErrors } = attachErrorCollectors(page);
    await page.goto("/workflows", { waitUntil: "domcontentloaded" });

    const testBypassBtn = page.getByRole("button", { name: /Test Bypass/i });
    const validateBtn = page.getByRole("button", { name: /^Validate$/i });
    await expect(testBypassBtn).toBeVisible({ timeout: 15_000 });
    await expect(validateBtn).toBeVisible({ timeout: 15_000 });

    await testBypassBtn.click();
    await validateBtn.click();

    const alert = page.getByTestId("risk-gate-bypass-alert");
    await expect(alert).toBeVisible({ timeout: 10_000 });
    await expect(alert).toContainText("RISK_GATE_BYPASS");
    await expect(alert).toHaveAttribute("role", "alert");

    expect(pageErrors).toEqual([]);
    expect(consoleErrors).toEqual([]);
  });

  test("/llm shows NineRouter base URL, masked password key field, and never leaks raw token", async ({
    page,
  }) => {
    if (E2E_TOKEN) {
      await page.addInitScript((tok: string) => {
        window.localStorage.setItem("nexus_api_token", tok);
      }, E2E_TOKEN);
    }

    const { pageErrors, consoleErrors } = attachErrorCollectors(page);
    await page.goto("/llm", { waitUntil: "domcontentloaded" });

    const baseUrlInput = page.locator('input[placeholder="http://127.0.0.1:20128/v1"]');
    await expect(baseUrlInput).toBeVisible({ timeout: 15_000 });
    await expect(baseUrlInput).toHaveValue("http://127.0.0.1:20128/v1");

    const apiKeyInput = page.locator('input[type="password"][autoComplete="new-password"]');
    await expect(apiKeyInput).toBeVisible();
    await expect(apiKeyInput).toHaveValue("");

    const bodyText = await page.locator("body").innerText();
    if (E2E_TOKEN) {
      expect(bodyText).not.toContain(E2E_TOKEN);
    }

    expect(pageErrors).toEqual([]);
    expect(consoleErrors).toEqual([]);
  });

  test("/accounts displays CENT and STANDARD as LOCKED by default", async ({ page }) => {
    const { pageErrors, consoleErrors } = attachErrorCollectors(page);
    await page.goto("/accounts", { waitUntil: "domcontentloaded" });

    await expect(page.getByText(/CENT LOCKED/i).first()).toBeVisible({ timeout: 15_000 });
    await expect(page.getByText(/STANDARD LOCKED/i).first()).toBeVisible({ timeout: 15_000 });
    await expect(page.getByText("DEFAULT LOCKED").first()).toBeVisible();

    expect(pageErrors).toEqual([]);
    expect(consoleErrors).toEqual([]);
  });

  test("/emergency displays all 4 distinct control sections", async ({ page }) => {
    const { pageErrors, consoleErrors } = attachErrorCollectors(page);
    await page.goto("/emergency", { waitUntil: "domcontentloaded" });

    await expect(page.getByText(/1\.\s*Pause New Entries/i)).toBeVisible({ timeout: 15_000 });
    await expect(page.getByText(/2\.\s*Stop Strategy/i)).toBeVisible();
    await expect(page.getByText(/3\.\s*Stop Service/i)).toBeVisible();
    await expect(page.getByText(/4\.\s*Authorized Emergency Close/i)).toBeVisible();

    expect(pageErrors).toEqual([]);
    expect(consoleErrors).toEqual([]);
  });
});

test.describe("NEXUS E2E — Responsive Horizontal Overflow", () => {
  const viewports = [
    { name: "desktop-1440x900", width: 1440, height: 900 },
    { name: "laptop-1280x800", width: 1280, height: 800 },
  ] as const;

  for (const vp of viewports) {
    for (const route of OVERFLOW_ROUTES) {
      test(`no horizontal overflow on ${route} at ${vp.name}`, async ({ page }) => {
        await page.setViewportSize({ width: vp.width, height: vp.height });
        await page.goto(route, { waitUntil: "domcontentloaded" });
        await page.waitForTimeout(800);

        const metrics = await page.evaluate(() => ({
          scrollWidth: document.documentElement.scrollWidth,
          innerWidth: window.innerWidth,
        }));
        expect(
          metrics.scrollWidth,
          `Overflow on ${route} at ${vp.name}: scrollWidth=${metrics.scrollWidth} > innerWidth=${metrics.innerWidth}`
        ).toBeLessThanOrEqual(metrics.innerWidth + 2);
      });
    }
  }
});
