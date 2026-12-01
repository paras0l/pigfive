import { expect, test, type Page } from "@playwright/test";
import type { LearnerWorkspaceView } from "../src/shared/api/contracts";

test.use({ viewport: { width: 1440, height: 900 }, contextOptions: { reducedMotion: "reduce" } });

async function openFirstArticle(page: Page) {
  await page.goto("/");
  await page.getByRole("button", { name: "没有邀请码？先以游客身份体验" }).press("Enter");
  await page.getByRole("button", { name: "开始阅读", exact: true }).press("Enter");
  await expect(page.locator("#reading-passage")).toBeVisible();
}

test("reading panes share a resizable desktop row and stack below 901px", async ({ page }) => {
  await openFirstArticle(page);
  const article = page.locator("#reading-passage");
  const tasks = page.locator("#reading-task");
  const splitter = page.getByRole("separator", { name: "调整阅读材料与任务区宽度" });

  for (const width of [1440, 1120, 901]) {
    await page.setViewportSize({ width, height: 900 });
    await expect(splitter).toHaveCSS("width", "8px");
    const [left, rail, right] = await Promise.all([article, splitter, tasks].map((item) => item.boundingBox()));
    if (!left || !rail || !right) throw new Error("Missing reading panes");
    expect(right.y).toBeCloseTo(left.y, 0);
    expect(right.height).toBeCloseTo(left.height, 0);
    expect(rail.x).toBeCloseTo(left.x + left.width, 0);
    expect(right.x).toBeCloseTo(rail.x + rail.width, 0);
  }
  await page.setViewportSize({ width: 1440, height: 900 });
  const initialWidth = await article.evaluate((el) => el.clientWidth);
  await splitter.press("ArrowLeft");
  await expect.poll(() => article.evaluate((el) => el.clientWidth)).toBeLessThan(initialWidth);
  const adjustedWidth = await article.evaluate((el) => el.clientWidth);
  await splitter.click();
  expect(await article.evaluate((el) => el.clientWidth)).toBe(adjustedWidth);

  for (const width of [900, 390]) {
    await page.setViewportSize({ width, height: 900 });
    await expect(splitter).toBeHidden();
    const [top, bottom] = await Promise.all([article.boundingBox(), tasks.boundingBox()]);
    if (!top || !bottom) throw new Error("Missing stacked reading panes");
    expect(bottom.x).toBeCloseTo(top.x, 0);
    expect(bottom.width).toBeCloseTo(top.width, 0);
    expect(bottom.y).toBeGreaterThanOrEqual(top.y + top.height - 1);
  }
});

test("the difficulty hint sits beside its button clear of the article title", async ({ page }) => {
  await openFirstArticle(page);
  const mark = page.getByRole("button", { name: "标出卡点", exact: true });
  const tip = page.getByRole("tooltip").filter({ hasText: "选中原文并标出卡点" });
  for (const width of [1440, 390]) {
    await page.setViewportSize({ width, height: 900 });
    await page.mouse.move(0, 0);
    await expect(tip).toBeHidden();
    await mark.hover();
    await expect(tip).toBeVisible();
    const [button, hint, title] = await Promise.all([mark, tip, page.locator("#material-title")].map((item) => item.boundingBox()));
    if (!button || !hint || !title) throw new Error("Missing hint or article title");
    expect(hint.x).toBeGreaterThanOrEqual(button.x + button.width);
    expect(hint.y).toBeGreaterThanOrEqual(title.y + title.height - 1);
    expect(hint.x + hint.width).toBeLessThanOrEqual(width);
    await page.keyboard.press("Escape");
    await expect(tip).toBeHidden();
  }
});

test("article rating help follows hover and keyboard focus without recording a rating", async ({ page }) => {
  const submissions: string[] = [];
  await page.route("**/material-feedback", async (route) => {
    const { sentiment } = route.request().postDataJSON();
    submissions.push(sentiment);
    await route.fulfill({ json: { sentiment } });
  });
  await openFirstArticle(page);
  const rating = page.locator(".material-feedback-card");
  const helpful = rating.getByRole("button", { name: "这篇文章有帮助" });
  const unhelpful = rating.getByRole("button", { name: "这篇文章没帮助" });
  const tip = rating.getByRole("tooltip");
  await expect(tip).toHaveCount(0);
  await helpful.hover();
  await expect(tip).toHaveText(/每篇文章可评价一次/);
  await tip.hover();
  await expect(tip).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(tip).toHaveCount(0);
  await helpful.focus();
  await helpful.press("Tab");
  await expect(unhelpful).toBeFocused();
  await expect(tip).toBeVisible();
  await unhelpful.press("Escape");
  await expect(tip).toHaveCount(0);
  await expect(unhelpful).toBeFocused();
  expect(submissions).toEqual([]);
  await helpful.click();
  await expect(rating.getByRole("status")).toHaveText("已记录：有帮助");
  await expect(unhelpful).toBeDisabled();
  expect(submissions).toEqual(["good"]);
});

