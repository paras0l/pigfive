\set ON_ERROR_STOP on
\set cohort_start '2026-11-23 00:00:00+00'
\set cohort_end '2026-11-24 00:00:00+00'
\set observed_through '2026-11-23 22:00:00+00'
-- Temporary relations hide real tables in this session only. No production rows are written.
CREATE TEMP TABLE personalized_training_materials (material_id text PRIMARY KEY, request_origin text, status text, created_at timestamptz);
CREATE TEMP TABLE personalized_material_events (event_id integer GENERATED ALWAYS AS IDENTITY, material_id text, event_type text, occurred_at timestamptz);
INSERT INTO personalized_training_materials VALUES
 ('ready','learner_generated','ready','2026-11-23 10:00+00'),
 ('started','learner_generated','in_progress','2026-11-23 10:00+00'),
 ('finished','learner_generated','completed','2026-11-23 10:00+00'),
 ('retry_late','learner_generated','ready','2026-11-23 10:00+00'),
 ('pending','learner_generated','generating','2026-11-23 10:00+00'),
 ('future_approval','learner_generated','ready','2026-11-23 21:30+00'),
 ('immature','learner_generated','generating','2026-11-23 21:50+00'),
 ('missing_request','learner_generated','ready','2026-11-23 10:00+00'),
 ('automatic','automatic_due','completed','2026-11-23 10:00+00'),
 ('outside','learner_generated','ready','2026-11-22 10:00+00'),
 ('imported','imported','ready','2026-11-23 10:00+00');
INSERT INTO personalized_material_events (material_id,event_type,occurred_at)
SELECT material_id,CASE request_origin WHEN 'automatic_due' THEN 'review_job_queued' ELSE 'generation_requested' END,created_at
FROM personalized_training_materials WHERE material_id<>'missing_request';
INSERT INTO personalized_material_events (material_id,event_type,occurred_at) VALUES
 ('ready','semantic_review_approved','2026-11-23 10:09+00'),
 ('ready','semantic_review_approved','2026-11-23 10:10+00'),
 ('started','semantic_review_approved','2026-11-23 10:09+00'),
 ('finished','semantic_review_approved','2026-11-23 10:09+00'),
 ('retry_late','manual_retry_requested','2026-11-23 10:19+00'),
 ('retry_late','semantic_review_approved','2026-11-23 10:20+00'),
 ('pending','semantic_review_approved','2026-11-23 09:59+00'),
 ('future_approval','semantic_review_approved','2026-11-23 22:01+00'),
 ('immature','semantic_review_approved','2026-11-23 21:58+00'),
 ('missing_request','semantic_review_approved','2026-11-23 10:09+00'),
 ('automatic','semantic_review_approved','2026-11-23 10:15+00'),
 ('outside','generation_requested','2026-11-23 10:00+00'),
 ('outside','semantic_review_approved','2026-11-23 10:09+00'),
 ('imported','semantic_review_approved','2026-11-23 10:09+00');
\ir mac-publication-cohort.sql
