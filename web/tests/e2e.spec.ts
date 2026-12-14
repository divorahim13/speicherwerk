import {test, expect} from "@playwright/test";

test("synthetic dashboard calculates the reference comparison", async ({page}) => {
  const errors:string[] = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.goto("/");
  await page.getByRole("button", {name:/Optimierung starten/}).click();
  await expect(page.getByText("2,75 €").first()).toBeVisible({timeout:20000});
  await page.getByRole("spinbutton", {name:/Mindestreserve/}).fill("30");
  await page.getByRole("button", {name:/Optimierung starten/}).click();
  await expect(page.getByText("-0,55 €")).toBeVisible({timeout:20000});
  expect(errors).toEqual([]);
});

test("workspace imports, optimizes and exports synthetic data", async ({page, context}) => {
  const base = process.env.SW_E2E_BASE_URL ?? "http://127.0.0.1:3000";
  await context.addCookies([
    {name:"sw_session",value:"synthetic-e2e-session",url:base,httpOnly:true},
    {name:"sw_csrf",value:"synthetic-e2e-csrf",url:base},
  ]);
  const errors:string[] = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.goto("/workspace");
  await expect(page.getByRole("combobox", { name: "Arbeitsbereich", exact: true })).toHaveValue("e2e-test");
  const teamToggle = page.getByRole("button", { name: /Organisation & Team/i });
  await expect(teamToggle).toHaveAttribute("aria-expanded", "false");
  await teamToggle.click();
  await expect(page.getByRole("heading", { name: "Mitglieder verwalten" })).toBeVisible();
  await teamToggle.click();
  await expect(page.getByRole("heading", { name: "Mitglieder verwalten" })).toBeHidden();
  await page.getByRole("combobox",{name:"Arbeitsbereich",exact:true}).selectOption("e2e-test");
  const assetName = "E2E " + Date.now();
  await page.getByRole("textbox",{name:"Bezeichnung",exact:true}).fill(assetName);
  await page.getByRole("button",{name:"Speicher speichern"}).click();
  await expect(page.getByText("Speicher angelegt.")).toBeVisible();
  const rows = ["start_utc,end_utc,price_eur_mwh,market_zone"];
  const start = Date.parse("2026-12-12T23:00:00Z");
  for(let i=0;i<96;i++) rows.push(`${new Date(start+i*900000).toISOString()},${new Date(start+(i+1)*900000).toISOString()},${i===0?150:30},DE-LU`);
  await page.getByLabel("CSV-Datei").setInputFiles({name:"synthetic.csv",mimeType:"text/csv",buffer:Buffer.from(rows.join("\n"))});
  await page.getByRole("checkbox",{name:"Export für diese Daten erlauben"}).check();
  await page.getByRole("button",{name:"CSV prüfen und importieren"}).click();
  await expect(page.getByText(/Intervalle importiert|bereits importiert/)).toBeVisible();
  await page.getByRole("combobox",{name:"Speicher",exact:true}).selectOption({label:assetName+" · Version 1"});
  await page.getByRole("combobox",{name:"Daten",exact:true}).selectOption({label:"2026-12-13 · user_csv"});
  const submitted = page.waitForResponse(response => response.url().endsWith("/runs") && response.request().method() === "POST");
  await page.getByRole("button",{name:"Optimierung starten"}).click();
  const created = await submitted;
  expect(created.status()).toBe(202);
  const run = await created.json();
  const row = page.getByRole("row").filter({hasText:run.id.slice(0,8)});
  const pdf = row.getByRole("link",{name:"PDF",exact:true});
  await expect(pdf).toBeVisible({timeout:20000});
  const href = await pdf.getAttribute("href");
  const report = await page.request.get(href!);
  expect(report.status()).toBe(200);
  expect((await report.body()).subarray(0,5).toString()).toBe("%PDF-");

  // CSV preview validation flags wrong market_zone before upload
  const badCsv = rows.map((r, idx) => (idx === 1 ? r.replace(",DE-LU", ",FR") : r)).join("\n");
  await page.getByLabel("CSV-Datei").setInputFiles({
    name: "bad.csv",
    mimeType: "text/csv",
    buffer: Buffer.from(badCsv),
  });
  await expect(page.getByText(/market_zone "FR" must be DE-LU/i)).toBeVisible();
  expect(errors).toEqual([]);
});

