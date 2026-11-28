import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import { StudyTopics } from "./study-topics";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("loads upon expansion and links the synthesized point to its source", async () => {
  const uri = "obsidian://open?vault=Study&file=Notes%2Fa.md";
  const fetchMock = vi.fn().mockResolvedValue(Response.json([{
    topic_key: "concession", title: "让步从句", summary_kind: "synthesis", source_count: 1,
    points: [{ text: "先定位主句", refs: ["r1"] }],
    sources: [{ ref: "r1", title: "第二次订正", quote: "Although it rained, we left.", uri }],
  }]));
  vi.stubGlobal("fetch", fetchMock);
  render(<StudyTopics />);
  expect(fetchMock).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText("笔记专题"));
  fireEvent.click(await screen.findByText("让步从句"));
  const cite = await screen.findByRole("link", { name: "[来源 1]" });
  const fragment = cite.getAttribute("href")!.slice(1);
  expect(document.getElementById(fragment)).toHaveTextContent("Although it rained");
  expect(screen.getByRole("link", { name: "第二次订正" })).toHaveAttribute("href", uri);
});

it("allows a failed read to retry and shows the empty state", async () => {
  vi.stubGlobal("fetch", vi.fn().mockRejectedValueOnce(new Error("offline")).mockResolvedValueOnce(Response.json([])));
  render(<StudyTopics />);
  fireEvent.click(screen.getByText("笔记专题"));
  fireEvent.click(await screen.findByRole("button", { name: "重试" }));
  expect(await screen.findByText("已授权笔记整理完成后，专题会出现在这里。")).toBeVisible();
});
