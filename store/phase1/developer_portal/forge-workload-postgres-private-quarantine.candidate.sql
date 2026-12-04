-- Private operator-only quarantine journal. No public routes, storage credentials, or release authority.
BEGIN;
CREATE TABLE store_forge_private.private_quarantine_transfer (
 admission_id uuid PRIMARY KEY REFERENCES store_forge_private.admission(id),
 bucket text NOT NULL DEFAULT 'musitu-store-phase1-releases' CHECK(bucket='musitu-store-phase1-releases'),
 object_key text NOT NULL UNIQUE CHECK(object_key ~ '^private/forge/quarantine/[a-f0-9]{32}$'),
 artifact_sha256 text NOT NULL CHECK(artifact_sha256 ~ '^[a-f0-9]{64}$'),
 artifact_bytes bigint NOT NULL CHECK(artifact_bytes BETWEEN 1 AND 1073741824),
 approval_evidence_sha256 text NOT NULL CHECK(approval_evidence_sha256 ~ '^[a-f0-9]{64}$'),
 state text NOT NULL DEFAULT 'reserved' CHECK(state IN ('reserved','uploading','completing','verified','revoked')),
 upload_id text UNIQUE CHECK(length(upload_id) BETWEEN 1 AND 2048 AND upload_id ~ '^[!-~]+$'),
 object_etag text CHECK(length(object_etag) BETWEEN 1 AND 256 AND object_etag ~ '^[!-~]+$'),
 readback_evidence_sha256 text CHECK(readback_evidence_sha256 ~ '^[a-f0-9]{64}$'),
 revocation_evidence_sha256 text CHECK(revocation_evidence_sha256 ~ '^[a-f0-9]{64}$'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 verified_at timestamptz,
 revoked_at timestamptz,
 CHECK((state='revoked')=(revocation_evidence_sha256 IS NOT NULL)),
 CHECK((state='revoked')=(revoked_at IS NOT NULL)),
 CHECK(state NOT IN ('uploading','completing','verified') OR upload_id IS NOT NULL),
 CHECK(state<>'verified' OR (object_etag IS NOT NULL AND readback_evidence_sha256 IS NOT NULL AND verified_at IS NOT NULL))
);
CREATE TABLE store_forge_private.private_quarantine_part (
 admission_id uuid NOT NULL REFERENCES store_forge_private.private_quarantine_transfer(admission_id),
 part_number integer NOT NULL CHECK(part_number BETWEEN 1 AND 128),
 part_bytes integer NOT NULL CHECK(part_bytes BETWEEN 1 AND 8388608),
 part_sha256 text NOT NULL CHECK(part_sha256 ~ '^[a-f0-9]{64}$'),
 etag text NOT NULL CHECK(length(etag) BETWEEN 1 AND 256 AND etag ~ '^[!-~]+$'),
 PRIMARY KEY(admission_id,part_number)
);
REVOKE ALL ON store_forge_private.private_quarantine_transfer,store_forge_private.private_quarantine_part FROM PUBLIC,store_forge_gate_runtime,store_forge_metadata_runtime;
-- Only database operator can run these functions. The operator must separately authenticate
-- the storage provider, verify package format and actual bytes, and preserve approval/readback evidence.
-- A supplied evidence hash alone is not proof of any external operation.
CREATE FUNCTION store_forge_private.reserve_private_quarantine(p_admission uuid,p_approval text)
RETURNS jsonb LANGUAGE plpgsql SET search_path=pg_catalog,store_forge_private AS $fn$
DECLARE a store_forge_private.admission%ROWTYPE; q store_forge_private.private_quarantine_transfer%ROWTYPE; quota bigint;
BEGIN
 IF p_admission IS NULL OR p_approval IS NULL OR p_approval !~ '^[a-f0-9]{64}$' THEN RETURN NULL; END IF;
 SELECT max_quarantine_bytes INTO quota FROM store_forge_private.workload_enrollment WHERE product_id='musitu-foundry-forge' AND NOT enabled FOR UPDATE;
 IF NOT FOUND THEN RETURN NULL; END IF;
 SELECT a0.* INTO a FROM store_forge_private.admission a0 JOIN store_forge_private.private_delivery_authority d ON d.admission_id=a0.id
 WHERE a0.id=p_admission AND a0.product_id='musitu-foundry-forge' AND a0.provenance_kind='private_delivery' AND NOT d.enabled
 AND a0.source_commit=d.provenance->>'sourceCommit' AND a0.artifact_sha256=d.provenance->>'artifactSha256' AND a0.artifact_bytes=(d.provenance->>'artifactBytes')::bigint;
 IF NOT FOUND THEN RETURN NULL; END IF;
 SELECT * INTO q FROM store_forge_private.private_quarantine_transfer WHERE admission_id=p_admission FOR UPDATE;
 IF NOT FOUND THEN
  IF (SELECT coalesce(sum(artifact_bytes),0) FROM store_forge_private.private_quarantine_transfer)+a.artifact_bytes>quota THEN RETURN NULL; END IF;
  INSERT INTO store_forge_private.private_quarantine_transfer(admission_id,object_key,artifact_sha256,artifact_bytes,approval_evidence_sha256)
  VALUES(a.id,'private/forge/quarantine/'||replace(gen_random_uuid()::text,'-',''),a.artifact_sha256,a.artifact_bytes,p_approval) RETURNING * INTO q;
 END IF;
 IF q.approval_evidence_sha256<>p_approval OR q.state='revoked' THEN RETURN NULL; END IF;
 RETURN jsonb_build_object('admissionId',q.admission_id,'bucket',q.bucket,'objectKey',q.object_key,'artifactSha256',q.artifact_sha256,'artifactBytes',q.artifact_bytes,'state',q.state,'uploadId',q.upload_id);
END
$fn$;
CREATE FUNCTION store_forge_private.bind_private_quarantine_upload(p_admission uuid,p_key text,p_upload text)
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog,store_forge_private AS $fn$
DECLARE q store_forge_private.private_quarantine_transfer%ROWTYPE;
BEGIN
 IF p_upload IS NULL OR length(p_upload) NOT BETWEEN 1 AND 2048 OR p_upload !~ '^[!-~]+$' THEN RETURN false; END IF;
 SELECT * INTO q FROM store_forge_private.private_quarantine_transfer WHERE admission_id=p_admission FOR UPDATE;
 IF NOT FOUND OR q.object_key IS DISTINCT FROM p_key OR q.state NOT IN ('reserved','uploading') THEN RETURN false; END IF;
 IF q.state='uploading' THEN RETURN q.upload_id=p_upload; END IF;
 BEGIN
 UPDATE store_forge_private.private_quarantine_transfer SET upload_id=p_upload,state='uploading' WHERE admission_id=p_admission;
 EXCEPTION WHEN unique_violation THEN RETURN false; END;
 RETURN true;
END
$fn$;
CREATE FUNCTION store_forge_private.record_private_quarantine_part(p_admission uuid,p_upload text,p_number integer,p_bytes integer,p_sha text,p_etag text)
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog,store_forge_private AS $fn$
DECLARE q store_forge_private.private_quarantine_transfer%ROWTYPE; part store_forge_private.private_quarantine_part%ROWTYPE;
BEGIN
 IF p_number IS NULL OR p_number NOT BETWEEN 1 AND 128 OR p_bytes IS NULL OR p_sha IS NULL OR p_sha !~ '^[a-f0-9]{64}$' OR p_etag IS NULL OR length(p_etag) NOT BETWEEN 1 AND 256 OR p_etag !~ '^[!-~]+$' THEN RETURN false; END IF;
 SELECT * INTO q FROM store_forge_private.private_quarantine_transfer WHERE admission_id=p_admission FOR UPDATE;
 IF NOT FOUND OR q.state<>'uploading' OR q.upload_id IS DISTINCT FROM p_upload OR (p_number-1)::bigint*8388608>=q.artifact_bytes OR p_bytes<>least(8388608,q.artifact_bytes-(p_number-1)::bigint*8388608) THEN RETURN false; END IF;
 SELECT * INTO part FROM store_forge_private.private_quarantine_part WHERE admission_id=p_admission AND part_number=p_number;
 IF FOUND THEN RETURN part.part_bytes=p_bytes AND part.part_sha256=p_sha AND part.etag=p_etag; END IF;
 INSERT INTO store_forge_private.private_quarantine_part(admission_id,part_number,part_bytes,part_sha256,etag) VALUES(p_admission,p_number,p_bytes,p_sha,p_etag);
 RETURN true;
END
$fn$;
CREATE FUNCTION store_forge_private.begin_private_quarantine_completion(p_admission uuid,p_upload text)
RETURNS jsonb LANGUAGE plpgsql SET search_path=pg_catalog,store_forge_private AS $fn$
DECLARE q store_forge_private.private_quarantine_transfer%ROWTYPE; parts jsonb; n bigint; total bigint;
BEGIN
 SELECT * INTO q FROM store_forge_private.private_quarantine_transfer WHERE admission_id=p_admission FOR UPDATE;
 IF NOT FOUND OR q.state NOT IN ('uploading','completing') OR q.upload_id IS DISTINCT FROM p_upload THEN RETURN NULL; END IF;
 SELECT count(*),coalesce(sum(part_bytes),0),jsonb_agg(jsonb_build_object('partNumber',part_number,'bytes',part_bytes,'sha256',part_sha256,'etag',etag) ORDER BY part_number)
 INTO n,total,parts FROM store_forge_private.private_quarantine_part WHERE admission_id=p_admission;
 IF n<>(q.artifact_bytes+8388607)/8388608 OR total<>q.artifact_bytes THEN RETURN NULL; END IF;
 UPDATE store_forge_private.private_quarantine_transfer SET state='completing' WHERE admission_id=p_admission;
 RETURN jsonb_build_object('admissionId',q.admission_id,'objectKey',q.object_key,'uploadId',q.upload_id,'state','completing','parts',parts);
END
$fn$;
CREATE FUNCTION store_forge_private.verify_private_quarantine(p_admission uuid,p_key text,p_bytes bigint,p_sha text,p_etag text,p_evidence text)
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog,store_forge_private AS $fn$
DECLARE q store_forge_private.private_quarantine_transfer%ROWTYPE;
BEGIN
 IF p_etag IS NULL OR length(p_etag) NOT BETWEEN 1 AND 256 OR p_etag !~ '^[!-~]+$' OR p_evidence IS NULL OR p_evidence !~ '^[a-f0-9]{64}$' THEN RETURN false; END IF;
 SELECT * INTO q FROM store_forge_private.private_quarantine_transfer WHERE admission_id=p_admission FOR UPDATE;
 IF NOT FOUND OR q.state NOT IN ('completing','verified') OR q.object_key IS DISTINCT FROM p_key OR q.artifact_bytes IS DISTINCT FROM p_bytes OR q.artifact_sha256 IS DISTINCT FROM p_sha THEN RETURN false; END IF;
 IF q.state='verified' THEN RETURN q.object_etag=p_etag AND q.readback_evidence_sha256=p_evidence; END IF;
 UPDATE store_forge_private.private_quarantine_transfer SET state='verified',object_etag=p_etag,readback_evidence_sha256=p_evidence,verified_at=clock_timestamp() WHERE admission_id=p_admission;
 RETURN true;
END
$fn$;
CREATE FUNCTION store_forge_private.revoke_private_quarantine(p_admission uuid,p_evidence text)
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog,store_forge_private AS $fn$
DECLARE q store_forge_private.private_quarantine_transfer%ROWTYPE;
BEGIN
 IF p_evidence IS NULL OR p_evidence !~ '^[a-f0-9]{64}$' THEN RETURN false; END IF;
 SELECT * INTO q FROM store_forge_private.private_quarantine_transfer WHERE admission_id=p_admission FOR UPDATE;
 IF NOT FOUND THEN RETURN false; END IF;
 IF q.state='revoked' THEN RETURN q.revocation_evidence_sha256=p_evidence; END IF;
 UPDATE store_forge_private.private_quarantine_transfer SET state='revoked',revocation_evidence_sha256=p_evidence,revoked_at=clock_timestamp() WHERE admission_id=p_admission;
 RETURN true;
END
$fn$;
REVOKE ALL ON FUNCTION store_forge_private.reserve_private_quarantine(uuid,text),store_forge_private.bind_private_quarantine_upload(uuid,text,text),store_forge_private.record_private_quarantine_part(uuid,text,integer,integer,text,text),store_forge_private.begin_private_quarantine_completion(uuid,text),store_forge_private.verify_private_quarantine(uuid,text,bigint,text,text,text),store_forge_private.revoke_private_quarantine(uuid,text) FROM PUBLIC,store_forge_gate_runtime,store_forge_metadata_runtime;
COMMIT;
