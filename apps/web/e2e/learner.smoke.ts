import { expect, test, type Locator, type Page } from "@playwright/test";
import { createServer } from "node:http";

import type { PersonalizedTrainingMaterial } from "../src/shared/api/api";
import type { AnnotationAnalysisView } from "../src/shared/api/contracts";

interface IntensiveTiming {
  firstReadableMs: number | null;
  settledMs: number;
  action: string;
}

type StreamWindow = Window & {
  intensiveStream?: Promise<string>;
  intensiveTiming?: Promise<IntensiveTiming>;
};
const intensiveRequest = "**/api/learner/v1/tasks/*/annotations/analyze";
const elapsedSeconds = /^PT\d+(?:\.\d+)?S$/;

const articleTitle = "A Shared Garden";
const paragraphs = [
  "The town started a shared garden on an empty piece of public land.",
  "Although the soil was poor, volunteers improved it over several seasons.",
  "The garden now gives neighbors a reason to spend time outdoors together.",
];

function waitForPost(page: Page, path: string) {
  return page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      new URL(response.url()).pathname === `/api/learner${path}`,
  );
}

async function signInAsGuest(page: Page) {
  const home = await page.goto("/", { waitUntil: "domcontentloaded" });
  expect(home?.status()).toBe(200);
  const login = waitForPost(page, "/v1/auth/guest-login");
  await page.getByRole("button", { name: "没有邀请码？先以游客身份体验" }).click();
  expect((await login).status()).toBe(201);
}

test("recent reading aligns with the materials header and list at each breakpoint", async ({ page }) => {
  await page.route("**/v1/training-history?*", (route) => route.fulfill({ json: {
    items: [{
      workflow_run_id: "history_alignment", run_version: 3, completed_at: "2026-11-27T12:42:00Z",
      material_title: articleTitle, matched_content_version_id: null, difficulty_rating: null,
      completed_task_count: 0, supported_task_count: 0,
    }],
    page: 1, page_size: 5, total_items: 1, total_pages: 1,
    summary: { completed_sessions: 1, independent_sessions: 0, completed_tasks: 0, supported_tasks: 0, completed_last_7_days: 1 },
  } }));
  await signInAsGuest(page);
  const history = page.getByRole("region", { name: "最近阅读" });
  const materials = page.getByRole("region", { name: "阅读材料" });
  await expect(history.getByRole("heading", { name: articleTitle })).toBeVisible();
  const list = history.locator(".history-list");
  for (const width of [1440, 901, 900, 390]) {
    await page.setViewportSize({ width, height: 900 });
    const [upperTitle, lowerTitle, upperBody, lowerBody] = await Promise.all([
      materials.getByRole("heading", { name: "阅读材料", exact: true }),
      history.getByRole("heading", { name: "最近阅读", exact: true }),
      materials.locator(".training-queue-heading"),
      list,
    ].map((element) => element.boundingBox()));
    if (!upperTitle || !lowerTitle || !upperBody || !lowerBody) throw new Error("Missing reading sections");
    expect(lowerTitle.x).toBeCloseTo(upperTitle.x, 0);
    expect(lowerBody.x).toBeCloseTo(upperBody.x, 0);
    expect(lowerBody.width).toBeCloseTo(upperBody.width, 0);
    await expect(list).toHaveCSS("border-width", "0px");
    await expect(list).toHaveCSS("box-shadow", "none");
  }
});

test("the themed preference picker supports keyboard selection and shows only supplemental help", async ({ page }) => {
  await signInAsGuest(page);
  await page.getByRole("button", { name: "偏好设置" }).click();
  const density = page.getByRole("combobox", { name: "页面留白" });
  await density.hover();
  await expect(page.getByRole("tooltip").filter({ hasText: "调整正文行距与信息密度，可即时预览。" })).toBeVisible();
  const picker = page.getByRole("combobox", { name: "选中原文时的提示" });
  await expect(picker).toHaveAccessibleDescription("");
  await picker.hover();
  await picker.focus();
  await expect(page.getByRole("tooltip")).toHaveCount(0);
  await picker.click();
  const menu = page.getByRole("listbox", { name: "选中原文时的提示" });
  await expect(menu).toBeVisible();
  await expect(menu.getByRole("option", { selected: true })).toHaveText("点击后查看");
  await expect(picker).toBeFocused();
  await page.keyboard.press("End");
  await page.keyboard.press("Enter");
  await expect(menu).toBeHidden();
  await expect(picker).toHaveText("只保留标记");
  await expect(picker).toBeFocused();
  await expect(page.getByRole("button", { name: "保存偏好" })).toBeEnabled();
  await picker.press("ArrowDown");
  await page.keyboard.press("Home");
  await page.keyboard.press("Escape");
  await expect(menu).toBeHidden();
  await expect(picker).toHaveText("只保留标记");
});

