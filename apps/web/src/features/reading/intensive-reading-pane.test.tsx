import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type { AnnotationAnalysisView } from "../../shared/api/contracts";
import { DEFAULT_COMPONENT_STYLES, type IntensiveReadingSession } from "./intensive-reading";
import { IntensiveReadingPane, IntensiveTemporaryTaskBody } from "./intensive-reading-pane";

function session(overrides: Partial<IntensiveReadingSession> = {}): IntensiveReadingSession {
  return {
    id: "intensive-reading:task:p1:0:32",
    taskItemId: "temporary-1",
    sentence: {
      paragraphId: "p1",
      start: 0,
      end: 32,
      textQuote: "Readers examine evidence carefully.",
      usedParagraphFallback: false,
    },
    paragraphNumber: 1,
    phase: "attempt",
    translation: "",
    marks: [],
    styles: { ...DEFAULT_COMPONENT_STYLES },
    analysis: null,
    analysisError: null,
    followUps: [],
    ...overrides,
  };
}

function analysis(): AnnotationAnalysisView {
  return {
    analysis_id: "analysis_1",
    analysis_status: "review_required",
    confidence: 0.8,
    provider_ref: "model:test",
    focus: "syntax",
    selection_scope: "sentence_or_paragraph",
    translation: "读者仔细审查证据。",
    vocabulary_note: null,
    learning_count: null,
    grammar_structure: [],
    sentence_components: [],
    component_map_status: "not_requested",
    component_map_reason_codes: [],
    grammar_points: [{ text_quote: "examine", explanation: "本句的谓语动词。" }],
    collocations: [],
    familiar_word_senses: [],
    diagnosis: "核对主干。",
    breakdown: ["找到谓语。"],
    next_check: "检查动作由谁发出。",
    source: "model",
    reason_code: "validated",
    boundary_note: "候选分析。",
  };
}

