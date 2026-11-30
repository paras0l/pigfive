import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import { StudyTopics } from "./study-topics";
import type { ReviewExample, ReviewSchedule } from "./study-topic-types";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("switches the reading pane and links the synthesized point to its source", async () => {
  const uri = "obsidian://open?vault=Study&file=Notes%2Fa.md";
  const fetchMock = vi.fn().mockResolvedValue(Response.json([{
    topic_key: "vocabulary", title: "词汇与搭配", summary_kind: "extractive", points: [], sources: [],
    review_items: [{ key: "word:air", title: "air", kind: "word", examples: [] }],
  }, {
    topic_key: "concession", title: "让步从句", summary_kind: "synthesis", source_count: 1,
    points: [{ text: "先定位主句", refs: ["r1"] }],
    sources: [{ ref: "r1", title: "第二次订正", quote: "Although it rained, we left.", uri }],
  }]));
  vi.stubGlobal("fetch", fetchMock);
  render(<StudyTopics />);
  expect(screen.getByRole("heading", { name: "笔记复习", level: 1 })).toBeVisible();
  const categories = within(await screen.findByRole("navigation", { name: "专题目录" }));
  expect(categories.getByRole("button", { name: /词汇与搭配/ })).toHaveAttribute("aria-current", "true");
  const concession = categories.getByRole("button", { name: "让步从句" });
  fireEvent.click(concession);
  expect(concession).toHaveAttribute("aria-current", "true");
  expect(screen.getByRole("heading", { name: "让步从句" })).toHaveFocus();
  expect(screen.queryByRole("heading", { name: "air" })).toBeNull();
  fireEvent.click(screen.getByText("跨笔记小结"));
  const cite = await screen.findByRole("link", { name: "[来源 1]" });
  const fragment = cite.getAttribute("href")!.slice(1);
  fireEvent.click(cite);
  const sources = screen.getByRole("list", { name: "来源摘录" });
  expect(sources).toContainElement(document.getElementById(fragment));
  expect(sources).toHaveTextContent("Although it rained");
  expect(screen.getByRole("link", { name: "在 Obsidian 打开 第二次订正" })).toHaveAttribute("href", uri);
});

it("shows a study entry before synthesis and reveals its evidence on demand", async () => {
  const quote = "🌱 The concentration of carbon dioxide rose.";
  const uri = "obsidian://open?vault=Study&file=Notes%2Fword.md%23原文证据";
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json([{
    topic_key: "vocabulary", title: "词汇与搭配", summary_kind: "updating", points: [],
    sources: [{ ref: "r1", title: "词汇标注", heading: "原文证据", quote: "concentration", uri }],
    review_items: [{
      key: "word:concentration", title: "concentration", kind: "word",
      examples: [{
        quote, selection_start: 6, selection_end: 19, material_title: "Carbon dioxide",
        sense_reference: null, records: [{ label: "我的记录", text: "这里的意思是浓度" }], refs: ["r1"],
      }, {
        quote: "It requires concentration.", selection_start: 12, selection_end: 25,
        material_title: "Study habits", sense_reference: null, records: [], refs: ["r2"],
      }],
    }],
  }])));
  render(<StudyTopics />);
  await screen.findByRole("heading", { name: "词汇与搭配" });

  expect(screen.getByRole("heading", { name: "concentration" })).toBeVisible();
  expect(screen.getByText("这里的意思是浓度")).toBeVisible();
  const original = screen.getByText("原文 · Carbon dioxide").closest("figure")!;
  expect(within(original).getByText("concentration", { selector: "mark" })).toBeVisible();
  expect(screen.queryByText("专题正在更新", { exact: false })).toBeNull();
  expect(screen.getByRole("link", { name: /Obsidian/ })).not.toBeVisible();

  fireEvent.click(screen.getByText("查看来源"));
  expect(screen.getByRole("link", { name: "在 Obsidian 打开 词汇标注 · 原文证据" })).toHaveAttribute("href", uri);
  expect(screen.getByText("原文 · Study habits")).not.toBeVisible();
  fireEvent.click(screen.getByText("其他 1 个语境"));
  expect(screen.getByText("原文 · Study habits")).toBeVisible();
});

