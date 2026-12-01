import { expect, test, type Page } from "@playwright/test";

const password = "Correct-Horse-42";

async function register(page: Page) {
  const email = `e2e${Date.now()}${Math.floor(Math.random() * 1000)}@e2etest.io`;
  await page.goto("/register");
  await page.getByLabel("Your name").fill("Eve Tester");
  await page.getByLabel("Company").fill("Eve Co");
  await page.getByLabel("Work email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Create account" }).click();
  await page.waitForURL(/\/app\/research/);
  return email;
}

test("landing page shows the product story and live pricing", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1 })).toContainText("shows its work");
  await expect(page.getByRole("heading", { name: "Simple plans that grow with you" })).toBeVisible();
  await expect(page.getByText("$49")).toBeVisible(); // from GET /api/v1/public/plans
  await expect(page.getByText("Where do the leads come from?")).toBeVisible();
});

test("unauthenticated users are sent to sign in", async ({ page }) => {
  await page.goto("/app/contacts");
  await expect(page).toHaveURL(/\/login\?next=%2Fapp%2Fcontacts/);
});

test("register validates passwords client-side", async ({ page }) => {
  await page.goto("/register");
  await page.getByLabel("Your name").fill("Weak");
  await page.getByLabel("Work email").fill("weak@e2etest.io");
  await page.getByLabel("Password").fill("alllowercase");
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page.getByText("Include upper- and lower-case letters and a digit.")).toBeVisible();
});

test("new user: analyse business, approve, generate ICP, discover demo leads", async ({ page }) => {
  await register(page);
  await expect(page.getByText("Welcome to OutreachOS")).toBeVisible();
  await page.getByLabel("Company website").fill("https://www.djangoproject.com");
  await page.getByRole("button", { name: "Analyse my business" }).click();
  await expect(page.getByRole("button", { name: /approve/i }).first()).toBeVisible({ timeout: 60_000 });
  await page.getByRole("button", { name: /approve/i }).first().click();
  await expect(page.getByText(/Approved/).first()).toBeVisible();

  await page.getByRole("navigation").getByRole("link", { name: "Find Leads", exact: true }).click();
  await page.getByRole("button", { name: "Generate ICPs" }).click();
  await expect(page.getByRole("button", { name: "Approve" }).first()).toBeVisible({ timeout: 60_000 });
  await page.getByRole("button", { name: "Approve" }).first().click();
  await expect(page.getByRole("button", { name: "Find leads" })).toBeEnabled();

  const provider = page.getByLabel("Data provider");
  await provider.selectOption("demo");
  await expect(page.getByText("Demo data", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Find leads" }).click();
  await expect(page.getByText(/Discovery finished/)).toBeVisible({ timeout: 60_000 });

  await page.getByRole("navigation").getByRole("link", { name: "Contacts", exact: true }).click();
  await expect(page.getByRole("row").nth(1)).toBeVisible();
  await expect(page.getByText("Demo").first()).toBeVisible(); // demo records are always labelled
});

test("every navigation page renders without errors", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await register(page);
  for (const [label, heading] of [
    ["Overview", /Welcome back/], ["Find Leads", "Find Leads"], ["Companies", "Companies"], ["Contacts", "Contacts"],
    ["AI Research", "AI Research"], ["Campaigns", "Campaigns"], ["Inbox", "Inbox"], ["Sales Pipeline", "Sales Pipeline"],
    ["Analytics", "Analytics"], ["Integrations", "Integrations"], ["Billing", "Billing"], ["Settings", "Settings"],
  ] as const) {
    await page.getByRole("navigation").getByRole("link", { name: label, exact: true }).click();
    await expect(page.getByRole("heading", { level: 1 })).toHaveText(heading);
  }
  expect(errors).toEqual([]);
});

test("theme can be switched to dark", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Change theme" }).click();
  await page.getByRole("menuitem", { name: "Dark" }).click();
  await expect(page.locator("html")).toHaveClass(/dark/);
});
