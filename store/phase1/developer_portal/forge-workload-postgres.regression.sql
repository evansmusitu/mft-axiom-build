-- Disposable database only, rollback every fixture. No production enrollment.
BEGIN;
INSERT INTO store_forge_private.workload_enrollment(product_id,repository_id,owner_id,issuer,audience,subject,environment_node_id,enabled)
VALUES('musitu-foundry-forge','1475546994','285482095','https://token.actions.githubusercontent.com',
 'urn:musitu:store:forge:ci-fixture','repo:evansmusitu@285482095/musitu_forge@1475546994:environment:forge-store','EN_fixture_identity',true);
SET LOCAL ROLE store_forge_gate_runtime;
DO $test$
DECLARE
 p text:='musitu-foundry-forge'; r text:='1475546994'; o text:='285482095';
 i text:='https://token.actions.githubusercontent.com'; a text:='urn:musitu:store:forge:ci-fixture';
 s text:='repo:evansmusitu@285482095/musitu_forge@1475546994:environment:forge-store';
 c text:=repeat('a',40); e bigint:=floor(extract(epoch from clock_timestamp()))::bigint+180;
BEGIN
 IF store_forge_private.consume_workload_claim(p,r,o,i,a,s,'EN_wrong_identity',c,e,repeat('f',64)) IS DISTINCT FROM false THEN RAISE EXCEPTION 'ENVIRONMENT_ID_MISMATCH_ACCEPTED'; END IF;
 IF store_forge_private.consume_workload_claim(p,r,o,i,a,s,'EN_fixture_identity',c,e,repeat('1',64)) IS DISTINCT FROM true THEN
  RAISE EXCEPTION 'VALID_CLAIM_NOT_CONSUMED'; END IF;
 IF store_forge_private.consume_workload_claim(p,r,o,i,a,s,'EN_fixture_identity',c,e,repeat('1',64)) IS DISTINCT FROM false THEN
  RAISE EXCEPTION 'REPLAY_ACCEPTED'; END IF;
 IF store_forge_private.consume_workload_claim('other',r,o,i,a,s,'EN_fixture_identity',c,e,repeat('2',64)) IS DISTINCT FROM false OR
    store_forge_private.consume_workload_claim(p,'other',o,i,a,s,'EN_fixture_identity',c,e,repeat('3',64)) IS DISTINCT FROM false OR
    store_forge_private.consume_workload_claim(p,r,'other',i,a,s,'EN_fixture_identity',c,e,repeat('4',64)) IS DISTINCT FROM false OR
    store_forge_private.consume_workload_claim(p,r,o,'other',a,s,'EN_fixture_identity',c,e,repeat('5',64)) IS DISTINCT FROM false OR
    store_forge_private.consume_workload_claim(p,r,o,i,'other',s,'EN_fixture_identity',c,e,repeat('6',64)) IS DISTINCT FROM false OR
    store_forge_private.consume_workload_claim(p,r,o,i,a,'other','EN_fixture_identity',c,e,repeat('7',64)) IS DISTINCT FROM false OR
    store_forge_private.consume_workload_claim(p,r,o,i,a,s,'EN_fixture_identity','bad',e,repeat('8',64)) IS DISTINCT FROM false OR
    store_forge_private.consume_workload_claim(p,r,o,i,a,s,'EN_fixture_identity',c,e-1000,repeat('9',64)) IS DISTINCT FROM false OR
    store_forge_private.consume_workload_claim(p,r,o,i,a,s,'EN_fixture_identity',c,e+1000,repeat('a',64)) IS DISTINCT FROM false OR
    store_forge_private.consume_workload_claim(p,r,o,i,a,s,'EN_fixture_identity',c,e,'bad') IS DISTINCT FROM false OR
    store_forge_private.consume_workload_claim(p,r,o,i,a,s,'EN_fixture_identity',c,NULL,repeat('b',64)) IS DISTINCT FROM false THEN
   RAISE EXCEPTION 'INVALID_CLAIM_ACCEPTED'; END IF;
 IF has_table_privilege(current_user,'store_forge_private.workload_enrollment','INSERT,UPDATE,DELETE,SELECT,TRUNCATE') OR
    has_table_privilege(current_user,'store_forge_private.workload_claim','INSERT,UPDATE,DELETE,SELECT,TRUNCATE') THEN
   RAISE EXCEPTION 'RUNTIME_TABLE_PRIVILEGE'; END IF;