async function selectFirstWord(paragraph: Locator) {
  await paragraph.evaluate((element) => {
    const selection = window.getSelection();
    if (!selection) throw new Error("Text selection is unavailable");
    selection.collapse(element, 0);
    selection.modify("extend", "forward", "word");
    element.dispatchEvent(new MouseEvent("mouseup", { bubbles: true }));
  });
}

async function beginIntensiveReading(page: Page) {
  await signInAsGuest(page);
  await page.getByRole("button", { name: "开始阅读", exact: true }).click();
  await page.getByRole("button", { name: "进入标注模式" }).click();
}

async function prepareIntensiveAttempt(page: Page, translation: string, sentenceIndex = 0) {
  const paragraph = page.locator(".annotation-reading-flow p[data-paragraph-id]").first();
  await paragraph.evaluate((element, index) => {
    const selection = window.getSelection();
    if (!selection) throw new Error("Text selection is unavailable");
    const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
    const sentences = (element.textContent ?? "").match(/[^.!?]+[.!?]/g) ?? [];
    const sentence = sentences[index]?.trimStart();
    if (!sentence) throw new Error("Benchmark sentence is unavailable");
    let offset = (element.textContent ?? "").indexOf(sentence);
    while (walker.nextNode()) {
      const node = walker.currentNode;
      const length = node.textContent?.length ?? 0;
      if (offset < length) {
        selection.collapse(node, offset);
        selection.modify("extend", "forward", "word");
        element.dispatchEvent(new MouseEvent("mouseup", { bubbles: true }));
        return;
      }
      offset -= length;
    }
    throw new Error("Benchmark sentence selection is unavailable");
  }, sentenceIndex);
  await page.getByRole("group", { name: "选区语义工具" })
    .getByRole("button", { name: "整句精读" }).click();
  await page.getByLabel("我的整句翻译").fill(translation);
  await selectFirstWord(page.locator("[data-intensive-sentence]"));
  await page.getByRole("toolbar", { name: "选择句子成分" })
    .getByRole("button", { name: "主语" }).click();
}

function parseAgentEvents(stream: string) {
  return stream.split("\n")
    .filter((line) => line.startsWith("data: "))
    .map((line) => JSON.parse(line.slice(6)));
}

function observeIntensiveStream(page: Page) {
  return page.addInitScript(() => {
    const fetchResponse = window.fetch.bind(window);
    window.fetch = async (request, options) => {
      const response = await fetchResponse(request, options);
      if (
        new URL(response.url).pathname.endsWith("/annotations/analyze") &&
        response.headers.get("content-type")?.startsWith("text/event-stream")
      ) {
        (window as StreamWindow).intensiveStream = response.clone().text();
      }
      return response;
    };
  });
}