describe("intensive reading teaching gates", () => {
  it("lets translation and marking progress independently while gating recognition on both", () => {
    const { rerender } = render(
      <IntensiveTemporaryTaskBody
        session={session({ translation: "读者仔细审查证据。" })}
        onTranslationChange={vi.fn()}
        onAnalyze={vi.fn()}
        onFollowUp={vi.fn()}
      />,
    );

    expect(screen.queryByText("相关语法")).toBeNull();
    expect(screen.getByRole("button", { name: "查看识别内容" })).toBeDisabled();
    expect(screen.queryByRole("button", { name: "回到左侧整句精读" })).toBeNull();

    rerender(
      <IntensiveTemporaryTaskBody
        session={session({
          translation: "读者仔细审查证据。",
          marks: [
            {
              id: "m1",
              role: "subject",
              start: 0,
              end: 7,
              textQuote: "Readers",
            },
          ],
        })}
        onTranslationChange={vi.fn()}
        onAnalyze={vi.fn()}
        onFollowUp={vi.fn()}
      />,
    );
    expect(screen.getByRole("button", { name: "查看识别内容" })).toBeEnabled();
  });

  it("keeps the recognition button, result region and keyboard focus through retry", () => {
    const ready = session({
      translation: "读者仔细审查证据。",
      marks: [{ id: "m1", role: "subject", start: 0, end: 7, textQuote: "Readers" }],
    });
    const onAnalyze = vi.fn();
    const props = { onAnalyze, onTranslationChange: vi.fn(), onFollowUp: vi.fn() };
    const { container, rerender } = render(<IntensiveTemporaryTaskBody {...props} session={ready} />);
    const pane = within(container);
    const control = pane.getByRole("button", { name: "查看识别内容" });
    const result = pane.getByRole("region", { name: "识别结果" });

    expect(control.querySelector('[aria-hidden="true"]')).toBeNull();
    control.focus();
    fireEvent.click(control);
    rerender(<IntensiveTemporaryTaskBody {...props} session={{ ...ready, phase: "analyzing" }} />);
    expect(pane.getByRole("button", { name: "正在识别" })).toBe(control);
    expect(control).toHaveAttribute("aria-disabled", "true");
    expect(control).toHaveFocus();
    expect(control.querySelector('[aria-hidden="true"]')).toBeVisible();
    const status = within(result).getByRole("status");
    expect(status).toHaveTextContent("正在核对翻译和标记");
    fireEvent.click(control);
    expect(onAnalyze).toHaveBeenCalledOnce();

    rerender(
      <IntensiveTemporaryTaskBody {...props} session={{ ...ready, analysisError: "识别超时。" }} />,
    );
    expect(pane.getByRole("button", { name: "重试识别" })).toBe(control);
    expect(control).toHaveFocus();
    expect(control.querySelector('[aria-hidden="true"]')).toBeNull();
    expect(within(result).getByRole("status")).toBe(status);
    expect(status).toHaveTextContent("你的翻译和标记仍保留。");
    fireEvent.click(control);
    expect(onAnalyze).toHaveBeenCalledTimes(2);

    rerender(<IntensiveTemporaryTaskBody {...props} session={{ ...ready, phase: "analyzing" }} />);
    expect(control.querySelector('[aria-hidden="true"]')).toBeVisible();
    rerender(
      <IntensiveTemporaryTaskBody
        {...props}
        session={{ ...ready, phase: "review", analysis: analysis() }}
      />,
    );
    expect(pane.getByRole("button", { name: "识别完成" })).toBe(control);
    expect(control).toHaveFocus();
    expect(control.querySelector('[aria-hidden="true"]')).toBeNull();
    expect(pane.getByRole("region", { name: "识别结果" })).toBe(result);
    expect(status).toHaveTextContent("本句的翻译和标记已核对。");
    expect(within(result).getByRole("heading", { name: "翻译诊断" })).toBeVisible();
    expect(container.querySelectorAll("[data-feedback-highlight]")).toHaveLength(1);
    expect(within(result).getByRole("heading", { name: "识别结果" })).toHaveAttribute(
      "data-feedback-highlight",
    );
  });

  it("renders only non-empty relevant recognition categories in review", () => {
    render(
      <IntensiveReadingPane
        session={session({
          phase: "review",
          translation: "读者仔细审查证据。",
          analysis: analysis(),
        })}
        reducedMotion={false}
        onExit={vi.fn()}
        onMarksChange={vi.fn()}
        onStylesChange={vi.fn()}
        onFollowUp={vi.fn()}
      />,
    );

    expect(screen.getByRole("heading", { name: "相关语法" })).toBeVisible();
    expect(screen.queryByRole("heading", { name: "固定 / 常用搭配" })).toBeNull();
    expect(screen.queryByRole("heading", { name: "熟词生义" })).toBeNull();
  });

  it("never renders a component reference when the backend omits an incomplete map", () => {
    render(
      <IntensiveReadingPane
        session={session({
          phase: "review",
          translation: "读者仔细审查证据。",
          analysis: {
            ...analysis(),
            sentence_components: [
              {
                role: "subject",
                start: 0,
                end: 7,
                text_quote: "Readers",
                explanation: "只有主语的半截候选。",
              },
            ],
            component_map_status: "omitted",
            component_map_reason_codes: ["clause_predicate_missing:0"],
          },
        })}
        reducedMotion={false}
        onExit={vi.fn()}
        onMarksChange={vi.fn()}
        onStylesChange={vi.fn()}
        onFollowUp={vi.fn()}
      />,
    );

    expect(screen.queryByRole("group", { name: "句子成分参考划分" })).toBeNull();
    expect(screen.getByText(/参考划分未通过完整性校验/)).toBeVisible();
  });

  it("renders the selected teaching skill and only the planned component families", () => {
    const onFollowUp = vi.fn();
    const { container } = render(
      <IntensiveReadingPane
        session={session({
          phase: "review",
          translation: "读者仔细审查证据。",
          analysis: {
            ...analysis(),
            agent_plan: {
              protocol_version: "1.0.0",
              status: "resolved",
              skill_id: "reading.sentence_analysis.grammar_depth",
              skill_version: "1.0.0",
              family_id: "reading.sentence_analysis",
              variant_id: "grammar_depth",
              trigger_reason: "grammar_rule_gap_detected",
              steps: [],
              ui_components: [
                {
                  component: "compatible_insights",
                  priority: 1,
                  reason_code: "compatible_insights_selected",
                  artifact_refs: ["grammar_points"],
                },
                {
                  component: "self_check",
                  priority: 2,
                  reason_code: "scaffold_fades_to_self_check",
                  artifact_refs: ["next_check"],
                },
              ],
            },
          },
        })}
        reducedMotion={false}
        onExit={vi.fn()}
        onMarksChange={vi.fn()}
        onStylesChange={vi.fn()}
        onFollowUp={onFollowUp}
      />,
    );

    const pane = within(container);
    expect(pane.getByText("语法辨析优先")).toBeVisible();
    expect(pane.getByRole("heading", { name: "相关语法" })).toBeVisible();
    expect(pane.getByRole("heading", { name: "下一步自检" })).toBeVisible();
    expect(pane.queryByRole("heading", { name: "知识卡片" })).toBeNull();

    const selfCheckButton = pane.getByRole("button", {
      name: "开始下一步自检",
    });
    expect(selfCheckButton).toHaveTextContent("开始自检");
    fireEvent.click(selfCheckButton);
    const selfCheckInput = pane.getByLabelText("写下你的改写与语义判断");
    expect(selfCheckInput).toHaveFocus();
    fireEvent.change(selfCheckInput, {
      target: {
        value: "Carefully, readers examine evidence. 语义重心略有变化。",
      },
    });
    fireEvent.click(pane.getByRole("button", { name: "提交自检" }));
    expect(onFollowUp).toHaveBeenCalledWith(
      expect.objectContaining({
        kind: "self_check",
        content: "检查动作由谁发出。",
      }),
      "Carefully, readers examine evidence. 语义重心略有变化。",
    );
  });

  it("offers a sentence-level question entry beyond generated knowledge cards", () => {
    const onFollowUp = vi.fn();
    const { container } = render(
      <IntensiveReadingPane
        session={session({
          phase: "review",
          translation: "读者仔细审查证据。",
          analysis: analysis(),
        })}
        reducedMotion={false}
        onExit={vi.fn()}
        onMarksChange={vi.fn()}
        onStylesChange={vi.fn()}
        onFollowUp={onFollowUp}
      />,
    );

    const pane = within(container);
    fireEvent.click(pane.getByRole("button", { name: "问这句话的其他知识点" }));
    const input = pane.getByLabelText("输入你想了解的问题");
    expect(input).toHaveFocus();
    fireEvent.change(input, {
      target: { value: "carefully 放在句首有什么语气差别？" },
    });
    fireEvent.click(pane.getByRole("button", { name: "关闭" }));
    fireEvent.click(pane.getByRole("button", { name: "问这句话的其他知识点" }));
    expect(pane.getByLabelText("输入你想了解的问题")).toHaveValue("carefully 放在句首有什么语气差别？");
    fireEvent.click(pane.getByRole("button", { name: "发送追问" }));
    expect(onFollowUp).toHaveBeenCalledWith(
      expect.objectContaining({
        kind: "sentence",
        content: "Readers examine evidence carefully.",
      }),
      "carefully 放在句首有什么语气差别？",
    );
  });

  it("explains the public degradation reason when no anchored item is reliable", () => {
    render(
      <IntensiveReadingPane
        session={session({
          phase: "review",
          translation: "读者仔细审查证据。",
          analysis: {
            ...analysis(),
            grammar_points: [],
            source: "local_fallback",
          },
        })}
        reducedMotion={false}
        onExit={vi.fn()}
        onMarksChange={vi.fn()}
        onStylesChange={vi.fn()}
        onFollowUp={vi.fn()}
      />,
    );

    fireEvent.click(screen.getByText("为什么只显示这些内容？"));
    expect(screen.getByText("本地简要分析")).toBeVisible();
    expect(screen.getByText("候选分析。")).toBeVisible();
  });

  it("lets a stored fallback result call the intensive Agent again", () => {
    const onAnalyze = vi.fn();
    const result = session({
      phase: "review",
      translation: "读者仔细审查证据。",
      marks: [{ id: "m1", role: "subject", start: 0, end: 7, textQuote: "Readers" }],
      analysis: { ...analysis(), source: "local_fallback" },
    });
    const props = { onAnalyze, onTranslationChange: vi.fn(), onFollowUp: vi.fn() };
    const { container, rerender } = render(<IntensiveTemporaryTaskBody {...props} session={result} />);
    const pane = within(container);
    const previousReview = pane.getByRole("heading", { name: "翻译诊断" });
    const retry = pane.getByRole("button", { name: "重新核对" });

    retry.focus();
    fireEvent.click(retry);
    expect(onAnalyze).toHaveBeenCalledOnce();
    rerender(<IntensiveTemporaryTaskBody {...props} session={{ ...result, phase: "analyzing" }} />);
    expect(pane.getByRole("heading", { name: "翻译诊断" })).toBe(previousReview);
    expect(pane.getByRole("button", { name: "正在识别" })).toBe(retry);
    expect(retry).toHaveFocus();
  });

  it("makes an idempotently replayed analysis visible instead of silently doing nothing", () => {
    const { container } = render(
      <IntensiveTemporaryTaskBody
        session={session({
          phase: "review",
          translation: "读者仔细审查证据。",
          marks: [
            {
              id: "m1",
              role: "subject",
              start: 0,
              end: 7,
              textQuote: "Readers",
            },
          ],
          analysis: { ...analysis(), source: "local_fallback", replayed: true },
        })}
        onTranslationChange={vi.fn()}
        onAnalyze={vi.fn()}
        onFollowUp={vi.fn()}
      />,
    );

    const body = within(container);
    expect(body.getByText("已恢复上次结果")).toBeVisible();
    expect(body.getByText(/这次显示的是简要分析/)).toBeVisible();
    expect(body.getByText(/更新翻译或成分标记后，可以重新核对/)).toBeVisible();
    expect(body.queryByRole("button", { name: "重新核对" })).toBeNull();
  });

  it("shows translation review, knowledge cards and component comparison as follow-up entries", () => {
    const onFollowUp = vi.fn();
    const enrichedSession = session({
      phase: "review",
      translation: "读者仔细审查证据。",
      marks: [{ id: "m1", role: "subject", start: 0, end: 7, textQuote: "Readers" }],
      analysis: {
        ...analysis(),
        translation_review: {
          summary: "主干基本准确，但要保留 carefully 的方式含义。",
          strengths: ["已经找到了动作发出者。"],
          issues: [
            {
              kind: "omission",
              source_quote: "carefully",
              learner_excerpt: null,
              explanation: "译文遗漏了动作方式。",
              suggestion: "补出“仔细地”。",
            },
          ],
        },
        knowledge_cards: [
          {
            category: "grammar",
            title: "方式状语",
            source_quote: "carefully",
            rule: "副词可以修饰动作发生的方式。",
            explanation: "carefully 修饰 examine。",
            check_question: "carefully 回答了动作的哪个问题？",
          },
        ],
        sentence_components: [
          {
            role: "subject",
            start: 0,
            end: 7,
            text_quote: "Readers",
            explanation: "动作发出者。",
          },
          {
            role: "predicate",
            start: 8,
            end: 15,
            text_quote: "examine",
            explanation: "句子的有限谓语。",
          },
        ],
        component_map_status: "complete",
      },
    });
    const { getByTestId } = render(
      <>
        <div data-testid="left-intensive-pane">
          <IntensiveReadingPane
            session={enrichedSession}
            reducedMotion={false}
            onExit={vi.fn()}
            onMarksChange={vi.fn()}
            onStylesChange={vi.fn()}
            onFollowUp={onFollowUp}
          />
        </div>
        <div data-testid="right-temporary-task">
          <IntensiveTemporaryTaskBody
            session={enrichedSession}
            onTranslationChange={vi.fn()}
            onAnalyze={vi.fn()}
            onFollowUp={onFollowUp}
          />
        </div>
      </>,
    );

    const left = within(getByTestId("left-intensive-pane"));
    const right = within(getByTestId("right-temporary-task"));
    expect(right.getByRole("heading", { name: "翻译诊断" })).toBeVisible();
    expect(right.queryByText("你的翻译")).toBeNull();
    expect(right.getByText("候选译法")).toBeVisible();
    expect(right.queryByRole("heading", { name: "知识卡片" })).toBeNull();
    expect(right.queryByRole("group", { name: "句子成分参考划分" })).toBeNull();
    expect(left.getByRole("heading", { name: "知识卡片" })).toBeVisible();
    const componentReference = left.getByRole("group", {
      name: "句子成分参考划分",
    });
    expect(componentReference).toBeVisible();
    expect(componentReference.closest(".intensive-sentence-stage")).not.toBeNull();
    expect(left.queryByText("我的标记")).toBeNull();
    fireEvent.click(left.getByRole("button", { name: /主语：Readers，点击追问/ }));
    expect(onFollowUp).not.toHaveBeenCalled();
    expect(left.getByLabelText("围绕这处继续问")).toBeVisible();
    fireEvent.click(left.getByRole("button", { name: /方式状语/ }));
    fireEvent.change(left.getByLabelText("围绕这处继续问"), {
      target: { value: "它为什么修饰 examine？" },
    });
    fireEvent.click(left.getByRole("button", { name: "发送追问" }));
    expect(onFollowUp).toHaveBeenCalledWith(
      expect.objectContaining({ kind: "knowledge_card", label: "方式状语" }),
      "它为什么修饰 examine？",
    );
  });
});