it("finds a term that starts on a later page", async () => {
  const terms = ["air", "bank", "coast", "demand", "field", "grain", "shelter"];
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json([{
    topic_key: "vocabulary", title: "练习包词义与搭配", summary_kind: "extractive", points: [], sources: [],
    review_items: terms.map((title) => ({ key: title, title, kind: "word", examples: [] })),
  }])));
  render(<StudyTopics />);
  await screen.findByRole("heading", { name: "练习包词义与搭配" });
  expect(screen.queryByRole("heading", { name: "shelter" })).toBeNull();

  fireEvent.change(screen.getByRole("searchbox", { name: "查找本专题条目" }), { target: { value: "shelter" } });
  expect(screen.getByRole("heading", { name: "shelter" })).toBeVisible();
  expect(screen.queryByRole("heading", { name: "air" })).toBeNull();
});

it("allows a failed read to retry and shows the empty state", async () => {
  vi.stubGlobal("fetch", vi.fn().mockRejectedValueOnce(new Error("offline")).mockResolvedValueOnce(Response.json([])));
  render(<StudyTopics />);
  fireEvent.click(await screen.findByRole("button", { name: "重试" }));
  expect(await screen.findByText("还没有同步可复习的笔记。")).toBeVisible();
});

it("reveals notes after recall, saves a rating, and queues practice from the same card", async () => {
  const review: ReviewSchedule = {
    card_id: "a".repeat(64), content_hash: "b".repeat(64), version: 0,
    state: "new", due_at: null, last_rating: null,
  };
  const example: ReviewExample = {
    quote: "The concentration of carbon dioxide rose.", selection_start: 4, selection_end: 17,
    material_title: "A Cooler Planet", sense_reference: null,
    records: [{ label: "我的记录", text: "这里的意思是浓度" }], refs: ["r1"], review,
  };
  const viewPractice = vi.fn();
  const fetchMock = vi.fn(async (url: string, options?: RequestInit) => {
    if (url.endsWith("/study-topics/review")) {
      example.review = { ...review, state: "scheduled", due_at: "2026-12-01T18:30:00Z", version: 1, last_rating: "remembered" };
      return Response.json(example.review);
    }
    if (url.endsWith("/personalized/study-card")) return Response.json({ material_id: "practice-123" });
    expect(options?.method).toBeUndefined();
    return Response.json([{
      topic_key: "vocabulary", title: "词汇", summary_kind: "updating", points: [],
      sources: [{ ref: "r1", title: "读后批注", quote: "这里的意思是浓度", uri: null }],
      review_items: [{ key: "word:concentration", title: "concentration", kind: "word", examples: [example] }],
    }]);
  });
  vi.stubGlobal("fetch", fetchMock);
  render(<StudyTopics onViewPractice={viewPractice} />);
  fireEvent.click(await screen.findByRole("button", { name: "开始复习" }));
  const dialog = within(screen.getByRole("dialog", { name: "笔记复习" }));
  expect(dialog.getByText("concentration", { selector: "mark" })).toBeVisible();
  expect(dialog.queryByText("这里的意思是浓度")).toBeNull();
  expect(dialog.getByRole("heading", { name: "concentration" })).toHaveFocus();
  fireEvent.click(dialog.getByRole("button", { name: "展开核对" }));
  expect(dialog.getByText("这里的意思是浓度", { selector: "dd" })).toBeVisible();
  expect(dialog.getByRole("heading", { name: "核对笔记" })).toHaveFocus();
  fireEvent.click(dialog.getByRole("button", { name: "想起来了" }));
  expect(await dialog.findByText(/已保存自评/)).toBeVisible();
  const rating = fetchMock.mock.calls.find(([url]) => url.endsWith("/study-topics/review"));
  expect(JSON.parse(String(rating?.[1]?.body))).toMatchObject({
    card_id: review.card_id, content_hash: review.content_hash, topic_key: "vocabulary", version: 0, rating: "remembered",
  });
  expect(fetchMock.mock.calls.some(([url]) => url.endsWith("/personalized/study-card"))).toBe(false);
  fireEvent.click(dialog.getByRole("button", { name: "用这张卡生成新阅读" }));
  fireEvent.click(await dialog.findByRole("button", { name: "查看任务" }));
  await waitFor(() => expect(viewPractice).toHaveBeenCalledWith("practice-123"));
  const practice = fetchMock.mock.calls.find(([url]) => url.endsWith("/personalized/study-card"));
  expect(JSON.parse(String(practice?.[1]?.body))).toMatchObject({
    card_id: review.card_id, content_hash: review.content_hash, topic_key: "vocabulary",
  });
  expect(screen.queryByRole("button", { name: "开始复习" })).toBeNull();
  expect(screen.getByText(/下一张在/)).toBeVisible();
});
