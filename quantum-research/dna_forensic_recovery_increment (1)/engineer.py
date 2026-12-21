import sys,types,pathlib,json,collections,hashlib,numpy as np
root=pathlib.Path(__file__).parent;p=types.ModuleType('dnalang');p.__path__=[str(root/'compiler/dnalang')];sys.modules['dnalang']=p
from dnalang.parser import parse
from dnalang.lower import lower
D=root/'06_EXPERT_CIRCUIT_LIBRARY/new';D.mkdir(exist_ok=True)
results=[]
def build(name,n,ops,expected,objective):
 ports=[f'q{i}' for i in range(n)];src='lang dna 0.5;\norganism '+name+' {\n gene circuit() on '+', '.join(ports)+' {\n  '+'\n  '.join(ops)+'\n }\n genome { circuit() @ ['+', '.join(map(str,range(n)))+']; }\n}\n';f=D/(name+'.dna');f.write_text(src);c=lower(parse(src));(D/(name+'.qasm')).write_text(c.to_qasm3());v=np.zeros(2**n,complex);v[0]=1;idx=np.arange(len(v));
 for o in c.ops:
  g=o.name;q=o.qubits
  if g in ('barrier','measure'):continue
  if g=='cx':v=v[idx^(((idx>>q[0])&1)<<q[1])];continue
  if g=='cz':v*=1-2*((idx>>q[0])&1)*((idx>>q[1])&1);continue
  if g=='swap':v=v[idx^((((idx>>q[0])^(idx>>q[1]))&1)*((1<<q[0])|(1<<q[1])))];continue
  a=idx[(idx&(1<<q[0]))==0];b=a|(1<<q[0]);u=v[a].copy();w=v[b].copy();t=o.params[0] if o.params else 0
  M={'h':np.array([[1,1],[1,-1]])/np.sqrt(2),'x':np.array([[0,1],[1,0]]),'rx':np.array([[np.cos(t/2),-1j*np.sin(t/2)],[-1j*np.sin(t/2),np.cos(t/2)]]),'rz':np.diag([np.exp(-1j*t/2),np.exp(1j*t/2)])}[g];v[a]=M[0,0]*u+M[0,1]*w;v[b]=M[1,0]*u+M[1,1]*w
 probs=abs(v)**2; err=float(np.max(abs(probs-expected)));assert err<1e-10,(name,err);results.append(dict(id=name,objective=objective,qubits=n,ops=dict(collections.Counter(o.name for o in c.ops)),max_probability_error=err,source_sha256=hashlib.sha256(f.read_bytes()).hexdigest(),expected_nonzero={str(i):float(x) for i,x in enumerate(expected) if x>1e-12}))
def meas(n):return [f'cleave q{i} -> c{i};' for i in range(n)]
def delta(n,i=0):a=np.zeros(2**n);a[i]=1;return a
for n in (4,8,12):
 prep=['h q0;']+[f'cx q{i}, q{i+1};' for i in range(n-1)];
 for k in (0,1):
  ops=prep+[f'rz({k}*pi()/{n}) q{i};' for i in range(n)]+[f'cx q{i}, q{i+1};' for i in reversed(range(n-1))]+['h q0;'];build(f'ghz_phase_n{n}_k{k}',n,ops+meas(n),delta(n,k),'GHZ phase accumulation and inverse preparation; phase-zero control')
for n in (4,6,8):
 for err in range(n):
  ops=[f'x q{err};']+[f'cx q{i}, q{n+i};' for i in range(n-1)]+[f'cx q{i+1}, q{n+i};' for i in range(n-1)];bits=(1<<err)|sum(1<<(n+i) for i in range(n-1) if i==err or i+1==err);build(f'rep_syndrome_n{n}_x{err}',2*n-1,ops+meas(2*n-1),delta(2*n-1,bits),'Open-chain repetition-code syndrome for injected single X error; no correction')
(root/'new_circuit_results.json').write_text(json.dumps(results,indent=2));print(len(results))
