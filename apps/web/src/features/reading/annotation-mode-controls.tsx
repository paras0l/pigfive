"use client";

import { useEffect, useRef, useState } from "react";
import { CaretDown, CaretUp, Question, SignOut, X } from "@phosphor-icons/react";

import { dismissModalFrom, Modal, openModalFrom } from "../../shared/ui/modal";

import { ANNOTATION_KIND_GROUPS, ANNOTATION_KIND_GUIDES } from "./annotation-kind-guide";

interface AnnotationModeControlsProps {
  onExit: () => void;
}

export function AnnotationModeControls({ onExit }: AnnotationModeControlsProps) {
  const [menuOpen, setMenuOpen] = useState(false);
  const [helpOpen, setHelpOpen] = useState(false);
  const triggerRef = useRef<HTMLButtonElement>(null);

  const closeHelp = () => {
    setHelpOpen(false);
    setMenuOpen(false);
    window.requestAnimationFrame(() => triggerRef.current?.focus({ preventScroll: true }));
  };

  useEffect(() => {
    if (!menuOpen || helpOpen) return;
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      event.preventDefault();
      event.stopPropagation();
      setMenuOpen(false);
      triggerRef.current?.focus();
    };
    document.addEventListener("keydown", handleKeyDown, true);
    return () => document.removeEventListener("keydown", handleKeyDown, true);
  }, [menuOpen, helpOpen]);

  return (
    <>
      <div className="annotation-mode-actions">
        <button
          id="annotation-mode-trigger"
          ref={triggerRef}
          type="button"
          className="annotation-mode-actions-trigger"
          aria-expanded={menuOpen}
          aria-controls={menuOpen ? "annotation-mode-action-menu" : undefined}
          onClick={() => setMenuOpen((current) => !current)}
        >
          标注模式
          {menuOpen ? (
            <CaretDown size={15} aria-hidden="true" />
          ) : (
            <CaretUp size={15} aria-hidden="true" />
          )}
        </button>
        {menuOpen ? (
          <div className="annotation-mode-action-menu" id="annotation-mode-action-menu">
            <button type="button" onClick={onExit}>
              <SignOut size={17} aria-hidden="true" />
              退出标注模式
            </button>
            <button
              type="button"
              aria-haspopup="dialog"
              onClick={(event) => openModalFrom(event.currentTarget, () => setHelpOpen(true))}
            >
              <Question size={17} aria-hidden="true" />
              标注帮助中心
            </button>
          </div>
        ) : null}
      </div>

      {helpOpen ? (
        <Modal
          className="annotation-help-dialog"
          aria-labelledby="annotation-help-title"
          aria-describedby="annotation-help-intro"
          dismissOnBackdrop
          onDismiss={closeHelp}
        >
          <header>
            <div>
              <p className="step-label">阅读标注使用指南</p>
              <h2 id="annotation-help-title">怎样选择标注？</h2>
            </div>
            <button
              type="button"
              data-ui-anchor="modal-close"
              aria-label="关闭标注帮助中心"
              onClick={(event) => dismissModalFrom(event.currentTarget)}
            >
              <X size={18} aria-hidden="true" />
            </button>
          </header>
          <p id="annotation-help-intro" className="annotation-help-intro">
            选这一次最能表达你阅读动作的一类；不必把文章标满。
          </p>
          <aside className="annotation-help-principles" aria-label="标注通用原则">
            <strong>四条通用原则</strong>
            <ul>
              <li>选择最小但足够表达意思的原文。</li>
              <li>尽量写一句自己的判断或疑问。</li>
              <li>拿不准时，先用“看不懂 / 不确定”。</li>
              <li>数量不代表掌握；AI 解释只用于对照，不替你判断。</li>
            </ul>
          </aside>
          <div className="annotation-help-groups">
            {ANNOTATION_KIND_GROUPS.map((group) => (
              <section
                className={`annotation-help-group annotation-help-group-${group.id}`}
                key={group.id}
              >
                <header>
                  <h3>{group.label}</h3>
                  <p>{group.description}</p>
                </header>
                <div className="annotation-help-grid">
                  {group.kinds.map((kind) => {
                    const guide = ANNOTATION_KIND_GUIDES.find((item) => item.kind === kind);
                    if (!guide) return null;
                    return (
                      <article
                        className={`annotation-help-card annotation-kind-${guide.kind}`}
                        key={guide.kind}
                      >
                        <div className="annotation-help-card-heading">
                          <h4>{guide.label}</h4>
                        </div>
                        <dl>
                          <div>
                            <dt>学习目的</dt>
                            <dd>{guide.purpose}</dd>
                          </div>
                          <div>
                            <dt>什么时候用</dt>
                            <dd>{guide.whenToUse}</dd>
                          </div>
                          <div>
                            <dt>例子</dt>
                            <dd>{guide.example}</dd>
                          </div>
                        </dl>
                      </article>
                    );
                  })}
                </div>
              </section>
            ))}
          </div>
          <footer>
            <p>同一段可以留下多种痕迹，但每次标注只回答一个最主要的问题。</p>
            <button
              className="primary-button strong-action"
              type="button"
              onClick={(event) => dismissModalFrom(event.currentTarget)}
            >
              知道了，继续标注
            </button>
          </footer>
        </Modal>
      ) : null}
    </>
  );
}
