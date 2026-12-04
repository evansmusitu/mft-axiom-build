-- Disposable database contract only. No actual storage objects or hosted credentials.
BEGIN;
DO $test$
BEGIN
 IF to_regprocedure('store_forge_private.reserve_private_quarantine(uuid,text)') IS NULL
 THEN RAISE EXCEPTION 'PRIVATE_QUARANTINE_RESERVATION_MISSING'; END IF;
END
$test$;
INSERT INTO store_forge_private.workload_enrollment(product_id,repository_id,owner_id,issuer,audience,subject,environment_node_id,enabled)
VALUES('musitu-foundry-forge','1475546994','285482095','https://token.actions.githubusercontent.com','urn:fixture:quarantine','repo:evansmusitu@285482095/musitu_forge@1475546994:environment:forge-store','fixture-environment',true);
DO $test$
DECLARE
 v text:=repeat('b',40); c text:=repeat('c',64); s text:=repeat('d',64);
 sha text:=repeat('e',64); approval text:=repeat('f',64); proof text:=repeat('1',64);
 exp bigint:=floor(extract(epoch from clock_timestamp()))::bigint+90;
 p jsonb; a jsonb; q jsonb; aid uuid; key text; upload text:='fixture-r2-upload-id';
BEGIN
 p:=jsonb_build_object('sourceCommit',repeat('a',40),'deliveryRunId',42,'deliveryWorkflowId',43,'receiptArtifactId',44,
 'receiptArchiveSha256',repeat('2',64),'readbackRunId',45,'readbackWorkflowId',46,'readbackAttempt',2,
 'readbackCommit',v,'releaseId',47,'assetId',48,'artifactSha256',sha,'artifactBytes',8388645);
 IF store_forge_private.reserve_private_quarantine(gen_random_uuid(),approval) IS NOT NULL THEN RAISE EXCEPTION 'ABSENT_ADMISSION_ACCEPTED'; END IF;
 INSERT INTO store_forge_private.private_delivery_authority(product_id,verifier_commit,enrollment_generation,provenance,approval_evidence_sha256,enabled)
 VALUES('musitu-foundry-forge',v,1,p,proof,true);
 IF NOT store_forge_private.consume_workload_claim('musitu-foundry-forge','1475546994','285482095','https://token.actions.githubusercontent.com','urn:fixture:quarantine','repo:evansmusitu@285482095/musitu_forge@1475546994:environment:forge-store','fixture-environment',v,exp,c)
 OR NOT store_forge_private.issue_access_session(c,s,v,exp) THEN RAISE EXCEPTION 'FIXTURE_SESSION_FAILED'; END IF;
 a:=store_forge_private.submit_private_delivery(c,s,v,exp,p);
 IF a IS NULL THEN RAISE EXCEPTION 'FIXTURE_ADMISSION_FAILED'; END IF;
 aid:=(a->>'id')::uuid;
 -- Quarantine is separately owner-operated after closing metadata staging.
 UPDATE store_forge_private.workload_enrollment SET enabled=false WHERE product_id='musitu-foundry-forge';
 UPDATE store_forge_private.private_delivery_authority SET enabled=false WHERE delivery_run_id=42;
 q:=store_forge_private.reserve_private_quarantine(aid,approval);
 key:=q->>'objectKey';
 IF q IS NULL OR q->>'state'<>'reserved' OR q->>'bucket'<>'musitu-store-phase1-releases' OR key !~ '^private/forge/quarantine/[a-f0-9]{32}$' OR
 q->>'artifactSha256'<>sha OR (q->>'artifactBytes')::bigint<>8388645 OR (q->>'admissionId')::uuid<>aid
 THEN RAISE EXCEPTION 'RESERVATION_INVALID'; END IF;
 IF store_forge_private.reserve_private_quarantine(aid,approval) IS DISTINCT FROM q OR
 store_forge_private.reserve_private_quarantine(aid,proof) IS NOT NULL THEN RAISE EXCEPTION 'RESERVATION_RETRY_INVALID'; END IF;
 IF store_forge_private.bind_private_quarantine_upload(aid,key||'x',upload) IS DISTINCT FROM false OR
 store_forge_private.bind_private_quarantine_upload(aid,key,upload) IS DISTINCT FROM true OR
 store_forge_private.bind_private_quarantine_upload(aid,key,upload) IS DISTINCT FROM true OR
 store_forge_private.bind_private_quarantine_upload(aid,key,'wrong-upload') IS DISTINCT FROM false THEN RAISE EXCEPTION 'UPLOAD_BINDING_INVALID'; END IF;
 IF store_forge_private.record_private_quarantine_part(aid,upload,1,8388607,proof,'etag-one') IS DISTINCT FROM false OR
 store_forge_private.record_private_quarantine_part(aid,upload,3,37,proof,'etag-three') IS DISTINCT FROM false OR
 store_forge_private.record_private_quarantine_part(aid,'wrong-upload',1,8388608,proof,'etag-one') IS DISTINCT FROM false THEN RAISE EXCEPTION 'BAD_PART_ACCEPTED'; END IF;
 IF store_forge_private.record_private_quarantine_part(aid,upload,1,8388608,proof,'etag-one') IS DISTINCT FROM true OR
 store_forge_private.record_private_quarantine_part(aid,upload,1,8388608,proof,'etag-one') IS DISTINCT FROM true OR
 store_forge_private.record_private_quarantine_part(aid,upload,1,8388608,sha,'etag-one') IS DISTINCT FROM false THEN RAISE EXCEPTION 'PART_IDEMPOTENCE_INVALID'; END IF;
 IF store_forge_private.begin_private_quarantine_completion(aid,upload) IS NOT NULL THEN RAISE EXCEPTION 'INCOMPLETE_TRANSFER_ACCEPTED'; END IF;
 IF store_forge_private.record_private_quarantine_part(aid,upload,2,37,sha,'etag-two') IS DISTINCT FROM true THEN RAISE EXCEPTION 'RESUME_FAILED'; END IF;
 q:=store_forge_private.begin_private_quarantine_completion(aid,upload);
 IF q IS NULL OR q->>'state'<>'completing' OR jsonb_array_length(q->'parts')<>2 OR q->'parts'->0->>'etag'<>'etag-one' OR q->'parts'->1->>'etag'<>'etag-two'
 OR store_forge_private.begin_private_quarantine_completion(aid,upload) IS DISTINCT FROM q THEN RAISE EXCEPTION 'COMPLETION_JOURNAL_INVALID'; END IF;
 IF store_forge_private.record_private_quarantine_part(aid,upload,2,37,sha,'etag-two') IS DISTINCT FROM false THEN RAISE EXCEPTION 'LATE_PART_WRITE_ACCEPTED'; END IF;
 IF store_forge_private.verify_private_quarantine(aid,key,8388645,proof,'object-etag',proof) IS DISTINCT FROM false OR
 store_forge_private.verify_private_quarantine(aid,key,8388644,sha,'object-etag',proof) IS DISTINCT FROM false OR
 store_forge_private.verify_private_quarantine(aid,key||'x',8388645,sha,'object-etag',proof) IS DISTINCT FROM false OR
 store_forge_private.verify_private_quarantine(aid,key,8388645,sha,'object-etag',proof) IS DISTINCT FROM true OR
 store_forge_private.verify_private_quarantine(aid,key,8388645,sha,'object-etag',proof) IS DISTINCT FROM true OR
 store_forge_private.verify_private_quarantine(aid,key,8388645,sha,'changed-etag',proof) IS DISTINCT FROM false THEN RAISE EXCEPTION 'READBACK_BINDING_INVALID'; END IF;
 IF NOT EXISTS(SELECT 1 FROM store_forge_private.private_quarantine_transfer WHERE admission_id=aid AND state='verified' AND object_etag='object-etag' AND readback_evidence_sha256=proof) THEN RAISE EXCEPTION 'VERIFIED_JOURNAL_NOT_DURABLE'; END IF;
 IF store_forge_private.revoke_private_quarantine(aid,approval) IS DISTINCT FROM true OR store_forge_private.revoke_private_quarantine(aid,approval) IS DISTINCT FROM true OR
 store_forge_private.verify_private_quarantine(aid,key,8388645,sha,'object-etag',proof) IS DISTINCT FROM false OR
 store_forge_private.reserve_private_quarantine(aid,approval) IS NOT NULL THEN RAISE EXCEPTION 'REVOKED_TRANSFER_REUSED'; END IF;
 IF NOT EXISTS(SELECT 1 FROM store_forge_private.private_quarantine_transfer WHERE admission_id=aid AND state='revoked' AND object_etag='object-etag') OR
 (SELECT count(*) FROM store_forge_private.private_quarantine_part WHERE admission_id=aid)<>2 THEN RAISE EXCEPTION 'REVOKED_EVIDENCE_LOST'; END IF;
 IF EXISTS(SELECT 1 FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='store_forge_private' AND p.proname LIKE '%private_quarantine%' AND
 (has_function_privilege('store_forge_metadata_runtime',p.oid,'EXECUTE') OR has_function_privilege('store_forge_gate_runtime',p.oid,'EXECUTE'))) OR
 has_table_privilege('store_forge_metadata_runtime','store_forge_private.private_quarantine_transfer','SELECT,INSERT,UPDATE,DELETE') OR
 has_table_privilege('store_forge_gate_runtime','store_forge_private.private_quarantine_part','SELECT,INSERT,UPDATE,DELETE') THEN RAISE EXCEPTION 'RUNTIME_QUARANTINE_PRIVILEGE_LEAK'; END IF;
 RAISE NOTICE 'FORGE_PRIVATE_QUARANTINE_JOURNAL_REGRESSION=PASS';
END
$test$;
ROLLBACK;
