import { test, expect } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

for (const width of [320, 390, 768, 1440]) {
  test(`dashboard accessibility at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.goto("/");
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
    expect(results.violations.map(v => ({ id: v.id, nodes: v.nodes.map(n => ({target: n.target, summary: n.failureSummary})) }))).toEqual([]);
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
    expect(overflow).toBe(false);
  });
}

for (const width of [390, 1440]) {
  test(`workspace accessibility at ${width}px`, async ({ page, context }) => {
    const base = process.env.SW_E2E_BASE_URL ?? "http://127.0.0.1:3000";
    await context.addCookies([
      { name: "sw_session", value: "synthetic-e2e-session", url: base, httpOnly: true },
      { name: "sw_csrf", value: "synthetic-e2e-csrf", url: base },
    ]);
    await page.setViewportSize({ width, height: 900 });
    await page.goto("/workspace");
    await page.getByRole("combobox", { name: "Arbeitsbereich", exact: true }).selectOption("e2e-test");
    await expect(page.getByRole("heading", { name: "Berechnung starten" })).toBeVisible();
    const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
    expect(results.violations.map(v => ({ id: v.id, nodes: v.nodes.map(n => ({target: n.target, summary: n.failureSummary})) }))).toEqual([]);
    expect(await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth)).toBe(false);
  });
}