test("guest opens progress and queues both kinds of reading material", async ({ page }) => {
  const navigation = page.getByRole("navigation", { name: "学习功能导航" });
  const queue = page.getByRole("region", { name: "阅读材料" });

  await test.step("Enter as a guest", async () => {
    await signInAsGuest(page);
    await expect(page.getByRole("heading", { name: "从一篇英文文章开始" })).toBeVisible();
  });

  await test.step("Open learning progress and return home", async () => {
    await expect(page.getByRole("heading", { name: /^(近 7 天阅读|阅读记录|辅助练习)$/ })).toHaveCount(0);
    await navigation.getByRole("button", { name: "学习进度" }).click();
    await expect(page.getByRole("heading", { name: "学习进度", exact: true })).toBeVisible();
    await expect(page.getByRole("region", { name: "阅读统计" })).toBeVisible();
    await navigation.getByRole("button", { name: "阅读首页" }).click();
    await expect(queue).toBeVisible();
  });

  await test.step("Open Obsidian setup from the AI action", async () => {
    const generate = queue.getByRole("button", { name: "由 AI 生成阅读材料" });
    await expect(queue.getByRole("button", { name: "去配置 Obsidian" })).toHaveCount(0);
    await generate.click();
    const prompt = page.getByRole("dialog", { name: "生成阅读材料" });
    await expect(prompt).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(prompt).toHaveCount(0);
    await expect(generate).toBeFocused();
    await generate.click();
    await prompt.getByRole("button", { name: "去配置 Obsidian" }).click();
    const setup = page.getByRole("dialog", { name: "连接你的知识库" });
    await expect(setup).toBeVisible();
    await setup.getByRole("button", { name: "关闭 Obsidian 配置" }).click();
  });

  await test.step("Request an AI-generated article after the plugin reports a connection", async () => {
    await page.route("**/v1/assets/obsidian-plugin-status", (route) => route.fulfill({
      json: { paired: true, connection_state: "active", synced_context_count: 0, last_synced_at: new Date().toISOString() },
    }));
    await navigation.getByRole("button", { name: "阅读首页" }).click();
    await queue.getByRole("button", { name: "由 AI 生成阅读材料" }).click();
    const options = page.getByRole("dialog", { name: "生成阅读材料" });
    await expect(options.getByLabel("练习目标（可选）")).toBeFocused();
    const submitted = waitForPost(page, "/v1/training-materials/personalized");
    await options.getByRole("button", { name: "开始生成" }).click();
    const response = await submitted;
    expect(response.status()).toBe(202);
    expect(response.request().postDataJSON()).toEqual({ goal: "巩固阅读理解", kinds: [] });
    const material = (await response.json()) as PersonalizedTrainingMaterial;
    expect(material).toMatchObject({
      source_kind: "agent_generated",
      source_context_count: 0,
      request_origin: "learner_generated",
    });
    await expect(
      queue.getByRole("article").filter({ hasText: "AI 生成原文与训练内容" }),
    ).toBeVisible();
  });

  await test.step("Import an article and answer its pasted exercises", async () => {
    await queue.getByText("导入已有文章", { exact: true }).click();
    await queue.getByLabel("文章标题").fill(articleTitle);
    await queue.getByLabel("文章正文").fill(paragraphs.join("\n\n"));
    await queue.getByLabel("习题（可选）").fill(
      "21. Who worked in the garden? [A] Volunteers [B] Tourists 22. Where did it open? A. In town B. At sea",
    );
    await expect(queue.getByText("已识别 2 道习题。")).toBeVisible();
    await queue.getByText("预览排版").click();
    await expect(queue.getByText("Who worked in the garden?", { exact: true })).toBeVisible();
    const submitted = waitForPost(page, "/v1/training-materials/imported");
    await queue.getByRole("button", { name: "导入并加入训练队列" }).click();
    const response = await submitted;
    expect(response.status()).toBe(202);
    const material = (await response.json()) as PersonalizedTrainingMaterial;
    expect(material).toMatchObject({
      source_kind: "imported",
      request_origin: "learner_imported",
      title: articleTitle,
      status: "ready",
      imported_exercise_count: 2,
    });
    const card = queue.getByRole("article").filter({ hasText: "2 道习题" });
    await expect(card.getByRole("heading", { name: articleTitle })).toBeVisible();
    await card.getByRole("button", { name: "选择并开始" }).click();
    const exercises = page.getByRole("region", { name: "习题 · 2 道" });
    const firstQuestion = exercises.getByRole("group", { name: "21. Who worked in the garden?" });
    const secondQuestion = exercises.getByRole("group", { name: "22. Where did it open?" });
    const volunteers = firstQuestion.getByRole("radio", { name: /Volunteers/ });
    const tourists = firstQuestion.getByRole("radio", { name: /Tourists/ });
    const atSea = secondQuestion.getByRole("radio", { name: /At sea/ });
    await firstQuestion.getByText("Volunteers", { exact: true }).click();
    await expect(volunteers).toBeChecked();
    await volunteers.press("ArrowDown");
    await expect(tourists).toBeChecked();
    await expect(volunteers).not.toBeChecked();
    await secondQuestion.getByText("At sea", { exact: true }).click();
    await expect(tourists).toBeChecked();
    await expect(atSea).toBeChecked();

    await page.getByRole("tab", { name: "随时记" }).click();
    await expect(exercises).toHaveCount(0);
    await page.getByRole("tab", { name: "习题", exact: true }).click();
    await expect(tourists).toBeChecked();
    await expect(atSea).toBeChecked();

    await page.reload({ waitUntil: "domcontentloaded" });
    await page.getByRole("button", { name: "继续阅读", exact: true }).click();
    await expect(tourists).toBeChecked();
    await expect(atSea).toBeChecked();
    await expect(page.getByText("已作答 2 / 2 道")).toBeVisible();

    const completing = page.waitForResponse((reply) =>
      reply.request().method() === "POST" && /\/v1\/tasks\/[^/]+\/complete$/.test(reply.url()),
    );
    await page.getByRole("button", { name: "完成阅读" }).click();
    const completion = await completing;
    expect(completion.status()).toBe(200);
    expect(completion.request().postDataJSON()).toMatchObject({ imported_answers: { 21: "B", 22: "B" } });
    await page.getByText("查看本次作答").click();
    await expect(page.getByText("第 21 题 · B. Tourists")).toBeVisible();
    await expect(page.getByText("第 22 题 · B. At sea")).toBeVisible();
    await expect(page.getByRole("button", { name: "进入阅读回顾" })).toBeVisible();
  });
});