END;
$test$;
RESET ROLE;
UPDATE store_forge_private.workload_enrollment SET enabled=false WHERE product_id='musitu-foundry-forge';
SET LOCAL ROLE store_forge_gate_runtime;
DO $test$
BEGIN
 IF store_forge_private.consume_workload_claim('musitu-foundry-forge','1475546994','285482095',
 'https://token.actions.githubusercontent.com','urn:musitu:store:forge:ci-fixture',
 'repo:evansmusitu@285482095/musitu_forge@1475546994:environment:forge-store','EN_fixture_identity',repeat('a',40),
 floor(extract(epoch from clock_timestamp()))::bigint+180,repeat('c',64)) IS DISTINCT FROM false
 THEN RAISE EXCEPTION 'REVOKED_ENROLLMENT_ACCEPTED'; END IF;
END;
$test$;
RESET ROLE;
DO $test$
BEGIN
 IF (SELECT count(*) FROM store_forge_private.workload_claim)<>1 THEN RAISE EXCEPTION 'UNEXPECTED_JOURNAL_ROWS'; END IF;
END;
$test$;

UPDATE store_forge_private.workload_enrollment SET enabled=true WHERE product_id='musitu-foundry-forge';

-- Session issuance must bind the consumed assertion and invalidate on enrollment change.
SET LOCAL ROLE store_forge_gate_runtime;
DO $session$
DECLARE e bigint:=floor(extract(epoch from clock_timestamp()))::bigint+100;
 c text:=repeat('a',40); d text:=repeat('3',64); s text:=repeat('d',64);
