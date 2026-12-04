-- Actual disposable PostgreSQL red/green regression; no hosted mutations.
BEGIN;
DO $test$
BEGIN
 IF to_regclass('store_forge_private.private_delivery_authorization_event') IS NULL OR
 to_regprocedure('store_forge_private.append_private_delivery_authorization(bigint,integer,text,text,bigint,text)') IS NULL
 THEN RAISE EXCEPTION 'PRIVATE_DELIVERY_REAUTHORIZATION_MISSING'; END IF;
END
$test$;
INSERT INTO store_forge_private.workload_enrollment(product_id,repository_id,owner_id,issuer,audience,subject,environment_node_id,enabled)
VALUES('musitu-foundry-forge','1475546994','285482095','https://token.actions.githubusercontent.com','urn:fixture:reauthorization','repo:evansmusitu@285482095/musitu_forge@1475546994:environment:forge-store','fixture-environment',true);
DO $test$
DECLARE
 source text:=repeat('a',40); v1 text:=repeat('b',40); v2 text:=repeat('c',40);
 c1 text:=repeat('d',64); s1 text:=repeat('e',64); c2 text:=repeat('f',64); s2 text:=repeat('1',64); c3 text:=repeat('6',64); s3 text:=repeat('7',64);
 proof1 text:=repeat('8',64); proof2 text:=repeat('9',64); proof3 text:=repeat('0',64);
 exp bigint:=floor(extract(epoch from clock_timestamp()))::bigint+100;
 p jsonb; first jsonb; second jsonb; third jsonb; rid uuid; gen bigint;