test("narrow layout opens the first article and keeps both reading panels reachable", async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 749 });
  await signInAsGuest(page);
  await expect(page.getByRole("heading", { name: "从一篇英文文章开始" })).toBeInViewport();
  const start = page.getByRole("button", { name: "开始阅读", exact: true });
  await expect(start).toBeInViewport();
  const started = waitForPost(page, "/v1/runs");
  await start.click();
  const response = await started;
  expect(response.status()).toBe(201);
  expect(response.request().postDataJSON()).toEqual({});
  expect(await response.json()).toMatchObject({ stage: "matched_reading" });
  await expect(page.getByRole("button", { name: "当前阅读", exact: true })).toBeVisible();

  const toTask = page.getByRole("link", { name: "前往本步任务" });
  await expect(toTask).toBeVisible();
  await toTask.press("Enter");
  await expect(page.locator("#reading-task")).toBeFocused();
  const toReading = page.getByRole("link", { name: "返回阅读材料" });
  await toReading.press("Enter");
  await expect(page.locator("#reading-passage")).toBeFocused();
  const viewportFit = await page.evaluate(() => {
    const overflow = document.documentElement.scrollWidth - window.innerWidth;
    const elements = Array.from(document.querySelectorAll<HTMLElement>("#learning-content *"))
      .filter((element) => element.getBoundingClientRect().right > window.innerWidth + 1)
      .slice(0, 8)
      .map((element) => element.className || element.tagName);
    return { overflow, elements };
  });
  expect(viewportFit).toEqual({ overflow: 0, elements: [] });
});

test("desktop pause and wrap-up preserve focus and distinguish early finishes", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await signInAsGuest(page);
  await page.getByRole("button", { name: "开始阅读", exact: true }).press("Enter");

  await page.getByRole("button", { name: "休息一下" }).press("Enter");
  const pausedHeading = page.getByRole("heading", { name: "训练已暂停" });
  await expect(pausedHeading).toBeFocused();
  await expect(pausedHeading).toBeInViewport();
  await page.getByRole("button", { name: "准备好后继续" }).press("Enter");
  await expect(page.locator("#reading-passage")).toBeFocused();

  await page.getByRole("button", { name: "提前结束本步" }).press("Enter");
  await page.getByRole("button", { name: "确认提前结束" }).press("Enter");
  await expect(page.getByRole("heading", { name: "本步已提前结束" })).toBeFocused();
  await page.getByRole("button", { name: "进入阅读回顾" }).press("Enter");

  const gains = page.getByRole("region", { name: "本次作答" });
  await expect(gains.getByText("0 项", { exact: true })).toBeVisible();
  await expect(gains.getByText("1 项提前结束")).toBeVisible();
  await expect(gains.getByText("本次没有完整作答")).toBeVisible();

  let completionRequests = 0;
  let readFailed = false;
  await page.route("**/api/learner/v1/runs/*/complete", async (route) => {
    completionRequests += 1;
    if (completionRequests === 1) {
      await route.fulfill({ status: 503, json: { code: "TEMPORARY_UNAVAILABLE" } });
    } else {
      await route.continue();
    }
  });
  await page.route("**/api/learner/v1/runs/*/workspace", async (route) => {
    if (completionRequests === 2 && !readFailed) {
      readFailed = true;
      await route.fulfill({ status: 503, json: { code: "TEMPORARY_UNAVAILABLE" } });
    } else {
      await route.continue();
    }
  });
  await page.getByRole("button", { name: "跳过评价并完成训练" }).press("Enter");
  const error = page.locator(".wrapup-footer").getByRole("alert");
  await expect(error).toContainText("收尾暂未完成");
  const retry = page.getByRole("button", { name: "重试完成训练" });
  await expect(retry).toBeFocused();
  await retry.press("Enter");
  await expect(error).toContainText("训练已收尾，暂时无法读取结果");
  const reload = page.getByRole("button", { name: "重新读取结果" });
  await expect(reload).toBeFocused();
  await reload.press("Enter");
  await expect(page.getByRole("heading", { name: "本次阅读已结束" })).toBeVisible();
  await expect(page.getByText("已保存阅读记录。本次没有完整作答。")).toBeVisible();
  expect(completionRequests).toBe(2);
});

test("selection tools dismiss on an outside click and reopen for the next passage", async ({ page }) => {
  await beginIntensiveReading(page);
  const paragraphs = page.locator(".annotation-reading-flow p[data-paragraph-id]");
  const tools = page.getByRole("group", { name: "选区语义工具" });
  await selectFirstWord(paragraphs.first());
  await expect(tools).toBeVisible();
  await expect(paragraphs.first()).toHaveAttribute("data-annotation-draft", "");

  await paragraphs.last().click();
  await expect(tools).toHaveCount(0);
  await expect(page.locator("p[data-annotation-draft]")).toHaveCount(0);
  await expect(page.locator(".margin-trace-draft:visible")).toHaveCount(0);

  await selectFirstWord(paragraphs.nth(1));
  await tools.getByRole("button", { name: "整句精读" }).click();
  await expect(page.getByLabel("我的整句翻译")).toBeVisible();
});

