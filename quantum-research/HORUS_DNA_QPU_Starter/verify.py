"""Run the candidate examples on Python 3.10+. Offline. No provider interfaces."""
from __future__ import annotations
import argparse
import cmath
from collections import Counter, defaultdict
import hashlib
from itertools import product
import json
import math
from pathlib import Path
import re
import sys
import types

ROOT = Path(__file__).resolve().parent
TV = 1e-10   # local ideal arithmetic regression only
PHASE = {"k0": 0, "k1": 1, "plus_y": 0, "minus_y": 1}
METRICS = ("bound","inputs_ok","has_run","checks_ok","review_complete","review_passed")

def require(cond, msg):
    if not cond:
        raise ValueError(msg)

def sha(b):
    return hashlib.sha256(b).hexdigest()

def oracle():
    out = {"ghz4_phase_"+k: (4,6,{format(y,"04b"):1.0}) for k,y in PHASE.items()}
    for d,targets in [(5,(1,3)),(7,(1,2,4,5))]:
        for k in targets:
            # Adjacent parity boundaries hit by the fault are k-1 and k.
            syn = (1 << (k-1)) | (1 << k)
            data = (1<<k, (1<<k)^((1<<d)-1))
            expected = {format((syn<<d)|b,"0%db"%(2*d-1)):0.5 for b in data}
            out[f"rep{d}_syndrome_x{k}"] = (2*d-1,3*(d-1),expected)
    return out

def simulate(s, n):
    """Sparse, all-zero, terminal-readout reference for these exact flat QASM cases."""
    lines = [l.strip() for l in s.splitlines() if l.strip()]
    require(lines[:4] == ["OPENQASM 3.0;",'include "stdgates.inc";',
            f"qubit[{n}] q;",f"bit[{n}] c;"],"unexpected registers or preamble")
    state = {0:1.0+0j}
    mapping = {}
    cx = 0
    for ins in lines[4:]:
        qs = [int(i) for i in re.findall(r"q\[(\d+)\]",ins)]
        require(qs and all(i<n for i in qs),"wire out of range")
        if re.fullmatch(r"barrier q\[\d+\](?:, q\[\d+\])*;",ins):
            continue
        read = re.fullmatch(r"c\[(\d+)\] = measure q\[(\d+)\];",ins)
        if read:
            dest,q = map(int,read.groups())
            require(dest<n and dest not in mapping.values() and q not in mapping,"bad readout")
            mapping[q] = dest
            continue
        require(not mapping,"expected terminal readout")
        a = 1 << qs[0]
        if re.fullmatch(r"h q\[\d+\];",ins):
            tmp = defaultdict(complex)
            for i,v in state.items():
                tmp[i & ~a] += v/math.sqrt(2)
                tmp[i | a] += (-v if i&a else v)/math.sqrt(2)
            state = tmp
        elif re.fullmatch(r"x q\[\d+\];",ins):
            state = {i^a:v for i,v in state.items()}
        elif re.fullmatch(r"cx q\[\d+\], q\[\d+\];",ins):
            require(qs[0]!=qs[1],"self-CX")
            b = 1 << qs[1]
            state = {(i^b if i&a else i):v for i,v in state.items()}
            cx += 1
        elif (m := re.fullmatch(r"rz\(([-+eE0-9.]+)\) q\[\d+\];",ins)):
            theta = float(m[1])
            require(math.isfinite(theta),"invalid angle")
            state = {i:v*cmath.exp((.5j if i&a else -.5j)*theta) for i,v in state.items()}
        else:
            raise ValueError(f"unsupported instruction {ins}")
    require(len(mapping)==n,"incomplete measurement")
    counts = defaultdict(float)
    for i,v in state.items():
        key = sum(((i>>q)&1)<<c for q,c in mapping.items())
        counts[format(key,"0%db"%n)] += abs(v)**2
    require(abs(math.fsum(counts.values())-1)<TV,"normalization")
    return dict(counts),cx,mapping

def tvd(actual, expected):
    return .5 * math.fsum(abs(actual.get(k,0)-expected.get(k,0)) for k in actual.keys()|expected.keys())

def advisory(bits):
    bound, inputs, ran, passed, reviewed, accepted = bits
    if not bound: return "INSPECT"
    if not inputs: return "RECONCILE"
    if not ran: return "RUN_OFFLINE"
    if not passed: return "REPAIR"
    if not reviewed: return "REQUEST_REVIEW"
    return "REPORT_OFFLINE" if accepted else "REPAIR"

