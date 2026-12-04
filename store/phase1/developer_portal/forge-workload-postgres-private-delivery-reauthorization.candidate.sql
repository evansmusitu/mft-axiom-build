-- Candidate reviewed on isolated disposable PostgreSQL first. No approval records are seeded.
BEGIN;
CREATE TABLE store_forge_private.private_delivery_authorization_event (
 delivery_run_id bigint NOT NULL REFERENCES store_forge_private.private_delivery_authority(delivery_run_id),
 revision integer NOT NULL CHECK(revision>0),
 previous_evidence_sha256 text NOT NULL CHECK(previous_evidence_sha256 ~ '^[a-f0-9]{64}$'),
 verifier_commit text NOT NULL CHECK(verifier_commit ~ '^[a-f0-9]{40}$'),
 enrollment_generation bigint NOT NULL CHECK(enrollment_generation>0),
 approval_evidence_sha256 text NOT NULL CHECK(approval_evidence_sha256 ~ '^[a-f0-9]{64}$' AND approval_evidence_sha256<>previous_evidence_sha256),
 authorization_kind text NOT NULL DEFAULT 'owner_controlled' CHECK(authorization_kind='owner_controlled'),
 approved_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(delivery_run_id,revision),
 UNIQUE(delivery_run_id,verifier_commit,enrollment_generation),
 UNIQUE(delivery_run_id,approval_evidence_sha256)
);
REVOKE ALL ON store_forge_private.private_delivery_authorization_event FROM PUBLIC,store_forge_gate_runtime,store_forge_metadata_runtime;

CREATE FUNCTION store_forge_private.private_delivery_event_immutable() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,store_forge_private AS $fn$
BEGIN
 RAISE EXCEPTION 'private_delivery_event_immutable' USING ERRCODE='23514';
END
$fn$;
REVOKE ALL ON FUNCTION store_forge_private.private_delivery_event_immutable() FROM PUBLIC;
CREATE TRIGGER private_delivery_event_immutable BEFORE UPDATE OR DELETE ON store_forge_private.private_delivery_authorization_event
 FOR EACH ROW EXECUTE FUNCTION store_forge_private.private_delivery_event_immutable();

-- Administrative-only append. The owner/operator must verify provider ancestry and
-- record actual approval evidence before supplying a new digest. This function
-- cannot prove human approval or provider ancestry from a caller-supplied hash.
CREATE FUNCTION store_forge_private.append_private_delivery_authorization(
 p_delivery_run bigint,p_expected_revision integer,p_previous_evidence text,p_verifier text,p_generation bigint,p_approval_evidence text
) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,store_forge_private AS $fn$
DECLARE
 root store_forge_private.private_delivery_authority%ROWTYPE;
 previous store_forge_private.private_delivery_authorization_event%ROWTYPE;
 g bigint; last_revision integer; last_verifier text; last_generation bigint; last_proof text;
BEGIN
 IF p_delivery_run IS NULL OR p_delivery_run<=0 OR p_expected_revision IS NULL OR p_expected_revision<0 OR p_expected_revision>=2147483647 OR
 p_previous_evidence IS NULL OR p_previous_evidence !~ '^[a-f0-9]{64}$' OR p_verifier IS NULL OR p_verifier !~ '^[a-f0-9]{40}$' OR
 p_generation IS NULL OR p_generation<=0 OR p_approval_evidence IS NULL OR p_approval_evidence !~ '^[a-f0-9]{64}$' THEN RETURN false; END IF;
 -- Serialize enrollment revocation, authorization append, receipt submission and readback.
 SELECT generation INTO g FROM store_forge_private.workload_enrollment WHERE product_id='musitu-foundry-forge' AND enabled FOR UPDATE;
 IF g IS NULL OR p_generation<>g THEN RETURN false; END IF;
 SELECT * INTO root FROM store_forge_private.private_delivery_authority WHERE delivery_run_id=p_delivery_run AND product_id='musitu-foundry-forge' AND enabled FOR UPDATE;
 IF NOT FOUND THEN RETURN false; END IF;
 SELECT * INTO previous FROM store_forge_private.private_delivery_authorization_event WHERE delivery_run_id=p_delivery_run ORDER BY revision DESC LIMIT 1;
 IF FOUND THEN last_revision:=previous.revision; last_verifier:=previous.verifier_commit; last_generation:=previous.enrollment_generation; last_proof:=previous.approval_evidence_sha256;
 ELSE last_revision:=0; last_verifier:=root.verifier_commit; last_generation:=root.enrollment_generation; last_proof:=root.approval_evidence_sha256; END IF;
 IF p_expected_revision<>last_revision OR p_previous_evidence<>last_proof OR p_generation<last_generation OR
 (p_verifier=last_verifier AND p_generation=last_generation) OR p_approval_evidence=root.approval_evidence_sha256 OR
 EXISTS(SELECT 1 FROM store_forge_private.private_delivery_authorization_event WHERE delivery_run_id=p_delivery_run AND approval_evidence_sha256=p_approval_evidence) THEN RETURN false; END IF;
 -- Same verifier may be reauthorized only after an enrollment generation advances.
 -- Do not return to an earlier distinct verifier in this delivery's authorization chain.
 IF p_verifier<>last_verifier AND (p_verifier=root.verifier_commit OR EXISTS(
 SELECT 1 FROM store_forge_private.private_delivery_authorization_event WHERE delivery_run_id=p_delivery_run AND verifier_commit=p_verifier)) THEN RETURN false; END IF;
 INSERT INTO store_forge_private.private_delivery_authorization_event(delivery_run_id,revision,previous_evidence_sha256,verifier_commit,enrollment_generation,approval_evidence_sha256)
 VALUES(p_delivery_run,last_revision+1,last_proof,p_verifier,p_generation,p_approval_evidence)
 ON CONFLICT DO NOTHING;
 RETURN FOUND;