test("saved annotation lookup follows card hover and keyboard focus", async ({ page }) => {
  await beginIntensiveReading(page);
  await selectFirstWord(page.locator(".annotation-reading-flow p[data-paragraph-id]").first());
  await page.getByRole("group", { name: "选区语义工具" }).getByRole("button", { name: "好表达" }).click();
  const explanation = "这个表达可以用在我的写作中。";
  await page.locator(".annotation-composer textarea").fill(explanation);
  await page.getByRole("button", { name: "保存语义标注" }).click();
  await page.getByRole("button", { name: "关闭标注编辑" }).click();

  const card = page.locator(".annotation-reading-row .margin-trace-annotation").filter({ hasText: explanation });
  const lookup = card.getByRole("button", { name: "在标注中查看" });
  await page.mouse.move(0, 0);
  await expect(lookup).toHaveCSS("opacity", "0");
  await card.getByText(explanation).hover();
  await expect(lookup).toHaveCSS("opacity", "1");
  await lookup.hover();
  await expect(lookup).toHaveCSS("opacity", "1");
  await card.getByText(explanation).click();
  await page.mouse.move(0, 0);
  await expect(lookup).toHaveCSS("opacity", "0");

  await page.keyboard.press("Tab");
  await expect(lookup).toBeFocused();
  await expect(lookup).toHaveCSS("opacity", "1");
  await page.keyboard.press("Enter");
  await expect(page.locator(".saved-annotation-detail")).toContainText(explanation);
});

test("intensive reading renders analysis from the live AG-UI stream", async ({ page }) => {
  test.setTimeout(120_000);

  await test.step("Open the first article", async () => {
    await observeIntensiveStream(page);
    await beginIntensiveReading(page);
  });

  await test.step("Submit a translation and a sentence-component mark", async () => {
    const paragraph = page.locator(".annotation-reading-flow p[data-paragraph-id]").first();
    await selectFirstWord(paragraph);
    await expect(paragraph).toHaveAttribute("data-annotation-draft", "");
    await expect.poll(() => paragraph.evaluate((element) => {
      let hasRanges = false;
      CSS.highlights.get("pigfive-annotation-draft")?.forEach(() => {
        hasRanges = true;
      });
      const style = getComputedStyle(element, "::highlight(pigfive-annotation-draft)");
      return { hasRanges, underline: style.textDecorationLine };
    })).toEqual({ hasRanges: true, underline: "underline" });
    await page
      .getByRole("group", { name: "选区语义工具" })
      .getByRole("button", { name: "整句精读" })
      .click();
    await page.getByLabel("我的整句翻译").fill("我尝试按主谓关系翻译这句话，先判断谁在做这个动作。");
    await selectFirstWord(page.locator("[data-intensive-sentence]"));
    await page
      .getByRole("toolbar", { name: "选择句子成分" })
      .getByRole("button", { name: "主语" })
      .click();

    const streamed = page.waitForResponse(
      (response) =>
        response.request().method() === "POST" &&
        /^\/api\/learner\/v1\/tasks\/[^/]+\/annotations\/analyze$/.test(
          new URL(response.url()).pathname,
        ),
    );
    await page.getByRole("button", { name: "查看识别内容" }).click();
    const response = await streamed;
    expect(response.headers()["content-type"]).toContain("text/event-stream");
    await expect(page.getByRole("region", { name: "识别结果" })).toBeVisible();
    const stream = (await page.evaluate(() => (window as StreamWindow).intensiveStream)) ?? "";
    const events = parseAgentEvents(stream);
    expect(events[0]).toEqual(expect.objectContaining({ type: "RUN_STARTED" }));
    expect(events.at(-1)).toEqual(expect.objectContaining({ type: "RUN_FINISHED" }));
    const surface = events.find((event) => event.name === "binnagent.a2ui.surface");
    if (surface) {
      expect(surface).toEqual(expect.objectContaining({
        type: "CUSTOM",
        name: "binnagent.a2ui.surface",
        value: {
          version: "1.0",
          createSurface: expect.objectContaining({
            components: expect.arrayContaining([
              expect.objectContaining({ component: "translation_review" }),
            ]),
          }),
        },
      }));
    } else {
      expect(events).toContainEqual(expect.objectContaining({
        type: "CUSTOM",
        name: "binnagent.intensive.module",
        value: expect.objectContaining({ module: "teaching", status: "ready" }),
      }));
    }
    const finalSnapshot = events.find((event) => event.type === "STATE_SNAPSHOT");
    expect(finalSnapshot).toBeDefined();
    const analysis = finalSnapshot.snapshot.result as AnnotationAnalysisView;
    const review = analysis.translation_review?.summary ?? analysis.translation;
    expect(review).toBeTruthy();
    const diagnosis = page.getByRole("region", { name: "翻译诊断" });
    await expect(diagnosis).toBeVisible();
    await expect(diagnosis).toContainText(review ?? "");
  });
});

