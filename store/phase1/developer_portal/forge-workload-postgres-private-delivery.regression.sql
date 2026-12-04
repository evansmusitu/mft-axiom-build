-- Disposable PostgreSQL regression. Never run against hosted data.
BEGIN;
DO $test$
BEGIN
 IF to_regclass('store_forge_private.private_delivery_authority') IS NULL OR
    to_regprocedure('store_forge_private.submit_private_delivery(text,text,text,bigint,jsonb)') IS NULL OR
    to_regprocedure('store_forge_private.read_private_delivery(text,text,text,bigint,uuid)') IS NULL THEN
   RAISE EXCEPTION 'PRIVATE_DELIVERY_AUTHORITY_MISSING';
 END IF;
END
$test$;
INSERT INTO store_forge_private.workload_enrollment(product_id,repository_id,owner_id,issuer,audience,subject,environment_node_id,enabled)
VALUES('musitu-foundry-forge','1475546994','285482095','https://token.actions.githubusercontent.com','urn:fixture:workload','repo:evansmusitu@285482095/musitu_forge@1475546994:environment:forge-store','fixture-environment',true);
DO $test$
DECLARE
 source text:=repeat('a',40); verifier text:=repeat('b',40); old_verifier text:=repeat('c',40);
 c text:=repeat('d',64); s text:=repeat('e',64); c2 text:=repeat('f',64); s2 text:=repeat('1',64);
 exp bigint:=floor(extract(epoch from clock_timestamp()))::bigint+100;
 p jsonb; r jsonb; other jsonb; rid uuid;
