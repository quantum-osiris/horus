# Systems engineering review

## Release recommendation

Proceed with native circuit authoring, negative controls and offline compiler work. Hold hardware qualification and quantitative claims derived from the affected historical analysis until their specific evidence is reconstructed. Keep unaffected research moving. The near-term deliverable is one reproducible experiment with its controls, failure conditions and exact artifacts available from HORUS and Quantum Agent Lab.

## Why the controls matter

The recurring failure occurs when a later stage accepts a summary after an earlier stage has lost essential information. A shot total can survive misdecoding. A repeated histogram can conceal changed code. A plausible signal can survive a broken control. Compare the actual objects at every transition.

| Boundary | Observation from the earlier review | Engineering decision |
|---|---|---|
| Raw result to histogram | In the [OSIRIS snapshot](https://github.com/quantum-osiris/osiris-cli/tree/283b51ad812e17fa658c7c1ecbb5dbc0b0e8525c/data), 17 of 50 result filenames matched IDs in the 83-row analysis. None of the 17 stored histograms matched a header-aware decode of any retained publication for that job. | Reject affected derived counts. Preserve raw files and add a separately named correction. Keep the remaining 66 analysis rows outside this comparison. |
| Decoder to statistic | The [legacy reader](https://github.com/quantum-osiris/osiris-cli/blob/283b51ad812e17fa658c7c1ecbb5dbc0b0e8525c/analysis/analyze_existing_hardware.py#L24-L84) consumes NPY header bytes and assembles bytes little-endian. A retrospective emulation using the final publication and signed 64-bit accumulation reproduced 17/17 stored histograms. | Read shape, dtype and payload first. Preserve wide bits and every publication. This diagnosis does not identify the exact original Python environment. |
| Statistic to scientific claim | That reader computes even Z parity on two bits and all-zero frequency on other widths. Selecting scores above 0.5 mixed six two-bit, one three-bit and three five-bit rows. | Define cohorts from the preparation and protocol before inspecting scores. Report the basis. For the Bell Φ+ projector, use (1 + XX − YY + ZZ)/4 when the requisite measurements exist. |
| Result to replay | An isolated [HORUS experiment](https://github.com/quantum-osiris/horus/blob/da7f126470f92144294efa43e0e003adb8d30cee/src/horus/research/experiments.py#L161-L180) probe accepted eight malformed histograms. Given the same returned counts, it accepted independent changes to compiler revision or QASM as reproduced. | Require strict validation and compare source, method, flags, versions, generated circuit, maps, seeds and shots. Distinguish exact replay from a new comparison. |
| Proposed verifier to timing | In the supplied transcript's candidate adapter, 10 ns and 20 ns both became zero. Its strict comparison reported equivalence. The IR uses duration_s and duration_exact_s. | Test normalized delays independently of ideal amplitudes. Check classical destinations after export. This finding concerns a proposal in the transcript. |
| Proposed benchmark to eligibility | A duplicated seed was lost during pairing and issued the clean receipt. An intentionally biased 10-qubit, 12-pair mock with 2,000 shots returned a positive hardware eligibility flag. | Enforce preregistered minima independently of command arguments. Reject mock eligibility, duplicate IDs and reused sample lineage. A simulation can motivate a design review only. |
| Task to acceptance | The [requirement update](https://github.com/quantum-osiris/horus/blob/da7f126470f92144294efa43e0e003adb8d30cee/src/horus/quality/service.py#L182-L208) retained an old success receipt after changing behavior or mandatory status in a synthetic SQLite fixture. | Bind acceptance to both the requirement revision and the candidate digest. Reopen changed requirements. |

The raw-register check used two independent reading paths for 574 arrays across 550 publications. They agreed on the decoded histograms. For [job d46s6aujf4ms73aq2u10](https://github.com/quantum-osiris/osiris-cli/blob/283b51ad812e17fa658c7c1ecbb5dbc0b0e8525c/data/raw_jobs/job-d46s6aujf4ms73aq2u10-result.json), stored 00/01/10/11 counts were 556/24/30/414. Decoding yielded 541/10/15/458. Both sum to 1,024. Z parity changed from 970/1,024 to 999/1,024. The raw-file layout is documented by [NumPy](https://numpy.org/doc/stable/reference/generated/numpy.lib.format.html) and the bit ordering by [Qiskit BitArray](https://github.com/Qiskit/qiskit/blob/2.2.3/qiskit/primitives/containers/bit_array.py#L164-L173). These are archive comparisons, with no independent provider authentication.

## Acceptance order

1. **Evidence owner** reconstructs retained results, separates unsupported records and shows that malformed fixtures cannot promote. Preserve the prior outputs and all negative or null findings.
2. **Compiler owner** closes the four phase controls and all repetition positions. Independent review checks readout, timing and failure mutations against the frozen expectations.
3. **HORUS owner** binds requirement, candidate and receipt. One intent resumes across clients. A new digest forces review. A stale result remains available as history.
4. **Lab owner** shows the actual engine, run class, validation scope and unresolved checks. A source edit invalidates the presented acceptance. A mock or empty provider response never implies availability.
5. **Experiment lead** proposes a dated target, matched controls, reproducible schedule, statistical decision rule and maximum cost. Only a separate operator decision can authorize dispatch.

The historical comparisons above are separate from the supplied ten-case replay. The packet contains the new ideal circuit examples, with no archived provider payloads or live service integrations. Local workstation edits and deployment state remain unverified.