test("a delayed intensive module leaves the ready translation readable across local retry", async ({ page }) => {
  const translation = "数字学习工具通常承诺减少学习中的阻力。";
  const diagnosis = "此处的 friction 指让学习变得费力的阻力。";
  let releaseTranslation: () => void = () => {};
  let releaseInitial: () => void = () => {};
  let releaseRetry: () => void = () => {};
  const pendingTranslation = new Promise<void>((resolve) => { releaseTranslation = resolve; });
  const initial = new Promise<void>((resolve) => { releaseInitial = resolve; });
  const retry = new Promise<void>((resolve) => { releaseRetry = resolve; });
  const requests: { delivery: string; span: unknown; learner_translation: string }[] = [];
  const server = createServer(async (request, response) => {
    request.setEncoding("utf8");
    let body = "";
    for await (const chunk of request) body += chunk;
    const input = JSON.parse(body);
    requests.push(input);
    const threadId = request.url?.split("/").at(-3);
    const runId = "browser-durable-run";
    const write = (event: object) => response.write(`data: ${JSON.stringify(event)}\n\n`);
    const writeModule = (module: string, status: string, result?: object) => write({
      type: "CUSTOM",
      name: "binnagent.intensive.module",
      value: { run_id: runId, module, status, result },
    });
    response.writeHead(200, { "Content-Type": "text/event-stream", "Cache-Control": "no-cache" });
    write({ type: "RUN_STARTED", threadId, runId });
    const translated = {
      translation,
      translation_review: { summary: diagnosis, strengths: [], issues: [] },
    };
    if (requests.length === 1) {
      await pendingTranslation;
      writeModule("translation", "ready", translated);
      await initial;
      writeModule("components", "failed");
      write({ type: "RUN_ERROR", message: "成分划分暂未完成。", code: "TEMPORARY_UNAVAILABLE" });
    } else {
      await retry;
      const sentence: string = input.span.text_quote;
      const [subject = "", predicate = ""] = sentence.match(/[a-z]+/gi) ?? [];
      const predicateStart = sentence.indexOf(predicate, subject.length);
      const components = {
        sentence_components: [
          { role: "subject", start: 0, end: subject.length, text_quote: subject, explanation: "主语。" },
          { role: "predicate", start: predicateStart, end: predicateStart + predicate.length, text_quote: predicate, explanation: "谓语。" },
        ],
        grammar_structure: ["主语 + 谓语"],
        component_map_status: "complete",
        component_map_reason_codes: [],
      };
      writeModule("components", "ready", components);
      write({ type: "STATE_SNAPSHOT", snapshot: { result: {
        analysis_id: "browser-analysis",
        analysis_status: "review_required",
        source: "model",
        selection_scope: "sentence_or_paragraph",
        focus: "syntax",
        ...translated,
        ...components,
      } } });
      write({ type: "RUN_FINISHED", threadId, runId });
    }
    response.end();
  });

  try {
    await new Promise<void>((resolve, reject) => {
      server.once("error", reject);
      server.listen(0, "127.0.0.1", resolve);
    });
    const address = server.address();
    if (!address || typeof address === "string") throw new Error("Missing fixture port");
    await page.route(intensiveRequest, (route) => {
      const path = new URL(route.request().url()).pathname;
      return route.continue({ url: `http://127.0.0.1:${address.port}${path}` });
    });
    await beginIntensiveReading(page);
    await prepareIntensiveAttempt(page, "这些工具会让学习更顺利。");

    const submit = page.getByRole("button", { name: "查看识别内容", exact: true });
    const translationModule = page.getByRole("region", { name: "翻译诊断" });
    const componentModule = page.getByRole("group", { name: "成分划分判断" });
    const teachingModule = page.getByRole("region", { name: "本轮教学策略" });
    const translationSkeleton = translationModule.locator(".ai-skeleton");
    const componentSkeleton = componentModule.locator(".ai-skeleton");
    const teachingSkeleton = teachingModule.locator(".ai-skeleton");
    await submit.click();
    await expect.poll(() => requests.length).toBe(1);
    await expect(translationSkeleton).toBeVisible();
    await expect(translationSkeleton).toHaveAttribute("aria-hidden", "true");
    await expect(componentSkeleton).toBeVisible();
    await expect(teachingSkeleton).toBeVisible();

    releaseTranslation();
    await expect(page.getByText(diagnosis, { exact: true })).toBeVisible();
    await expect(translationSkeleton).toHaveCount(0);
    await expect(componentSkeleton).toBeVisible();
    await expect(teachingSkeleton).toBeVisible();
    const translationTime = translationModule.locator("time");
    await expect(translationTime).toBeVisible();
    await expect(translationTime).toHaveAttribute("datetime", elapsedSeconds);
    const firstTranslationDuration = await translationTime.getAttribute("datetime");
    await expect(page.getByRole("button", { name: "正在识别" })).toBeFocused();
    await expect(page.getByRole("group", { name: "句子成分参考划分" })).toHaveCount(0);

    releaseInitial();
    const retryButton = page.getByRole("button", { name: "重试未完成项", exact: true });
    await expect(retryButton).toBeVisible();
    await expect(page.getByText(diagnosis, { exact: true })).toBeVisible();
    await expect(componentModule).toContainText("暂未完成，可以重试。");
    await expect(componentSkeleton).toHaveCount(0);
    await expect(teachingSkeleton).toHaveCount(0);
    await retryButton.click();
    await expect.poll(() => requests.length).toBe(2);
    await expect(page.getByText(diagnosis, { exact: true })).toBeVisible();
    await expect(translationSkeleton).toHaveCount(0);
    await expect(componentSkeleton).toBeVisible();
    await expect(teachingSkeleton).toBeVisible();
    expect(await translationTime.getAttribute("datetime")).toBe(firstTranslationDuration);

    releaseRetry();
    const componentTime = page.getByRole("group", { name: "句子成分参考划分" }).locator("time");
    await expect(componentTime).toBeVisible();
    await expect(componentTime).toHaveAttribute("datetime", elapsedSeconds);
    await expect(page.getByRole("button", { name: "识别完成", exact: true })).toBeVisible();
    await expect(page.locator("#reading-passage .ai-skeleton, #reading-task .ai-skeleton")).toHaveCount(0);
    const wholeTime = page.getByRole("region", { name: "识别结果" })
      .locator(".ai-elapsed").filter({ hasText: "整轮耗时" }).locator("time");
    await expect(wholeTime).toBeVisible();
    await expect(wholeTime).toHaveAttribute("datetime", elapsedSeconds);
    expect(await translationTime.getAttribute("datetime")).toBe(firstTranslationDuration);
    expect(requests).toHaveLength(2);
    expect(requests[0]).toMatchObject({ delivery: "modules", learner_translation: "这些工具会让学习更顺利。" });
    expect(requests[1]).toEqual(requests[0]);
  } finally {
    releaseTranslation();
    releaseInitial();
    releaseRetry();
    server.closeAllConnections();
    server.close();
  }
});

