export type ReviewRating = "again" | "remembered";

export type ReviewSchedule = {
  card_id: string;
  content_hash: string;
  version: number;
  state: "new" | "due" | "scheduled";
  due_at: string | null;
  last_rating: ReviewRating | null;
};

export type StudyCardSelection = {
  topic_key: string;
  card_id: string;
  content_hash: string;
  request_id: string;
};

export type TopicSource = {
  ref: string;
  title: string;
  quote: string;
  uri: string | null;
  heading?: string;
  source_key?: string;
};

export type ReviewExample = {
  question?: string | null;
  review?: ReviewSchedule | null;
  quote: string | null;
  selection_start: number | null;
  selection_end: number | null;
  material_title: string | null;
  sense_reference: string | null;
  records: { label: string; text: string }[];
  refs: string[];
};

export type ReviewItem = {
  key: string;
  title: string;
  kind: "word" | "note";
  examples: ReviewExample[];
};

export type TopicPage = {
  topic_key: string;
  title: string;
  summary_kind: "updating" | "synthesis" | "extractive";
  points: { text: string; refs: string[] }[];
  sources: TopicSource[];
  review_items?: ReviewItem[];
};

export type StudyCard = {
  topicKey: string;
  topicTitle: string;
  item: ReviewItem;
  example: ReviewExample;
  review: ReviewSchedule;
  sources: Map<string, TopicSource>;
};