test("language switch DE <-> EN formats EUR and toggles simulator controls cleanly", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.goto("/");
  await page.getByRole("button", { name: "EN", exact: true }).click();
  await expect(page.getByRole("heading", { name: /Scenario Comparison/i })).toBeVisible();
  await expect(page.getByRole("button", { name: "Pause", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Pause", exact: true }).click();
  await expect(page.getByRole("button", { name: "Resume auto-poll", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "DE", exact: true }).click();
  await expect(page.getByRole("heading", { name: /Szenariovergleich/i })).toBeVisible();
  expect(errors).toEqual([]);
});

test("Apache ECharts renders dual-axis Fahrplan chart, ESP32 telemetry filter works, and /workspace translates to EN", async ({
  page,
  context,
}) => {
  const base = process.env.SW_E2E_BASE_URL ?? "http://127.0.0.1:3000";
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));

  // Send one synthetic ESP32+INA226 reading before opening dashboard
  const ingest = await page.request.post("/v1/devices/telemetry", {
    data: {
      device_id: "esp32-e2e-01",
      asset_id: "esp32-mini-bess-01",
      timestamp: new Date().toISOString(),
      soc_percent: "68.5",
      voltage_v: "4.050",
      current_a: "-0.850",
      source: "esp32_ina226",
    },
  });
  expect(ingest.status()).toBe(201);

  await page.goto("/");
  await page.getByRole("button", { name: /Optimierung starten/ }).click();
  await expect(page.locator(".echarts-box svg")).toHaveCount(1, { timeout: 20000 });

  await page.getByRole("combobox", { name: "Quelle", exact: true }).selectOption("esp32_ina226");
  await expect(page.getByText(/4,05 V/)).toBeVisible({ timeout: 10000 });

  await context.addCookies([
    { name: "sw_session", value: "synthetic-e2e-session", url: base, httpOnly: true },
    { name: "sw_csrf", value: "synthetic-e2e-csrf", url: base },
  ]);
  await page.goto("/workspace");
  await page.getByRole("button", { name: "EN", exact: true }).click();
  await expect(page.getByRole("combobox", { name: "Workspace", exact: true })).toBeVisible();
  await page.getByRole("combobox", { name: "Workspace", exact: true }).selectOption("e2e-test");
  await expect(page.getByRole("button", { name: "Fetch SMARD DE-LU", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Start optimisation", exact: true })).toBeVisible();

  // Dashboard `/` switches badge/banner to Signed-in Sandbox mode and routes to locked /workspace on sign-out
  await page.goto("/");
  await expect(page.getByText("SIGNED IN", { exact: true })).toBeVisible();
  await expect(page.getByText(/Sandbox Mode \(Signed in\)/i)).toBeVisible();
  await expect(page.getByRole("button", { name: "Sign out", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Sign out", exact: true }).click();
  await expect(page).toHaveURL(/\/workspace\?signed_out=1/);
  await expect(page.getByText(/You have been securely signed out/i)).toBeVisible();
  expect(errors).toEqual([]);
});

test("HRD auto-login via /workspace?demo=1 provisions Demo Workspace without credentials and signs out cleanly", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.goto("/workspace?demo=1");
  await expect(page.getByRole("banner").getByText("DEMO-SANDBOX", { exact: true })).toBeVisible({
    timeout: 15000,
  });
  await expect(page.getByRole("combobox", { name: "Arbeitsbereich", exact: true })).toContainText(
    "Demo Workspace (Pre-filled)",
  );
  await expect(page.getByRole("button", { name: /Komplette Simulation ausführen/ })).toBeVisible();
  await expect(page.getByRole("button", { name: /Ergebnisse & Vergleich ansehen/ })).toBeVisible({
    timeout: 15000,
  });
  await page.getByRole("button", { name: /Ergebnisse & Vergleich ansehen/ }).click();
  await expect(page.getByText(/Unterschied B − A/)).toBeVisible({ timeout: 10000 });
  const scrollBeforeWait = await page.evaluate(() => window.scrollY);
  await page.waitForTimeout(800);
  const scrollAfterWait = await page.evaluate(() => window.scrollY);
  expect(Math.abs(scrollAfterWait - scrollBeforeWait)).toBeLessThan(5);
  await page.getByRole("button", { name: "Abmelden", exact: true }).click();
  await expect(page.getByRole("button", { name: /1-Klick HRD Demo-Zugang/i })).toBeVisible();
  expect(errors).toEqual([]);
});
