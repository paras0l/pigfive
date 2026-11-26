import { expect, test, type Locator, type Page } from "@playwright/test";

import type { PersonalizedTrainingMaterial } from "../src/shared/api/api";
import type { AnnotationAnalysisView } from "../src/shared/api/contracts";

type StreamWindow = Window & { intensiveStream?: Promise<string> };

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

async function selectFirstWord(paragraph: Locator) {
  await paragraph.evaluate((element) => {
    const selection = window.getSelection();
    if (!selection) throw new Error("Text selection is unavailable");
    selection.collapse(element, 0);
    selection.modify("extend", "forward", "word");
    element.dispatchEvent(new MouseEvent("mouseup", { bubbles: true }));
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
    await navigation.getByRole("button", { name: "学习进度" }).click();
    await expect(page.getByRole("heading", { name: "学习进度", exact: true })).toBeVisible();
    await navigation.getByRole("button", { name: "阅读首页" }).click();
    await expect(queue).toBeVisible();
  });

  await test.step("Request an AI-generated article without an Obsidian connection", async () => {
    const submitted = waitForPost(page, "/v1/training-materials/personalized");
    await queue.getByRole("button", { name: "由 AI 生成阅读材料" }).click();
    const response = await submitted;
    expect(response.status()).toBe(202);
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

  await test.step("Import and enqueue an existing article", async () => {
    await queue.getByText("导入已有文章", { exact: true }).click();
    await queue.getByLabel("文章标题").fill(articleTitle);
    await queue.getByLabel("文章正文").fill(paragraphs.join("\n\n"));
    const submitted = waitForPost(page, "/v1/training-materials/imported");
    await queue.getByRole("button", { name: "导入并加入训练队列" }).click();
    const response = await submitted;
    expect(response.status()).toBe(202);
    const material = (await response.json()) as PersonalizedTrainingMaterial;
    expect(material).toMatchObject({
      source_kind: "imported",
      request_origin: "learner_imported",
      title: articleTitle,
    });
    const card = queue.getByRole("article").filter({ hasText: "导入原文 · AI 生成训练内容" });
    await expect(card.getByRole("heading", { name: articleTitle })).toBeVisible();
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

test("intensive reading renders analysis from the live AG-UI and A2UI stream", async ({ page }) => {
  test.setTimeout(120_000);

  await test.step("Open the first article", async () => {
    await page.addInitScript(() => {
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
    await signInAsGuest(page);
    await page.getByRole("button", { name: "开始阅读", exact: true }).click();
    await expect(page.locator("#reading-passage")).toBeVisible();
  });

  await test.step("Submit a translation and a sentence-component mark", async () => {
    await page.getByRole("button", { name: "进入标注模式" }).click();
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
    const events = stream
      .split("\n")
      .filter((line) => line.startsWith("data: "))
      .map((line) => JSON.parse(line.slice(6)));
    expect(events).toEqual([
      expect.objectContaining({ type: "RUN_STARTED" }),
      expect.objectContaining({ type: "STATE_SNAPSHOT" }),
      expect.objectContaining({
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
      }),
      expect.objectContaining({ type: "RUN_FINISHED" }),
    ]);
    const analysis = events[1].snapshot.result as AnnotationAnalysisView;
    const review = analysis.translation_review?.summary ?? analysis.translation;
    expect(review).toBeTruthy();
    const diagnosis = page.getByRole("region", { name: "翻译诊断" });
    await expect(diagnosis).toBeVisible();
    await expect(diagnosis).toContainText(review ?? "");
  });
});
