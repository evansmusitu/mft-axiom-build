import hashlib,io,os,pathlib,subprocess,tempfile,unittest
from forge_private_quarantine_transport import transfer, TransferDenied, PART_SIZE

def sha(v):return hashlib.sha256(v).hexdigest()
def md5(v):return '"'+hashlib.md5(v,usedforsecurity=False).hexdigest()+'"'
AID="99eaa18c-99ec-4191-accb-df1b4bc8bd52"
KEY="private/forge/quarantine/"+"a"*32
BUCKET="musitu-store-phase1-releases"
APPROVAL="b"*64

class Journal:
    def __init__(self,data):
        self.q=dict(admissionId=AID,bucket=BUCKET,objectKey=KEY,artifactSha256=sha(data),artifactBytes=len(data),state="reserved",uploadId=None)
        self.parts={};self.evidence=None
    def reserve(self,aid,approval):
        return dict(self.q) if aid==AID and approval==APPROVAL and self.q["state"]!="revoked" else None
    def bind(self,aid,key,upload):
        if aid!=AID or key!=KEY or self.q["state"] not in ("reserved","uploading"):return False
        if self.q["uploadId"] not in (None,upload):return False
        self.q.update(state="uploading",uploadId=upload);return True
    def recorded(self,aid):return list(self.parts.values())
    def record(self,aid,upload,number,size,digest,etag):
        p=dict(partNumber=number,bytes=size,sha256=digest,etag=etag)
        if aid!=AID or upload!=self.q["uploadId"] or self.q["state"]!="uploading":return False
        if number in self.parts:return self.parts[number]==p
        self.parts[number]=p;return True
    def begin(self,aid,upload):
        if sum(p["bytes"] for p in self.parts.values())!=self.q["artifactBytes"]:return None
        self.q["state"]="completing"
        return dict(admissionId=aid,objectKey=KEY,uploadId=upload,state="completing",parts=[self.parts[i] for i in sorted(self.parts)])
    def verify(self,aid,key,size,digest,etag,evidence):
        if key!=KEY or size!=self.q["artifactBytes"] or digest!=self.q["artifactSha256"]:return False
        if self.q["state"]=="verified":return self.evidence==evidence
        if self.q["state"]!="completing":return False
        self.q["state"]="verified";self.evidence=evidence;return True

class S3Error(Exception):
    def __init__(self,status,code):self.response={"ResponseMetadata":{"HTTPStatusCode":status},"Error":{"Code":code}}
class Storage:
    def __init__(self):
        self.parts={};self.created=False;self.object=None;self.meta=None;self.complete_calls=[];self.upload_calls=[];self.mode=None
    def check(self,Bucket,Key):
        assert Bucket==BUCKET and Key==KEY
    def head_object(self,*,Bucket,Key):
        self.check(Bucket,Key)
        if self.object is None:raise S3Error(404,"NoSuchKey")
        return dict(ContentLength=len(self.object),ETag=md5(self.object),Metadata=self.meta)
    def list_multipart_uploads(self,*,Bucket,Prefix,MaxUploads):
        assert Bucket==BUCKET and Prefix==KEY
        return dict(IsTruncated=False,Uploads=[dict(Key=KEY,UploadId="fixture") ] if self.created and self.object is None else [])
    def create_multipart_upload(self,*,Bucket,Key,Metadata,ContentType,CacheControl,StorageClass):
        self.check(Bucket,Key);assert self.object is None
        self.created=True;self.meta=Metadata
        return dict(UploadId="fixture")
    def list_parts(self,*,Bucket,Key,UploadId,MaxParts):
        self.check(Bucket,Key);assert UploadId=="fixture"
        return dict(IsTruncated=False,Parts=[dict(PartNumber=i,Size=len(v),ETag=md5(v)) for i,v in sorted(self.parts.items())])
    def upload_part(self,*,Bucket,Key,UploadId,PartNumber,Body,ContentLength,ContentMD5):
        self.check(Bucket,Key);assert ContentLength==len(Body)
        self.parts[PartNumber]=Body;self.upload_calls.append(PartNumber)
        if self.mode=="lost-part":
            self.mode=None;raise TimeoutError()
        return dict(ETag=md5(Body))
    def complete_multipart_upload(self,*,Bucket,Key,UploadId,MultipartUpload,IfNoneMatch):
        self.check(Bucket,Key);self.complete_calls.append(IfNoneMatch);assert IfNoneMatch=="*"
        if self.object is not None:raise S3Error(412,"PreconditionFailed")
        assert MultipartUpload["Parts"]==[dict(PartNumber=i,ETag=md5(v)) for i,v in sorted(self.parts.items())]
        if self.mode=="before-complete":
            self.mode=None;raise TimeoutError()
        self.object=b"".join(self.parts[i] for i in sorted(self.parts))
        if self.mode=="lost-completion":
            self.mode=None;raise TimeoutError()
        return dict(ETag=md5(self.object))
    def get_object(self,*,Bucket,Key,IfMatch):
        h=self.head_object(Bucket=Bucket,Key=Key)
        assert IfMatch==h["ETag"]
        body=self.object if self.mode!="bad-readback" else b"x"*len(self.object)
        return dict(**h,Body=io.BytesIO(body))

class Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp=tempfile.TemporaryDirectory();root=pathlib.Path(cls.temp.name)
        pkg=root/"pkg";(pkg/"DEBIAN").mkdir(parents=True)
        (pkg/"DEBIAN/control").write_text("Package: forge-quarantine-fixture\nVersion: 1\nArchitecture: all\nMaintainer: Fixture <fixture@example.invalid>\nDescription: Disposable test only\n")
        (pkg/"data").write_bytes(b"q"*(PART_SIZE+123))
        cls.path=root/"fixture.deb"
        subprocess.run(["dpkg-deb","-Znone","--build",str(pkg),str(cls.path)],check=True,stdout=subprocess.DEVNULL)
        cls.data=cls.path.read_bytes()
    @classmethod
    def tearDownClass(cls):cls.temp.cleanup()
    def setUp(self):self.j=Journal(self.data);self.s=Storage()
    def run_transfer(self):return transfer(self.path,AID,APPROVAL,self.j,self.s)
    def test_actual_debian_bytes_and_conditional_completion(self):
        self.run_transfer()
        self.assertEqual(self.j.q["state"],"verified")
        self.assertEqual(self.s.object,self.data)
        self.assertEqual(self.s.complete_calls,["*"])
        self.assertEqual(self.s.upload_calls,[1,2])
        self.run_transfer()
        self.assertEqual(self.s.complete_calls,["*"])
    def test_lost_part_ack_is_reconciled_without_overwrite(self):
        self.s.mode="lost-part"
        with self.assertRaises(TransferDenied):self.run_transfer()
        self.assertEqual(self.j.q["state"],"uploading")
        self.run_transfer()
        self.assertEqual(self.s.upload_calls,[1,2])
        self.assertEqual(self.j.q["state"],"verified")
    def test_lost_completion_ack_reads_exact_object(self):
        self.s.mode="lost-completion"
        self.run_transfer()
        self.assertEqual(self.j.q["state"],"verified")
        self.assertEqual(self.s.complete_calls,["*"])
    def test_absent_object_after_ambiguous_completion_is_not_failure_proof(self):
        self.s.mode="before-complete"
        with self.assertRaises(TransferDenied):self.run_transfer()
        self.assertEqual(self.j.q["state"],"completing")
        self.run_transfer()
        self.assertEqual(self.j.q["state"],"verified")
        self.assertEqual(self.s.upload_calls,[1,2])
    def test_wrong_source_rejected_before_provider_write(self):
        self.j.q["artifactSha256"]="d"*64
        with self.assertRaises(TransferDenied):self.run_transfer()
        self.assertFalse(self.s.created)
    def test_conflicting_remote_part_never_overwritten(self):
        self.s.mode="lost-part"
        with self.assertRaises(TransferDenied):self.run_transfer()
        self.s.parts[1]=b"z"*PART_SIZE
        with self.assertRaises(TransferDenied):self.run_transfer()
        self.assertEqual(self.s.upload_calls,[1])
        self.assertIsNone(self.s.object)
    def test_bad_readback_never_marks_verified(self):
        self.s.mode="bad-readback"
        with self.assertRaises(TransferDenied):self.run_transfer()
        self.assertEqual(self.j.q["state"],"completing")
        self.s.mode=None;self.run_transfer()
        self.assertEqual(self.j.q["state"],"verified")
    def test_preexisting_object_is_not_adopted(self):
        self.s.object=self.data;self.s.meta={"write-id":"wrong"}
        with self.assertRaises(TransferDenied):self.run_transfer()
        self.assertEqual(self.j.q["state"],"reserved")
        self.assertEqual(self.s.complete_calls,[])
    def test_revoked_journal_rejects_before_storage(self):
        self.j.q["state"]="revoked"
        with self.assertRaises(TransferDenied):self.run_transfer()
        self.assertFalse(self.s.created)
if __name__=="__main__":unittest.main()
