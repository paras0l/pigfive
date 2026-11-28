import { ANNOTATION_LABELS } from "./annotation-kind-guide";
import type { AnnotationAnalysisView, AnnotationView } from "../../shared/api/contracts";
import { AiElapsed } from "../../shared/ui/ai-elapsed";

interface SavedAnnotationsProps {
  annotations: AnnotationView[];
  paragraphIds?: string[];
  expanded: boolean;
  expandedAnnotationId: string | null;
  highlightedAnnotationId: string | null;
  onToggle: () => void;
  onToggleAnnotation: (annotationId: string) => void;
  onAnnotationHighlightEnd: (annotationId: string) => void;
}

export function SavedAnnotations({
  annotations,
  paragraphIds = [],
  expanded,
  expandedAnnotationId,
  highlightedAnnotationId,
  onToggle,
  onToggleAnnotation,
  onAnnotationHighlightEnd,
}: SavedAnnotationsProps) {
  return (
    <section className="saved-annotations" aria-labelledby="saved-annotations-title">
      <button
        type="button"
        className="saved-annotations-toggle"
        aria-expanded={expanded}
        aria-controls="saved-annotations-list"
        onClick={onToggle}
      >
        <span>
          <strong id="saved-annotations-title">已保存标记</strong>
          <small>
            {annotations.length > 0
              ? `${annotations.length} 条 · 原文中的痕迹也已保留`
              : "保存后会在原文和这里保留记录"}
          </small>
        </span>
        <span aria-hidden="true">{expanded ? "收起" : "查看"}</span>
      </button>
      {expanded ? (
        <div id="saved-annotations-list" className="saved-annotations-list">
          {annotations.length > 0 ? (
            annotations.map((annotation) => {
              const itemExpanded = expandedAnnotationId === annotation.annotation_id;
              const detailId = `saved-annotation-detail-${annotation.annotation_id}`;
              const paragraphIndex = paragraphIds.indexOf(annotation.span.paragraph_id);
              return (
                <article
                  key={annotation.annotation_id}
                  id={`saved-annotation-${annotation.annotation_id}`}
                  className={`saved-annotation-card annotation-kind-${annotation.kind}${itemExpanded ? " expanded" : ""}`}
                  data-feedback-highlight={
                    highlightedAnnotationId === annotation.annotation_id ? "" : undefined
                  }
                  onAnimationEnd={(event) => {
                    if (
                      event.target === event.currentTarget &&
                      event.animationName === "action-feedback-outline"
                    ) {
                      onAnnotationHighlightEnd(annotation.annotation_id);
                    }
                  }}
                >
                  <button
                    id={`saved-annotation-trigger-${annotation.annotation_id}`}
                    type="button"
                    className="saved-annotation-item-toggle"
                    aria-expanded={itemExpanded}
                    aria-controls={detailId}
                    onClick={() => onToggleAnnotation(annotation.annotation_id)}
                  >
                    <span className="saved-annotation-item-copy">
                      <span>
                        <strong>{ANNOTATION_LABELS[annotation.kind]}</strong>
                        <small>{paragraphIndex >= 0 ? `第 ${paragraphIndex + 1} 段` : "原文位置待确认"}</small>
                      </span>
                      <q lang="en">{annotation.span.text_quote}</q>
                    </span>
                    <span className="saved-annotation-item-status" aria-hidden="true">
                      {itemExpanded ? "−" : "+"}
                    </span>
                  </button>
                  {itemExpanded ? (
                    <div className="saved-annotation-detail" id={detailId}>
                      <section>
                        <span>你的说明</span>
                        <p>{annotation.user_explanation}</p>
                      </section>
                      {annotation.analysis ? (
                        <SavedAnnotationAnalysis analysis={annotation.analysis} />
                      ) : (
                        <p className="saved-annotation-no-analysis">
                          这条标注保存时没有附带 Agent 解释，目前只保留了你的说明。
                        </p>
                      )}
                    </div>
                  ) : null}
                </article>
              );
            })
          ) : (
            <p className="empty-annotations">还没有记录。选中原文，写下它的作用或你的卡点。</p>
          )}
        </div>
      ) : null}
    </section>
  );
}

function SavedAnnotationAnalysis({ analysis }: { analysis: AnnotationAnalysisView }) {
  return (
    <section className="saved-annotation-analysis" aria-label="Agent 具体解释">
      <header>
        <span>Agent 解释</span>
        <small>
          {analysis.source === "model"
            ? "模型分析"
            : analysis.source === "local_dictionary"
              ? "词典核验"
              : "保守降级"}
        </small>
        <AiElapsed milliseconds={analysis.elapsed_ms} />
      </header>
      {analysis.vocabulary_note ? <p>{analysis.vocabulary_note}</p> : null}
      {analysis.translation ? (
        <p>
          <strong>参考翻译：</strong>
          {analysis.translation}
        </p>
      ) : null}
      {analysis.grammar_structure.length > 0 ? (
        <div>
          <strong>结构拆解</strong>
          <ul>
            {analysis.grammar_structure.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </div>
      ) : null}
      <p>
        <strong>具体诊断：</strong>
        {analysis.diagnosis}
      </p>
      <ol>
        {analysis.breakdown.map((step) => (
          <li key={step}>{step}</li>
        ))}
      </ol>
      <p className="saved-annotation-next-check">
        <strong>下一步自查：</strong>
        {analysis.next_check}
      </p>
      <small>{analysis.boundary_note}</small>
    </section>
  );
}

export function ThinkingGuide() {
  return (
    <div id="thinking-guide" className="thinking-guide">
      <p className="guide-boundary">方法示例，不对应当前题目；不会给出当前答案。</p>

      <ol>
        <li>先问：题目问的是原因、结果、态度，还是两者关系？</li>
        <li>回原文找发生变化后的结果句，再用自己的话缩写。</li>
        <li>逐项排除：是否偷换对象、扩大范围，或加入原文没有的信息？</li>
      </ol>
      <p className="method-example">
        <strong>无关题目的方法示例：</strong>
        如果短文说“调整排队规则后，等待时间下降”，问题问规则的效果，就先抓“等待时间下降”，不要把“调整规则”本身当成效果。
      </p>
    </div>
  );
}
