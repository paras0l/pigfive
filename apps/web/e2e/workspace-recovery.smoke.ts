import { expect, test, type Page } from "@playwright/test";

test.use({ viewport: { width: 1440, height: 900 }, contextOptions: { reducedMotion: "reduce" } });

async function openFirstArticle(page: Page) {
  await page.goto("/");
  await page.getByRole("button", { name: "没有邀请码？先以游客身份体验" }).press("Enter");
  await page.getByRole("button", { name: "开始阅读", exact: true }).press("Enter");
  await expect(page.locator("#reading-passage")).toBeVisible();
}

async function endStageEarly(page: Page) {
  await page.getByRole("button", { name: "提前结束本步" }).press("Enter");
  await page.getByRole("button", { name: "确认提前结束" }).press("Enter");
  const recap = page.getByRole("heading", { name: "本步已提前结束", exact: true });
  await expect(recap).toBeFocused();
  await expect(recap).toBeInViewport();
}

const advanceReplies = [
  {
    label: "returns success",
    conflict: false,
    retryLabel: "重新载入下一步",
    error: "下一步暂时未载入",
  },
  {
    label: "returns a conflict",
    conflict: true,
    retryLabel: "重新载入训练状态",
    error: "暂时无法载入最新状态",
  },
];

for (const { label, conflict, retryLabel, error } of advanceReplies) {
  test(`opening the reading recap retries only the read when a committed advance ${label}`, async ({
    page,
  }) => {
    await openFirstArticle(page);
    await endStageEarly(page);
    let advances = 0;
    let workspaceReads = 0;
    const stageApi = /\/v1\/runs\/[^/]+\/(advance|workspace)$/;
    await page.route(stageApi, async (route) => {
      if (route.request().method() === "POST") {
        advances += 1;
        if (conflict) {
          const response = await route.fetch();
          expect(response.ok()).toBeTruthy();
          await route.fulfill({ status: 409, json: {} });
        } else {
          await route.continue();
        }
        return;
      }
      workspaceReads += 1;
      if (workspaceReads === 1) {
        await route.fulfill({ status: 503, json: {} });
      } else {
        await route.continue();
      }
    });

    await page.keyboard.press("Tab");
    const continueButton = page.getByRole("button", { name: "进入阅读回顾" });
    await expect(continueButton).toBeFocused();
    await page.keyboard.press("Enter");
    const retry = page.getByRole("button", { name: retryLabel });
    const inlineError = page.locator(".stage-rest-actions").getByRole("alert");
    await expect(inlineError).toContainText(error);
    await expect(inlineError).toBeInViewport();
    await expect(retry).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(page.getByLabel("当前页面位置")).toContainText("阅读回顾");
    await expect(page.getByRole("heading", { name: "刚才的文章，对你来说有多难？" })).toBeVisible();
    expect([advances, workspaceReads]).toEqual([1, 2]);
  });
}

test("desktop keyboard can enter annotation mode and mark one sentence", async ({ page }) => {
  await openFirstArticle(page);
  await expect(page.locator("#learning-content")).toBeFocused();
  await expect(page.locator("#material-title")).toBeInViewport();

  const enterMode = page.getByRole("button", { name: "进入标注模式" });
  await enterMode.press("Enter");
  const modeMenu = page.getByRole("button", { name: "标注模式", exact: true });
  await expect(modeMenu).toBeFocused();
  await page.keyboard.press("Enter");
  await page.keyboard.press("Tab");
  await expect(page.getByRole("button", { name: "退出标注模式" })).toBeFocused();
  await page.keyboard.press("Tab");
  await expect(page.getByRole("button", { name: "标注帮助中心" })).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(modeMenu).toBeFocused();

  const sentencePicker = page.locator(".paragraph-sentence-picker").first();
  await sentencePicker.locator("summary").press("Enter");
  const sentence = sentencePicker.getByRole("button").first();
  const sentenceText = await sentence.innerText();
  await page.keyboard.press("Tab");
  await expect(sentence).toBeFocused();
  await page.keyboard.press("Enter");
  const actions = page.getByRole("group", { name: "选区语义工具" });
  const vocabulary = actions.getByRole("button", { name: "生词 / 短语" });
  await expect(vocabulary).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(actions).toHaveCount(0);
  await expect(sentence).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(vocabulary).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page.locator(".annotation-composer textarea")).toBeFocused();
  await expect(page.locator("#annotation-title")).toHaveText(`“${sentenceText}”`);

  await modeMenu.press("Enter");
  await page.keyboard.press("Tab");
  await page.keyboard.press("Enter");
  await expect(enterMode).toBeFocused();
});