BEGIN
 p:=jsonb_build_object('sourceCommit',source,'deliveryRunId',42,'deliveryWorkflowId',43,'receiptArtifactId',44,
 'receiptArchiveSha256',repeat('2',64),'readbackRunId',45,'readbackWorkflowId',46,'readbackAttempt',2,
 'readbackCommit',v1,'releaseId',47,'assetId',48,'artifactSha256',repeat('3',64),'artifactBytes',600901908);
 INSERT INTO store_forge_private.private_delivery_authority(product_id,verifier_commit,enrollment_generation,provenance,approval_evidence_sha256,enabled)
 VALUES('musitu-foundry-forge',v1,1,p,proof1,true);
 IF NOT store_forge_private.consume_workload_claim('musitu-foundry-forge','1475546994','285482095','https://token.actions.githubusercontent.com','urn:fixture:reauthorization','repo:evansmusitu@285482095/musitu_forge@1475546994:environment:forge-store','fixture-environment',v1,exp,c1)
 OR NOT store_forge_private.issue_access_session(c1,s1,v1,exp) THEN RAISE EXCEPTION 'FIRST_SESSION_FAILED'; END IF;
 first:=store_forge_private.submit_private_delivery(c1,s1,v1,exp,p);
 IF first IS NULL THEN RAISE EXCEPTION 'FIRST_ADMISSION_FAILED'; END IF;
 rid:=(first->>'id')::uuid;
 IF store_forge_private.append_private_delivery_authorization(42,0,proof1,v2,2,proof2) IS DISTINCT FROM false OR
    store_forge_private.append_private_delivery_authorization(42,0,proof2,v2,1,proof3) IS DISTINCT FROM false OR
    store_forge_private.append_private_delivery_authorization(42,0,proof1,v1,1,proof2) IS DISTINCT FROM false OR
    store_forge_private.append_private_delivery_authorization(42,0,proof1,v2,1,proof1) IS DISTINCT FROM false THEN RAISE EXCEPTION 'INVALID_REAUTHORIZATION_ACCEPTED'; END IF;
 IF store_forge_private.append_private_delivery_authorization(42,0,proof1,v2,1,proof2) IS DISTINCT FROM true THEN RAISE EXCEPTION 'SUCCESSOR_NOT_APPENDED'; END IF;
 IF store_forge_private.append_private_delivery_authorization(42,0,proof1,v2,1,proof3) IS DISTINCT FROM false OR
    store_forge_private.append_private_delivery_authorization(42,1,proof2,v1,1,proof3) IS DISTINCT FROM false THEN RAISE EXCEPTION 'STALE_OR_ROLLBACK_AUTHORITY_ACCEPTED'; END IF;
 IF store_forge_private.read_private_delivery(c1,s1,v1,exp,rid) IS NOT NULL OR store_forge_private.submit_private_delivery(c1,s1,v1,exp,p) IS NOT NULL THEN RAISE EXCEPTION 'OLD_AUTHORITY_REMAINS_ACTIVE'; END IF;
 IF NOT store_forge_private.consume_workload_claim('musitu-foundry-forge','1475546994','285482095','https://token.actions.githubusercontent.com','urn:fixture:reauthorization','repo:evansmusitu@285482095/musitu_forge@1475546994:environment:forge-store','fixture-environment',v2,exp,c2)
 OR NOT store_forge_private.issue_access_session(c2,s2,v2,exp) THEN RAISE EXCEPTION 'SECOND_SESSION_FAILED'; END IF;
 second:=store_forge_private.read_private_delivery(c2,s2,v2,exp,rid);
 IF second IS DISTINCT FROM (first||jsonb_build_object('verifierCommit',v2)) OR store_forge_private.submit_private_delivery(c2,s2,v2,exp,p) IS DISTINCT FROM second THEN RAISE EXCEPTION 'SUCCESSOR_RECEIPT_CHANGED'; END IF;
 IF NOT EXISTS(SELECT 1 FROM store_forge_private.private_delivery_authority WHERE delivery_run_id=42 AND verifier_commit=v1 AND enrollment_generation=1 AND approval_evidence_sha256=proof1 AND admission_id=rid AND provenance=p) THEN RAISE EXCEPTION 'ROOT_AUTHORITY_REWRITTEN'; END IF;
 BEGIN
  UPDATE store_forge_private.private_delivery_authorization_event SET approval_evidence_sha256=proof3 WHERE delivery_run_id=42;
  RAISE EXCEPTION 'UPDATE_NOT_DENIED';
 EXCEPTION WHEN check_violation THEN NULL; END;
 BEGIN
  DELETE FROM store_forge_private.private_delivery_authorization_event WHERE delivery_run_id=42;
  RAISE EXCEPTION 'DELETE_NOT_DENIED';
 EXCEPTION WHEN check_violation THEN NULL; END;
 IF has_table_privilege('store_forge_metadata_runtime','store_forge_private.private_delivery_authorization_event','SELECT,INSERT,UPDATE,DELETE') OR
    has_function_privilege('store_forge_metadata_runtime','store_forge_private.append_private_delivery_authorization(bigint,integer,text,text,bigint,text)','EXECUTE') OR
    has_function_privilege('store_forge_gate_runtime','store_forge_private.append_private_delivery_authorization(bigint,integer,text,text,bigint,text)','EXECUTE') THEN RAISE EXCEPTION 'RUNTIME_CAN_CHANGE_AUTHORITY'; END IF;
 UPDATE store_forge_private.workload_enrollment SET enabled=false WHERE product_id='musitu-foundry-forge';
 IF store_forge_private.read_private_delivery(c2,s2,v2,exp,rid) IS NOT NULL THEN RAISE EXCEPTION 'REVOKED_SESSION_ACCEPTED'; END IF;
 UPDATE store_forge_private.workload_enrollment SET enabled=true WHERE product_id='musitu-foundry-forge';
 SELECT generation INTO gen FROM store_forge_private.workload_enrollment WHERE product_id='musitu-foundry-forge';
 IF store_forge_private.append_private_delivery_authorization(42,1,proof2,v2,1,proof3) IS DISTINCT FROM false OR
    store_forge_private.append_private_delivery_authorization(42,1,proof2,v2,gen,proof3) IS DISTINCT FROM true THEN RAISE EXCEPTION 'GENERATION_REAUTHORIZATION_FAILED'; END IF;
 IF NOT store_forge_private.consume_workload_claim('musitu-foundry-forge','1475546994','285482095','https://token.actions.githubusercontent.com','urn:fixture:reauthorization','repo:evansmusitu@285482095/musitu_forge@1475546994:environment:forge-store','fixture-environment',v2,exp,c3)
 OR NOT store_forge_private.issue_access_session(c3,s3,v2,exp) THEN RAISE EXCEPTION 'THIRD_SESSION_FAILED'; END IF;
 third:=store_forge_private.read_private_delivery(c3,s3,v2,exp,rid);
 IF third IS DISTINCT FROM second OR (SELECT count(*) FROM store_forge_private.admission)<>1 OR (SELECT count(*) FROM store_forge_private.private_delivery_authorization_event)<>2 THEN RAISE EXCEPTION 'GENERATION_RECEIPT_CHANGED'; END IF;
 UPDATE store_forge_private.private_delivery_authority SET enabled=false WHERE delivery_run_id=42;
 IF store_forge_private.read_private_delivery(c3,s3,v2,exp,rid) IS NOT NULL THEN RAISE EXCEPTION 'ROOT_KILL_SWITCH_IGNORED'; END IF;
 RAISE NOTICE 'FORGE_PRIVATE_DELIVERY_REAUTHORIZATION_REGRESSION=PASS';
END
$test$;
ROLLBACK;
