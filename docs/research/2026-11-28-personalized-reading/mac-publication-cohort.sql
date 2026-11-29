\set ON_ERROR_STOP on
-- Required timestamptz parameters (include a UTC offset):
-- cohort_start (inclusive), cohort_end (exclusive), observed_through (inclusive).
WITH params AS (
  SELECT :'cohort_start'::timestamptz AS cohort_start,
         :'cohort_end'::timestamptz AS cohort_end,
         :'observed_through'::timestamptz AS observed_through
), origins(request_origin, request_event_type) AS (
  VALUES ('learner_generated','generation_requested'), ('automatic_due','review_job_queued')
), first_requests AS (
  SELECT m.material_id, m.request_origin, m.created_at, r.occurred_at AS requested_at,
         r.event_id AS request_event_id
  FROM personalized_training_materials m
  JOIN origins o USING (request_origin)
  CROSS JOIN params p
  LEFT JOIN LATERAL (
    SELECT e.occurred_at, e.event_id
    FROM personalized_material_events e
    WHERE e.material_id=m.material_id AND e.event_type=o.request_event_type
      AND e.occurred_at<=p.observed_through
    ORDER BY e.occurred_at, e.event_id
    LIMIT 1
  ) r ON true
), cohort AS (
  SELECT f.*, a.approved_at, p.observed_through,
         f.requested_at + interval '15 minutes' AS deadline
  FROM first_requests f
  CROSS JOIN params p
  LEFT JOIN LATERAL (
    SELECT min(e.occurred_at) AS approved_at
    FROM personalized_material_events e
    WHERE e.material_id=f.material_id AND e.event_type='semantic_review_approved'
      AND (e.occurred_at,e.event_id)>=(f.requested_at,f.request_event_id)
      AND e.occurred_at<=p.observed_through
  ) a ON true
  WHERE coalesce(f.requested_at,f.created_at)>=p.cohort_start
    AND coalesce(f.requested_at,f.created_at)<p.cohort_end
    AND coalesce(f.requested_at,f.created_at)<=p.observed_through
)
SELECT o.request_origin,
       count(c.requested_at) AS observed_requests,
       count(c.material_id) FILTER (WHERE c.requested_at IS NULL) AS missing_request_event,
       count(*) FILTER (WHERE c.deadline<=c.observed_through) AS mature_15m,
       count(*) FILTER (WHERE c.deadline>c.observed_through) AS immature_15m,
       count(*) FILTER (WHERE c.deadline<=c.observed_through
                         AND c.approved_at<=c.deadline) AS published_15m,
       count(*) FILTER (WHERE c.approved_at>c.deadline) AS published_late_as_of,
       count(c.approved_at) AS published_as_of
FROM origins o
LEFT JOIN cohort c USING (request_origin)
GROUP BY o.request_origin
ORDER BY o.request_origin;
