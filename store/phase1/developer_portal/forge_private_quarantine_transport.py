"""Private R2 transport candidate. Only a trusted operator may supply the
journal, a single-object-scoped S3 client and an exclusive admission lease.
Never use this module as an anonymous or customer-facing endpoint.
"""
import base64, hashlib, json, os, re, stat, subprocess, uuid

PART_SIZE=8388608
MAX_BYTES=1073741824
BUCKET="musitu-store-phase1-releases"
KEY=re.compile(r"private/forge/quarantine/[a-f0-9]{32}\Z")
SHA=re.compile(r"[a-f0-9]{64}\Z")
PART_ETAG=re.compile(r'"[a-f0-9]{32}"\Z')

class TransferDenied(Exception):
    pass

def check(ok):
    if not ok:raise TransferDenied("PRIVATE_QUARANTINE_TRANSPORT_DENIED")

def valid_sha(x):return isinstance(x,str) and SHA.fullmatch(x) is not None
def digest(v):return hashlib.sha256(v).hexdigest()
def md5(v):return hashlib.md5(v,usedforsecurity=False)
def etag(v):return '"'+md5(v).hexdigest()+'"'
def status(exc):
    response=getattr(exc,"response",{})
    return response.get("ResponseMetadata",{}).get("HTTPStatusCode"),response.get("Error",{}).get("Code")
def head(s3,ident):
    try:return s3.head_object(**ident)
    except Exception as e:
        if status(e) in ((404,"NoSuchKey"),(404,"NotFound"),(404,"404")):return None
        raise
def read_exact(fd,size,offset):
    blocks=[];n=0
    while n<size:
        b=os.pread(fd,size-n,offset+n)
        check(bool(b));blocks.append(b);n+=len(b)
    return b"".join(blocks)
def fingerprint(fd):
    s=os.fstat(fd)
    return s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns
def package_proof(fd,expected_size,expected_sha):
    before=fingerprint(fd)
    check(stat.S_ISREG(os.fstat(fd).st_mode) and before[2]==expected_size)
    check(read_exact(fd,8,0)==b"!<arch>\n")
    h=hashlib.sha256()
    for off in range(0,expected_size,PART_SIZE):
        h.update(read_exact(fd,min(PART_SIZE,expected_size-off),off))
    check(h.hexdigest()==expected_sha)
    # Parse Debian format without installing it or executing maintainer scripts.
    for option in ("--info","--contents"):
        subprocess.run(["dpkg-deb",option,"/proc/self/fd/"+str(fd)],pass_fds=(fd,),
                       stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                       timeout=120,check=True)
    check(fingerprint(fd)==before)
    return before
def parts_map(rows,kind):
    check(isinstance(rows,list) and len(rows)<=128)
    out={}
    for row in rows:
        check(isinstance(row,dict))
        n=row.get("PartNumber" if kind=="remote" else "partNumber")
        check(type(n) is int and 1<=n<=128 and n not in out)
        out[n]=row
    return out

