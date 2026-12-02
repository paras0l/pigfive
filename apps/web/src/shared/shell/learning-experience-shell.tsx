"use client";

import type { ReactNode, RefObject } from "react";

import type { LearnerUsage } from "../api/api";
import type { LearnerWorkspaceView } from "../api/contracts";
import type { LearnerIdentity } from "../../features/account/auth-api";
import type { LearnerPreferences } from "../../features/account/experience-storage";
import { ThemeProvider } from "../theme/theme-provider";
import { LearnerUsageDrawer, ThemeArtbook } from "./learning-experience-overlays";
import { AccountSidebar } from "../../features/account/account-sidebar";
import { TRAINING_STAGE_LABELS } from "../../features/progress/learning-experience-display";

export type LearningSurface = "home" | "training" | "progress" | "preferences" | "assets" | "study-topics" | "knowledge-review";

interface LearningExperienceShellProps {
  activePreferences: LearnerPreferences;
  activeThemeLabel: string;
  content: ReactNode;
  contentRef: RefObject<HTMLDivElement | null>;
  error: string | null;
  identity: LearnerIdentity;
  isTrainingSurface: boolean;
  learnerUsage: LearnerUsage | null;
  navCollapsed: boolean;
  onCloseThemeArtbook: () => void;
  onDismissError: () => void;
  onLogout: () => Promise<void>;
  onResumeTraining: () => void;
  onReturnHome: () => void;
  onSurfaceChange: (surface: LearningSurface) => void;
  onThemeArtbookOpen: () => void;
  onToggleNavigation: () => void;
  studyTopicsAvailable: boolean;
  surface: LearningSurface;
  surfaceSubtitle: string;
  surfaceTitle: string;
  themeArtbookOpen: boolean;
  themeArtbookTriggerRef: RefObject<HTMLButtonElement | null>;
  trainingProgress: number;
  trainingStageIndex: number;
  trainingStageOrder: readonly string[];
  workspace: LearnerWorkspaceView | null;
  hasStartedWorkspace: boolean;
}

export function LearningExperienceShell({
  activePreferences,
  activeThemeLabel,
  content,
  contentRef,
  error,
  identity,
  isTrainingSurface,
  learnerUsage,
  navCollapsed,
  onCloseThemeArtbook,
  onDismissError,
  onLogout,
  onResumeTraining: resumeTraining,
  onReturnHome: returnHome,
  onSurfaceChange: setSurface,
  onThemeArtbookOpen,
  onToggleNavigation: toggleNavigation,
  studyTopicsAvailable,
  surface,
  surfaceSubtitle,
  surfaceTitle,
  themeArtbookOpen,
  themeArtbookTriggerRef,
  trainingProgress,
  trainingStageIndex,
  trainingStageOrder,
  workspace,
  hasStartedWorkspace,
}: LearningExperienceShellProps) {
  const trainingStage = isTrainingSurface && workspace
    ? TRAINING_STAGE_LABELS[workspace.run.stage]
    : null;
  return (
    <ThemeProvider
      theme={activePreferences.skin}
      density={activePreferences.readingComfort}
      motion={activePreferences.reducedMotion ? "reduced" : "full"}
      collectorMode={activePreferences.collectorMode}
    >
      <div
        className={`experience-frame training-frame${navCollapsed ? " nav-collapsed" : ""}`}
        data-ui-anchor="app-shell"
        data-surface={surface}
      >
        <a
          className="skip-to-learning-content"
          href="#learning-content"
          onClick={(event) => {
            event.preventDefault();
            contentRef.current?.focus();
          }}
        >
          跳到主要内容
        </a>
        <AccountSidebar
          identity={identity}
          surface={surface}
          workspacePresent={Boolean(workspace) || hasStartedWorkspace}
          studyTopicsAvailable={studyTopicsAvailable}
          navCollapsed={navCollapsed}
          activeThemeLabel={activeThemeLabel}
          onReturnHome={returnHome}
          onResumeTraining={resumeTraining}
          onSurfaceChange={setSurface}
          onToggleNavigation={toggleNavigation}
          onThemeArtbookOpen={onThemeArtbookOpen}
          onLogout={onLogout}
          themeArtbookTriggerRef={themeArtbookTriggerRef}
        />
        {learnerUsage ? <LearnerUsageDrawer usage={learnerUsage} placement="edge" /> : null}
        <header
          className="training-location-bar"
          aria-label="当前页面位置"
          data-ui-anchor="titlebar"
        >
          <div className="training-breadcrumb">
            <strong>{trainingStage ?? surfaceTitle}</strong>
            {!trainingStage ? <span className="surface-location-note">{surfaceSubtitle}</span> : null}
          </div>
          <div className="learning-location-actions">
            {trainingStage ? (
              <div className="training-session-status" data-ui-anchor="status-area">
                <span>第 {Math.max(trainingStageIndex + 1, 1)} / {trainingStageOrder.length} 步</span>
                <div
                  className="training-progress-track"
                  role="progressbar"
                  aria-label="本次阅读进度"
                  aria-valuenow={trainingProgress}
                >
                  <i style={{ width: `${trainingProgress}%` }} />
                </div>
              </div>
            ) : null}
            {learnerUsage ? <LearnerUsageDrawer usage={learnerUsage} placement="header" /> : null}
          </div>
        </header>
        {error ? (
          <div className="global-error">
            <span role="alert">{error}</span>
            <button
              type="button"
              className="quiet-button"
              onClick={() => {
                onDismissError();
                contentRef.current?.focus({ preventScroll: true });
              }}
            >
              关闭
            </button>
          </div>
        ) : null}
        <div
          id="learning-content"
          role="region"
          aria-label={trainingStage ?? surfaceTitle}
          tabIndex={-1}
          className="training-content"
          data-ui-anchor="workspace"
          ref={contentRef}
        >
          {content}
        </div>
        {themeArtbookOpen ? (
          <ThemeArtbook label={activeThemeLabel} onClose={onCloseThemeArtbook} />
        ) : null}
      </div>
    </ThemeProvider>
  );
}
