import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { AnnotationModeControls } from "./annotation-mode-controls";

describe("AnnotationModeControls", () => {
  afterEach(cleanup);

  it("expands the mode actions and preserves the existing exit action", () => {
    const onExit = vi.fn();
    render(<AnnotationModeControls onExit={onExit} />);

    const trigger = screen.getByRole("button", { name: "标注模式" });
    expect(trigger).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(trigger);
    expect(trigger).toHaveAttribute("aria-expanded", "true");

    fireEvent.click(screen.getByRole("button", { name: "退出标注模式" }));
    expect(onExit).toHaveBeenCalledOnce();
  });

  it("opens an accessible guide for all seven annotation categories", () => {
    const onExit = vi.fn();
    render(<AnnotationModeControls onExit={onExit} />);

    fireEvent.click(screen.getByRole("button", { name: "标注模式" }));
    fireEvent.click(screen.getByRole("button", { name: "标注帮助中心" }));

    const dialog = screen.getByRole("dialog", { name: "怎样选择标注？" });
    expect(dialog).toHaveAttribute("aria-modal", "true");
    expect(within(dialog).getAllByRole("article")).toHaveLength(7);
    expect(within(dialog).getByRole("heading", { name: "生词 / 短语" })).toBeVisible();
    expect(within(dialog).getByRole("heading", { name: "可迁移表达" })).toBeVisible();
    expect(within(dialog).getByRole("heading", { name: "读懂语言" })).toBeVisible();
    expect(within(dialog).getByRole("heading", { name: "看清论证" })).toBeVisible();
    expect(within(dialog).getAllByText("学习目的")).toHaveLength(7);
    expect(within(dialog).getAllByText("什么时候用")).toHaveLength(7);
    expect(within(dialog).getAllByText("例子")).toHaveLength(7);

    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(onExit).not.toHaveBeenCalled();
  });
});