BEGIN
 IF store_forge_private.consume_workload_claim('musitu-foundry-forge','1475546994','285482095',
 'https://token.actions.githubusercontent.com','urn:musitu:store:forge:ci-fixture',
 'repo:evansmusitu@285482095/musitu_forge@1475546994:environment:forge-store','EN_fixture_identity',c,e+60,d) IS DISTINCT FROM true THEN RAISE EXCEPTION 'SESSION_CLAIM_NOT_CONSUMED'; END IF;
 IF store_forge_private.issue_access_session(d,s,c,e) IS DISTINCT FROM true THEN RAISE EXCEPTION 'VALID_SESSION_NOT_ISSUED'; END IF;
 IF store_forge_private.access_session_active(d,s,c,e) IS DISTINCT FROM true THEN RAISE EXCEPTION 'VALID_SESSION_INACTIVE'; END IF;
 IF store_forge_private.issue_access_session(d,repeat('e',64),c,e) IS DISTINCT FROM false OR
    store_forge_private.issue_access_session(repeat('f',64),repeat('e',64),c,e) IS DISTINCT FROM false OR
    store_forge_private.access_session_active(d,s,repeat('b',40),e) IS DISTINCT FROM false OR
    store_forge_private.access_session_active(d,s,c,e+1) IS DISTINCT FROM false OR
    store_forge_private.access_session_active(d,repeat('e',64),c,e) IS DISTINCT FROM false OR
    store_forge_private.access_session_active(d,s,c,e-1000) IS DISTINCT FROM false THEN RAISE EXCEPTION 'INVALID_SESSION_ACCEPTED'; END IF;
 IF store_forge_private.consume_workload_claim('musitu-foundry-forge','1475546994','285482095',
 'https://token.actions.githubusercontent.com','urn:musitu:store:forge:ci-fixture',
 'repo:evansmusitu@285482095/musitu_forge@1475546994:environment:forge-store','EN_fixture_identity',c,e+60,repeat('2',64)) IS DISTINCT FROM true THEN RAISE EXCEPTION 'SECOND_CLAIM_NOT_CONSUMED'; END IF;

 IF store_forge_private.submit_admission(d,s,c,e,repeat('4',64),123456) IS NULL THEN RAISE EXCEPTION 'VALID_ADMISSION_NOT_RECORDED'; END IF;
 DECLARE rec jsonb; again jsonb;
 BEGIN
 rec:=store_forge_private.submit_admission(d,s,c,e,repeat('4',64),123456);
 again:=store_forge_private.read_admission(d,s,c,e,(rec->>'id')::uuid);
 IF rec IS DISTINCT FROM again OR rec->>'status' IS DISTINCT FROM 'pending_artifact_verification' OR rec->>'productId' IS DISTINCT FROM 'musitu-foundry-forge' OR rec->>'sourceCommit' IS DISTINCT FROM c THEN RAISE EXCEPTION 'ADMISSION_RECEIPT_MISMATCH'; END IF;
 IF store_forge_private.submit_admission(d,s,c,e,repeat('4',64),123457) IS NOT NULL OR
    store_forge_private.submit_admission(d,s,c,e,repeat('5',64),0) IS NOT NULL OR
    store_forge_private.submit_admission(d,s,repeat('b',40),e,repeat('5',64),123) IS NOT NULL OR
    store_forge_private.submit_admission(d,repeat('f',64),c,e,repeat('5',64),123) IS NOT NULL THEN RAISE EXCEPTION 'INVALID_ADMISSION_ACCEPTED'; END IF;
 PERFORM set_config('store_test.admission_id',rec->>'id',true);
 END;


 DECLARE artifact jsonb; aid uuid:=current_setting('store_test.admission_id')::uuid;
 BEGIN
 IF store_forge_private.record_artifact(d,s,c,e,aid,repeat('5',64),123456,'private/forge/'||repeat('a',48)) IS NOT NULL OR
    store_forge_private.record_artifact(d,s,c,e,aid,repeat('4',64),123455,'private/forge/'||repeat('a',48)) IS NOT NULL OR
    store_forge_private.record_artifact(d,s,c,e,aid,repeat('4',64),123456,'public/forge/'||repeat('a',48)) IS NOT NULL THEN RAISE EXCEPTION 'INVALID_ARTIFACT_RECEIPT'; END IF;
 IF store_forge_private.request_review(d,s,c,e,aid,gen_random_uuid()) IS NOT NULL THEN RAISE EXCEPTION 'PREMATURE_REVIEW_REQUEST'; END IF;
 artifact:=store_forge_private.record_artifact(d,s,c,e,aid,repeat('4',64),123456,'private/forge/'||repeat('a',48));
 IF artifact IS NULL THEN RAISE EXCEPTION 'VALID_ARTIFACT_RECEIPT_NOT_RECORDED'; END IF;
 IF artifact->>'status' IS DISTINCT FROM 'quarantined_unscanned' OR artifact->>'admissionId' IS DISTINCT FROM aid::text OR
    artifact IS DISTINCT FROM store_forge_private.read_artifact_receipt(d,s,c,e,aid) OR
    artifact ? 'objectKey' THEN RAISE EXCEPTION 'ARTIFACT_RECEIPT_MISMATCH'; END IF;
 IF store_forge_private.record_artifact(d,s,c,e,aid,repeat('4',64),123456,'private/forge/'||repeat('b',48)) IS NOT NULL THEN RAISE EXCEPTION 'DUPLICATE_ARTIFACT_RECEIPT'; END IF;

 DECLARE review jsonb; rid uuid:=(artifact->>'id')::uuid;
 BEGIN
 IF store_forge_private.request_review(d,s,c,e,aid,gen_random_uuid()) IS NOT NULL OR
    store_forge_private.request_review(d,s,repeat('b',40),e,aid,rid) IS NOT NULL THEN RAISE EXCEPTION 'WRONG_ARTIFACT_REVIEW_ACCEPTED'; END IF;
 review:=store_forge_private.request_review(d,s,c,e,aid,rid);
 IF review IS NULL THEN RAISE EXCEPTION 'VALID_REVIEW_REQUEST_NOT_RECORDED'; END IF;
 IF review->>'status' IS DISTINCT FROM 'requested_unreviewed' OR review->>'artifactReceiptId' IS DISTINCT FROM rid::text OR
    review->>'admissionId' IS DISTINCT FROM aid::text OR
    review IS DISTINCT FROM store_forge_private.read_review_request(d,s,c,e,aid) OR
    review IS DISTINCT FROM store_forge_private.request_review(d,s,c,e,aid,rid) OR review ? 'objectKey'
 THEN RAISE EXCEPTION 'REVIEW_REQUEST_RECEIPT_MISMATCH'; END IF;
 IF has_table_privilege(current_user,'store_forge_private.review_request','INSERT,UPDATE,DELETE,SELECT,TRUNCATE') THEN RAISE EXCEPTION 'RUNTIME_REVIEW_TABLE_PRIVILEGE'; END IF;
 END;

 END;

 PERFORM set_config('store_test.session_expiry',e::text,true);
