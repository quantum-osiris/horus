/* HORUS capture. Shared by the browser, Android assets and horus capture.
 * The input is data. No evaluation, tools, network or credentials. */
"use strict";
function studioIntent(text) {
  if (typeof text !== "string" || !text.trim() || new TextEncoder().encode(text).length > 300000 || text.includes("\0") || /[\ud800-\udfff]/u.test(text))
    throw Error("Use 1–300,000 bytes of valid UTF-8 text.");
  // Recognize source before looking for template keywords. Keep malformed and
  // versioned organisms intact so the compiler checks the actual input.
  const clean = text.replace(/^(?:\s|\/\/[^\n]*|\/\*[\s\S]*?\*\/)*/, "");
  const native = /^(?:lang\s+dna\b|organism\s+\w+\s*\{)/.test(clean);
  const qasm = /^OPENQASM\s+(?:2|3)\b/i.test(clean);
  const url = /^https?:\/\/\S+$/i.test(text.trim());
  const rules = [
    ["Bell", /\b(?:bell(?:[\s-]*(?:state|pair|phi))?|epr)\b/i],
    ["GHZ", /\b(?:ghz|greenberger.horne.zeilinger)\b/i],
    ["Repetition", /\b(?:bit[ -]?flip|repetition|syndrome extraction|adaptive qec)\b/i],
    ["Quantum", /\b(?:quantum|circuit|qubits?|qasm|qiskit|dnalang|qec)\b/i],
    ["Code", /\b(?:python|algorithm|function|code|implementation|typescript|implement|def|class)\b/i],
    ["Research", /\b(?:paper|abstract|hypothesis|study|research|methods|results|experiment|compare|analysis|doi)\b/i]
  ];
  const cues = [];
  for (const [i,line] of text.split("\n").entries()) for (const [key,re] of rules) {
    if (cues.some(x=>x.key===key)) continue;
    const m=line.match(re);
    if(m) cues.push({key,line:i+1,word:m[0]});
  }
  const hits = cues.map(x=>x.key);
  const families = hits.filter(x=>["Bell","GHZ","Repetition"].includes(x));
  let target = native || qasm || (families.length===1 && !url) ? "circuit" : hits.includes("Code") && !hits.includes("Research") && !url ? "code" : "research";
  const family = families.length===1 && !url ? families[0] : "";
  if (/^\s*(?:create|write|generate|build|implement|convert)[^\n.]{0,50}\b(?:python|code|function)\b/i.test(text)) target="code";
  const label=native?"Circuit genome":qasm?"OpenQASM":url?"Link only":family || (families.length>1?"Multiple circuit families":"Source notes");
  return {native,qasm,url,cues,family,target,label};
}
function studioDraft(text,target="auto") {
  const info=studioIntent(text);
  if(target==="auto") target=info.target;
  if (!["code","circuit","research"].includes(target)) throw Error("Unknown conversion.");
  const family=info.family;
  const normalized=text.replace(/\b(two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)(?=[ -]qubits?\b)/gi,w=>String(2+"two three four five six seven eight nine ten eleven twelve".split(" ").indexOf(w.toLowerCase())));
  const nmatch=normalized.match(/\b(\d+)[ -]?(?:qubits?|q)\b/i) || text.match(/\bghz[-_ ]?(\d+)\b/i);
  const basis=(text.match(/\b(XX|YY|ZZ)\b/i)?.[1]||"ZZ").toUpperCase();
  const title=(info.native || info.qasm ? "Imported circuit" : family ? family+" study" : text.trim().split("\n")[0].replace(/^#+\s*/,"").slice(0,64).replace(/[\ud800-\udbff]$/,"")) || "Research notes";
  const refs=info.cues.map(c=>"L"+c.line+" · "+c.word).join(", ")||"No recognized markers";
  const result=(name,content,explanation,t=title)=>({name,content,explanation,title:t});
  if (target==="circuit" && (info.native||info.qasm))
    return result(info.qasm?"imported.qasm":"imported.dna",text,"Imported the supplied source unchanged. Compile to check compatibility.");
  let gap=info.url?"Only a link was supplied. Share the PDF or paste a passage to analyze its contents.":"Select a passage describing one preparation, its operations, and the readout basis.";
  if (target==="circuit" && family==="Repetition" && /\badaptive[ _-]+qec\b/i.test(text) &&
      (!nmatch || Number(nmatch[1])===5) && !/\b(dynamic|reset|mid[ -]circuit|phase[ -]flip|q[02]|d\s*=\s*[57])\b/i.test(text)) {
    const clean=/\b(?:control|no error|without injection)\b/i.test(text);
    const source=clean?adaptiveExample.replace("    inject_error() @ [1];\n",""):adaptiveExample;
    return result(clean?"adaptive_control.dna":"adaptive_qec.dna",source,
      "Workbench starter · coherent 5-qubit recovery "+(clean?"without injection":"with an X on q1")+". This dialect requires the Lab compiler. No hardware or logical-suppression claim.","Adaptive QEC");
  }
  if (target==="circuit" && family && !info.native && !info.qasm) {
    const d=Number(text.match(/\b(?:d|distance)\s*[=:-]?\s*(\d+)\b/i)?.[1]||3);
    let n=nmatch?Number(nmatch[1]):family==="Bell"?2:family==="GHZ"?3:2*d-1;
    const ops=[], add=x=>ops.push("    "+x+";");
    const q=(i)=>"q"+i;
    const bond=(i,j)=>add("bond "+q(i)+", "+q(j));
    const wire=(j)=>Array.from({length:j},(_,i)=>i);
    let name="",desc="",display="";
    if (/\b(?:dynamic|mid[- ]circuit|qldpc|reset|floquet|ramsey|stagger|xy8|dynamical decoupling|trotter|leakage)\b/i.test(text)) {
      gap="This passage includes dynamics, timing or code constraints outside the offline templates. Specify the operations and schedule before lowering.";
    } else if(family==="Bell" && n===2 && !/\b(?:psi|minus)\b|Ψ|Φ[-⁻]/i.test(text)) {
      const bases=[...new Set((text.match(/\b(?:XX|YY|ZZ)\b/gi)||[]).map(x=>x.toUpperCase()))];
      if (bases.length>1) gap="Multiple measurement settings detected. Select one of XX, YY or ZZ for each circuit.";
      else {
        const product=/\bproduct\b/i.test(text);
        const zero=product&&/(?:00|zero)/i.test(text);
        if(!zero) add("helix q0");
        if(product){if(!zero)add("helix q1")} else bond(0,1);
        for(const i of [0,1]) {
          if(basis==="YY") for(let k=0;k<3;k++) add("s "+q(i));
          if(basis!=="ZZ") add("helix "+q(i));
        }
        name=product?(zero?"ZeroControl":"PlusControl"):"BellPair";
        desc="Proposed "+(product?(zero?"|00⟩ control":"|++⟩ control"):"|Φ+⟩ preparation")+" with "+basis+" readout. A single basis does not certify entanglement.";
        display=(product?"Product control":"Bell pair")+" · "+basis;
      }
    } else if(family==="GHZ" && n>=2 && n<=12 && !/\b(?:minus|phase|y basis|YY)\b/i.test(text)) {
      const mode=/\bstar\b/i.test(text)?"star":/\btree\b/i.test(text)?"tree":"chain";
      add("helix q0");
      for(let i=1;i<n;i++) bond(mode==="star"?0:mode==="tree"?i-2**Math.floor(Math.log2(i)):i-1,i);
      const x=/\b(?:x[- ]basis|x readout|XX)\b/i.test(text);
      if(x) for(const i of wire(n)) add("helix "+q(i));
      name="GHZ"+n;display=n+"-qubit GHZ "+mode;
      desc="Proposed "+display+" with "+(x?"X":"Z")+" readout."+(nmatch?"":" Assumed three qubits.")+" Check phase coherence separately.";
    } else if(family==="Repetition" && [3,5,7].includes(d) && n===2*d-1) {
      const fault=text.match(/(?:error|flip|inject|apply|X)[^\n.]{0,35}?\bq(?:ubit)?\s*\[?(\d+)/i);
      const i=fault?Number(fault[1]):/\b(?:inject\w*|middle)\b/i.test(text)?Math.floor(d/2):-1;
      if(i>=d) gap="The specified injection index falls outside the data register.";
      else {
        if(i>=0) add("x "+q(i));
        for(let j=0;j<d-1;j++){bond(j,d+j);bond(j+1,d+j)}
        name="SyndromeD"+d;display="Repetition · d="+d;
        desc="One pass of nearest-neighbor parity checks on |0…0⟩"+(i>=0?" with X on q"+i:" without injection")+". No recovery. "+(n>12?"Exceeds the 12-qubit browser limit.":"");
      }
    } else gap="The requested size or state falls outside this template. Supply an explicit compatible circuit or revise the passage.";
    if(name) {
      for(const i of wire(n)) add("cleave "+q(i)+" -> c"+i);
      const src=["organism "+name+" {","  gene prepare() on "+wire(n).map(q).join(", ")+" {",...ops,"  }","","  genome {","    prepare() @ ["+wire(n).join(", ")+"];","  }","}",""].join("\n");
      return result(name.toLowerCase()+".dna",src,desc,display);
    }
  }
  if(target==="code") {
    let snippet="", detail="";
    if (family==="Bell") {
      snippet='def parity(counts):\n    if not counts or any(k not in ("00", "01", "10", "11") or type(v) is not int or v < 0 for k, v in counts.items()):\n        raise ValueError("Expected two-bit nonnegative counts")\n    n = sum(counts.values())\n    if not n: raise ValueError("Empty sample")\n    return sum(v if k[0] == k[1] else -v for k, v in counts.items()) / n\n\ndef phi_plus_overlap(xx, yy, zz):\n    """Supply separate basis counts with the same preparation."""\n    return (1 + parity(xx) - parity(yy) + parity(zz)) / 4\n\nif __name__ == "__main__":\n    assert phi_plus_overlap({"00":1},{"10":1},{"11":1}) == 1\n';
      detail="Python estimator for Bell Φ+ overlap from three matching basis count sets.";
    } else if(family==="GHZ") {
      snippet='def extremes(counts):\n    """Total Z population on the two GHZ strings. Coherence is untested."""\n    if not counts: raise ValueError("Missing counts")\n    n = len(next(iter(counts)))\n    if n < 2 or any(len(k)!=n or set(k)-set("01") or type(v) is not int or v<0 for k,v in counts.items()) or not sum(counts.values()):\n        raise ValueError("Expected equal-width bitstrings and nonnegative counts")\n    return (counts.get("0"*n,0)+counts.get("1"*n,0))/sum(counts.values())\n\nif __name__ == "__main__":\n    assert extremes({"000":4,"111":4,"010":2}) == 0.8\n';
      detail="Python analysis of GHZ Z-basis population. This statistic cannot establish fidelity.";
    } else if(family==="Repetition") {
      snippet='def syndrome(bits):\n    """Data supplied left to right in increasing qubit order."""\n    if len(bits)<2 or set(bits)-set("01"): raise ValueError("Invalid bit string")\n    return "".join(str(int(a!=b)) for a,b in zip(bits,bits[1:]))\n\nif __name__ == "__main__":\n    assert syndrome("010")=="11" and syndrome("000")=="00"\n';
      detail="Python parity-check oracle for a single repetition-code round.";
    } else if (/\b(?:mean|average|variance)\b/i.test(text)) {
      snippet='from statistics import mean, variance\nfrom math import isfinite\n\ndef summarize(values):\n    xs=list(values)\n    if len(xs)<2 or any(not isfinite(x) for x in xs): raise ValueError("Expected two or more finite samples")\n    return {"mean":mean(xs), "sample_variance":variance(xs)}\n\nif __name__=="__main__":\n    assert summarize([2,4])=={"mean":3, "sample_variance":2}\n';
      detail="Generated a Python mean and sample-variance function.";
    } else {
      snippet='import re\nimport json\n\ndef measurements(text):\n    """Find candidate values and source lines for human review."""\n    pattern = r"(?<![\\w.])[+-]?\\d+(?:\\.\\d+)?(?:[eE][+-]?\\d+)?(?:\\s*(?:GHz|MHz|kHz|Hz|ms|µs|ns|shots?|qubits?|%))?(?!\\w)"\n    return [{"line":i,"value":m.group()} for i,line in enumerate(text.splitlines(),1) for m in re.finditer(pattern,line)]\n\nif __name__=="__main__":\n    print(json.dumps(measurements('+JSON.stringify(text)+'),ensure_ascii=False,indent=2))\n';
      detail="No matching algorithm template. This Python utility extracts quantities with line numbers from this passage.";
    }
    return result("analysis.py",snippet,detail);
  }
  const question=family==="Bell"?"Does the Φ+ preparation outperform matched separable controls in XX, YY and ZZ?":family==="GHZ"?"Does the chosen topology preserve both extreme-string population and phase coherence?":family==="Repetition"?"Does the measured syndrome identify the injected bit flip against the no-error control?":"Which measurable prediction distinguishes the source’s claim from a matched baseline?";
  const test=family==="GHZ"?"Compare with the incoherent mixture. Measure Z populations and a separate phase-sensitive observable.":family==="Bell"?"Run matched |00⟩ and |++⟩ controls. Estimate (1 + XX − YY + ZZ) / 4, with uncertainty.":family==="Repetition"?"Compare no injection with one X per data position. Score parity patterns separately from logical recovery.":"Specify a falsifiable endpoint and control. List assumptions and alternative explanations.";
  const quotes=text.trim().split(/\n+/).filter(Boolean).slice(0,3).join("\n").slice(0,1200).replace(/[\ud800-\udbff]$/,"");
  return result(target==="circuit"?"requirements.md":"research.md",[
    "# "+title,"","## Question",question,"","## Source excerpt",...quotes.split("\n").map(x=>"> "+x),"",refs,"","## Proposed method",test,"",
    "## Open decisions",...(target==="circuit" || info.url?["- "+gap]:[]),"- Define the primary endpoint, units and rejection criterion.","- Freeze input and compiler hashes, backend, mapping and timing.","- Choose seed, randomized blocks, sample size and multiplicity rule.","- Record failures, missing data and null outcomes.","","Draft only. No experimental result has been verified.",""
  ].join("\n"),target==="circuit"||info.url?gap:"Drafted a research question, controls and open decisions from the passage.");
}
const adaptiveExample="// DNA-Lang Adaptive QEC: bit-flip repetition code with syndrome-dependent (Toffoli) correction.\n// Data qubits q0..q2, syndrome ancillas q3 (checks q0,q1) and q4 (checks q1,q2).\norganism AdaptiveQEC {\n  gene prepare(theta) on d {\n    fold(theta) d;\n  }\n  gene encode() on d0, d1, d2 {\n    bond d0, d1;\n    bond d0, d2;\n  }\n  gene inject_error() on d {\n    flip d;\n  }\n  // One parity check as a self-contained H-CZ-H gadget (equivalent to CX d -> a).\n  gene zcheck() on d, a {\n    helix a;\n    cz d, a;\n    helix a;\n  }\n  // Syndrome 11: the middle data qubit flipped.\n  gene correct_middle() on a0, a1, t {\n    toffoli a0, a1, t;\n  }\n  // Syndrome (s=1, n=0): flip t only when s is set and n is clear.\n  gene correct_edge() on s, n, t {\n    flip n;\n    toffoli s, n, t;\n    flip n;\n  }\n  gene decode(theta) on d0, d1, d2 {\n    bond d0, d2;\n    bond d0, d1;\n    fold(-theta) d0;\n  }\n  gene readout() on d0, d1, d2, a0, a1 {\n    cleave d0 -> m0;\n    cleave d1 -> m1;\n    cleave d2 -> m2;\n    cleave a0 -> s0;\n    cleave a1 -> s1;\n  }\n  genome {\n    prepare(pi/3) @ [0];\n    encode() @ [0, 1, 2];\n    inject_error() @ [1];\n    zcheck() @ [0, 3];\n    zcheck() @ [1, 3];\n    zcheck() @ [1, 4];\n    zcheck() @ [2, 4];\n    correct_middle() @ [3, 4, 1];\n    correct_edge() @ [3, 4, 0];\n    correct_edge() @ [4, 3, 2];\n    decode(pi/3) @ [0, 1, 2];\n    readout() @ [0, 1, 2, 3, 4];\n  }\n}\n";
if (typeof module !== "undefined" && module.exports) module.exports = { studioDraft, studioIntent };