const benchmarkCases = [
  { id: "short", sentenceIndex: 0, translation: "数字学习工具经常承诺简化学习过程。" },
  { id: "multiple-clauses", sentenceIndex: 1, translation: "定义出现后读者才发现疑惑，打两个词可以写完一句话，几秒就能改好草稿。" },
  { id: "nested-clauses", sentenceIndex: 4, translation: "不过，当学习者偷偷练习这些操作时，辅助就变得不太有用。" },
] as const;

for (const input of benchmarkCases) {
  for (const mode of ["baseline", "modules"] as const) {
    test(`real-model intensive benchmark ${input.id} ${mode}`, async ({ page }) => {
      const benchmark = process.env.PIGFIVE_E2E_INTENSIVE_BENCHMARK;
      test.skip(benchmark !== "compare" && benchmark !== mode, "Opt-in real-model benchmark");
      test.setTimeout(360_000);

      await observeIntensiveStream(page);
      if (mode === "baseline") {
        await page.route(intensiveRequest, (route) => {
          const request = { ...route.request().postDataJSON(), delivery: undefined };
          return route.continue({ postData: JSON.stringify(request) });
        });
      }
      await beginIntensiveReading(page);
      await prepareIntensiveAttempt(page, input.translation, input.sentenceIndex);
      const usageBefore = await page.request.get("/api/learner/v1/usage");
      expect(usageBefore.ok()).toBe(true);
      const baselineUsage = await usageBefore.json();
      const submit = page.getByRole("button", { name: "查看识别内容", exact: true });
      await submit.evaluate((button) => {
        button.addEventListener("click", () => {
          const start = performance.now();
          let firstReadableMs: number | null = null;
          (window as StreamWindow).intensiveTiming = new Promise((resolve) => {
            const observer = new MutationObserver(() => {
              const elapsed = Math.round(performance.now() - start);
              const visible = Array.from(document.querySelectorAll<HTMLElement>(
                ".component-answer-sentence, .intensive-candidate-translation p, .translation-summary",
              )).some((item) => Boolean(item.textContent?.trim() && item.getClientRects().length > 0));
              if (visible) firstReadableMs ??= elapsed;
              const action = button.textContent?.trim() ?? "";
              if (["识别完成", "重新核对", "重试识别", "重试未完成项"].includes(action)) {
                observer.disconnect();
                resolve({ firstReadableMs, settledMs: elapsed, action });
              }
            });
            observer.observe(document.getElementById("learning-content") ?? document.body, {
              childList: true,
              subtree: true,
              characterData: true,
            });
          });
        }, { once: true });
      });
      const analyzeRequest = page.waitForRequest(intensiveRequest);
      await submit.click();
      const submitted = (await analyzeRequest).postDataJSON() as {
        span: { text_quote: string };
        delivery?: string;
      };
      if (mode === "modules") expect(submitted.delivery).toBe("modules");
      const timing = await page.evaluate(() => (window as StreamWindow).intensiveTiming);
      if (!timing) throw new Error("Missing intensive reading timings");
      const stream = (await page.evaluate(() => (window as StreamWindow).intensiveStream)) ?? "";
      const events = parseAgentEvents(stream);
      const final = events.find((event) => event.type === "STATE_SNAPSHOT")?.snapshot.result as
        | AnnotationAnalysisView
        | undefined;
      const usageAfter = await page.request.get("/api/learner/v1/usage");
      expect(usageAfter.ok()).toBe(true);
      const finalUsage = await usageAfter.json();
      const sentence = submitted.span.text_quote;
      const invalidTranslationAnchors = (final?.translation_review?.issues ?? []).filter(
        (issue) => !sentence.includes(issue.source_quote),
      ).length;
      const completed = events.some((event) => event.type === "RUN_FINISHED");
      const modules = events.filter((event) => event.name === "binnagent.intensive.module");
      const durations: Record<string, string | null> = {};
      if (mode === "modules") {
        const durationElements = {
          components: page.getByRole("group", { name: "句子成分参考划分" }).locator("time"),
          reference: page.getByRole("region", { name: "翻译诊断" }).locator(".intensive-candidate-translation time"),
          translation: page.getByRole("region", { name: "翻译诊断" }).locator(":scope > .ai-elapsed time"),
          teaching: page.getByRole("region", { name: "本轮教学策略" }).locator("time"),
          round: page.getByRole("region", { name: "识别结果" })
            .locator(".ai-elapsed").filter({ hasText: "整轮耗时" }).locator("time"),
        };
        for (const [name, element] of Object.entries(durationElements)) {
          durations[name] = await element.evaluateAll((nodes) => nodes[0]?.getAttribute("datetime") ?? null);
          if (name === "round" || modules.some((event) =>
            event.value.module === name && event.value.status === "ready"
          )) {
            await expect(element).toBeVisible();
            await expect(element).toHaveAttribute("datetime", elapsedSeconds);
          }
        }
      }
      console.log(`intensive-benchmark ${JSON.stringify({
        case: input.id,
        mode,
        sentenceLength: sentence.length,
        ...timing,
        completedMs: completed ? timing.settledMs : null,
        source: final?.source ?? null,
        componentMap: final?.component_map_status ?? null,
        components: final?.sentence_components?.map(({ role, text_quote }) => [role, text_quote]) ?? [],
        translationIssues: final?.translation_review?.issues.length ?? null,
        invalidTranslationAnchors,
        stages: modules.map((event) => [event.value.module, event.value.status, event.value.reason_code ?? null]),
        durations,
        inputTokens: finalUsage.input_tokens - baselineUsage.input_tokens,
        outputTokens: finalUsage.output_tokens - baselineUsage.output_tokens,
        costCny: Number(finalUsage.cost_cny) - Number(baselineUsage.cost_cny),
        failure: events.find((event) => event.type === "RUN_ERROR")?.code ?? null,
      })}`);
      expect(sentence.length).toBeGreaterThan(0);
      expect(invalidTranslationAnchors).toBe(0);
      expect(modules.length > 0).toBe(mode === "modules");
      if (mode === "modules") {
        expect(completed).toBe(true);
        expect(timing.firstReadableMs).toBeLessThanOrEqual(timing.settledMs);
        if (input.id === "short") {
          expect(final?.component_map_status).toBe("complete");
          expect(final?.sentence_components).toContainEqual(expect.objectContaining({
            role: "predicate",
            text_quote: expect.stringMatching(/\bpromise\b/u),
          }));
          expect(final?.sentence_components).toContainEqual(expect.objectContaining({
            role: "subject",
            text_quote: "Digital learning tools",
          }));
        }
      }
    });
  }
}