def transfer(path,admission_id,approval,journal,s3):
    """Perform or reconcile one reserved transfer. Journal calls commit
    independently. Caller MUST hold an exclusive operator lease for this
    admission until return; no other writer may possess the scoped credential.
    A failure keeps evidence and never deletes or overwrites an object.
    """
    fd=None
    try:
        check(str(uuid.UUID(admission_id))==admission_id and valid_sha(approval))
        q=journal.reserve(admission_id,approval)
        check(isinstance(q,dict) and q.get("admissionId")==admission_id and q.get("bucket")==BUCKET)
        key=q.get("objectKey");size=q.get("artifactBytes");sha=q.get("artifactSha256")
        check(isinstance(key,str) and KEY.fullmatch(key) is not None and type(size) is int and 8<=size<=MAX_BYTES and valid_sha(sha))
        state=q.get("state");upload=q.get("uploadId")
        check(state in ("reserved","uploading","completing","verified"))
        check((state=="reserved" and upload is None) or (state!="reserved" and isinstance(upload,str) and 1<=len(upload)<=2048))
        ident={"Bucket":BUCKET,"Key":key}
        meta={"write-id":key.rsplit("/",1)[1],"admission-id":admission_id,"sha256":sha}
        fd=os.open(os.fspath(path),os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        original=package_proof(fd,size,sha)
        def readback(h):
            check(state in ("completing","verified") and isinstance(h,dict))
            check(h.get("ContentLength")==size and h.get("Metadata")==meta)
            tag=h.get("ETag")
            check(isinstance(tag,str) and re.fullmatch(r'"[a-f0-9]{32}(?:-[1-9][0-9]{0,3})?"',tag) is not None)
            obj=s3.get_object(**ident,IfMatch=tag)
            body=obj.get("Body")
            try:
                check(obj.get("ContentLength")==size and obj.get("Metadata")==meta and obj.get("ETag")==tag and hasattr(body,"read"))
                n=0;dg=hashlib.sha256()
                while True:
                    block=body.read(min(PART_SIZE,size-n+1))
                    check(isinstance(block,bytes))
                    if not block:break
                    n+=len(block);check(n<=size);dg.update(block)
                check(n==size and dg.hexdigest()==sha)
            finally:
                if hasattr(body,"close"):body.close()
            evidence=digest(json.dumps(dict(admissionId=admission_id,bucket=BUCKET,objectKey=key,artifactBytes=size,artifactSha256=sha,etag=tag,writeId=meta["write-id"]),sort_keys=True,separators=(",",":")).encode())
            check(journal.verify(admission_id,key,size,sha,tag,evidence) is True)
            return dict(admissionId=admission_id,artifactBytes=size,artifactSha256=sha,state="verified",readbackEvidenceSha256=evidence)
        h=head(s3,ident)
        if h is not None:return readback(h)
        check(state!="verified")
        if state=="reserved":
            # A crash between provider initiation and journal bind leaves an
            # orphan; never assume an unknown upload belongs to this operator.
            inventory=s3.list_multipart_uploads(Bucket=BUCKET,Prefix=key,MaxUploads=100)
            check(inventory.get("IsTruncated") is False and isinstance(inventory.get("Uploads",[]),list))
            check(not any(x.get("Key")==key for x in inventory.get("Uploads",[])))
            created=s3.create_multipart_upload(**ident,Metadata=meta,ContentType="application/vnd.debian.binary-package",CacheControl="no-store",StorageClass="STANDARD")
            upload=created.get("UploadId")
            check(isinstance(upload,str) and 1<=len(upload)<=2048)
            check(journal.bind(admission_id,key,upload) is True)
            state="uploading"
        n_parts=(size+PART_SIZE-1)//PART_SIZE
        logged=parts_map(journal.recorded(admission_id),"journal")
        # Completing means every part was durably journaled; if its provider
        # upload disappeared, reconcile only by authenticated object readback.
        try:
            inventory=s3.list_parts(**ident,UploadId=upload,MaxParts=128)
        except Exception:
            h=head(s3,ident)
            if h is not None:return readback(h)
            raise
        check(inventory.get("IsTruncated") is False)
        remote=parts_map(inventory.get("Parts",[]),"remote")
        check(all(n<=n_parts for n in logged) and all(n<=n_parts for n in remote))
        check(set(logged)<=set(remote))
        if state=="completing":check(len(logged)==n_parts and len(remote)==n_parts)
        # Validate every existing part before writing another part.
        descriptors=[];full=hashlib.sha256()
        for n in range(1,n_parts+1):
            offset=(n-1)*PART_SIZE;count=min(PART_SIZE,size-offset)
            data=read_exact(fd,count,offset);full.update(data)
            desc=dict(partNumber=n,bytes=count,sha256=digest(data),etag=etag(data))
            if n in remote:
                r=remote[n];check(r.get("Size")==count and r.get("ETag")==desc["etag"])
            if n in logged:check(logged[n]==desc)
            descriptors.append(desc)
        check(full.hexdigest()==sha and fingerprint(fd)==original)
        if state=="uploading":
            for desc in descriptors:
                n=desc["partNumber"]
                if n in logged:continue
                if n not in remote:
                    data=read_exact(fd,desc["bytes"],(n-1)*PART_SIZE)
                    check(digest(data)==desc["sha256"] and fingerprint(fd)==original)
                    result=s3.upload_part(**ident,UploadId=upload,PartNumber=n,Body=data,ContentLength=len(data),ContentMD5=base64.b64encode(md5(data).digest()).decode("ascii"))
                    check(result.get("ETag")==desc["etag"])
                check(journal.record(admission_id,upload,n,desc["bytes"],desc["sha256"],desc["etag"]) is True)
        check(fingerprint(fd)==original)
        done=journal.begin(admission_id,upload)
        check(isinstance(done,dict) and done.get("admissionId")==admission_id and done.get("objectKey")==key and done.get("uploadId")==upload and done.get("state")=="completing" and done.get("parts")==descriptors)
        state="completing"
        # R2 conditional completion prevents replacing a pre-existing key.
        # Never retry an ambiguous commit with a new upload or delete evidence.
        try:
            s3.complete_multipart_upload(**ident,UploadId=upload,MultipartUpload={"Parts":[{"PartNumber":x["partNumber"],"ETag":x["etag"]} for x in descriptors]},IfNoneMatch="*")
        except Exception:
            h=head(s3,ident)
            if h is not None:return readback(h)
            raise
        return readback(head(s3,ident))
    except TransferDenied:raise
    except Exception:raise TransferDenied("PRIVATE_QUARANTINE_TRANSPORT_UNCONFIRMED") from None
    finally:
        if fd is not None:os.close(fd)
