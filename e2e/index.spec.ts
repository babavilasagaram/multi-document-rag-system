import { test, expect } from "@playwright/test";

for (const width of [1440, 390]) {
  test("Index sample stays local at " + width + "px", async ({ page }) => {
    await page.setViewportSize({ width, height: width > 800 ? 900 : 844 });
    const calls: string[] = [];
    await page.route("**/mock/**", (route) => {
      calls.push(new URL(route.request().url()).pathname);
      return route.fulfill({ json: { client_id: "demo" } });
    });
    await page.route("https://accounts.google.com/gsi/client", (route) =>
      route.fulfill({
        contentType: "application/javascript",
        body: `window.google={accounts:{id:{initialize(){},renderButton(el){
        const b=document.createElement('button'); b.textContent='Continue with Google';el.replaceChildren(b)
      }}}}`,
      }),
    );
    const button = (name: string) => page.getByRole("button", { name, exact: true });
    const check = async (name: string) => {
      await expect
        .poll(() => page.evaluate(() => document.documentElement.scrollWidth))
        .toBeLessThanOrEqual(width);
      if (process.env.INDEX_PREVIEW)
        await page.screenshot({
          path: ".cache/index-" + name + "-" + width + ".png",
          animations: "disabled",
        });
    };
    await page.goto("/");
    await expect(button("Continue with Google")).toBeVisible();
    await check("landing");
    await button("How it works").click();
    await expect(page.getByRole("dialog")).toBeVisible();
    await button("Close dialog").click();
    await button("Try a sample").click();
    await expect(page.locator(".document-card")).toHaveCount(12);
    await expect(page.locator(".document-card .cover-art").first()).toHaveCSS(
      "background-image",
      /covers.png/,
    );
    await expect(button("Grid view")).toHaveCSS("color", "rgb(0, 0, 0)");
    await check("library");
    await button("Papers").click();
    await button("Bookmark Attention Is All You Need.pdf").click();
    await button("Saved").click();
    await expect(page.locator(".document-card")).toHaveCount(1);
    await button("All").click();
    await button("List view").click();
    await page.keyboard.press("Control+k");
    await page.getByLabel("Search documents").fill("Atlas");
    await expect(page.locator(".document-card")).toHaveCount(1);
    await button("Clear search").click();
    await button("Grid view").click();
    await button("Research Attention Is All You Need.pdf").click();
    await button("How does the decoder use attention?").click();
    await button("Send question").click();
    await expect(page.getByText("Cross-attention", { exact: true }).first()).toBeVisible();
    if (width < 801) await button("Attention Is All You Need.pdf, p. 3").click();
    await expect(page.getByRole("dialog", { name: "Source preview" })).toBeVisible();
    await check("research");
    await button("Zoom in").click();
    await expect(page.getByText("110%")).toBeVisible();
    await button("[1] p. 5").click();
    await expect(page.locator("mark")).toContainText("Masked");
    await button("Close dialog").click();
    await button("Documents").click();
    await page.getByLabel("Ask your library").fill("What drives ocean currents?");
    await button("Ask question").click();
    await expect(page.locator(".markdown-answer")).toContainText("Surface currents");
    await expect(page.locator(".message-pair")).toHaveCount(1);
    await button("Exit sample").click();
    await expect(button("Try a sample")).toBeVisible();
    expect(calls.every((path) => path === "/mock/auth/config")).toBe(true);
  });
}