END;
$session$;
RESET ROLE;
UPDATE store_forge_private.workload_enrollment SET enabled=false WHERE product_id='musitu-foundry-forge';
SET LOCAL ROLE store_forge_gate_runtime;
DO $session$
BEGIN
 IF store_forge_private.access_session_active(repeat('3',64),repeat('d',64),repeat('a',40),current_setting('store_test.session_expiry')::bigint) IS DISTINCT FROM false THEN RAISE EXCEPTION 'DISABLED_SESSION_ACTIVE'; END IF;
 IF store_forge_private.read_admission(repeat('3',64),repeat('d',64),repeat('a',40),current_setting('store_test.session_expiry')::bigint,current_setting('store_test.admission_id')::uuid) IS NOT NULL THEN RAISE EXCEPTION 'REVOKED_ADMISSION_READ'; END IF;
 IF store_forge_private.read_artifact_receipt(repeat('3',64),repeat('d',64),repeat('a',40),current_setting('store_test.session_expiry')::bigint,current_setting('store_test.admission_id')::uuid) IS NOT NULL THEN RAISE EXCEPTION 'REVOKED_ARTIFACT_READ'; END IF;
 IF store_forge_private.read_review_request(repeat('3',64),repeat('d',64),repeat('a',40),current_setting('store_test.session_expiry')::bigint,current_setting('store_test.admission_id')::uuid) IS NOT NULL THEN RAISE EXCEPTION 'REVOKED_REVIEW_READ'; END IF;
END;
$session$;
RESET ROLE;
UPDATE store_forge_private.workload_enrollment SET enabled=true WHERE product_id='musitu-foundry-forge';
SET LOCAL ROLE store_forge_gate_runtime;
DO $session$
DECLARE e bigint:=current_setting('store_test.session_expiry')::bigint;
BEGIN
 IF store_forge_private.access_session_active(repeat('3',64),repeat('d',64),repeat('a',40),e) IS DISTINCT FROM false OR
    store_forge_private.issue_access_session(repeat('2',64),repeat('e',64),repeat('a',40),e) IS DISTINCT FROM false THEN RAISE EXCEPTION 'REVOKED_GENERATION_RESURRECTED'; END IF;
END;
$session$;
RESET ROLE;

ROLLBACK;
-- Separate disposable capacity fixtures. Old records count against total capacity.
BEGIN;
INSERT INTO store_forge_private.workload_enrollment(product_id,repository_id,owner_id,issuer,audience,subject,environment_node_id,enabled,max_claims_per_hour,max_admissions_per_hour,max_admissions_total,max_quarantine_bytes)
VALUES('musitu-foundry-forge','1475546994','285482095','https://token.actions.githubusercontent.com','urn:musitu:store:forge:ci-fixture','repo:evansmusitu@285482095/musitu_forge@1475546994:environment:forge-store','EN_fixture_identity',true,5,5,2,10);
SET LOCAL ROLE store_forge_gate_runtime;
DO $quota$
DECLARE c text:=repeat('a',40); d text:=repeat('1',64); s text:=repeat('2',64); e bigint:=floor(extract(epoch from clock_timestamp()))::bigint+100;
 a jsonb; b jsonb;
BEGIN
 IF store_forge_private.consume_workload_claim('musitu-foundry-forge','1475546994','285482095','https://token.actions.githubusercontent.com','urn:musitu:store:forge:ci-fixture','repo:evansmusitu@285482095/musitu_forge@1475546994:environment:forge-store','EN_fixture_identity',c,e+60,d) IS DISTINCT FROM true OR
    store_forge_private.issue_access_session(d,s,c,e) IS DISTINCT FROM true THEN RAISE EXCEPTION 'QUOTA_FIXTURE_FAILED'; END IF;
 a:=store_forge_private.submit_admission(d,s,c,e,repeat('3',64),6);
 b:=store_forge_private.submit_admission(d,s,c,e,repeat('4',64),6);
 IF a IS NULL OR b IS NULL THEN RAISE EXCEPTION 'QUOTA_VALID_ADMISSION_DENIED'; END IF;
 IF store_forge_private.submit_admission(d,s,c,e,repeat('5',64),1) IS NOT NULL THEN RAISE EXCEPTION 'TOTAL_ADMISSION_CAP_BYPASSED'; END IF;
 IF store_forge_private.submit_admission(d,s,c,e,repeat('3',64),6) IS DISTINCT FROM a THEN RAISE EXCEPTION 'QUOTA_RETRY_DENIED'; END IF;
 IF store_forge_private.record_artifact(d,s,c,e,(a->>'id')::uuid,repeat('3',64),6,'private/forge/'||repeat('a',48)) IS NULL THEN RAISE EXCEPTION 'QUOTA_VALID_ARTIFACT_DENIED'; END IF;
 IF store_forge_private.record_artifact(d,s,c,e,(b->>'id')::uuid,repeat('4',64),6,'private/forge/'||repeat('b',48)) IS NOT NULL THEN RAISE EXCEPTION 'QUARANTINE_CAP_BYPASSED'; END IF;
END;
$quota$;
RESET ROLE;
ROLLBACK;
