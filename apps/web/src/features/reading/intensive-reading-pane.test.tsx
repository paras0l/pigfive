import { act, cleanup, fireEvent, render, renderHook, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { AnnotationAnalysisView, LearnerTaskView } from "../../shared/api/contracts";
import { createSentenceMindMap, runAnnotationAnalysis } from "../../shared/api/task-api";
import {
  DEFAULT_COMPONENT_STYLES,
  invalidateIntensiveReadingProgress,
  type IntensiveReadingSession,
} from "./intensive-reading";
import { IntensiveReadingPane, IntensiveTemporaryTaskBody } from "./intensive-reading-pane";
import { useIntensiveReadingAgentActions } from "./intensive-reading-agent-actions";

vi.mock("../../shared/api/task-api", () => ({
  createSentenceMindMap: vi.fn(),
  runAnnotationAnalysis: vi.fn(),
}));

afterEach(cleanup);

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
  it("starts the mind map automatically and preserves the sentence notes on retry", async () => {
    const html = '<html><svg id="mindmap"></svg></html>';
    const convert = vi.mocked(createSentenceMindMap);
    const result = analysis();
    const notes = {
      original: "Readers examine evidence carefully.",
      reference_translation: result.translation,
      structure: [{
        label: "主句",
        text_quote: "Readers examine evidence",
        explanation: "读者是动作的发出者。",
        children: [{ label: "宾语", text_quote: "evidence", explanation: "证据是审查对象。", children: [] }],
      }],
      grammar_points: [],
    };
    // Older completed analyses get their notes from the conversion endpoint.
    const tool = "markdown_to_mindmap";
    convert.mockResolvedValueOnce({ notes, tool, status: "failed", html: null, elapsed_ms: 32, reason: "unavailable" })
      .mockResolvedValueOnce({ notes, tool, status: "ready", html, elapsed_ms: 38, reason: null });
    const completed = session({ phase: "review", analysis: result });
    render(
      <IntensiveReadingPane
        taskId="task_reading"
        session={completed}
        reducedMotion={false}
        onExit={vi.fn()}
        onMarksChange={vi.fn()}
        onStylesChange={vi.fn()}
        onFollowUp={vi.fn()}
      />,
    );
    expect(convert).toHaveBeenCalledWith("task_reading", "analysis_1", completed.sentence, expect.any(AbortSignal));
    expect(screen.getByText("正在转换…")).toBeVisible();
    const study = screen.getByRole("region", { name: "句子知识笔记和思维导图" });
    expect(study.parentElement).toHaveClass("intensive-left-analysis");
    const disclosure = (await within(study).findByText("句子知识笔记")).closest("details")!;
    const map = within(study).getByText("思维导图").closest("details")!;
    const conversion = within(study).getByRole("status");
    expect(within(conversion).getByText(tool)).toBeVisible();
    expect(within(conversion).getByText("转换失败")).toBeVisible();
    await act(async () => {
      disclosure.open = true;
      map.open = true;
      fireEvent(map, new Event("toggle"));
    });
    expect(within(disclosure).getByText("证据是审查对象。")).toBeVisible();
    const retry = await screen.findByRole("button", { name: "重试生成思维导图" });
    await act(async () => fireEvent.click(retry));
    const preview = await screen.findByTitle("句子知识笔记思维导图");
    expect(preview).toHaveAttribute("sandbox", "allow-scripts allow-downloads");
    expect(preview).toHaveAttribute("srcdoc", html);
    const fullscreenButton = within(study).getByRole("button", { name: "全屏查看" });
    expect(fullscreenButton).toBeVisible();
    expect(within(disclosure).getByText("证据是审查对象。")).toBeVisible();
    expect(within(conversion).getByText("转换完成")).toBeVisible();
    expect(convert).toHaveBeenCalledTimes(2);

    const viewer = preview.parentElement!;
    let fullscreenElement: HTMLElement | null = null;
    const changeFullscreen = (element: HTMLElement | null) => {
      fullscreenElement = element;
      viewer.dispatchEvent(new Event("fullscreenchange"));
    };
    const enterFullscreen = vi.fn(async () => changeFullscreen(viewer));
    const exitFullscreen = vi.fn(async () => changeFullscreen(null));
    Object.defineProperties(document, {
      fullscreenEnabled: { configurable: true, value: true },
      fullscreenElement: { configurable: true, get: () => fullscreenElement },
      exitFullscreen: { configurable: true, value: exitFullscreen },
    });
    Object.defineProperty(viewer, "requestFullscreen", { value: enterFullscreen });

    try {
      await act(async () => fireEvent.click(fullscreenButton));
      expect(enterFullscreen).toHaveBeenCalledOnce();
      expect(screen.getByTitle("句子知识笔记思维导图")).toBe(preview);

      const exitButton = within(study).getByRole("button", { name: "退出全屏" });
      await act(async () => fireEvent.click(exitButton));
      expect(exitFullscreen).toHaveBeenCalledOnce();
      expect(fullscreenButton).toHaveAccessibleName("全屏查看");
      expect(fullscreenButton).toHaveFocus();
    } finally {
      Reflect.deleteProperty(document, "fullscreenEnabled");
      Reflect.deleteProperty(document, "fullscreenElement");
      Reflect.deleteProperty(document, "exitFullscreen");
    }
  });

  it("fetches only the expanded detail and reuses the result after closing it", async () => {
    const result = analysis();
    let rejectFirst: (reason: Error) => void = () => { throw new Error("detail did not start"); };
    const onOpenDetail = vi.fn().mockImplementationOnce(() => new Promise((_, reject) => {
      rejectFirst = reject;
    })).mockResolvedValue(result);
    const initial: AnnotationAnalysisView = {
      ...result,
      grammar_points: [],
      intensive_details: { knowledge_cards: "deferred", grammar_points: "deferred" },
    };
    render(
      <IntensiveReadingPane
        session={session({ phase: "review", analysis: initial })}
        reducedMotion={false}
        onExit={vi.fn()}
        onMarksChange={vi.fn()}
        onStylesChange={vi.fn()}
        onFollowUp={vi.fn()}
        onOpenDetail={onOpenDetail}
      />,
    );
    const grammar = screen.getByText("句法详解");
    const disclosure = grammar.closest("details")!;
    expect(onOpenDetail).not.toHaveBeenCalled();
    expect(screen.getByText("知识卡片").closest("details")).not.toHaveAttribute("open");
    await act(async () => {
      disclosure.open = true;
      fireEvent(disclosure, new Event("toggle"));
    });
    expect(onOpenDetail).toHaveBeenCalledWith("analysis_1", "grammar_points", expect.any(AbortSignal));
    await act(async () => rejectFirst(new Error("unavailable")));
    const retry = screen.getByRole("button", { name: "重试句法详解" });
    retry.focus();
    await act(async () => fireEvent.click(retry));
    expect(disclosure.querySelector("summary")).toHaveFocus();
    expect(screen.getByText("本句的谓语动词。")).toBeVisible();
    disclosure.open = false;
    await waitFor(() => expect(disclosure).not.toHaveAttribute("open"));
    await act(async () => {
      disclosure.open = true;
      fireEvent(disclosure, new Event("toggle"));
    });
    expect(screen.getByText("本句的谓语动词。")).toBeVisible();
    expect(onOpenDetail).toHaveBeenCalledTimes(2);
  });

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

  it("shows ready modules before completion and preserves them when another module fails", () => {
    const learner = session({
      translation: "读者审查证据。",
      marks: [{ id: "m1", role: "subject", start: 0, end: 7, textQuote: "Readers" }],
    });
    const onAnalyze = vi.fn();
    const body = (current: IntensiveReadingSession) => (
      <>
        <IntensiveReadingPane
          session={current}
          reducedMotion={false}
          onExit={vi.fn()}
          onMarksChange={vi.fn()}
          onStylesChange={vi.fn()}
          onFollowUp={vi.fn()}
        />
        <IntensiveTemporaryTaskBody
          session={current}
          onTranslationChange={vi.fn()}
          onAnalyze={onAnalyze}
          onFollowUp={vi.fn()}
        />
      </>
    );
    const partial = {
      ...learner,
      phase: "analyzing",
      analysisProgress: {
        taskVersion: 1,
        runId: "run-1",
        modules: {
          translation: {
            run_id: "run-1",
            module: "translation",
            status: "ready",
            result: { translation: "读者仔细审查证据。" },
          },
        },
      },
    } satisfies IntensiveReadingSession;
    const { container, rerender } = render(body(learner));
    const pane = within(container);
    const control = pane.getByRole("button", { name: "查看识别内容" });
    control.focus();
    rerender(body(partial));
    expect(pane.getByText("读者仔细审查证据。")).toBeVisible();
    const result = pane.getByRole("region", { name: "识别结果" });
    expect(within(result).getByRole("status")).toHaveTextContent("翻译诊断已就绪");
    expect(pane.queryByRole("button", { name: "追问参考译文" })).toBeNull();
    expect(control).toHaveFocus();

    rerender(body({
      ...partial,
      phase: "attempt",
      analysisError: "本轮精读未全部完成。",
      analysisProgress: {
        ...partial.analysisProgress,
        modules: {
          ...partial.analysisProgress.modules,
          components: { run_id: "run-1", module: "components", status: "failed" },
        },
      },
    }));
    expect(pane.getByText("读者仔细审查证据。")).toBeVisible();
    expect(pane.getByRole("group", { name: "成分划分判断" }))
      .toHaveTextContent("暂未完成，可以重试。");
    expect(pane.getByRole("button", { name: "重试未完成项" })).toBe(control);
    expect(control).toHaveFocus();
    fireEvent.click(control);
    expect(onAnalyze).toHaveBeenCalledOnce();

    expect(invalidateIntensiveReadingProgress(partial, 1)).toBe(partial);
    rerender(body(invalidateIntensiveReadingProgress(partial, 2)));
    expect(pane.queryByText("读者仔细审查证据。")).toBeNull();
    expect(pane.getByRole("textbox", { name: "我的整句翻译" })).toHaveValue("读者审查证据。");
    expect(within(result).getByRole("status")).toHaveTextContent("任务已更新，请重新核对这句。");

    rerender(body({ ...learner, phase: "review", analysis: analysis() }));
    expect(pane.getByRole("button", { name: "识别完成" })).toBe(control);
    expect(pane.getByRole("button", { name: "追问参考译文" })).toBeVisible();
  });

  it("aborts an analysis after the same task version changes and discards its late result", async () => {
    let resolveAnalysis!: (value: { result: AnnotationAnalysisView }) => void;
    const settled = new Promise<{ result: AnnotationAnalysisView }>((resolve) => {
      resolveAnalysis = resolve;
    });
    const analyze = vi.mocked(runAnnotationAnalysis);
    analyze.mockReturnValueOnce(settled);
    const attempt = session({
      translation: "读者审查证据。",
      marks: [{ id: "m1", role: "subject", start: 0, end: 7, textQuote: "Readers" }],
    });
    const updateIntensiveSession = vi.fn();
    const completeIntensiveTask = vi.fn();
    const { result, rerender } = renderHook(
      ({ version }) => useIntensiveReadingAgentActions({
        task: { task_id: "task-1", current_content_version_id: "content-1", version } as LearnerTaskView,
        intensiveSessions: { [attempt.id]: attempt },
        updateIntensiveSession,
        completeIntensiveTask,
      }),
      { initialProps: { version: 1 } },
    );

    const pending = result.current.analyzeIntensiveReading(attempt.id);
    const signal = analyze.mock.lastCall?.[4];
    const receiveModule = analyze.mock.lastCall?.[5];
    expect(signal?.aborted).toBe(false);

    rerender({ version: 2 });
    expect(signal?.aborted).toBe(true);
    updateIntensiveSession.mockClear();
    await act(async () => {
      receiveModule?.({
        run_id: "previous-attempt",
        module: "translation",
        status: "ready",
        result: { translation: "旧反馈" },
      });
      resolveAnalysis({ result: analysis() });
      await pending;
    });
    expect(updateIntensiveSession).not.toHaveBeenCalled();
    expect(completeIntensiveTask).not.toHaveBeenCalled();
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

  it.each(["analyzing", "review"] as const)("explains omitted references during %s", (phase) => {
    render(
      <IntensiveReadingPane
        session={session({
          phase,
          translation: "读者仔细审查证据。",
          analysisProgress: phase === "analyzing" ? {
            taskVersion: 1,
            runId: "run-1",
            modules: {
              components: {
                run_id: "run-1",
                module: "components",
                status: "omitted",
                result: { sentence_components: [], component_map_status: "omitted" },
              },
            },
          } : undefined,
          analysis: phase === "review" ? {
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
          } : null,
        })}
        reducedMotion={false}
        onExit={vi.fn()}
        onMarksChange={vi.fn()}
        onStylesChange={vi.fn()}
        onFollowUp={vi.fn()}
      />,
    );

    expect(screen.queryByRole("group", { name: "句子成分参考划分" })).toBeNull();
    const omission = screen.getByRole("group", { name: "成分划分判断" });
    expect(within(omission).getByText("本轮暂无可靠的参考划分。你的标记仍可查看。")).toBeVisible();
  });

  it("shows the grammar point and its knowledge card together for grammar depth", () => {
    const onFollowUp = vi.fn();
    const { container } = render(
      <IntensiveReadingPane
        session={session({
          phase: "review",
          translation: "读者仔细审查证据。",
          analysis: {
            ...analysis(),
            grammar_points: [
              { text_quote: "Readers examine", explanation: "复数主语 Readers 搭配动词原形 examine。" },
            ],
            knowledge_cards: [
              {
                category: "grammar",
                title: "一般现在时的主谓一致",
                source_quote: "Readers examine",
                rule: "一般现在时中，复数主语搭配动词原形。",
                explanation: "Readers 指多位读者，所以谓语用 examine。",
                check_question: "如果只写一位读者，谓语应该怎样变化？",
              },
            ],
            collocations: [{ text_quote: "examine evidence", explanation: "指仔细审查证据。" }],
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
                  priority: 3,
                  reason_code: "grammar_rule_gap_detected",
                  artifact_refs: ["grammar_points"],
                },
                {
                  component: "knowledge_cards",
                  priority: 3,
                  reason_code: "knowledge_cards_selected",
                  artifact_refs: ["knowledge_cards"],
                },
                {
                  component: "self_check",
                  priority: 4,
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
    expect(pane.getByText("复数主语 Readers 搭配动词原形 examine。")).toBeVisible();
    expect(pane.getByRole("heading", { name: "知识卡片" })).toBeVisible();
    expect(pane.getByText("一般现在时的主谓一致")).toBeVisible();
    expect(pane.getByRole("heading", { name: "下一步自检" })).toBeVisible();
    expect(pane.queryByRole("heading", { name: "固定 / 常用搭配" })).toBeNull();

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

  it("can recheck an older omitted component map while keeping the existing translation", () => {
    const recheck = vi.fn();
    const result = {
      ...analysis(),
      component_map_status: "omitted" as const,
      component_map_reason_codes: ["clause_predicate_missing:0"],
    };
    const review = session({
      phase: "review",
      translation: "读者仔细审查证据。",
      marks: [{ id: "m1", role: "subject", start: 0, end: 7, textQuote: "Readers" }],
      analysis: result,
    });
    const props = { onAnalyze: recheck, onTranslationChange: vi.fn(), onFollowUp: vi.fn() };
    const { rerender } = render(<IntensiveTemporaryTaskBody session={review} {...props} />);
    fireEvent.click(screen.getByRole("button", { name: "重新核对成分" }));
    expect(recheck).toHaveBeenCalledOnce();
    expect(screen.getByRole("region", { name: "翻译诊断" })).toHaveTextContent(result.translation!);

    rerender(<IntensiveTemporaryTaskBody {...props} session={{
      ...review,
      analysis: { ...result, component_retry_available: false },
    }} />);
    expect(screen.queryByRole("button", { name: "重新核对成分" })).toBeNull();
  });

  it("offers a translation-only retry for a saved contradiction and shows the reference before the diagnosis", () => {
    const recheck = vi.fn();
    const learner = "非常复古";
    const reference = "因此，一个学生团队为每次小组展示制作了一份核对清单。";
    const attempted = session({
      phase: "review", translation: learner,
      marks: [{ id: "m1", role: "subject", start: 0, end: 7, textQuote: "Readers" }],
      analysis: {
        ...analysis(), translation: learner, translation_review: {
          summary: "译文的意思与原句无关。", strengths: [], issues: [{
            kind: "logic", source_quote: "created a checklist", learner_excerpt: null,
            explanation: "遗漏了做清单的动作。", suggestion: "先写出原句的动作。",
          }],
        },
      },
    });
    const props = { onAnalyze: recheck, onTranslationChange: vi.fn(), onFollowUp: vi.fn() };
    const { rerender } = render(<IntensiveTemporaryTaskBody session={attempted} {...props} />);
    expect(screen.getByDisplayValue(learner)).toBeVisible();
    expect(screen.queryByText("参考译文")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "重新核对译文" }));
    expect(recheck).toHaveBeenCalledOnce();

    rerender(<IntensiveTemporaryTaskBody {...props} session={{
      ...attempted, phase: "analyzing", analysisProgress: {
        runId: "run", taskVersion: 1, modules: { reference: {
          run_id: "run", module: "reference", status: "ready", result: { translation: reference },
        } },
      },
    }} />);
    const region = screen.getByRole("region", { name: "翻译诊断" });
    expect(within(region).getByText(reference)).toBeVisible();
    expect(region.querySelector(".ai-skeleton")).toBeVisible();
    expect(region).not.toHaveTextContent(learner);
  });

  it("shows translation review, knowledge cards and component comparison as follow-up entries", () => {
    const onFollowUp = vi.fn();
    const enrichedSession = session({
      phase: "review",
      translation: "读者审查证据。",
      marks: [{ id: "m1", role: "subject", start: 0, end: 7, textQuote: "Readers" }],
      analysis: {
        ...analysis(),
        translation_review: {
          summary: "学习者的译文已经抓住了主干，可以再补上 carefully 的意思。",
          strengths: ["已经找到了动作发出者。"],
          issues: [
            {
              kind: "omission",
              source_quote: "carefully",
              learner_excerpt: "审查",
              explanation: "学习者将 examine 译成了「审查」，可以再补出动作的方式。",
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
    expect(right.getByText("参考译文")).toBeVisible();
    expect(right.getByText("你的译文已经抓住了主干，可以再补上 carefully 的意思。")).toBeVisible();
    expect(right.getByText("你把 examine 译成了「审查」，可以再补出动作的方式。")).toBeVisible();
    expect(right.getByText("“carefully”")).toBeVisible();
    expect(right.getByText("你的表达：审查")).toBeVisible();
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
