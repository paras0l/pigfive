"use client";

import { useRef, useState } from "react";
import type { PersonalizedMaterialGenerationInput } from "../../shared/api/api";
import type { LearningAssetInput } from "./learning-assets-storage";

export const DEFAULT_IMPORT_GOAL = "理解文章并练习原文证据定位";

export function useMaterialGenerationDraft() {
  return {
    goal: useState(""),
    kinds: useState<PersonalizedMaterialGenerationInput["kinds"]>([]),
  };
}

export function useArticleImportDraft() {
  return {
    disclosure: useState(false),
    title: useState(""),
    content: useState(""),
    exercises: useState(""),
    goal: useState(""),
    fileFeedback: useState(""),
    filePending: useState(false),
    errors: useState<{ title?: string; content?: string; exercises?: string }>({}),
    fileReadSequenceRef: useRef(0),
    titleWasEnteredRef: useRef(false),
    draftRevisionRef: useRef(0),
  };
}

export function useLearningAssetDraft() {
  return {
    disclosure: useState(false),
    tags: useState(""),
    pending: useState(false),
    submittingRef: useRef(false),
    error: useState<{ message: string; invalidVocabulary?: boolean } | null>(null),
    notice: useState(""),
    mode: useState<"single" | "vocabulary">("single"),
    vocabularySource: useState(""),
    vocabularyPreview: useState<string | null>(null),
    fields: useState<LearningAssetInput>({
      kind: "vocabulary",
      title: "",
      tags: [],
      sourceTitle: "",
    }),
  };
}
