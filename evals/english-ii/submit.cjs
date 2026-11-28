const { chromium } = require("@playwright/test");
const fs = require("node:fs");

function materialPost(request) {
  return request.method() === "POST" && request.url().endsWith("/v1/training-materials/personalized");
}

async function submit(input) {
  const options = {};
  const chrome = process.env.CHROME_PATH || "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
  if (fs.existsSync(chrome)) options.executablePath = chrome;
  const browser = await chromium.launch(options);
  try {
    const context = await browser.newContext({ viewport: { width: 1440, height: 960 } });
    await context.addCookies([{ name: input.cookieName, value: input.cookie, url: input.url, httpOnly: true }]);
    const page = await context.newPage();
    page.setDefaultTimeout(20000);
    let dispatched = false;
    page.on("request", request => { if (materialPost(request)) dispatched = true; });
    const interruptions = [];
    for (let attempt = 1; attempt <= 3; attempt++) {
      try {
        await page.goto(input.url, { waitUntil: "domcontentloaded" });
        const open = page.getByRole("button", { name: "由 AI 生成阅读材料", exact: true });
        await open.waitFor();
        await page.waitForLoadState("networkidle", { timeout: 20000 });
        await open.click();
        const dialog = page.getByRole("dialog", { name: "生成阅读材料" });
        if (input.goal) await dialog.getByRole("textbox").fill(input.goal);
        for (const label of input.kinds) {
          await dialog.getByRole("checkbox", { name: label, exact: true }).check();
        }
        const start = dialog.getByRole("button", { name: "开始生成", exact: true });
        await start.waitFor();
        if (input.screenshot) await dialog.screenshot({ path: input.screenshot });
        const [response] = await Promise.all([
          page.waitForResponse(response => materialPost(response.request()), { timeout: 45000 }),
          start.click(),
        ]);
        if (response.status() !== 202) throw Error("Generation HTTP " + response.status());
        return {
          status: response.status(), request: response.request().postDataJSON(),
          material: await response.json(), ui_interruptions: interruptions,
        };
      } catch (error) {
        const observation = {
          attempt, time: new Date().toISOString(), dispatched, error: error.message.split("\n")[0],
          dialogs: await page.getByRole("dialog").allTextContents(),
          submitButtons: await page.locator("button[type=submit]").allTextContents(),
        };
        interruptions.push(observation);
        console.error(JSON.stringify(observation));
        if (dispatched || attempt === 3) throw error;
      }
    }
  } finally {
    await browser.close();
  }
}

let raw = "";
process.stdin.setEncoding("utf8").on("data", chunk => raw += chunk).on("end", async () => {
  try {
    process.stdout.write(JSON.stringify(await submit(JSON.parse(raw))));
  } catch (error) {
    console.error(error.message);
    process.exitCode = 1;
  }
});
