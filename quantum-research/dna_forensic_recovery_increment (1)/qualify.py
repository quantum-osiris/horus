import sys,types,pathlib,json,collections,hashlib,importlib.util
root=pathlib.Path(__file__).parent
# Isolated frontend only: package initializer requires unavailable rfc8785.
p=types.ModuleType('dnalang');p.__path__=[str(root/'compiler/dnalang')];sys.modules['dnalang']=p
from dnalang.parser import parse
from dnalang.sema import check
from dnalang.lower import lower
spec=importlib.util.spec_from_file_location('document_compiler',str(root/'compiler/document_compiler.py')); e=importlib.util.module_from_spec(spec);spec.loader.exec_module(e)
rows=[]
for f in sorted((root/'06_EXPERT_CIRCUIT_LIBRARY/recovered').rglob('*.dna')):
 s=f.read_text();r={'path':str(f.relative_to(root)),'sha256':hashlib.sha256(f.read_bytes()).hexdigest()}
 try:
  a=parse(s);d=check(a);r['B_semantic']=d.ok();r['B_errors']=d.errors
  if d.ok():
   c=lower(a);q=c.to_qasm3();r.update(B_lowered=True,qubits=c.n_qubits,cbits=c.n_cbits,ops=dict(collections.Counter(o.name for o in c.ops)))
 except Exception as ex:r['B_error']=str(ex)
 try:e.compile_source(s);r['E_valid']=True
 except Exception as ex:r['E_error']=str(ex)
 rows.append(r)
(root/'circuit_qualification.json').write_text(json.dumps(rows,indent=2));print(len(rows),sum(r.get('B_lowered',False) for r in rows),sum(r.get('E_valid',False) for r in rows))
