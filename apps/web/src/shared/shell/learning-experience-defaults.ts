import type { TrainingHistoryPage } from "../api/api";

export const EMPTY_TRAINING_HISTORY: TrainingHistoryPage = {
  items: [],
  page: 1,
  pageSize: 5,
  totalItems: 0,
  totalPages: 0,
  summary: {
    completedSessions: 0,
    independentSessions: 0,
    completedTasks: 0,
    supportedTasks: 0,
    completedLast7Days: 0,
  },
};
