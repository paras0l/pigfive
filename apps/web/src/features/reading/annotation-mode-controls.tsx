"use client";

import { useEffect, useRef, useState } from "react";
import { CaretDown, CaretUp, Question, SignOut, X } from "@phosphor-icons/react";

import { ANNOTATION_KIND_GROUPS, ANNOTATION_KIND_GUIDES } from "./annotation-kind-guide";

interface AnnotationModeControlsProps {
  onExit: () => void;
}

export function AnnotationModeControls({ onExit }: AnnotationModeControlsProps) {
  const [menuOpen, setMenuOpen] = useState(false);
  const [helpOpen, setHelpOpen] = useState(false);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  const dialogRef = useRef<HTMLElement>(null);

  const closeHelp = () => {
    setHelpOpen(false);
    window.requestAnimationFrame(() => triggerRef.current?.focus());
  };

  useEffect(() => {
    if (!menuOpen && !helpOpen) return;
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        if (helpOpen) {
          setHelpOpen(false);
        } else {
          setMenuOpen(false);
        }
        window.requestAnimationFrame(() => triggerRef.current?.focus());
        return;
      }
      if (event.key !== "Tab" || !helpOpen || !dialogRef.current) return;
      const focusable = Array.from(
        dialogRef.current.querySelectorAll<HTMLElement>(
          'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
        ),
      );
      if (focusable.length === 0) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        event.stopPropagation();
        last?.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        event.stopPropagation();
        first?.focus();
      }
    };
    document.addEventListener("keydown", handleKeyDown, true);
    return () => document.removeEventListener("keydown", handleKeyDown, true);
  }, [helpOpen, menuOpen]);

  useEffect(() => {
    if (helpOpen) closeRef.current?.focus();
  }, [helpOpen]);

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
              onClick={() => {
                setMenuOpen(false);
                setHelpOpen(true);
              }}
            >
              <Question size={17} aria-hidden="true" />
              标注帮助中心
            </button>
          </div>
        ) : null}
      </div>

      {helpOpen ? (
        <div className="annotation-help-backdrop" role="presentation" onMouseDown={closeHelp}>
          <section
            ref={dialogRef}
            className="annotation-help-dialog"
            role="dialog"
            aria-modal="true"
            aria-labelledby="annotation-help-title"
            aria-describedby="annotation-help-intro"
            onMouseDown={(event) => event.stopPropagation()}
          >
            <header>
              <div>
                <p className="step-label">阅读标注使用指南</p>
                <h2 id="annotation-help-title">怎样选择标注？</h2>
              </div>
              <button
                ref={closeRef}
                type="button"
                aria-label="关闭标注帮助中心"
                onClick={closeHelp}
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
              <button type="button" onClick={closeHelp}>
                知道了，继续标注
              </button>
            </footer>
          </section>
        </div>
      ) : null}
    </>
  );
}
