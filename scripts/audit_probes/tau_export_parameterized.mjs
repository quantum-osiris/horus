import {resolve} from 'node:path';
import {execFileSync} from 'node:child_process';
import assert from 'node:assert/strict';
const repo=resolve(process.argv[2]);
const git=(...args)=>execFileSync("git",['-C',repo,...args],{encoding:'utf8'}).trim();
assert.equal(git('rev-parse','HEAD'),'9db25899e139e70faa9a77d548a070963b9fc3ea');
// Parameterized: runs on live quantum-ide checkout without extract/p0 snapshot pin
const {compileSource,applyUnitaryGate}=await import(resolve(repo,'lib/quantum/engine.ts'));
const {TAU_CASES,buildTauCircuit}=await import(resolve(repo,'lib/quantum/tau-family.ts'));
for (const t of TAU_CASES) {
  const {dna}=buildTauCircuit(t);
  const compiled=compileSource(dna);
  assert.equal(compiled.ok,true);
  assert.equal(compiled.fixtureId,t.id);
  assert.equal(compiled.schedule.model,'IDEAL_IDLE');
  const re=new Float64Array([1,0,0,0]), im=new Float64Array(4);
  for (const g of compiled.gates) {
    if (g.op==='measure') continue;
    applyUnitaryGate(re,im,2,g);
  }
  const p=Array.from(re,(r,i)=>r*r+im[i]*im[i]);
  const mutated=compileSource(dna.replace('gene probe(', 'gene  probe('));
  assert.equal(mutated.ok,false);
  console.log(JSON.stringify({...t,dna,p,qasm:compiled.openqasm3,schedule:compiled.schedule.events}));
}