test("the selected workspace tab stays visible when the tab strip narrows", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "no-preference" });
  await openFirstArticle(page);
  const list = page.getByRole("tablist", { name: "任务与学习记录" });
  const task = list.getByRole("tab", { name: "本步任务" });
  const notes = list.getByRole("tab", { name: /随时记/ });
  await notes.click();
  await page.setViewportSize({ width: 320, height: 740 });
  await list.scrollIntoViewIfNeeded();
  await expect(notes).toBeInViewport({ ratio: 1 });
  await notes.press("Home");
  await expect(task).toBeFocused();
  await expect(task).toBeInViewport({ ratio: 1 });
  await task.press("End");
  await expect(notes).toBeFocused();
  await expect(notes).toBeInViewport({ ratio: 1 });
  await expect(page.getByRole("tabpanel", { name: /随时记/ })).toBeVisible();
});

test("the anytime notes heading has readable contrast in moonlight mode", async ({ page }) => {
  await page.route("**/api/learner/v1/preferences", async (route) => {
    const response = await route.fetch();
    const record = await response.json();
    await route.fulfill({ response, json: {
      ...record,
      persisted: true,
      preferences: { ...record.preferences, skin: "seal-summer", collector_mode: "night" },
    } });
  });
  await openFirstArticle(page);
  const root = page.locator("html");
  await expect(root).toHaveAttribute("data-theme", "seal-summer");
  await expect(root).toHaveAttribute("data-collector-mode", "night");
  await page.getByRole("tab", { name: /随时记/ }).click();
  const heading = page.getByRole("heading", { name: "随时记一点正在发生的思考" });
  await expect(heading).toBeVisible();

  const contrast = await heading.evaluate((element) => {
    const pane = element.closest(".response-pane");
    const canvas = document.createElement("canvas");
    canvas.width = canvas.height = 1;
    const context = canvas.getContext("2d");
    if (!pane || !context) throw new Error("Unable to measure the notes heading colors");

    const paint = (color: string) => {
      context.fillStyle = color;
      context.fillRect(0, 0, 1, 1);
    };
    const luminance = () => {
      const channels = context.getImageData(0, 0, 1, 1).data.slice(0, 3);
      const [red = 0, green = 0, blue = 0] = Array.from(channels, (channel) => {
        const srgb = channel / 255;
        return srgb <= 0.04045 ? srgb / 12.92 : ((srgb + 0.055) / 1.055) ** 2.4;
      });
      return 0.2126 * red + 0.7152 * green + 0.0722 * blue;
    };

    const layers: string[] = [];
    for (let layer: Element | null = element; layer; layer = layer.parentElement) {
      layers.unshift(getComputedStyle(layer).backgroundColor);
      if (layer === pane) break;
    }
    layers.forEach(paint);
    const background = luminance();
    paint(getComputedStyle(element).color);
    const foreground = luminance();
    return (Math.max(foreground, background) + 0.05) / (Math.min(foreground, background) + 0.05);
  });
  expect(contrast).toBeGreaterThanOrEqual(4.5);
});

test("grammar choices keep the radio beside the answer at desktop and phone widths", async ({ page }) => {
  const concession = "It concedes a fact before asserting a counter-expectation.";
  await page.route("**/api/learner/v1/runs/*/workspace", async (route) => {
    const response = await route.fetch();
    const workspace: LearnerWorkspaceView = await response.json();
    if (workspace.material?.content_type !== "matched_reading") {
      throw new Error("Expected a reviewed reading material in this workspace");
    }
    const challenge = workspace.material.grammar_challenge;
    challenge.task_kind = "relation_choice";
    challenge.options = [
      { option_id: "A", text: "It gives the cause of the main event." },
      { option_id: "B", text: concession },
    ];
    await route.fulfill({ response, json: workspace });
  });
  await openFirstArticle(page);
  const choices = page.getByRole("group", { name: "选择最符合原句的关系或功能" });
  const first = choices.getByRole("radio").first();
  const second = choices.getByRole("radio").last();
  const answerText = choices.getByText(concession);
  const submit = page.getByRole("button", { name: "提交答案", exact: true });
  await expect(submit).toBeDisabled();

  for (const width of [1440, 390]) {
    await page.setViewportSize({ width, height: 900 });
    await answerText.click();
    await expect(second).toBeChecked();
    const [radio, text, group, button] = await Promise.all(
      [second, answerText, choices, submit].map((locator) => locator.boundingBox()),
    );
    if (!radio || !text || !group || !button) throw new Error("Missing choice layout");
    expect(radio.height).toBeLessThanOrEqual(24);
    expect(radio.x + radio.width).toBeLessThanOrEqual(text.x);
    expect(radio.y).toBeLessThan(text.y + text.height);
    expect(radio.y + radio.height).toBeGreaterThan(text.y);
    expect(button.y).toBeGreaterThanOrEqual(group.y + group.height);
    await second.press("ArrowUp");
    await expect(first).toBeChecked();
    await expect(submit).toBeEnabled();
  }
});