END
$fn$;
REVOKE ALL ON FUNCTION store_forge_private.append_private_delivery_authorization(bigint,integer,text,text,bigint,text) FROM PUBLIC,store_forge_gate_runtime,store_forge_metadata_runtime;

-- Preserve the root provenance and its canonical admission ID. Only the latest
-- authorized revision can bind a valid session. Existing archive routes remain barred.
CREATE OR REPLACE FUNCTION store_forge_private.submit_private_delivery(p_claim text,p_session text,p_verifier text,p_expires bigint,p_provenance jsonb)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,store_forge_private AS $fn$
DECLARE
 a store_forge_private.admission%ROWTYPE;
 d store_forge_private.private_delivery_authority%ROWTYPE;
 g bigint; active_verifier text; active_generation bigint; successor store_forge_private.private_delivery_authorization_event%ROWTYPE; hourly_limit integer; total_limit integer;
BEGIN
 IF NOT store_forge_private.valid_private_delivery_provenance(p_provenance) THEN RETURN NULL; END IF;
 SELECT generation,max_admissions_per_hour,max_admissions_total INTO g,hourly_limit,total_limit
 FROM store_forge_private.workload_enrollment WHERE product_id='musitu-foundry-forge' AND enabled FOR UPDATE;
 IF g IS NULL OR store_forge_private.access_session_active(p_claim,p_session,p_verifier,p_expires) IS DISTINCT FROM true THEN RETURN NULL; END IF;
 SELECT * INTO d FROM store_forge_private.private_delivery_authority WHERE product_id='musitu-foundry-forge'
 AND enabled AND provenance=p_provenance FOR UPDATE;
 IF NOT FOUND THEN RETURN NULL; END IF;
 SELECT * INTO successor FROM store_forge_private.private_delivery_authorization_event WHERE delivery_run_id=d.delivery_run_id ORDER BY revision DESC LIMIT 1;
 IF FOUND THEN active_verifier:=successor.verifier_commit; active_generation:=successor.enrollment_generation;
 ELSE active_verifier:=d.verifier_commit; active_generation:=d.enrollment_generation; END IF;
 IF active_verifier IS DISTINCT FROM p_verifier OR active_generation IS DISTINCT FROM g OR p_expires<=floor(extract(epoch from clock_timestamp()))::bigint THEN RETURN NULL; END IF;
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
 RETURN d.provenance || jsonb_build_object('id',a.id,'productId',a.product_id,'verifierCommit',active_verifier,'status','pending_artifact_verification');
END
$fn$;

CREATE OR REPLACE FUNCTION store_forge_private.read_private_delivery(p_claim text,p_session text,p_verifier text,p_expires bigint,p_id uuid)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,store_forge_private AS $fn$
DECLARE
 d store_forge_private.private_delivery_authority%ROWTYPE; a store_forge_private.admission%ROWTYPE; g bigint; active_verifier text; active_generation bigint; successor store_forge_private.private_delivery_authorization_event%ROWTYPE;
BEGIN
 SELECT generation INTO g FROM store_forge_private.workload_enrollment WHERE product_id='musitu-foundry-forge' AND enabled FOR SHARE;
 IF g IS NULL OR p_id IS NULL OR store_forge_private.access_session_active(p_claim,p_session,p_verifier,p_expires) IS DISTINCT FROM true THEN RETURN NULL; END IF;
 SELECT * INTO d FROM store_forge_private.private_delivery_authority WHERE product_id='musitu-foundry-forge' AND admission_id=p_id
 AND enabled FOR SHARE;
 IF NOT FOUND THEN RETURN NULL; END IF;
 SELECT * INTO successor FROM store_forge_private.private_delivery_authorization_event WHERE delivery_run_id=d.delivery_run_id ORDER BY revision DESC LIMIT 1;
 IF FOUND THEN active_verifier:=successor.verifier_commit; active_generation:=successor.enrollment_generation;
 ELSE active_verifier:=d.verifier_commit; active_generation:=d.enrollment_generation; END IF;
 IF active_verifier IS DISTINCT FROM p_verifier OR active_generation IS DISTINCT FROM g OR p_expires<=floor(extract(epoch from clock_timestamp()))::bigint THEN RETURN NULL; END IF;
 SELECT * INTO a FROM store_forge_private.admission WHERE id=p_id AND product_id=d.product_id AND provenance_kind='private_delivery'
 AND source_commit=d.provenance->>'sourceCommit' AND artifact_sha256=d.provenance->>'artifactSha256' AND artifact_bytes=(d.provenance->>'artifactBytes')::bigint;
 IF NOT FOUND THEN RETURN NULL; END IF;
 RETURN d.provenance || jsonb_build_object('id',a.id,'productId',a.product_id,'verifierCommit',active_verifier,'status','pending_artifact_verification');
END
$fn$;
COMMIT;
