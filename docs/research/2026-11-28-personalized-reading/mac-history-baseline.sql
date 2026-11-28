\set ON_ERROR_STOP on
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
WITH first_request AS (
 SELECT DISTINCT ON (material_id) material_id, occurred_at AS requested_at, event_id
 FROM personalized_material_events
 WHERE event_type IN ('generation_requested','review_job_queued')
 ORDER BY material_id,occurred_at,event_id
), per_job AS (
 SELECT p.request_origin,p.status,p.quality_status, r.requested_at,
   min(e.occurred_at) FILTER (WHERE e.event_type='semantic_review_approved') AS approved_at,
   count(*) FILTER (WHERE e.event_type='reading_candidate_retried') AS first_draft_retry_events,
   bool_or(e.event_type='reading_candidate_retried'
     AND e.detail->>'reason_code' LIKE '%personalized_article_grammar_target_not_unique%') AS anchor_duplicate,
   count(*) FILTER (WHERE e.event_type='generation_retry_scheduled') AS automatic_worker_retries,
   count(*) FILTER (WHERE e.event_type='manual_retry_requested') AS learner_regenerations,
   count(*) FILTER (WHERE e.event_type='human_checkpoint_resume_requested') AS operator_resumes,
   count(*) FILTER (WHERE e.event_type='checkpoint_resume_started') AS completed_resume_starts,
   count(*) FILTER (WHERE e.event_type='assessment_deterministic_fallback') AS fallback_events,
   bool_or(e.event_type IN ('generation_failed','generation_retry_scheduled')
     AND e.detail->>'error_code' LIKE '%personalized_model_invocation_hash_mismatch%') AS hash_mismatch,
   CASE WHEN p.objective_bundle #>> '{target_grammar_structures,0,construction_id}'
          ~ '^[a-z][a-z0-9_.-]{0,74}$'
        THEN p.objective_bundle #>> '{target_grammar_structures,0,construction_id}' ELSE 'unknown' END AS recorded_target,
   coalesce(p.status='ready' AND p.quality_status='semantic_reviewed'
    AND jsonb_array_length(p.question_bank)>=3 AND jsonb_array_length(p.grammar_annotations)>0
    AND length(p.objective_bundle->>'objective_bundle_id')>0,false) AS ready_bundle
 FROM personalized_training_materials p
 LEFT JOIN first_request r USING(material_id)
 LEFT JOIN personalized_material_events e ON e.material_id=p.material_id
  AND (e.occurred_at,e.event_id)>=(r.requested_at,r.event_id)
  AND e.occurred_at<=now()
 WHERE p.request_origin IN ('learner_generated','automatic_due')
   AND coalesce(r.requested_at,p.created_at)<=now()-interval '15 minutes'
 GROUP BY p.material_id,r.requested_at
)
SELECT request_origin, coalesce(recorded_target,'ALL') AS recorded_target, status, count(*) AS requests,
   count(*) FILTER (WHERE requested_at IS NULL) AS missing_request_event,
   min(requested_at AT TIME ZONE 'UTC')::date AS earliest_utc,
   max(requested_at AT TIME ZONE 'UTC')::date AS latest_utc,
   count(*) FILTER (WHERE ready_bundle AND approved_at<=requested_at+interval '15 minutes') AS ready_15m,
   count(*) FILTER (WHERE ready_bundle AND approved_at>requested_at+interval '15 minutes') AS ready_late,
   count(*) FILTER (WHERE ready_bundle AND approved_at IS NULL) AS ready_without_approval_event,
   round(min(extract(epoch FROM approved_at-requested_at))) AS min_ready_sec,
   round(max(extract(epoch FROM approved_at-requested_at))) AS max_ready_sec,
   count(*) FILTER (WHERE first_draft_retry_events>0) AS with_draft_retry,
   count(*) FILTER (WHERE anchor_duplicate) AS with_anchor_duplicates,
   count(*) FILTER (WHERE automatic_worker_retries>0) AS with_worker_retry,
   count(*) FILTER (WHERE learner_regenerations>0) AS with_learner_regeneration,
   count(*) FILTER (WHERE operator_resumes>0) AS with_operator_resume,
   count(*) FILTER (WHERE completed_resume_starts>0) AS with_checkpoint_resume,
   count(*) FILTER (WHERE fallback_events>0) AS with_assessment_fallback,
   count(*) FILTER (WHERE hash_mismatch) AS with_hash_mismatch
FROM per_job GROUP BY GROUPING SETS ((request_origin,status),(request_origin,status,recorded_target))
ORDER BY 1,2,3;

SELECT p.status, e.event_type,
 CASE WHEN e.detail->>'scope' IN ('article','question_bank','grammar_annotations')
      THEN e.detail->>'scope' ELSE 'not_applicable' END AS repair_scope,
 CASE
   WHEN e.detail->>'error_code' ~* 'model_output_json_invalid' THEN 'invalid_json'
   WHEN e.detail->>'error_code' ~* 'model_response_content_missing' THEN 'empty_response'
   WHEN e.detail->>'error_code' ~* 'timeout' THEN 'timeout'
   WHEN e.detail->>'error_code' ~* 'model_provider_balance|learner_model_balance|insufficient.*balance' THEN 'balance'
   WHEN e.detail->>'error_code' ~* 'rate_limit|429' THEN 'rate_limit'
   WHEN e.detail->>'error_code' ~* 'provider_cooldown' THEN 'provider_cooldown'
   WHEN e.detail->>'error_code' ~* 'provider_transport_error' THEN 'transport'
   WHEN e.detail->>'error_code' ~* 'provider_http_error' THEN 'http_error'
   WHEN coalesce(e.detail->>'reason_code',e.detail->>'error_code','') LIKE '%personalized_article_grammar_target_not_unique%' THEN 'target_duplicate'
   WHEN coalesce(e.detail->>'reason_code',e.detail->>'error_code','') LIKE '%personalized_article_grammar_target_missing%' THEN 'target_missing'
   WHEN e.detail->>'reason_code' LIKE '%question_evidence_not_in_article%' THEN 'question_evidence_missing'
   WHEN e.detail->>'reason_code' ~* 'schema_invalid|validationerror' THEN 'schema_invalid'
   ELSE 'other_or_not_recorded' END AS observed_reason,
 count(*) AS event_count,count(DISTINCT p.material_id) AS requests
FROM personalized_training_materials p JOIN personalized_material_events e USING (material_id)
WHERE p.request_origin IN ('learner_generated','automatic_due')
 AND e.event_type IN ('generation_failed','generation_retry_scheduled','reading_candidate_retried',
 'semantic_repair_requested','assessment_deterministic_fallback','semantic_review_rejected')
GROUP BY 1,2,3,4 ORDER BY 1,2,3,4;
ROLLBACK;
