import { beforeEach, describe, expect, it } from "vitest";

import {
  clearLegacyLearnerPreferences,
  loadLearnerPreferences,
  loadTemporaryTasksCompleted,
  recordTemporaryTask,
} from "./experience-storage";

const learnerId = "learner_test_0001";
const legacyExperienceKey = `pigfive:learner-experience:v1:${learnerId}`;

describe("learner experience storage", () => {
  beforeEach(() => localStorage.clear());

  it("keeps temporary task counts separated by learner account", () => {
    expect(recordTemporaryTask(learnerId)).toBe(1);
    expect(loadTemporaryTasksCompleted(learnerId)).toBe(1);
    expect(loadTemporaryTasksCompleted("learner_other_0001")).toBe(0);
  });

  it("reads and clears a legacy browser preference during server migration", () => {
    localStorage.setItem(
      `pigfive:learner-preferences:v1:${learnerId}`,
      JSON.stringify({ skin: "ragdoll" }),
    );
    expect(loadLearnerPreferences(learnerId).skin).toBe("ragdoll");
    clearLegacyLearnerPreferences(learnerId);
    expect(loadLearnerPreferences(learnerId).skin).toBe("paper");
  });

  it("loads preferences saved before account skins existed", () => {
    localStorage.setItem(legacyExperienceKey, JSON.stringify({ preferences: { reducedMotion: true } }));

    expect(loadLearnerPreferences(learnerId)).toMatchObject({ skin: "paper", reducedMotion: true });
  });

  it("migrates the former sakura skin to the ragdoll theme", () => {
    localStorage.setItem(legacyExperienceKey, JSON.stringify({ preferences: { skin: "sakura" } }));

    expect(loadLearnerPreferences(learnerId).skin).toBe("ragdoll");
  });

  it("continues an existing temporary task count without rewriting legacy preferences", () => {
    const legacyExperience = JSON.stringify({
      schemaVersion: 1,
      profile: { exam_track: "english_1", target_score: 70 },
      preferences: { skin: "ragdoll" },
      temporaryTasksCompleted: 2,
    });
    localStorage.setItem(legacyExperienceKey, legacyExperience);

    expect(loadTemporaryTasksCompleted(learnerId)).toBe(2);
    expect(recordTemporaryTask(learnerId)).toBe(3);
    expect(loadTemporaryTasksCompleted(learnerId)).toBe(3);
    expect(localStorage.getItem(legacyExperienceKey)).toBe(legacyExperience);
    expect(loadLearnerPreferences(learnerId).skin).toBe("ragdoll");
  });
});