async function endStageEarly(page: Page) {
  await page.getByRole("button", { name: "提前结束本步" }).press("Enter");
  await page.getByRole("button", { name: "确认提前结束" }).press("Enter");
  const recap = page.getByRole("heading", { name: "本步已提前结束", exact: true });
  await expect(recap).toBeFocused();
  await expect(recap).toBeInViewport();
}

test("the seal theme keeps step results, difficulty feedback and completion readable", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.emulateMedia({ reducedMotion: "no-preference" });
  await page.route("**/api/learner/v1/preferences", async (route) => {
    const response = await route.fetch();
    const record = await response.json();
    await route.fulfill({
      response,
      json: {
        ...record,
        persisted: true,
        preferences: { ...record.preferences, skin: "seal-summer", reduced_motion: false },
      },
    });
  });
  await openFirstArticle(page);
  await expect(page.locator(".collector-pointer-trail-canvas")).toBeAttached();
  await endStageEarly(page);

  const card = page.getByRole("region", { name: "本步已提前结束" });
  await expect(card.locator("h1 canvas")).toHaveCount(0);
  const records = await card.getByRole("heading", { name: "本步记录" }).boundingBox();
  const next = await card.getByRole("heading", { name: "下一步" }).boundingBox();
  if (!records || !next) throw new Error("Missing step result sections");
  expect(next.x).toBeCloseTo(records.x);
  expect(next.y).toBeGreaterThan(records.y + records.height);
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBe(0);

  await page.keyboard.press("Tab");
  await expect(card.getByRole("button", { name: "进入阅读回顾" })).toBeFocused();
  await page.keyboard.press("Enter");
  const feedbackHeading = page.getByRole("heading", { name: "这篇文章有多难？" });
  await expect(feedbackHeading).toBeVisible();
  await expect(feedbackHeading.locator("canvas")).toBeVisible();
  const feedback = page.getByRole("group", { name: "选择材料难度" });
  for (const width of [390, 1440]) {
    await page.setViewportSize({ width, height: 900 });
    const titleBox = await feedbackHeading.boundingBox();
    const choicesBox = await feedback.boundingBox();
    if (!titleBox || !choicesBox) throw new Error("Missing feedback layout");
    const lineHeight = await feedbackHeading.evaluate((element) => parseFloat(getComputedStyle(element).lineHeight));
    expect(titleBox.height).toBeLessThanOrEqual(Math.ceil(lineHeight));
    if (width === 390) expect(choicesBox.y).toBeGreaterThanOrEqual(titleBox.y + titleBox.height);
    else expect(choicesBox.x).toBeGreaterThanOrEqual(titleBox.x + titleBox.width);
    await expect(feedback.getByRole("radio", { name: /刚刚好/ })).toBeChecked();
  }
  await feedback.getByRole("radio", { name: /偏简单/ }).check();
  await page.getByRole("button", { name: "提交评价并完成训练" }).click();
  const result = page.getByRole("main", { name: "本次阅读已结束" });
  await expect(result).toBeVisible();
  await expect(result.locator("h1 canvas")).toBeVisible();
  for (const width of [1440, 390]) {
    await page.setViewportSize({ width, height: 900 });
    const art = await result.locator(".completion-next").evaluate((element) => {
      const cardStyle = getComputedStyle(element);
      const image = getComputedStyle(element, "::after");
      const available = element.clientHeight - parseFloat(cardStyle.paddingTop) - parseFloat(cardStyle.paddingBottom);
      return { height: parseFloat(image.height), available, source: image.backgroundImage };
    });
    expect(art.source).toContain("milestone-companion");
    expect(art.height).toBeGreaterThan(0);
    expect(art.height).toBeLessThanOrEqual(art.available + 1);
    expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBe(0);
    await expect(result.getByRole("button", { name: "阅读下一篇" })).toBeEnabled();
  }
  await page.emulateMedia({ reducedMotion: "reduce" });
  await expect(result.locator("h1 canvas")).toHaveCount(0);
  await expect(result.getByRole("heading", { name: "本次阅读已结束" })).toBeVisible();
});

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
    await expect(page.getByRole("heading", { name: "这篇文章有多难？" })).toBeVisible();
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
