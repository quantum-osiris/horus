import zipfile,tarfile,hashlib,json,io,ast,pathlib,collections,stat
root=pathlib.Path('/mnt/data'); out=root/'recovery_work'; rows=[]; total=0; limit=2_000_000_000

def inspect(name,b,depth=0,mtime=None):
 global total
 total+=len(b); p=pathlib.PurePosixPath(name.split('!')[-1]); ext=p.suffix.lower(); r=dict(path=name,bytes=len(b),sha256=hashlib.sha256(b).hexdigest(),mtime=mtime,format=ext,status='hashed_binary_uninterpreted'); rows.append(r)
 if not b:r['status']='empty';return
 if ext=='.zip' or b[:4]==b'PK\x03\x04':
  if depth>=4:r['status']='depth_limit';return
  try:
   with zipfile.ZipFile(io.BytesIO(b)) as z:
    r['status']='archive_enumerated'
    for i in z.infolist():
     if i.is_dir():continue
     n=name+'!'+i.filename
     if i.file_size>200_000_000 or total+i.file_size>limit or i.file_size>1000*max(i.compress_size,1) or '..' in pathlib.PurePosixPath(i.filename).parts or i.filename.startswith('/') or stat.S_ISLNK(i.external_attr>>16):rows.append(dict(path=n,bytes=i.file_size,status='blocked_safety_limit'));continue
     try:inspect(n,z.read(i),depth+1,i.date_time)
     except Exception as e:rows.append(dict(path=n,status='read_error',error=str(e)))
  except Exception as e:r.update(status='archive_error',error=str(e))
 elif ext in ('.gz','.tgz') and (name.endswith('.tar.gz') or ext=='.tgz'):
  try:
   with tarfile.open(fileobj=io.BytesIO(b)) as t:
    r['status']='archive_enumerated'
    for i in t:
     if not i.isfile():continue
     n=name+'!'+i.name
     if depth>=4 or i.size>200_000_000 or total+i.size>limit or '..' in pathlib.PurePosixPath(i.name).parts or i.name.startswith('/'):rows.append(dict(path=n,status='blocked_safety_limit',bytes=i.size));continue
     inspect(n,t.extractfile(i).read(),depth+1,i.mtime)
  except Exception as e:r.update(status='archive_error',error=str(e))
 else:
  try:s=b.decode('utf-8'); assert '\x00' not in s
  except (UnicodeError,AssertionError):return
  r.update(status='text_decoded',lines=len(s.splitlines()))
  try:
   if ext=='.py':
    a=ast.parse(s);r.update(status='python_ast_parsed',symbols=[x.name for x in a.body if isinstance(x,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef))])
   elif ext=='.json':
    a=json.loads(s);r.update(status='json_parsed',shape=type(a).__name__,items=len(a) if isinstance(a,(dict,list)) else None)
   elif ext=='.dna':
    r['status']='dna_text_decoded'; dest=out/'06_EXPERT_CIRCUIT_LIBRARY'/'recovered'/r['sha256'][:16]/p.name;dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes(b)
  except Exception as e:r.update(status='parse_error',error=str(e))
for p in sorted(root.iterdir()):
 if p.is_file():inspect(p.name,p.read_bytes())
counts=collections.Counter(r['status'] for r in rows); hashes=collections.Counter(r.get('sha256') for r in rows if r.get('sha256')); print(len(rows),total,counts, 'duplicate occurrences',sum(n-1 for n in hashes.values())); (out/'09_PROVENANCE_MANIFEST.json').write_text(json.dumps({'rows':rows,'counts':counts,'bytes_processed':total,'duplicate_occurrences':sum(n-1 for n in hashes.values())},indent=2))
