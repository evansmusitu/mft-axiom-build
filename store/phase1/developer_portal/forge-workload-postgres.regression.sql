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
ROLLBACK;
