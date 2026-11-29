"use client";

import { BookOpenText, CaretRight, X } from "@phosphor-icons/react";
import { useEffect, useRef, useState } from "react";

import {
  getLearningSkillDetail,
  getLearningSkillRecommendation,
  type LearningSkillDetail,
  type LearningSkillSummary,
} from "../../shared/api/learning-skills-api";
import { dismissModalFrom, Modal } from "../../shared/ui/modal";

function LearningSkillDetailSections({ detail }: { detail: LearningSkillDetail }) {
  return (
    <div className="learning-skill-detail">
      <section>
        <header>
          <span>01</span>
          <div>
            <small>自主完成</small>
            <h3>先按这个顺序做</h3>
          </div>
        </header>
        <ol className="learning-skill-steps">
          {detail.cognitive_steps.map((step) => (
            <li key={step}>{step}</li>
          ))}
        </ol>
      </section>

      <section>
        <header>
          <span>02</span>
          <div>
            <small>卡住再用</small>
            <h3>帮助会逐级增加</h3>
          </div>
        </header>
        <ol className="learning-skill-ladder">
          {detail.scaffold_ladder.map((step, index) => (
            <li key={step}>
              <span>H{index + 1}</span>
              {step}
            </li>
          ))}
        </ol>
      </section>

      <section>
        <header>
          <span>03</span>
          <div>
            <small>完成证据</small>
            <h3>本轮留下这些</h3>
          </div>
        </header>
        <ul className="learning-skill-artifacts">
          {detail.required_learner_artifacts.map((artifact) => (
            <li key={artifact}>{artifact}</li>
          ))}
        </ul>
      </section>

      <footer>
        <strong>边界</strong>
        <p>{detail.prohibited_actions.join("；")}</p>
      </footer>
    </div>
  );
}

export function LearningSkillGuide({ taskId }: { taskId: string }) {
  const [summary, setSummary] = useState<LearningSkillSummary | null>(null);
  const [detail, setDetail] = useState<LearningSkillDetail | null>(null);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [detailError, setDetailError] = useState(false);
  const [open, setOpen] = useState(false);
  const triggerRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    let active = true;
    void getLearningSkillRecommendation(taskId)
      .then((result) => {
        if (active) setSummary(result);
      })
      .catch(() => {
        // Skill guidance is fail-open and must never block the learner's task.
        if (active) setSummary(null);
      });
    return () => {
      active = false;
    };
  }, [taskId]);

  if (!summary) return null;

  async function loadDetail() {
    const currentSummary = summary;
    if (!currentSummary) return;
    if (detail || loadingDetail) return;
    setDetailError(false);
    setLoadingDetail(true);
    try {
      setDetail(await getLearningSkillDetail(currentSummary));
    } catch {
      setDetailError(true);
    } finally {
      setLoadingDetail(false);
    }
  }

  function openGuide() {
    triggerRef.current?.focus({ preventScroll: true });
    setOpen(true);
    void loadDetail();
  }

  return (
    <div className="learning-skill-guide">
      <button
        ref={triggerRef}
        type="button"
        className="learning-skill-trigger"
        aria-expanded={open}
        aria-haspopup="dialog"
        aria-controls="learning-skill-drawer"
        onClick={openGuide}
      >
        <span className="learning-skill-trigger-icon" aria-hidden="true">
          <BookOpenText size={18} weight="duotone" />
        </span>
        <span className="learning-skill-trigger-copy">
          <small>思考方法</small>
          <strong>{summary.name}</strong>
        </span>
        <CaretRight className="learning-skill-trigger-caret" size={15} aria-hidden="true" />
      </button>

      {open ? (
        <Modal
          id="learning-skill-drawer"
          className="learning-skill-drawer"
          aria-labelledby="learning-skill-title"
          aria-describedby="learning-skill-purpose"
          onDismiss={() => setOpen(false)}
        >
          <header className="learning-skill-drawer-header">
            <div>
              <p>本轮思考方法</p>
            </div>
            <button
              type="button"
              data-ui-anchor="modal-close"
              onClick={(event) => dismissModalFrom(event.currentTarget)}
            >
              <X size={18} aria-hidden="true" />
              <span className="sr-only">关闭思考方法</span>
            </button>
          </header>

          <div className="learning-skill-drawer-body">
            <section className="learning-skill-intro">
              <span className="learning-skill-intro-icon" aria-hidden="true">
                <BookOpenText size={22} weight="duotone" />
              </span>
              <div>
                <h1 id="learning-skill-title">{summary.name}</h1>
                <p id="learning-skill-purpose">{summary.learner_facing_purpose}</p>
              </div>
            </section>

            {loadingDetail ? (
              <div className="learning-skill-loading" role="status">
                <span />
                <span />
                <span />
                <small>正在准备本轮步骤…</small>
              </div>
            ) : null}

            {detailError ? (
              <div className="learning-skill-error" role="alert">
                <p>具体步骤暂时没有加载出来，不影响继续完成当前任务。</p>
                <button type="button" onClick={() => void loadDetail()}>
                  再试一次
                </button>
              </div>
            ) : null}

            {detail ? <LearningSkillDetailSections detail={detail} /> : null}
          </div>
        </Modal>
      ) : null}
    </div>
  );
}