describe("intensive reading component display configuration", () => {
  it("removes a mistaken component mark and can restart all marking", () => {
    const onMarksChange = vi.fn();
    const { container } = render(
      <IntensiveReadingPane
        session={session({
          phase: "review",
          translation: "读者仔细审查证据。",
          marks: [
            {
              id: "m1",
              role: "subject",
              start: 0,
              end: 7,
              textQuote: "Readers",
            },
            {
              id: "m2",
              role: "predicate",
              start: 8,
              end: 15,
              textQuote: "examine",
            },
          ],
          analysis: analysis(),
        })}
        reducedMotion={false}
        onExit={vi.fn()}
        onMarksChange={onMarksChange}
        onStylesChange={vi.fn()}
        onFollowUp={vi.fn()}
      />,
    );

    const pane = within(container);
    fireEvent.click(pane.getByRole("button", { name: "移除主语标记：Readers" }));
    expect(onMarksChange).toHaveBeenLastCalledWith([
      expect.objectContaining({ id: "m2", role: "predicate" }),
    ]);

    fireEvent.click(pane.getByRole("button", { name: "重新标记全部" }));
    expect(pane.getByRole("alertdialog")).toHaveTextContent("已写的整句翻译会保留");
    fireEvent.click(pane.getByRole("button", { name: "确认重新标记" }));
    expect(onMarksChange).toHaveBeenLastCalledWith([]);
  });

  it("asks before reassigning an occupied visual style", () => {
    const onStylesChange = vi.fn();
    const { container } = render(
      <IntensiveReadingPane
        session={session({
          phase: "attempt",
          translation: "读者仔细审查证据。",
        })}
        reducedMotion={false}
        onExit={vi.fn()}
        onMarksChange={vi.fn()}
        onStylesChange={onStylesChange}
        onFollowUp={vi.fn()}
      />,
    );

    const pane = within(container);
    const settingsButton = pane.getByRole("button", { name: "标记显示设置" });
    expect(settingsButton.closest("header")).toBeInTheDocument();
    fireEvent.click(settingsButton);
    expect(screen.getByRole("dialog", { name: "标记显示设置" })).toBeVisible();
    const subjectStyle = screen.getByRole("button", { name: "主语标记样式" });
    fireEvent.click(subjectStyle);
    fireEvent.click(screen.getByRole("option", { name: "双横线" }));
    expect(screen.getByRole("alertdialog")).toHaveTextContent("双横线当前用于宾语");
    expect(screen.getByRole("button", { name: "取消" })).toHaveFocus();
    fireEvent.click(screen.getByRole("button", { name: "确认替换" }));
    expect(onStylesChange).toHaveBeenCalledWith(
      expect.objectContaining({ subject: "double", object: "none" }),
    );
    expect(subjectStyle).toHaveFocus();
  });
});
