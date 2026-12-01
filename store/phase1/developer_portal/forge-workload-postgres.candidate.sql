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
 environment_node_id text NOT NULL CHECK(environment_node_id ~ '^[A-Za-z0-9_+/=-]{8,200}
 generation bigint NOT NULL DEFAULT 1 CHECK(generation>0),
 max_claims_per_hour integer NOT NULL DEFAULT 60 CHECK(max_claims_per_hour BETWEEN 1 AND 600),
 max_admissions_per_hour integer NOT NULL DEFAULT 20 CHECK(max_admissions_per_hour BETWEEN 1 AND 100),
 max_admissions_total integer NOT NULL DEFAULT 256 CHECK(max_admissions_total BETWEEN 1 AND 10000),
 max_quarantine_bytes bigint NOT NULL DEFAULT 1073741824 CHECK(max_quarantine_bytes BETWEEN 1 AND 17179869184)
);
CREATE TABLE store_forge_private.workload_claim (
 replay_digest text PRIMARY KEY CHECK(replay_digest ~ '^[a-f0-9]{64}$'),
 product_id text NOT NULL REFERENCES store_forge_private.workload_enrollment(product_id),
 source_commit text NOT NULL CHECK(source_commit ~ '^[a-f0-9]{40}$'),
 expires_unix bigint NOT NULL,
 enrollment_generation bigint NOT NULL CHECK(enrollment_generation>0),
 claimed_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX workload_claim_recent_idx ON store_forge_private.workload_claim(product_id,claimed_at);
REVOKE ALL ON ALL TABLES IN SCHEMA store_forge_private FROM PUBLIC,store_forge_gate_runtime;
CREATE FUNCTION store_forge_private.consume_workload_claim(
 p_product text,p_repository text,p_owner text,p_issuer text,p_audience text,p_subject text,p_environment text,
 p_commit text,p_expires bigint,p_digest text
) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,store_forge_private
AS $fn$
DECLARE
 current_epoch bigint;
 enrolled boolean;
 current_generation bigint;
 claim_limit integer;
BEGIN
 current_epoch:=floor(extract(epoch from clock_timestamp()))::bigint;
 IF p_product IS DISTINCT FROM 'musitu-foundry-forge' OR
    p_repository IS DISTINCT FROM '1475546994' OR p_owner IS DISTINCT FROM '285482095' OR
    p_issuer IS DISTINCT FROM 'https://token.actions.githubusercontent.com' OR
    p_audience IS NULL OR length(p_audience) NOT BETWEEN 10 AND 256 OR
    p_subject IS NULL OR p_commit IS NULL OR p_commit !~ '^[a-f0-9]{40}$' OR
    p_digest IS NULL OR p_digest !~ '^[a-f0-9]{64}$' OR
    p_expires IS NULL OR p_expires<=current_epoch OR p_expires>current_epoch+300 THEN
  RETURN false;
 END IF;
 -- Serialize enrollment revocation with assertion consumption. Only the
 -- independently administered enrollment may authorize this fixed product.
 SELECT enabled,generation,max_claims_per_hour INTO enrolled,current_generation,claim_limit FROM store_forge_private.workload_enrollment
 WHERE product_id=p_product AND repository_id=p_repository AND owner_id=p_owner
 AND issuer=p_issuer AND audience=p_audience AND subject=p_subject FOR UPDATE;
 IF enrolled IS DISTINCT FROM true THEN RETURN false; END IF;
 IF (SELECT count(*) FROM store_forge_private.workload_claim WHERE product_id=p_product
     AND claimed_at>=clock_timestamp()-interval '1 hour')>=claim_limit THEN RETURN false; END IF;
 IF p_expires<=floor(extract(epoch from clock_timestamp()))::bigint THEN RETURN false; END IF;
 INSERT INTO store_forge_private.workload_claim(replay_digest,product_id,source_commit,expires_unix,enrollment_generation)
 VALUES(p_digest,p_product,p_commit,p_expires,current_generation)
 ON CONFLICT(replay_digest) DO NOTHING;
 RETURN FOUND;
END;
$fn$;
REVOKE ALL ON FUNCTION store_forge_private.consume_workload_claim(text,text,text,text,text,text,text,text,bigint,text) FROM PUBLIC;
GRANT USAGE ON SCHEMA store_forge_private TO store_forge_gate_runtime;
GRANT EXECUTE ON FUNCTION store_forge_private.consume_workload_claim(text,text,text,text,text,text,text,text,bigint,text) TO store_forge_gate_runtime;


-- Any administrative enrollment change invalidates earlier assertions and sessions.
CREATE FUNCTION store_forge_private.advance_enrollment_generation() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,store_forge_private AS $fn$
BEGIN
 NEW.generation:=OLD.generation+1;
 RETURN NEW;
END;
$fn$;
REVOKE ALL ON FUNCTION store_forge_private.advance_enrollment_generation() FROM PUBLIC;
CREATE TRIGGER workload_enrollment_generation BEFORE UPDATE ON store_forge_private.workload_enrollment
FOR EACH ROW EXECUTE FUNCTION store_forge_private.advance_enrollment_generation();

CREATE TABLE store_forge_private.access_session (
 session_digest text PRIMARY KEY CHECK(session_digest ~ '^[a-f0-9]{64}$'),
 replay_digest text NOT NULL UNIQUE REFERENCES store_forge_private.workload_claim(replay_digest),
 expires_unix bigint NOT NULL,
 issued_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
REVOKE ALL ON store_forge_private.access_session FROM PUBLIC,store_forge_gate_runtime;

CREATE FUNCTION store_forge_private.issue_access_session(p_claim text,p_session text,p_commit text,p_expires bigint)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,store_forge_private AS $fn$
DECLARE
 epoch bigint;
 g bigint;
BEGIN
 epoch:=floor(extract(epoch from clock_timestamp()))::bigint;
 IF p_claim IS NULL OR p_claim !~ '^[a-f0-9]{64}$' OR
    p_session IS NULL OR p_session !~ '^[a-f0-9]{64}$' OR
    p_commit IS NULL OR p_commit !~ '^[a-f0-9]{40}$' OR
    p_expires IS NULL OR p_expires<=epoch OR p_expires>epoch+120 THEN RETURN false; END IF;
 SELECT generation INTO g FROM store_forge_private.workload_enrollment
 WHERE product_id='musitu-foundry-forge' AND enabled FOR UPDATE;
 IF g IS NULL THEN RETURN false; END IF;
 epoch:=floor(extract(epoch from clock_timestamp()))::bigint;
 IF p_expires<=epoch THEN RETURN false; END IF;
 INSERT INTO store_forge_private.access_session(session_digest,replay_digest,expires_unix)
 SELECT p_session,c.replay_digest,p_expires FROM store_forge_private.workload_claim c
 WHERE c.replay_digest=p_claim AND c.product_id='musitu-foundry-forge' AND c.source_commit=p_commit
 AND c.enrollment_generation=g AND c.expires_unix>=p_expires
 ON CONFLICT DO NOTHING;
 RETURN FOUND;
END;
$fn$;

CREATE FUNCTION store_forge_private.access_session_active(p_claim text,p_session text,p_commit text,p_expires bigint)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,store_forge_private AS $fn$
DECLARE
 g bigint;
 epoch bigint;
BEGIN
 IF p_claim IS NULL OR p_claim !~ '^[a-f0-9]{64}$' OR
    p_session IS NULL OR p_session !~ '^[a-f0-9]{64}$' OR
    p_commit IS NULL OR p_commit !~ '^[a-f0-9]{40}$' OR p_expires IS NULL THEN RETURN false; END IF;
 SELECT generation INTO g FROM store_forge_private.workload_enrollment
 WHERE product_id='musitu-foundry-forge' AND enabled FOR SHARE;
 IF g IS NULL THEN RETURN false; END IF;
 epoch:=floor(extract(epoch from clock_timestamp()))::bigint;
 IF p_expires<=epoch THEN RETURN false; END IF;
 RETURN EXISTS(SELECT 1 FROM store_forge_private.access_session a
 JOIN store_forge_private.workload_claim c ON c.replay_digest=a.replay_digest
 WHERE a.session_digest=p_session AND a.replay_digest=p_claim AND a.expires_unix=p_expires
 AND c.product_id='musitu-foundry-forge' AND c.source_commit=p_commit
 AND c.enrollment_generation=g AND c.expires_unix>=p_expires);
END;
$fn$;
REVOKE ALL ON FUNCTION store_forge_private.issue_access_session(text,text,text,bigint),store_forge_private.access_session_active(text,text,text,bigint) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION store_forge_private.issue_access_session(text,text,text,bigint),store_forge_private.access_session_active(text,text,text,bigint) TO store_forge_gate_runtime;



-- Only pending metadata. Artifact bytes, signing, publication and review are separate gates.
CREATE TABLE store_forge_private.admission (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 product_id text NOT NULL CHECK(product_id='musitu-foundry-forge'),
 source_commit text NOT NULL CHECK(source_commit ~ '^[a-f0-9]{40}$'),
 artifact_sha256 text NOT NULL CHECK(artifact_sha256 ~ '^[a-f0-9]{64}$'),
 artifact_bytes bigint NOT NULL CHECK(artifact_bytes BETWEEN 1 AND 1073741824),
 created_by text NOT NULL REFERENCES store_forge_private.access_session(session_digest),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE(product_id,source_commit,artifact_sha256)
);
CREATE INDEX admission_recent_idx ON store_forge_private.admission(product_id,created_at);
REVOKE ALL ON store_forge_private.admission FROM PUBLIC,store_forge_gate_runtime;

CREATE FUNCTION store_forge_private.submit_admission(p_claim text,p_session text,p_commit text,p_expires bigint,p_sha text,p_bytes bigint)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,store_forge_private AS $fn$
DECLARE
 a store_forge_private.admission%ROWTYPE;
 hourly_limit integer;
 total_limit integer;
BEGIN
 IF p_sha IS NULL OR p_sha !~ '^[a-f0-9]{64}$' OR p_bytes IS NULL OR p_bytes NOT BETWEEN 1 AND 1073741824 THEN RETURN NULL; END IF;
 -- Serialize quota checks with all claim consumption, enrollment changes, and artifact writes.
 SELECT max_admissions_per_hour,max_admissions_total INTO hourly_limit,total_limit
 FROM store_forge_private.workload_enrollment WHERE product_id='musitu-foundry-forge' AND enabled FOR UPDATE;
 IF hourly_limit IS NULL OR store_forge_private.access_session_active(p_claim,p_session,p_commit,p_expires) IS DISTINCT FROM true THEN RETURN NULL; END IF;
 SELECT * INTO a FROM store_forge_private.admission
 WHERE product_id='musitu-foundry-forge' AND source_commit=p_commit AND artifact_sha256=p_sha;
 IF NOT FOUND THEN
  IF (SELECT count(*) FROM store_forge_private.admission WHERE product_id='musitu-foundry-forge')>=total_limit OR
     (SELECT count(*) FROM store_forge_private.admission WHERE product_id='musitu-foundry-forge' AND created_at>=clock_timestamp()-interval '1 hour')>=hourly_limit
     THEN RETURN NULL; END IF;
  IF p_expires<=floor(extract(epoch from clock_timestamp()))::bigint THEN RETURN NULL; END IF;
  INSERT INTO store_forge_private.admission(product_id,source_commit,artifact_sha256,artifact_bytes,created_by)
  VALUES('musitu-foundry-forge',p_commit,p_sha,p_bytes,p_session)
  ON CONFLICT(product_id,source_commit,artifact_sha256) DO NOTHING;
  SELECT * INTO a FROM store_forge_private.admission
  WHERE product_id='musitu-foundry-forge' AND source_commit=p_commit AND artifact_sha256=p_sha;
 END IF;
 IF NOT FOUND OR a.artifact_bytes<>p_bytes THEN RETURN NULL; END IF;
 RETURN jsonb_build_object('id',a.id,'productId',a.product_id,'sourceCommit',a.source_commit,
 'artifactSha256',a.artifact_sha256,'artifactBytes',a.artifact_bytes,'status','pending_artifact_verification');
END;
$fn$;

CREATE FUNCTION store_forge_private.read_admission(p_claim text,p_session text,p_commit text,p_expires bigint,p_id uuid)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,store_forge_private AS $fn$
DECLARE
 a store_forge_private.admission%ROWTYPE;
BEGIN
 IF p_id IS NULL OR store_forge_private.access_session_active(p_claim,p_session,p_commit,p_expires) IS DISTINCT FROM true THEN RETURN NULL; END IF;
 SELECT * INTO a FROM store_forge_private.admission WHERE id=p_id AND product_id='musitu-foundry-forge' AND source_commit=p_commit;
 IF NOT FOUND THEN RETURN NULL; END IF;
 RETURN jsonb_build_object('id',a.id,'productId',a.product_id,'sourceCommit',a.source_commit,
 'artifactSha256',a.artifact_sha256,'artifactBytes',a.artifact_bytes,'status','pending_artifact_verification');
END;
$fn$;
REVOKE ALL ON FUNCTION store_forge_private.submit_admission(text,text,text,bigint,text,bigint),store_forge_private.read_admission(text,text,text,bigint,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION store_forge_private.submit_admission(text,text,text,bigint,text,bigint),store_forge_private.read_admission(text,text,text,bigint,uuid) TO store_forge_gate_runtime;



-- Private object binding only. Receipt does not authorize signature, malware, license or release clearance.
CREATE TABLE store_forge_private.artifact_receipt (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 admission_id uuid NOT NULL UNIQUE REFERENCES store_forge_private.admission(id),
 object_key text NOT NULL UNIQUE CHECK(object_key ~ '^private/forge/[0-9a-f]{48}$'),
 created_by text NOT NULL REFERENCES store_forge_private.access_session(session_digest),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
REVOKE ALL ON store_forge_private.artifact_receipt FROM PUBLIC,store_forge_gate_runtime;

CREATE FUNCTION store_forge_private.record_artifact(p_claim text,p_session text,p_commit text,p_expires bigint,p_admission uuid,p_sha text,p_bytes bigint,p_key text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,store_forge_private AS $fn$
DECLARE
 a store_forge_private.admission%ROWTYPE;
 receipt_id uuid;
 byte_limit bigint;
BEGIN
 IF p_admission IS NULL OR p_sha IS NULL OR p_sha !~ '^[a-f0-9]{64}$' OR p_bytes IS NULL OR p_bytes NOT BETWEEN 1 AND 1073741824 OR
    p_key IS NULL OR p_key !~ '^private/forge/[0-9a-f]{48}$' THEN RETURN NULL; END IF;
 SELECT max_quarantine_bytes INTO byte_limit FROM store_forge_private.workload_enrollment
 WHERE product_id='musitu-foundry-forge' AND enabled FOR UPDATE;
 IF byte_limit IS NULL OR store_forge_private.access_session_active(p_claim,p_session,p_commit,p_expires) IS DISTINCT FROM true THEN RETURN NULL; END IF;
 SELECT * INTO a FROM store_forge_private.admission WHERE id=p_admission AND product_id='musitu-foundry-forge' AND source_commit=p_commit
 AND artifact_sha256=p_sha AND artifact_bytes=p_bytes;
 IF NOT FOUND THEN RETURN NULL; END IF;
 IF (SELECT coalesce(sum(x.artifact_bytes),0) FROM store_forge_private.artifact_receipt r
 JOIN store_forge_private.admission x ON x.id=r.admission_id WHERE x.product_id='musitu-foundry-forge')+p_bytes>byte_limit THEN RETURN NULL; END IF;
 IF p_expires<=floor(extract(epoch from clock_timestamp()))::bigint THEN RETURN NULL; END IF;
 INSERT INTO store_forge_private.artifact_receipt(admission_id,object_key,created_by)
 VALUES(p_admission,p_key,p_session) ON CONFLICT DO NOTHING RETURNING id INTO receipt_id;
 IF receipt_id IS NULL THEN RETURN NULL; END IF;
 RETURN jsonb_build_object('id',receipt_id,'admissionId',a.id,'productId',a.product_id,'sourceCommit',a.source_commit,
 'artifactSha256',a.artifact_sha256,'artifactBytes',a.artifact_bytes,'status','quarantined_unscanned');
END;
$fn$;
CREATE FUNCTION store_forge_private.read_artifact_receipt(p_claim text,p_session text,p_commit text,p_expires bigint,p_admission uuid)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,store_forge_private AS $fn$
DECLARE
 result jsonb;
BEGIN
 IF p_admission IS NULL OR store_forge_private.access_session_active(p_claim,p_session,p_commit,p_expires) IS DISTINCT FROM true THEN RETURN NULL; END IF;
 SELECT jsonb_build_object('id',r.id,'admissionId',a.id,'productId',a.product_id,'sourceCommit',a.source_commit,
 'artifactSha256',a.artifact_sha256,'artifactBytes',a.artifact_bytes,'status','quarantined_unscanned') INTO result
 FROM store_forge_private.artifact_receipt r JOIN store_forge_private.admission a ON a.id=r.admission_id
 WHERE a.id=p_admission AND a.product_id='musitu-foundry-forge' AND a.source_commit=p_commit;
 RETURN result;
END;
$fn$;
REVOKE ALL ON FUNCTION store_forge_private.record_artifact(text,text,text,bigint,uuid,text,bigint,text),store_forge_private.read_artifact_receipt(text,text,text,bigint,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION store_forge_private.record_artifact(text,text,text,bigint,uuid,text,bigint,text),store_forge_private.read_artifact_receipt(text,text,text,bigint,uuid) TO store_forge_gate_runtime;


CREATE TABLE store_forge_private.review_request (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 artifact_receipt_id uuid NOT NULL UNIQUE REFERENCES store_forge_private.artifact_receipt(id),
 requested_by text NOT NULL REFERENCES store_forge_private.access_session(session_digest),
 requested_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
REVOKE ALL ON store_forge_private.review_request FROM PUBLIC,store_forge_gate_runtime;
-- The machine may request independent review, but cannot issue reviewer decisions.
CREATE FUNCTION store_forge_private.request_review(p_claim text,p_session text,p_commit text,p_expires bigint,p_admission uuid,p_artifact uuid)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,store_forge_private AS $fn$
DECLARE
 a store_forge_private.admission%ROWTYPE;
 request_id uuid;
BEGIN
 IF p_admission IS NULL OR p_artifact IS NULL OR
 store_forge_private.access_session_active(p_claim,p_session,p_commit,p_expires) IS DISTINCT FROM true THEN RETURN NULL; END IF;
 SELECT a0.* INTO a FROM store_forge_private.admission a0 JOIN store_forge_private.artifact_receipt r ON r.admission_id=a0.id
 WHERE a0.id=p_admission AND a0.product_id='musitu-foundry-forge' AND a0.source_commit=p_commit AND r.id=p_artifact;
 IF NOT FOUND THEN RETURN NULL; END IF;
 INSERT INTO store_forge_private.review_request(artifact_receipt_id,requested_by)
 VALUES(p_artifact,p_session) ON CONFLICT(artifact_receipt_id) DO NOTHING;
 SELECT id INTO request_id FROM store_forge_private.review_request WHERE artifact_receipt_id=p_artifact;
 IF request_id IS NULL THEN RETURN NULL; END IF;
 RETURN jsonb_build_object('id',request_id,'admissionId',a.id,'artifactReceiptId',p_artifact,'productId',a.product_id,
 'sourceCommit',a.source_commit,'artifactSha256',a.artifact_sha256,'artifactBytes',a.artifact_bytes,'status','requested_unreviewed');
END;
$fn$;
CREATE FUNCTION store_forge_private.read_review_request(p_claim text,p_session text,p_commit text,p_expires bigint,p_admission uuid)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,store_forge_private AS $fn$
DECLARE result jsonb;
BEGIN
 IF p_admission IS NULL OR store_forge_private.access_session_active(p_claim,p_session,p_commit,p_expires) IS DISTINCT FROM true THEN RETURN NULL; END IF;
 SELECT jsonb_build_object('id',q.id,'admissionId',a.id,'artifactReceiptId',r.id,'productId',a.product_id,'sourceCommit',a.source_commit,
 'artifactSha256',a.artifact_sha256,'artifactBytes',a.artifact_bytes,'status','requested_unreviewed') INTO result
 FROM store_forge_private.review_request q JOIN store_forge_private.artifact_receipt r ON r.id=q.artifact_receipt_id
 JOIN store_forge_private.admission a ON a.id=r.admission_id
 WHERE a.id=p_admission AND a.product_id='musitu-foundry-forge' AND a.source_commit=p_commit;
 RETURN result;
END;
$fn$;
REVOKE ALL ON FUNCTION store_forge_private.request_review(text,text,text,bigint,uuid,uuid),store_forge_private.read_review_request(text,text,text,bigint,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION store_forge_private.request_review(text,text,text,bigint,uuid,uuid),store_forge_private.read_review_request(text,text,text,bigint,uuid) TO store_forge_gate_runtime;

-- Separate hosted metadata-only capability. Never inherit the laboratory artifact/review role.
CREATE ROLE store_forge_metadata_runtime NOLOGIN;
GRANT USAGE ON SCHEMA store_forge_private TO store_forge_metadata_runtime;
GRANT EXECUTE ON FUNCTION store_forge_private.consume_workload_claim(text,text,text,text,text,text,text,text,bigint,text),
 store_forge_private.issue_access_session(text,text,text,bigint),
 store_forge_private.access_session_active(text,text,text,bigint),
 store_forge_private.submit_admission(text,text,text,bigint,text,bigint),
 store_forge_private.read_admission(text,text,text,bigint,uuid)
 TO store_forge_metadata_runtime;

COMMIT;
),
 enabled boolean NOT NULL DEFAULT false,
 generation bigint NOT NULL DEFAULT 1 CHECK(generation>0),
 max_claims_per_hour integer NOT NULL DEFAULT 60 CHECK(max_claims_per_hour BETWEEN 1 AND 600),
 max_admissions_per_hour integer NOT NULL DEFAULT 20 CHECK(max_admissions_per_hour BETWEEN 1 AND 100),
 max_admissions_total integer NOT NULL DEFAULT 256 CHECK(max_admissions_total BETWEEN 1 AND 10000),
 max_quarantine_bytes bigint NOT NULL DEFAULT 1073741824 CHECK(max_quarantine_bytes BETWEEN 1 AND 17179869184)
);
CREATE TABLE store_forge_private.workload_claim (
 replay_digest text PRIMARY KEY CHECK(replay_digest ~ '^[a-f0-9]{64}$'),
 product_id text NOT NULL REFERENCES store_forge_private.workload_enrollment(product_id),
 source_commit text NOT NULL CHECK(source_commit ~ '^[a-f0-9]{40}$'),
 expires_unix bigint NOT NULL,
 enrollment_generation bigint NOT NULL CHECK(enrollment_generation>0),
 claimed_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX workload_claim_recent_idx ON store_forge_private.workload_claim(product_id,claimed_at);
REVOKE ALL ON ALL TABLES IN SCHEMA store_forge_private FROM PUBLIC,store_forge_gate_runtime;
CREATE FUNCTION store_forge_private.consume_workload_claim(
 p_product text,p_repository text,p_owner text,p_issuer text,p_audience text,p_subject text,
 p_commit text,p_expires bigint,p_digest text
) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,store_forge_private
AS $fn$
DECLARE
 current_epoch bigint;
 enrolled boolean;
 current_generation bigint;
 claim_limit integer;
BEGIN
 current_epoch:=floor(extract(epoch from clock_timestamp()))::bigint;
 IF p_product IS DISTINCT FROM 'musitu-foundry-forge' OR
    p_repository IS DISTINCT FROM '1475546994' OR p_owner IS DISTINCT FROM '285482095' OR
    p_issuer IS DISTINCT FROM 'https://token.actions.githubusercontent.com' OR
    p_audience IS NULL OR length(p_audience) NOT BETWEEN 10 AND 256 OR
    p_subject IS NULL OR p_commit IS NULL OR p_commit !~ '^[a-f0-9]{40}$' OR
    p_digest IS NULL OR p_digest !~ '^[a-f0-9]{64}$' OR
    p_expires IS NULL OR p_expires<=current_epoch OR p_expires>current_epoch+300 THEN
  RETURN false;
 END IF;
 -- Serialize enrollment revocation with assertion consumption. Only the
 -- independently administered enrollment may authorize this fixed product.
 SELECT enabled,generation,max_claims_per_hour INTO enrolled,current_generation,claim_limit FROM store_forge_private.workload_enrollment
 WHERE product_id=p_product AND repository_id=p_repository AND owner_id=p_owner
 AND issuer=p_issuer AND audience=p_audience AND subject=p_subject FOR UPDATE;
 IF enrolled IS DISTINCT FROM true THEN RETURN false; END IF;
 IF (SELECT count(*) FROM store_forge_private.workload_claim WHERE product_id=p_product
     AND claimed_at>=clock_timestamp()-interval '1 hour')>=claim_limit THEN RETURN false; END IF;
 IF p_expires<=floor(extract(epoch from clock_timestamp()))::bigint THEN RETURN false; END IF;
 INSERT INTO store_forge_private.workload_claim(replay_digest,product_id,source_commit,expires_unix,enrollment_generation)
 VALUES(p_digest,p_product,p_commit,p_expires,current_generation)
 ON CONFLICT(replay_digest) DO NOTHING;
 RETURN FOUND;
END;
$fn$;
REVOKE ALL ON FUNCTION store_forge_private.consume_workload_claim(text,text,text,text,text,text,text,text,bigint,text) FROM PUBLIC;
GRANT USAGE ON SCHEMA store_forge_private TO store_forge_gate_runtime;
GRANT EXECUTE ON FUNCTION store_forge_private.consume_workload_claim(text,text,text,text,text,text,text,text,bigint,text) TO store_forge_gate_runtime;


-- Any administrative enrollment change invalidates earlier assertions and sessions.
CREATE FUNCTION store_forge_private.advance_enrollment_generation() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,store_forge_private AS $fn$
BEGIN
 NEW.generation:=OLD.generation+1;
 RETURN NEW;
END;
$fn$;
REVOKE ALL ON FUNCTION store_forge_private.advance_enrollment_generation() FROM PUBLIC;
CREATE TRIGGER workload_enrollment_generation BEFORE UPDATE ON store_forge_private.workload_enrollment
FOR EACH ROW EXECUTE FUNCTION store_forge_private.advance_enrollment_generation();

CREATE TABLE store_forge_private.access_session (
 session_digest text PRIMARY KEY CHECK(session_digest ~ '^[a-f0-9]{64}$'),
 replay_digest text NOT NULL UNIQUE REFERENCES store_forge_private.workload_claim(replay_digest),
 expires_unix bigint NOT NULL,
 issued_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
REVOKE ALL ON store_forge_private.access_session FROM PUBLIC,store_forge_gate_runtime;

CREATE FUNCTION store_forge_private.issue_access_session(p_claim text,p_session text,p_commit text,p_expires bigint)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,store_forge_private AS $fn$
DECLARE
 epoch bigint;
 g bigint;
BEGIN
 epoch:=floor(extract(epoch from clock_timestamp()))::bigint;
 IF p_claim IS NULL OR p_claim !~ '^[a-f0-9]{64}$' OR
    p_session IS NULL OR p_session !~ '^[a-f0-9]{64}$' OR
    p_commit IS NULL OR p_commit !~ '^[a-f0-9]{40}$' OR
    p_expires IS NULL OR p_expires<=epoch OR p_expires>epoch+120 THEN RETURN false; END IF;
 SELECT generation INTO g FROM store_forge_private.workload_enrollment
 WHERE product_id='musitu-foundry-forge' AND enabled FOR UPDATE;
 IF g IS NULL THEN RETURN false; END IF;
 epoch:=floor(extract(epoch from clock_timestamp()))::bigint;
 IF p_expires<=epoch THEN RETURN false; END IF;
 INSERT INTO store_forge_private.access_session(session_digest,replay_digest,expires_unix)
 SELECT p_session,c.replay_digest,p_expires FROM store_forge_private.workload_claim c
 WHERE c.replay_digest=p_claim AND c.product_id='musitu-foundry-forge' AND c.source_commit=p_commit
 AND c.enrollment_generation=g AND c.expires_unix>=p_expires
 ON CONFLICT DO NOTHING;
 RETURN FOUND;
END;
$fn$;

CREATE FUNCTION store_forge_private.access_session_active(p_claim text,p_session text,p_commit text,p_expires bigint)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,store_forge_private AS $fn$
DECLARE
 g bigint;
 epoch bigint;
BEGIN
 IF p_claim IS NULL OR p_claim !~ '^[a-f0-9]{64}$' OR
    p_session IS NULL OR p_session !~ '^[a-f0-9]{64}$' OR
    p_commit IS NULL OR p_commit !~ '^[a-f0-9]{40}$' OR p_expires IS NULL THEN RETURN false; END IF;
 SELECT generation INTO g FROM store_forge_private.workload_enrollment
 WHERE product_id='musitu-foundry-forge' AND enabled FOR SHARE;
 IF g IS NULL THEN RETURN false; END IF;
 epoch:=floor(extract(epoch from clock_timestamp()))::bigint;
 IF p_expires<=epoch THEN RETURN false; END IF;
 RETURN EXISTS(SELECT 1 FROM store_forge_private.access_session a
 JOIN store_forge_private.workload_claim c ON c.replay_digest=a.replay_digest
 WHERE a.session_digest=p_session AND a.replay_digest=p_claim AND a.expires_unix=p_expires
 AND c.product_id='musitu-foundry-forge' AND c.source_commit=p_commit
 AND c.enrollment_generation=g AND c.expires_unix>=p_expires);
END;
$fn$;
REVOKE ALL ON FUNCTION store_forge_private.issue_access_session(text,text,text,bigint),store_forge_private.access_session_active(text,text,text,bigint) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION store_forge_private.issue_access_session(text,text,text,bigint),store_forge_private.access_session_active(text,text,text,bigint) TO store_forge_gate_runtime;



-- Only pending metadata. Artifact bytes, signing, publication and review are separate gates.
CREATE TABLE store_forge_private.admission (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 product_id text NOT NULL CHECK(product_id='musitu-foundry-forge'),
 source_commit text NOT NULL CHECK(source_commit ~ '^[a-f0-9]{40}$'),
 artifact_sha256 text NOT NULL CHECK(artifact_sha256 ~ '^[a-f0-9]{64}$'),
 artifact_bytes bigint NOT NULL CHECK(artifact_bytes BETWEEN 1 AND 1073741824),
 created_by text NOT NULL REFERENCES store_forge_private.access_session(session_digest),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE(product_id,source_commit,artifact_sha256)
);
CREATE INDEX admission_recent_idx ON store_forge_private.admission(product_id,created_at);
REVOKE ALL ON store_forge_private.admission FROM PUBLIC,store_forge_gate_runtime;

CREATE FUNCTION store_forge_private.submit_admission(p_claim text,p_session text,p_commit text,p_expires bigint,p_sha text,p_bytes bigint)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,store_forge_private AS $fn$
DECLARE
 a store_forge_private.admission%ROWTYPE;
 hourly_limit integer;
 total_limit integer;
BEGIN
 IF p_sha IS NULL OR p_sha !~ '^[a-f0-9]{64}$' OR p_bytes IS NULL OR p_bytes NOT BETWEEN 1 AND 1073741824 THEN RETURN NULL; END IF;
 -- Serialize quota checks with all claim consumption, enrollment changes, and artifact writes.
 SELECT max_admissions_per_hour,max_admissions_total INTO hourly_limit,total_limit
 FROM store_forge_private.workload_enrollment WHERE product_id='musitu-foundry-forge' AND enabled FOR UPDATE;
 IF hourly_limit IS NULL OR store_forge_private.access_session_active(p_claim,p_session,p_commit,p_expires) IS DISTINCT FROM true THEN RETURN NULL; END IF;
 SELECT * INTO a FROM store_forge_private.admission
 WHERE product_id='musitu-foundry-forge' AND source_commit=p_commit AND artifact_sha256=p_sha;
 IF NOT FOUND THEN
  IF (SELECT count(*) FROM store_forge_private.admission WHERE product_id='musitu-foundry-forge')>=total_limit OR
     (SELECT count(*) FROM store_forge_private.admission WHERE product_id='musitu-foundry-forge' AND created_at>=clock_timestamp()-interval '1 hour')>=hourly_limit
     THEN RETURN NULL; END IF;
  IF p_expires<=floor(extract(epoch from clock_timestamp()))::bigint THEN RETURN NULL; END IF;
  INSERT INTO store_forge_private.admission(product_id,source_commit,artifact_sha256,artifact_bytes,created_by)
  VALUES('musitu-foundry-forge',p_commit,p_sha,p_bytes,p_session)
  ON CONFLICT(product_id,source_commit,artifact_sha256) DO NOTHING;
  SELECT * INTO a FROM store_forge_private.admission
  WHERE product_id='musitu-foundry-forge' AND source_commit=p_commit AND artifact_sha256=p_sha;
 END IF;
 IF NOT FOUND OR a.artifact_bytes<>p_bytes THEN RETURN NULL; END IF;
 RETURN jsonb_build_object('id',a.id,'productId',a.product_id,'sourceCommit',a.source_commit,
 'artifactSha256',a.artifact_sha256,'artifactBytes',a.artifact_bytes,'status','pending_artifact_verification');
END;
$fn$;

CREATE FUNCTION store_forge_private.read_admission(p_claim text,p_session text,p_commit text,p_expires bigint,p_id uuid)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,store_forge_private AS $fn$
DECLARE
 a store_forge_private.admission%ROWTYPE;
BEGIN
 IF p_id IS NULL OR store_forge_private.access_session_active(p_claim,p_session,p_commit,p_expires) IS DISTINCT FROM true THEN RETURN NULL; END IF;
 SELECT * INTO a FROM store_forge_private.admission WHERE id=p_id AND product_id='musitu-foundry-forge' AND source_commit=p_commit;
 IF NOT FOUND THEN RETURN NULL; END IF;
 RETURN jsonb_build_object('id',a.id,'productId',a.product_id,'sourceCommit',a.source_commit,
 'artifactSha256',a.artifact_sha256,'artifactBytes',a.artifact_bytes,'status','pending_artifact_verification');
END;
$fn$;
REVOKE ALL ON FUNCTION store_forge_private.submit_admission(text,text,text,bigint,text,bigint),store_forge_private.read_admission(text,text,text,bigint,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION store_forge_private.submit_admission(text,text,text,bigint,text,bigint),store_forge_private.read_admission(text,text,text,bigint,uuid) TO store_forge_gate_runtime;



-- Private object binding only. Receipt does not authorize signature, malware, license or release clearance.
CREATE TABLE store_forge_private.artifact_receipt (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 admission_id uuid NOT NULL UNIQUE REFERENCES store_forge_private.admission(id),
 object_key text NOT NULL UNIQUE CHECK(object_key ~ '^private/forge/[0-9a-f]{48}$'),
 created_by text NOT NULL REFERENCES store_forge_private.access_session(session_digest),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
REVOKE ALL ON store_forge_private.artifact_receipt FROM PUBLIC,store_forge_gate_runtime;

CREATE FUNCTION store_forge_private.record_artifact(p_claim text,p_session text,p_commit text,p_expires bigint,p_admission uuid,p_sha text,p_bytes bigint,p_key text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,store_forge_private AS $fn$
DECLARE
 a store_forge_private.admission%ROWTYPE;
 receipt_id uuid;
 byte_limit bigint;
BEGIN
 IF p_admission IS NULL OR p_sha IS NULL OR p_sha !~ '^[a-f0-9]{64}$' OR p_bytes IS NULL OR p_bytes NOT BETWEEN 1 AND 1073741824 OR
    p_key IS NULL OR p_key !~ '^private/forge/[0-9a-f]{48}$' THEN RETURN NULL; END IF;
 SELECT max_quarantine_bytes INTO byte_limit FROM store_forge_private.workload_enrollment
 WHERE product_id='musitu-foundry-forge' AND enabled FOR UPDATE;
 IF byte_limit IS NULL OR store_forge_private.access_session_active(p_claim,p_session,p_commit,p_expires) IS DISTINCT FROM true THEN RETURN NULL; END IF;
 SELECT * INTO a FROM store_forge_private.admission WHERE id=p_admission AND product_id='musitu-foundry-forge' AND source_commit=p_commit
 AND artifact_sha256=p_sha AND artifact_bytes=p_bytes;
 IF NOT FOUND THEN RETURN NULL; END IF;
 IF (SELECT coalesce(sum(x.artifact_bytes),0) FROM store_forge_private.artifact_receipt r
 JOIN store_forge_private.admission x ON x.id=r.admission_id WHERE x.product_id='musitu-foundry-forge')+p_bytes>byte_limit THEN RETURN NULL; END IF;
 IF p_expires<=floor(extract(epoch from clock_timestamp()))::bigint THEN RETURN NULL; END IF;
 INSERT INTO store_forge_private.artifact_receipt(admission_id,object_key,created_by)
 VALUES(p_admission,p_key,p_session) ON CONFLICT DO NOTHING RETURNING id INTO receipt_id;
 IF receipt_id IS NULL THEN RETURN NULL; END IF;
 RETURN jsonb_build_object('id',receipt_id,'admissionId',a.id,'productId',a.product_id,'sourceCommit',a.source_commit,
 'artifactSha256',a.artifact_sha256,'artifactBytes',a.artifact_bytes,'status','quarantined_unscanned');
END;
$fn$;
CREATE FUNCTION store_forge_private.read_artifact_receipt(p_claim text,p_session text,p_commit text,p_expires bigint,p_admission uuid)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,store_forge_private AS $fn$
DECLARE
 result jsonb;
BEGIN
 IF p_admission IS NULL OR store_forge_private.access_session_active(p_claim,p_session,p_commit,p_expires) IS DISTINCT FROM true THEN RETURN NULL; END IF;
 SELECT jsonb_build_object('id',r.id,'admissionId',a.id,'productId',a.product_id,'sourceCommit',a.source_commit,
 'artifactSha256',a.artifact_sha256,'artifactBytes',a.artifact_bytes,'status','quarantined_unscanned') INTO result
 FROM store_forge_private.artifact_receipt r JOIN store_forge_private.admission a ON a.id=r.admission_id
 WHERE a.id=p_admission AND a.product_id='musitu-foundry-forge' AND a.source_commit=p_commit;
 RETURN result;
END;
$fn$;
REVOKE ALL ON FUNCTION store_forge_private.record_artifact(text,text,text,bigint,uuid,text,bigint,text),store_forge_private.read_artifact_receipt(text,text,text,bigint,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION store_forge_private.record_artifact(text,text,text,bigint,uuid,text,bigint,text),store_forge_private.read_artifact_receipt(text,text,text,bigint,uuid) TO store_forge_gate_runtime;


CREATE TABLE store_forge_private.review_request (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 artifact_receipt_id uuid NOT NULL UNIQUE REFERENCES store_forge_private.artifact_receipt(id),
 requested_by text NOT NULL REFERENCES store_forge_private.access_session(session_digest),
 requested_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
REVOKE ALL ON store_forge_private.review_request FROM PUBLIC,store_forge_gate_runtime;
-- The machine may request independent review, but cannot issue reviewer decisions.
CREATE FUNCTION store_forge_private.request_review(p_claim text,p_session text,p_commit text,p_expires bigint,p_admission uuid,p_artifact uuid)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,store_forge_private AS $fn$
DECLARE
 a store_forge_private.admission%ROWTYPE;
 request_id uuid;
BEGIN
 IF p_admission IS NULL OR p_artifact IS NULL OR
 store_forge_private.access_session_active(p_claim,p_session,p_commit,p_expires) IS DISTINCT FROM true THEN RETURN NULL; END IF;
 SELECT a0.* INTO a FROM store_forge_private.admission a0 JOIN store_forge_private.artifact_receipt r ON r.admission_id=a0.id
 WHERE a0.id=p_admission AND a0.product_id='musitu-foundry-forge' AND a0.source_commit=p_commit AND r.id=p_artifact;
 IF NOT FOUND THEN RETURN NULL; END IF;
 INSERT INTO store_forge_private.review_request(artifact_receipt_id,requested_by)
 VALUES(p_artifact,p_session) ON CONFLICT(artifact_receipt_id) DO NOTHING;
 SELECT id INTO request_id FROM store_forge_private.review_request WHERE artifact_receipt_id=p_artifact;
 IF request_id IS NULL THEN RETURN NULL; END IF;
 RETURN jsonb_build_object('id',request_id,'admissionId',a.id,'artifactReceiptId',p_artifact,'productId',a.product_id,
 'sourceCommit',a.source_commit,'artifactSha256',a.artifact_sha256,'artifactBytes',a.artifact_bytes,'status','requested_unreviewed');
END;
$fn$;
CREATE FUNCTION store_forge_private.read_review_request(p_claim text,p_session text,p_commit text,p_expires bigint,p_admission uuid)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,store_forge_private AS $fn$
DECLARE result jsonb;
BEGIN
 IF p_admission IS NULL OR store_forge_private.access_session_active(p_claim,p_session,p_commit,p_expires) IS DISTINCT FROM true THEN RETURN NULL; END IF;
 SELECT jsonb_build_object('id',q.id,'admissionId',a.id,'artifactReceiptId',r.id,'productId',a.product_id,'sourceCommit',a.source_commit,
 'artifactSha256',a.artifact_sha256,'artifactBytes',a.artifact_bytes,'status','requested_unreviewed') INTO result
 FROM store_forge_private.review_request q JOIN store_forge_private.artifact_receipt r ON r.id=q.artifact_receipt_id
 JOIN store_forge_private.admission a ON a.id=r.admission_id
 WHERE a.id=p_admission AND a.product_id='musitu-foundry-forge' AND a.source_commit=p_commit;
 RETURN result;
END;
$fn$;
REVOKE ALL ON FUNCTION store_forge_private.request_review(text,text,text,bigint,uuid,uuid),store_forge_private.read_review_request(text,text,text,bigint,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION store_forge_private.request_review(text,text,text,bigint,uuid,uuid),store_forge_private.read_review_request(text,text,text,bigint,uuid) TO store_forge_gate_runtime;

-- Separate hosted metadata-only capability. Never inherit the laboratory artifact/review role.
CREATE ROLE store_forge_metadata_runtime NOLOGIN;
GRANT USAGE ON SCHEMA store_forge_private TO store_forge_metadata_runtime;
GRANT EXECUTE ON FUNCTION store_forge_private.consume_workload_claim(text,text,text,text,text,text,text,text,bigint,text),
 store_forge_private.issue_access_session(text,text,text,bigint),
 store_forge_private.access_session_active(text,text,text,bigint),
 store_forge_private.submit_admission(text,text,text,bigint,text,bigint),
 store_forge_private.read_admission(text,text,text,bigint,uuid)
 TO store_forge_metadata_runtime;

COMMIT;
