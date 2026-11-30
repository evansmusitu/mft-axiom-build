-- Candidate only. Never apply to the existing Store staging/production database without reviewed migration and role provisioning.
BEGIN;
CREATE ROLE store_forge_gate_runtime NOLOGIN;
CREATE SCHEMA store_forge_private;
REVOKE ALL ON SCHEMA store_forge_private FROM PUBLIC;
CREATE TABLE store_forge_private.workload_enrollment (
 product_id text PRIMARY KEY CHECK(product_id='musitu-foundry-forge'),
 repository_id text NOT NULL CHECK(repository_id='1475546994'),
 owner_id text NOT NULL CHECK(owner_id='285482095'),
 issuer text NOT NULL CHECK(issuer='https://token.actions.githubusercontent.com'),
 audience text NOT NULL CHECK(length(audience) BETWEEN 10 AND 256),
 subject text NOT NULL CHECK(subject IN ('repo:evansmusitu/musitu_forge:environment:forge-store','repo:evansmusitu@285482095/musitu_forge@1475546994:environment:forge-store')),
 enabled boolean NOT NULL DEFAULT false
);
CREATE TABLE store_forge_private.workload_claim (
 replay_digest text PRIMARY KEY CHECK(replay_digest ~ '^[a-f0-9]{64}$'),
 product_id text NOT NULL REFERENCES store_forge_private.workload_enrollment(product_id),
 source_commit text NOT NULL CHECK(source_commit ~ '^[a-f0-9]{40}$'),
 expires_unix bigint NOT NULL,
 claimed_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
REVOKE ALL ON ALL TABLES IN SCHEMA store_forge_private FROM PUBLIC,store_forge_gate_runtime;
CREATE FUNCTION store_forge_private.consume_workload_claim(
 p_product text,p_repository text,p_owner text,p_issuer text,p_audience text,p_subject text,
 p_commit text,p_expires bigint,p_digest text
) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,store_forge_private
AS $fn$
BEGIN
 RETURN false;
END;
$fn$;
REVOKE ALL ON FUNCTION store_forge_private.consume_workload_claim(text,text,text,text,text,text,text,bigint,text) FROM PUBLIC;
GRANT USAGE ON SCHEMA store_forge_private TO store_forge_gate_runtime;
GRANT EXECUTE ON FUNCTION store_forge_private.consume_workload_claim(text,text,text,text,text,text,text,bigint,text) TO store_forge_gate_runtime;
COMMIT;
