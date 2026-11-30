-- Disposable database only, rollback every fixture. No production enrollment.
BEGIN;
INSERT INTO store_forge_private.workload_enrollment(product_id,repository_id,owner_id,issuer,audience,subject,enabled)
VALUES('musitu-foundry-forge','1475546994','285482095','https://token.actions.githubusercontent.com',
 'urn:musitu:store:forge:ci-fixture','repo:evansmusitu@285482095/musitu_forge@1475546994:environment:forge-store',true);
SET LOCAL ROLE store_forge_gate_runtime;
DO $test$
DECLARE
 p text:='musitu-foundry-forge'; r text:='1475546994'; o text:='285482095';
 i text:='https://token.actions.githubusercontent.com'; a text:='urn:musitu:store:forge:ci-fixture';
 s text:='repo:evansmusitu@285482095/musitu_forge@1475546994:environment:forge-store';
 c text:=repeat('a',40); e bigint:=floor(extract(epoch from clock_timestamp()))::bigint+180;
BEGIN
 IF store_forge_private.consume_workload_claim(p,r,o,i,a,s,c,e,repeat('1',64)) IS DISTINCT FROM true THEN
  RAISE EXCEPTION 'VALID_CLAIM_NOT_CONSUMED'; END IF;
 IF store_forge_private.consume_workload_claim(p,r,o,i,a,s,c,e,repeat('1',64)) IS DISTINCT FROM false THEN
  RAISE EXCEPTION 'REPLAY_ACCEPTED'; END IF;
 IF store_forge_private.consume_workload_claim('other',r,o,i,a,s,c,e,repeat('2',64)) IS DISTINCT FROM false OR
    store_forge_private.consume_workload_claim(p,'other',o,i,a,s,c,e,repeat('3',64)) IS DISTINCT FROM false OR
    store_forge_private.consume_workload_claim(p,r,'other',i,a,s,c,e,repeat('4',64)) IS DISTINCT FROM false OR
    store_forge_private.consume_workload_claim(p,r,o,'other',a,s,c,e,repeat('5',64)) IS DISTINCT FROM false OR
    store_forge_private.consume_workload_claim(p,r,o,i,'other',s,c,e,repeat('6',64)) IS DISTINCT FROM false OR
    store_forge_private.consume_workload_claim(p,r,o,i,a,'other',c,e,repeat('7',64)) IS DISTINCT FROM false OR
    store_forge_private.consume_workload_claim(p,r,o,i,a,s,'bad',e,repeat('8',64)) IS DISTINCT FROM false OR
    store_forge_private.consume_workload_claim(p,r,o,i,a,s,c,e-1000,repeat('9',64)) IS DISTINCT FROM false OR
    store_forge_private.consume_workload_claim(p,r,o,i,a,s,c,e+1000,repeat('a',64)) IS DISTINCT FROM false OR
    store_forge_private.consume_workload_claim(p,r,o,i,a,s,c,e,'bad') IS DISTINCT FROM false OR
    store_forge_private.consume_workload_claim(p,r,o,i,a,s,c,NULL,repeat('b',64)) IS DISTINCT FROM false THEN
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
 'repo:evansmusitu@285482095/musitu_forge@1475546994:environment:forge-store',repeat('a',40),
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
 'repo:evansmusitu@285482095/musitu_forge@1475546994:environment:forge-store',c,e+60,d) IS DISTINCT FROM true THEN RAISE EXCEPTION 'SESSION_CLAIM_NOT_CONSUMED'; END IF;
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
 'repo:evansmusitu@285482095/musitu_forge@1475546994:environment:forge-store',c,e+60,repeat('2',64)) IS DISTINCT FROM true THEN RAISE EXCEPTION 'SECOND_CLAIM_NOT_CONSUMED'; END IF;
 PERFORM set_config('store_test.session_expiry',e::text,true);
END;
$session$;
RESET ROLE;
UPDATE store_forge_private.workload_enrollment SET enabled=false WHERE product_id='musitu-foundry-forge';
SET LOCAL ROLE store_forge_gate_runtime;
DO $session$
BEGIN
 IF store_forge_private.access_session_active(repeat('3',64),repeat('d',64),repeat('a',40),current_setting('store_test.session_expiry')::bigint) IS DISTINCT FROM false THEN RAISE EXCEPTION 'DISABLED_SESSION_ACTIVE'; END IF;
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