def local_replay(paths):
    """Load only pinned Python source bytes from two already trusted local checkouts."""
    pins = json.loads((ROOT/"expected/versions.json").read_text())
    raw = {}
    for rel,h in pins["modules"].items():
        p = (paths[0] if rel.startswith("dnalang/") else paths[1])/rel
        data = p.read_bytes()
        require(sha(data)==h,f"unreviewed module {rel}, stop and requalify")
        raw[rel] = data
    pkg = types.ModuleType("dnalang")
    pkg.__path__ = []
    sys.modules["dnalang"] = pkg
    def load(name, data):
        m = types.ModuleType(name)
        m.__package__ = name.rpartition(".")[0]
        sys.modules[name] = m
        if name.startswith("dnalang."):
            setattr(pkg,name.split(".")[1],m)
        exec(compile(data,name,"exec",dont_inherit=True),m.__dict__)
        return m
    for name in ("ast","timing","lexer","action_dsl","regulation","rules_ir","parser",
                 "sema","qc_ir","lower","semantics"):
        load("dnalang."+name,raw["dnalang/"+name+".py"])
    for name in oracle():
        org = pkg.parser.parse((ROOT/"circuits"/(name+".dna")).read_text())
        diag = pkg.sema.check(org)
        require(diag.ok() and org.genome and str(org.lang_version)=="0.5",f"{name}: source diagnostics {diag.errors}")
        ir = pkg.lower.lower(org).validate()
        require(ir.to_qasm3().encode()==(ROOT/"emitted"/(name+".qasm")).read_bytes(),f"{name}: output drift")
    doc = load("dna_doc_v01",raw["dna_lang.py"])
    plan = doc.compile_source((ROOT/"agent/plan.dna").read_text())
    require(doc.content_id(plan)==pins["plan_id"],"document drift")
    reg = pkg.parser.parse((ROOT/"agent/advice.dna").read_text())
    require(pkg.sema.check(reg).ok() and not reg.genome,"regulator diagnostics")
    graph = pkg.rules_ir.lower_regulation(reg)
    actions = Counter()
    for case in product((0,1),repeat=6):
        tick = pkg.semantics.run_regulation(graph,[dict(zip(METRICS,case))]).ticks[0]
        effects = tick.effects["D0"]
        require(not tick.errors and effects["emits"]==[advisory(case)] and
                not any(v for k,v in effects.items() if k!="emits"),"unexpected advice or effect")
        actions[effects["emits"][0]] += 1
    return dict(compared_emissions=10,plan_id=doc.content_id(plan),advice_rows=sum(actions.values()),actions=dict(actions))

def audit(with_sources=None):
    specs = oracle()
    rows = {}
    for name,(n,cx,ref) in specs.items():
        source = (ROOT/"circuits"/(name+".dna")).read_bytes()
        text = (ROOT/"emitted"/(name+".qasm")).read_bytes()
        observed,ncx,mp = simulate(text.decode(),n)
        err = tvd(observed,ref)
        require(err<=TV and cx==ncx and all(q==c for q,c in mp.items()),name)
        rows[name] = dict(source_sha256=sha(source),qasm_sha256=sha(text),width=n,logical_cx=ncx,
                          expected=ref,observed=observed,tvd=err)
    phase = (ROOT/"emitted/ghz4_phase_plus_y.qasm").read_text()
    sign = phase.replace("rz(0.39269908169872414)","rz(-0.39269908169872414)")
    base = (ROOT/"emitted/rep5_syndrome_x1.qasm").read_text()
    flip = base.replace("c[0] = measure q[0];","c[1] = measure q[0];").replace(
            "c[1] = measure q[1];","c[0] = measure q[1];")
    incomplete = base.replace("cx q[1], q[5];","")
    mutants = {}
    for kind,variant,name in (("phase_sign",sign,"ghz4_phase_plus_y"),
                             ("readout_permutation",flip,"rep5_syndrome_x1"),
                             ("missing_coupling",incomplete,"rep5_syndrome_x1")):
        n,_,ref = specs[name]
        separation = tvd(simulate(variant,n)[0],ref)
        require(separation>TV,f"missed mutation {kind}")
        mutants[kind] = separation
    return dict(evidence="IDEAL_SIMULATION",hardware=False,shots=None,ideal_tvd_tolerance=TV,
                max_tvd=max(x["tvd"] for x in rows.values()),cases=rows,mutation_tvd=mutants,
                compiler_and_policy=local_replay(with_sources) if with_sources else "NOT_RUN")

if __name__=="__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--sources",nargs=2,type=Path,metavar=("DNALANG_CORE","OSIRIS_CLI"))
    ap.add_argument("--details",action="store_true")
    opt = ap.parse_args()
    hashes = ROOT/"SHA256SUMS"
    declared = set()
    for row in hashes.read_text().splitlines():
        h,rel = row.split("  ",1)
        file = (ROOT/rel).resolve()
        require(file.is_relative_to(ROOT) and rel not in declared and sha(file.read_bytes())==h,"content mismatch "+rel)
        declared.add(rel)
    critical = {"verify.py","agent/plan.dna","agent/advice.dna","agent/backlog.json","expected/versions.json","run_sheet.json"}
    for case in oracle():
        critical.update({"circuits/"+case+".dna","emitted/"+case+".qasm"})
    require(critical<=declared,"incomplete manifest")
    sheet = json.loads((ROOT/"run_sheet.json").read_bytes())
    require(sheet["execution_authorized"] is False and sheet["qpu_minutes_authorized"]==0 and
            set(sheet["arms"])==set(oracle()),"invalid scope")
    require(all(row["state"]=="PROPOSED" for row in json.loads((ROOT/"agent/backlog.json").read_bytes())["stories"]),"unrecognized backlog state")
    result = audit(opt.sources)
    if not opt.details: result["cases"] = len(result["cases"])
    print(json.dumps(result,indent=2,allow_nan=False))