BEGIN
 p:=jsonb_build_object('sourceCommit',source,'deliveryRunId',42,'deliveryWorkflowId',43,'receiptArtifactId',44,
 'receiptArchiveSha256',repeat('2',64),'readbackRunId',45,'readbackWorkflowId',46,'readbackAttempt',2,
 'readbackCommit',old_verifier,'releaseId',47,'assetId',48,'artifactSha256',repeat('3',64),'artifactBytes',600901908);
 IF NOT store_forge_private.consume_workload_claim('musitu-foundry-forge','1475546994','285482095','https://token.actions.githubusercontent.com','urn:fixture:workload','repo:evansmusitu@285482095/musitu_forge@1475546994:environment:forge-store','fixture-environment',verifier,exp,c)
 OR NOT store_forge_private.issue_access_session(c,s,verifier,exp) THEN RAISE EXCEPTION 'FIXTURE_SESSION_FAILED'; END IF;
 IF store_forge_private.submit_private_delivery(c,s,verifier,exp,p) IS NOT NULL THEN RAISE EXCEPTION 'UNAPPROVED_DELIVERY_ACCEPTED'; END IF;
 INSERT INTO store_forge_private.private_delivery_authority(product_id,verifier_commit,enrollment_generation,provenance,approval_evidence_sha256)
 VALUES('musitu-foundry-forge',verifier,1,p,repeat('4',64));
 IF store_forge_private.submit_private_delivery(c,s,verifier,exp,p) IS NOT NULL THEN RAISE EXCEPTION 'DISABLED_DELIVERY_ACCEPTED'; END IF;
 UPDATE store_forge_private.private_delivery_authority SET enabled=true WHERE verifier_commit=verifier;
 FOR other IN SELECT p||jsonb_build_object(k,v) FROM (VALUES
 ('sourceCommit',to_jsonb(repeat('b',40))),('deliveryRunId',to_jsonb(99)),('deliveryWorkflowId',to_jsonb(99)),
 ('receiptArtifactId',to_jsonb(99)),('receiptArchiveSha256',to_jsonb(repeat('9',64))),('readbackRunId',to_jsonb(99)),
 ('readbackWorkflowId',to_jsonb(99)),('readbackAttempt',to_jsonb(1)),('readbackCommit',to_jsonb(repeat('9',40))),
 ('releaseId',to_jsonb(99)),('assetId',to_jsonb(99)),('artifactSha256',to_jsonb(repeat('9',64))),('artifactBytes',to_jsonb(99)),
 ('status',to_jsonb('approved'::text))) AS x(k,v)
 LOOP
  IF store_forge_private.submit_private_delivery(c,s,verifier,exp,other) IS NOT NULL THEN RAISE EXCEPTION 'ALTERED_PROVENANCE_ACCEPTED'; END IF;
 END LOOP;
 IF store_forge_private.submit_private_delivery(c,s,source,exp,p) IS NOT NULL THEN RAISE EXCEPTION 'WRONG_VERIFIER_ACCEPTED'; END IF;
 r:=store_forge_private.submit_private_delivery(c,s,verifier,exp,p);
 IF r IS NULL OR r->>'sourceCommit'<>source OR r->>'verifierCommit'<>verifier OR r->>'status'<>'pending_artifact_verification' OR (r-'id'-'productId'-'verifierCommit'-'status')<>p THEN RAISE EXCEPTION 'INCORRECT_PRIVATE_RECEIPT'; END IF;
 rid:=(r->>'id')::uuid;
 IF store_forge_private.submit_private_delivery(c,s,verifier,exp,p) IS DISTINCT FROM r OR store_forge_private.read_private_delivery(c,s,verifier,exp,rid) IS DISTINCT FROM r THEN RAISE EXCEPTION 'IDEMPOTENT_READBACK_FAILED'; END IF;
 IF (SELECT count(*) FROM store_forge_private.admission)<>1 OR NOT EXISTS(SELECT 1 FROM store_forge_private.admission WHERE id=rid AND source_commit=source AND artifact_sha256=p->>'artifactSha256' AND provenance_kind='private_delivery') THEN RAISE EXCEPTION 'CANONICAL_ADMISSION_NOT_BOUND'; END IF;
 IF NOT store_forge_private.consume_workload_claim('musitu-foundry-forge','1475546994','285482095','https://token.actions.githubusercontent.com','urn:fixture:workload','repo:evansmusitu@285482095/musitu_forge@1475546994:environment:forge-store','fixture-environment',source,exp,c2)
 OR NOT store_forge_private.issue_access_session(c2,s2,source,exp) THEN RAISE EXCEPTION 'FIXTURE_SECOND_SESSION_FAILED'; END IF;
 IF store_forge_private.read_private_delivery(c2,s2,source,exp,rid) IS NOT NULL OR
    store_forge_private.read_admission(c2,s2,source,exp,rid) IS NOT NULL OR
    store_forge_private.submit_admission(c2,s2,source,exp,p->>'artifactSha256',600901908) IS NOT NULL OR
    store_forge_private.record_artifact(c2,s2,source,exp,rid,p->>'artifactSha256',600901908,'private/forge/'||repeat('5',48)) IS NOT NULL THEN RAISE EXCEPTION 'LEGACY_OR_WRONG_COMMIT_ACCESS'; END IF;
 IF has_table_privilege('store_forge_metadata_runtime','store_forge_private.private_delivery_authority','SELECT,INSERT,UPDATE,DELETE') OR
    has_function_privilege('store_forge_metadata_runtime','store_forge_private.submit_admission(text,text,text,bigint,text,bigint)','EXECUTE') OR
    NOT has_function_privilege('store_forge_metadata_runtime','store_forge_private.submit_private_delivery(text,text,text,bigint,jsonb)','EXECUTE') THEN RAISE EXCEPTION 'WRONG_RUNTIME_PRIVILEGES'; END IF;
 UPDATE store_forge_private.workload_enrollment SET enabled=false WHERE product_id='musitu-foundry-forge';
 IF store_forge_private.read_private_delivery(c,s,verifier,exp,rid) IS NOT NULL THEN RAISE EXCEPTION 'REVOKED_SESSION_ACCEPTED'; END IF;
 RAISE NOTICE 'FORGE_PRIVATE_DELIVERY_SQL_REGRESSION=PASS';
END
$test$;
ROLLBACK;
