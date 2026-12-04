-- Reviewed-migration candidate only; do not execute against hosted databases yet.
-- No approved/enabled authority rows are seeded. Preserve the canonical admission table.
BEGIN;
ALTER TABLE store_forge_private.admission ADD COLUMN provenance_kind text NOT NULL DEFAULT 'archive'
 CHECK(provenance_kind IN ('archive','private_delivery'));

CREATE FUNCTION store_forge_private.valid_private_delivery_provenance(p jsonb)
RETURNS boolean LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,store_forge_private AS $fn$
 SELECT CASE WHEN jsonb_typeof(p)='object' THEN COALESCE(
 p ?& ARRAY['sourceCommit','deliveryRunId','deliveryWorkflowId','receiptArtifactId','receiptArchiveSha256','readbackRunId','readbackWorkflowId','readbackAttempt','readbackCommit','releaseId','assetId','artifactSha256','artifactBytes'] AND
 p - ARRAY['sourceCommit','deliveryRunId','deliveryWorkflowId','receiptArtifactId','receiptArchiveSha256','readbackRunId','readbackWorkflowId','readbackAttempt','readbackCommit','releaseId','assetId','artifactSha256','artifactBytes'] = '{}'::jsonb AND
 jsonb_typeof(p->'sourceCommit')='string' AND p->>'sourceCommit' ~ '^[a-f0-9]{40}$' AND
 jsonb_typeof(p->'readbackCommit')='string' AND p->>'readbackCommit' ~ '^[a-f0-9]{40}$' AND
 jsonb_typeof(p->'receiptArchiveSha256')='string' AND p->>'receiptArchiveSha256' ~ '^[a-f0-9]{64}$' AND
 jsonb_typeof(p->'artifactSha256')='string' AND p->>'artifactSha256' ~ '^[a-f0-9]{64}$' AND
 NOT EXISTS (SELECT 1 FROM unnest(ARRAY['deliveryRunId','deliveryWorkflowId','receiptArtifactId','readbackRunId','readbackWorkflowId','readbackAttempt','releaseId','assetId','artifactBytes']) k
  WHERE CASE WHEN jsonb_typeof(p->k)='number' AND p->>k ~ '^[1-9][0-9]{0,15}$' THEN (p->>k)::numeric>9007199254740991 OR (k='artifactBytes' AND (p->>k)::numeric>1073741824) ELSE true END),false)
 ELSE false END
$fn$;
REVOKE ALL ON FUNCTION store_forge_private.valid_private_delivery_provenance(jsonb) FROM PUBLIC;

CREATE TABLE store_forge_private.private_delivery_authority (
 product_id text NOT NULL REFERENCES store_forge_private.workload_enrollment(product_id) CHECK(product_id='musitu-foundry-forge'),
 verifier_commit text NOT NULL CHECK(verifier_commit ~ '^[a-f0-9]{40}$'),
 enrollment_generation bigint NOT NULL CHECK(enrollment_generation>0),
 provenance jsonb NOT NULL CHECK(store_forge_private.valid_private_delivery_provenance(provenance)),
 delivery_run_id bigint GENERATED ALWAYS AS ((provenance->>'deliveryRunId')::bigint) STORED PRIMARY KEY,
 approval_evidence_sha256 text NOT NULL CHECK(approval_evidence_sha256 ~ '^[a-f0-9]{64}$'),
 enabled boolean NOT NULL DEFAULT false,
 admission_id uuid UNIQUE REFERENCES store_forge_private.admission(id),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
REVOKE ALL ON store_forge_private.private_delivery_authority FROM PUBLIC,store_forge_gate_runtime,store_forge_metadata_runtime;

CREATE FUNCTION store_forge_private.private_delivery_authority_immutable() RETURNS trigger LANGUAGE plpgsql
 SET search_path=pg_catalog,store_forge_private AS $fn$
BEGIN
 IF NEW.product_id IS DISTINCT FROM OLD.product_id OR NEW.verifier_commit IS DISTINCT FROM OLD.verifier_commit OR
 NEW.enrollment_generation IS DISTINCT FROM OLD.enrollment_generation OR NEW.provenance IS DISTINCT FROM OLD.provenance OR
 NEW.approval_evidence_sha256 IS DISTINCT FROM OLD.approval_evidence_sha256 OR NEW.created_at IS DISTINCT FROM OLD.created_at OR
 (OLD.admission_id IS NOT NULL AND NEW.admission_id IS DISTINCT FROM OLD.admission_id) THEN
 RAISE EXCEPTION 'private_delivery_authority_immutable';
 END IF;
 RETURN NEW;
END
$fn$;
REVOKE ALL ON FUNCTION store_forge_private.private_delivery_authority_immutable() FROM PUBLIC;
CREATE TRIGGER private_delivery_authority_immutable BEFORE UPDATE ON store_forge_private.private_delivery_authority
 FOR EACH ROW EXECUTE FUNCTION store_forge_private.private_delivery_authority_immutable();

CREATE FUNCTION store_forge_private.submit_private_delivery(p_claim text,p_session text,p_verifier text,p_expires bigint,p_provenance jsonb)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,store_forge_private AS $fn$
DECLARE
 a store_forge_private.admission%ROWTYPE;
 d store_forge_private.private_delivery_authority%ROWTYPE;
 g bigint; hourly_limit integer; total_limit integer;
BEGIN
 IF NOT store_forge_private.valid_private_delivery_provenance(p_provenance) THEN RETURN NULL; END IF;
 SELECT generation,max_admissions_per_hour,max_admissions_total INTO g,hourly_limit,total_limit
 FROM store_forge_private.workload_enrollment WHERE product_id='musitu-foundry-forge' AND enabled FOR UPDATE;
 IF g IS NULL OR store_forge_private.access_session_active(p_claim,p_session,p_verifier,p_expires) IS DISTINCT FROM true THEN RETURN NULL; END IF;
 SELECT * INTO d FROM store_forge_private.private_delivery_authority WHERE product_id='musitu-foundry-forge'
 AND verifier_commit=p_verifier AND enrollment_generation=g AND enabled AND provenance=p_provenance FOR UPDATE;
 IF NOT FOUND THEN RETURN NULL; END IF;
 IF d.admission_id IS NULL THEN
  IF (SELECT count(*) FROM store_forge_private.admission WHERE product_id='musitu-foundry-forge')>=total_limit OR
     (SELECT count(*) FROM store_forge_private.admission WHERE product_id='musitu-foundry-forge' AND created_at>=clock_timestamp()-interval '1 hour')>=hourly_limit OR
     p_expires<=floor(extract(epoch from clock_timestamp()))::bigint THEN RETURN NULL; END IF;
  INSERT INTO store_forge_private.admission(product_id,source_commit,artifact_sha256,artifact_bytes,created_by,provenance_kind)
  VALUES('musitu-foundry-forge',p_provenance->>'sourceCommit',p_provenance->>'artifactSha256',(p_provenance->>'artifactBytes')::bigint,p_session,'private_delivery')
  ON CONFLICT(product_id,source_commit,artifact_sha256) DO NOTHING RETURNING * INTO a;
  IF NOT FOUND THEN RETURN NULL; END IF;
  UPDATE store_forge_private.private_delivery_authority SET admission_id=a.id WHERE delivery_run_id=d.delivery_run_id;
 ELSE
  SELECT * INTO a FROM store_forge_private.admission WHERE id=d.admission_id AND product_id=d.product_id AND provenance_kind='private_delivery'
   AND source_commit=d.provenance->>'sourceCommit' AND artifact_sha256=d.provenance->>'artifactSha256' AND artifact_bytes=(d.provenance->>'artifactBytes')::bigint;
  IF NOT FOUND THEN RETURN NULL; END IF;
 END IF;
 RETURN d.provenance || jsonb_build_object('id',a.id,'productId',a.product_id,'verifierCommit',d.verifier_commit,'status','pending_artifact_verification');
END
$fn$;

CREATE FUNCTION store_forge_private.read_private_delivery(p_claim text,p_session text,p_verifier text,p_expires bigint,p_id uuid)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,store_forge_private AS $fn$
DECLARE
 d store_forge_private.private_delivery_authority%ROWTYPE; a store_forge_private.admission%ROWTYPE; g bigint;
BEGIN
 SELECT generation INTO g FROM store_forge_private.workload_enrollment WHERE product_id='musitu-foundry-forge' AND enabled FOR SHARE;
 IF g IS NULL OR p_id IS NULL OR store_forge_private.access_session_active(p_claim,p_session,p_verifier,p_expires) IS DISTINCT FROM true THEN RETURN NULL; END IF;
 SELECT * INTO d FROM store_forge_private.private_delivery_authority WHERE product_id='musitu-foundry-forge' AND admission_id=p_id
 AND verifier_commit=p_verifier AND enrollment_generation=g AND enabled FOR SHARE;
 IF NOT FOUND THEN RETURN NULL; END IF;
 SELECT * INTO a FROM store_forge_private.admission WHERE id=p_id AND product_id=d.product_id AND provenance_kind='private_delivery'
 AND source_commit=d.provenance->>'sourceCommit' AND artifact_sha256=d.provenance->>'artifactSha256' AND artifact_bytes=(d.provenance->>'artifactBytes')::bigint;
 IF NOT FOUND THEN RETURN NULL; END IF;
 RETURN d.provenance || jsonb_build_object('id',a.id,'productId',a.product_id,'verifierCommit',d.verifier_commit,'status','pending_artifact_verification');
END
$fn$;
REVOKE ALL ON FUNCTION store_forge_private.submit_private_delivery(text,text,text,bigint,jsonb),store_forge_private.read_private_delivery(text,text,text,bigint,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION store_forge_private.submit_private_delivery(text,text,text,bigint,jsonb),store_forge_private.read_private_delivery(text,text,text,bigint,uuid) TO store_forge_metadata_runtime;
REVOKE EXECUTE ON FUNCTION store_forge_private.submit_admission(text,text,text,bigint,text,bigint),store_forge_private.read_admission(text,text,text,bigint,uuid) FROM store_forge_metadata_runtime;

-- Existing archive/laboratory operations may not adopt, read, upload or request review for a private-delivery row.
CREATE OR REPLACE FUNCTION store_forge_private.submit_admission(p_claim text,p_session text,p_commit text,p_expires bigint,p_sha text,p_bytes bigint)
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
 WHERE product_id='musitu-foundry-forge' AND source_commit=p_commit AND provenance_kind='archive' AND artifact_sha256=p_sha;
 IF NOT FOUND THEN
  IF (SELECT count(*) FROM store_forge_private.admission WHERE product_id='musitu-foundry-forge')>=total_limit OR
     (SELECT count(*) FROM store_forge_private.admission WHERE product_id='musitu-foundry-forge' AND created_at>=clock_timestamp()-interval '1 hour')>=hourly_limit
     THEN RETURN NULL; END IF;
  IF p_expires<=floor(extract(epoch from clock_timestamp()))::bigint THEN RETURN NULL; END IF;
  INSERT INTO store_forge_private.admission(product_id,source_commit,artifact_sha256,artifact_bytes,created_by)
  VALUES('musitu-foundry-forge',p_commit,p_sha,p_bytes,p_session)
  ON CONFLICT(product_id,source_commit,artifact_sha256) DO NOTHING;
  SELECT * INTO a FROM store_forge_private.admission
  WHERE product_id='musitu-foundry-forge' AND source_commit=p_commit AND provenance_kind='archive' AND artifact_sha256=p_sha;
 END IF;
 IF NOT FOUND OR a.artifact_bytes<>p_bytes THEN RETURN NULL; END IF;
 RETURN jsonb_build_object('id',a.id,'productId',a.product_id,'sourceCommit',a.source_commit,
 'artifactSha256',a.artifact_sha256,'artifactBytes',a.artifact_bytes,'status','pending_artifact_verification');
END;
$fn$;

CREATE OR REPLACE FUNCTION store_forge_private.read_admission(p_claim text,p_session text,p_commit text,p_expires bigint,p_id uuid)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,store_forge_private AS $fn$
DECLARE
 a store_forge_private.admission%ROWTYPE;
BEGIN
 IF p_id IS NULL OR store_forge_private.access_session_active(p_claim,p_session,p_commit,p_expires) IS DISTINCT FROM true THEN RETURN NULL; END IF;
 SELECT * INTO a FROM store_forge_private.admission WHERE id=p_id AND product_id='musitu-foundry-forge' AND source_commit=p_commit AND provenance_kind='archive';
 IF NOT FOUND THEN RETURN NULL; END IF;
 RETURN jsonb_build_object('id',a.id,'productId',a.product_id,'sourceCommit',a.source_commit,
 'artifactSha256',a.artifact_sha256,'artifactBytes',a.artifact_bytes,'status','pending_artifact_verification');
END;
$fn$;

CREATE OR REPLACE FUNCTION store_forge_private.record_artifact(p_claim text,p_session text,p_commit text,p_expires bigint,p_admission uuid,p_sha text,p_bytes bigint,p_key text)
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
 SELECT * INTO a FROM store_forge_private.admission WHERE id=p_admission AND product_id='musitu-foundry-forge' AND source_commit=p_commit AND provenance_kind='archive'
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

CREATE OR REPLACE FUNCTION store_forge_private.read_artifact_receipt(p_claim text,p_session text,p_commit text,p_expires bigint,p_admission uuid)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,store_forge_private AS $fn$
DECLARE
 result jsonb;
BEGIN
 IF p_admission IS NULL OR store_forge_private.access_session_active(p_claim,p_session,p_commit,p_expires) IS DISTINCT FROM true THEN RETURN NULL; END IF;
 SELECT jsonb_build_object('id',r.id,'admissionId',a.id,'productId',a.product_id,'sourceCommit',a.source_commit,
 'artifactSha256',a.artifact_sha256,'artifactBytes',a.artifact_bytes,'status','quarantined_unscanned') INTO result
 FROM store_forge_private.artifact_receipt r JOIN store_forge_private.admission a ON a.id=r.admission_id
 WHERE a.id=p_admission AND a.product_id='musitu-foundry-forge' AND a.source_commit=p_commit AND a.provenance_kind='archive';
 RETURN result;
END;
$fn$;

CREATE OR REPLACE FUNCTION store_forge_private.request_review(p_claim text,p_session text,p_commit text,p_expires bigint,p_admission uuid,p_artifact uuid)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,store_forge_private AS $fn$
DECLARE
 a store_forge_private.admission%ROWTYPE;
 request_id uuid;
BEGIN
 IF p_admission IS NULL OR p_artifact IS NULL OR
 store_forge_private.access_session_active(p_claim,p_session,p_commit,p_expires) IS DISTINCT FROM true THEN RETURN NULL; END IF;
 SELECT a0.* INTO a FROM store_forge_private.admission a0 JOIN store_forge_private.artifact_receipt r ON r.admission_id=a0.id
 WHERE a0.id=p_admission AND a0.product_id='musitu-foundry-forge' AND a0.source_commit=p_commit AND a0.provenance_kind='archive' AND r.id=p_artifact;
 IF NOT FOUND THEN RETURN NULL; END IF;
 INSERT INTO store_forge_private.review_request(artifact_receipt_id,requested_by)
 VALUES(p_artifact,p_session) ON CONFLICT(artifact_receipt_id) DO NOTHING;
 SELECT id INTO request_id FROM store_forge_private.review_request WHERE artifact_receipt_id=p_artifact;
 IF request_id IS NULL THEN RETURN NULL; END IF;
 RETURN jsonb_build_object('id',request_id,'admissionId',a.id,'artifactReceiptId',p_artifact,'productId',a.product_id,
 'sourceCommit',a.source_commit,'artifactSha256',a.artifact_sha256,'artifactBytes',a.artifact_bytes,'status','requested_unreviewed');
END;
$fn$;

CREATE OR REPLACE FUNCTION store_forge_private.read_review_request(p_claim text,p_session text,p_commit text,p_expires bigint,p_admission uuid)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,store_forge_private AS $fn$
DECLARE result jsonb;
BEGIN
 IF p_admission IS NULL OR store_forge_private.access_session_active(p_claim,p_session,p_commit,p_expires) IS DISTINCT FROM true THEN RETURN NULL; END IF;
 SELECT jsonb_build_object('id',q.id,'admissionId',a.id,'artifactReceiptId',r.id,'productId',a.product_id,'sourceCommit',a.source_commit,
 'artifactSha256',a.artifact_sha256,'artifactBytes',a.artifact_bytes,'status','requested_unreviewed') INTO result
 FROM store_forge_private.review_request q JOIN store_forge_private.artifact_receipt r ON r.id=q.artifact_receipt_id
 JOIN store_forge_private.admission a ON a.id=r.admission_id
 WHERE a.id=p_admission AND a.product_id='musitu-foundry-forge' AND a.source_commit=p_commit AND a.provenance_kind='archive';
 RETURN result;
END;
$fn$;
COMMIT;
