package org.horus.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class AntigravityIdeAndQuantumTest {

    @Test
    fun `A1 4-wire GHZ phase and uncompute family resolves exact phase sensitivity with 6 CX gates`() {
        val cases = listOf(
            "ghz4_phase_k0" to "0000",
            "ghz4_phase_k1" to "0001",
            "ghz4_phase_plus_y" to "0000",
            "ghz4_phase_minus_y" to "0001",
        )
        for ((id, expectedBitstring) in cases) {
            val tmpl = HorusQuantumEngine.STARTER_CIRCUITS.first { it.id == id }
            val res = HorusQuantumEngine.simulate(tmpl.source, shots = 256, seed = 42, circuitName = id)
            assertNull(res.capsuleHandoff)
            assertEquals(4, res.circuit.numQubits)
            val cxCount = res.circuit.ops.count { it.kind == HorusQuantumEngine.GateKind.CX }
            assertEquals("Expected 6 logical CX gates in $id", 6, cxCount)
            assertEquals(1, res.probabilities.size)
            assertEquals("Failed bitstring outcome for $id", 1.0, res.probabilities[expectedBitstring] ?: 0.0, 1e-9)
            assertEquals(256, res.counts[expectedBitstring])
            assertFalse(res.receipt.hardware)
            assertEquals("CLASSICAL_SIMULATION", res.receipt.evidenceClass)
            assertEquals("NOT_ESTABLISHED_BY_RECEIPT", res.receipt.scientificValidity)
        }
    }

    @Test
    fun `E1 repetition syndrome family d=3 d=5 d=7 produces 50-50 complementary data strings and exact XOR syndromes`() {
        val matrix = listOf(
            3 to 1,
            5 to 1,
            5 to 3,
            7 to 1,
            7 to 2,
            7 to 4,
            7 to 5,
        )
        for ((d, faultWire) in matrix) {
            val qasm = HorusQuantumEngine.buildRepetitionCircuit(distance = d, faultWire = faultWire)
            val res = HorusQuantumEngine.simulate(qasm, shots = 512, seed = 101, circuitName = "rep${d}_x$faultWire")
            assertNull(res.capsuleHandoff)
            assertEquals(2 * d - 1, res.circuit.numQubits)
            assertEquals("Expected exact 2 basis branches for d=$d fault=$faultWire", 2, res.probabilities.size)

            // Expected syndrome bits s[0..d-2] where s[i] = 1 iff faultWire == i or faultWire == i+1
            val expectedSyndromeMsbToLsb = ((d - 2) downTo 0).joinToString("") { s ->
                if (faultWire == s || faultWire == s + 1) "1" else "0"
            }
            val entries = res.probabilities.entries.toList()
            for ((bitstr, prob) in entries) {
                assertEquals(0.5, prob, 1e-9)
                val synPart = bitstr.substring(0, d - 1)
                assertEquals("Syndrome mismatch for d=$d fault=$faultWire", expectedSyndromeMsbToLsb, synPart)
            }
            // Data portions (low d chars) must be bitwise complements
            val dataA = entries[0].key.substring(d - 1)
            val dataB = entries[1].key.substring(d - 1)
            for (i in 0 until d) {
                assertNotEquals("Data bit $i must be complementary", dataA[i], dataB[i])
            }
        }
    }

    @Test
    fun `AdaptiveQEC and LaflammePerfect513 recover arbitrary logical superpositions with 100 percent fidelity`() {
        val adaptive = HorusQuantumEngine.STARTER_CIRCUITS.first { it.id == "AdaptiveQEC" }
        val adaptiveRes = HorusQuantumEngine.simulate(adaptive.source, shots = 1024, seed = 20261130, circuitName = adaptive.id)
        assertEquals(1.0, adaptiveRes.probabilities["11000"] ?: 0.0, 1e-9)
        assertEquals(1024, adaptiveRes.counts["11000"])
        assertEquals(0.0, adaptiveRes.entropyBits, 1e-9)

        val laflamme = HorusQuantumEngine.STARTER_CIRCUITS.first { it.id == "LaflammePerfect513" }
        val laflammeRes = HorusQuantumEngine.simulate(laflamme.source, shots = 128, seed = 42, circuitName = laflamme.id)
        assertEquals(1.0, laflammeRes.probabilities["000000"] ?: 0.0, 1e-9)
        assertEquals(128, laflammeRes.counts["000000"])
        assertEquals(0.0, laflammeRes.entropyBits, 1e-9)
    }

    @Test
    fun `Circuits exceeding 13-qubit mobile guard stage deterministic Execution Capsule CLI handoff`() {
        val patch16 = HorusQuantumEngine.STARTER_CIRCUITS.first { it.id == "SurfacePatch16Q_Capsule" }
        val res = HorusQuantumEngine.simulate(patch16.source, shots = 2048, seed = 7, circuitName = patch16.id)
        assertNotNull(res.capsuleHandoff)
        assertEquals(16, res.capsuleHandoff?.numQubits)
        assertTrue(res.capsuleHandoff!!.cliCommand.startsWith("osiris run --capsule "))
        assertTrue(res.probabilities.isEmpty())
    }

    @Test
    fun `HorusReasoningFilter strips paired dangling unclosed and self-closing tags while protecting code spans and streams`() {
        assertEquals("Hello", HorusReasoningFilter.stripAllReasoningBlocks("<think>secret</think>Hello"))
        assertEquals("Answer", HorusReasoningFilter.stripAllReasoningBlocks("dangling 1</think>dangling 2</think>Answer"))
        assertEquals("Keep prefix", HorusReasoningFilter.stripAllReasoningBlocks("Keep prefix<think>unclosed tail"))
        assertEquals("Full answer kept", HorusReasoningFilter.stripAllReasoningBlocks("<think />Full answer kept"))

        val wrapped = HorusReasoningFilter.formatReasoningContent("step 1\nstep 2")
        assertTrue(HorusReasoningFilter.REASONING_TAG in wrapped)
        assertEquals("Final output", HorusReasoningFilter.stripAllReasoningBlocks("$wrapped\nFinal output"))

        val mdSample = "<think>Plan explanation</think>\nUse `<think>` and `</think>`:\n```xml\n<think>example</think>\n```"
        val preserved = HorusReasoningFilter.stripAllReasoningBlocks(mdSample, preserveCodeSpans = true)
        assertFalse("Plan explanation" in preserved)
        assertTrue("`<think>`" in preserved)
        assertTrue("<think>example</think>" in preserved)

        val stream = HorusReasoningFilter.ReasoningStreamFilter()
        val rawStream = "Math x < 5 and <think attr='1'>step < 2</think >Final!"
        val ansAcc = StringBuilder()
        val reaAcc = StringBuilder()
        for (ch in rawStream) {
            val delta = stream.feed(ch.toString())
            ansAcc.append(delta.answer)
            reaAcc.append(delta.reasoning)
        }
        val tail = stream.flush()
        ansAcc.append(tail.answer)
        reaAcc.append(tail.reasoning)
        assertEquals("Math x < 5 and Final!", ansAcc.toString())
        assertEquals("step < 2", reaAcc.toString())
    }

    @Test
    fun `HorusCaptureGovernanceGuard enforces bidi scrub decimal nonces SafePathGuard 403 and SYS-024 quarantine`() {
        val guard = HorusCaptureGovernanceGuard()

        // 403 SafePathGuard on .env and path traversal
        val envReject = guard.submitCapture("TOKEN=abc", ".env.local", "OPERATOR_LOCAL", "stage")
        assertTrue(envReject is HorusCaptureGovernanceGuard.CaptureDecision.Rejected)
        assertEquals(403, (envReject as HorusCaptureGovernanceGuard.CaptureDecision.Rejected).httpStatus)

        val traversalReject = guard.submitCapture("hello", "../outside/note.md", "OPERATOR_LOCAL", "stage")
        assertTrue(traversalReject is HorusCaptureGovernanceGuard.CaptureDecision.Rejected)
        assertEquals(403, (traversalReject as HorusCaptureGovernanceGuard.CaptureDecision.Rejected).httpStatus)

        // 403 SYS-021 UNTRUSTED_EXTERNAL advance block
        val advanceReject = guard.submitCapture("external note", "inbox/ext.md", "UNTRUSTED_EXTERNAL", "advance")
        assertTrue(advanceReject is HorusCaptureGovernanceGuard.CaptureDecision.Rejected)
        assertEquals(403, (advanceReject as HorusCaptureGovernanceGuard.CaptureDecision.Rejected).httpStatus)

        // Trojan Source bidi strip + SYS-024 detection + hash chain + decimal nonce
        val bidiNote = "Audit \u202E51.843\u202C and \u200B2.176435e-8 check"
        val accepted1 = guard.submitCapture(
            rawText = bidiNote,
            targetPath = "inbox/audit.md",
            explicitNonceDecimal = "9007199254740993",
            explicitTimestampNsDecimal = "1766340000123456789",
        )
        assertTrue(accepted1 is HorusCaptureGovernanceGuard.CaptureDecision.Accepted)
        val e1 = (accepted1 as HorusCaptureGovernanceGuard.CaptureDecision.Accepted).entry
        assertFalse(e1.trainingEligible)
        assertEquals(3, e1.strippedUnicodeCount)
        assertEquals(2, e1.sys024Warnings.size)
        assertEquals("9007199254740993", e1.monotonicNonceDecimal)

        // Replay of same nonce must fail with 401
        val replay = guard.submitCapture("second", "inbox/audit2.md", explicitNonceDecimal = "9007199254740993")
        assertTrue(replay is HorusCaptureGovernanceGuard.CaptureDecision.Rejected)
        assertEquals(401, (replay as HorusCaptureGovernanceGuard.CaptureDecision.Rejected).httpStatus)

        // Valid second chained entry
        val accepted2 = guard.submitCapture("Clean quantum note", "inbox/clean.md")
        assertTrue(accepted2 is HorusCaptureGovernanceGuard.CaptureDecision.Accepted)
        val e2 = (accepted2 as HorusCaptureGovernanceGuard.CaptureDecision.Accepted).entry
        assertEquals(e1.entryHashSha256, e2.prevHashSha256)
        assertTrue(guard.verifyChainIntegrity())
    }

    @Test
    fun `HorusPowerAndLinkWatchdog detects S3-S4 sleep drift rotates HA-02 session hash and caps ring buffer`() {
        val watchdog = HorusPowerAndLinkWatchdog()
        assertFalse(watchdog.profile.credentialsEarned)
        val bootHash = watchdog.sessionInitSha256

        watchdog.recordHeartbeatTick(deltaMs = 1_012L)
        assertEquals(0, watchdog.s3WakeCount)
        assertEquals(bootHash, watchdog.sessionInitSha256)

        watchdog.recordHeartbeatTick(deltaMs = 18_500L, autoHeal = true)
        assertEquals(1, watchdog.s3WakeCount)
        assertNotEquals(bootHash, watchdog.sessionInitSha256)
        assertTrue("REBOUND" in watchdog.wslBridgeState)

        repeat(240) { watchdog.recordHeartbeatTick(1_000L) }
        assertEquals(HorusPowerAndLinkWatchdog.RING_BUFFER_CAPACITY, watchdog.events().size)
    }

    @Test
    fun `Vault endpoints use active IBM Quantum Cloud and TF-IDF plus Component Qualification gates hold accurately`() {
        val ibm = HorusVaultAndEvidenceRepository.VAULT_PROVIDERS.first { it.provider == "IBM Quantum" }
        assertTrue("https://quantum.cloud.ibm.com" in ibm.endpointOrNote)
        assertFalse("api.quantum-computing.ibm.com" in ibm.endpointOrNote)

        val hits = HorusVaultAndEvidenceRepository.semanticSearch("ibm_fez hardware replication")
        assertTrue(hits.isNotEmpty())
        assertEquals("HP004B-B", hits.first().id)

        val underPowered = HorusVaultAndEvidenceRepository.evaluateComponentQualification(
            matchedPairs = 42,
            candidateWins = 32,
            baselineWins = 10,
            baselineCompletionPct = 70.0,
            candidateCompletionPct = 80.0,
            baselineInterventions = 10.0,
            candidateInterventions = 6.0,
            baselineRecurrence = 8.0,
            candidateRecurrence = 4.0,
        )
        assertFalse(underPowered.qualified)

        val qualified = HorusVaultAndEvidenceRepository.evaluateComponentQualification(
            matchedPairs = 56,
            candidateWins = 36,
            baselineWins = 20,
            baselineCompletionPct = 70.0,
            candidateCompletionPct = 77.5,
            baselineInterventions = 10.0,
            candidateInterventions = 7.5,
            baselineRecurrence = 8.0,
            candidateRecurrence = 5.5,
        )
        assertTrue(qualified.qualified)
        assertTrue(qualified.oneSidedSignTestP < 0.05)
    }

    @Test
    fun `HorusQuantumOptimizer extracts 8 AdaptiveQEC genes optimizes 31 to 27 ops and preserves UNITARY_EQUIVALENT`() {
        val adaptive = HorusQuantumEngine.STARTER_CIRCUITS.first { it.id == "AdaptiveQEC" }
        val genes = HorusQuantumOptimizer.extractDnaGenes(adaptive.source)
        assertEquals(8, genes.size)
        assertEquals("prepare", genes.first().name)
        assertEquals("readout", genes.last().name)

        val sim = HorusQuantumEngine.simulate(adaptive.source, shots = 512, seed = 42, circuitName = adaptive.id)
        val opt = HorusQuantumOptimizer.runPassOrderingSearch(sim.circuit)
        assertEquals(31, opt.baseline.totalOps)
        assertEquals(27, opt.searchBest.totalOps)
        assertEquals(4, opt.certifiedRewrites)
        assertTrue(opt.searchBest.depth < opt.baseline.depth)
        assertTrue(opt.searchBest.fitness < opt.baseline.fitness)
        assertEquals("UNITARY_EQUIVALENT", opt.equivalenceStatus)
        assertEquals(0.0, opt.maxProbabilityDrift, 1e-9)

        val matrix = HorusQuantumOptimizer.computeDecisionMatrix(sim, heronP2 = 0.006)
        assertEquals(8, matrix.logical2Q)
        assertEquals(3, matrix.logical3Q)
        assertEquals(26, matrix.qccdNative2Q)
        assertEquals(0, matrix.qccdSwaps)
        assertEquals(27, matrix.heronSwaps)
        assertEquals(107, matrix.heronNative2Q)
        assertTrue(matrix.qccdOverlap > matrix.heronOverlap)

        val towers = HorusQuantumOptimizer.computeAmplitudePhaseTowers(sim)
        assertTrue(towers.isNotEmpty())
        assertEquals("11000", towers.first().bitstring)
        assertEquals(1.0, towers.first().magnitude, 1e-9)
    }

    @Test
    fun `HorusQuantumOptimizer fault-vs-control experiment and 7-bit employee_dna rule lab evaluate deterministically`() {
        val adaptive = HorusQuantumEngine.STARTER_CIRCUITS.first { it.id == "AdaptiveQEC" }
        val parsed = HorusQuantumEngine.simulate(adaptive.source, shots = 256, seed = 42).circuit

        for (preset in listOf(
            HorusQuantumOptimizer.FaultPreset.X_Q0,
            HorusQuantumOptimizer.FaultPreset.X_Q1,
            HorusQuantumOptimizer.FaultPreset.X_Q2,
        )) {
            val rep = HorusQuantumOptimizer.runFaultVsControlExperiment(parsed, preset, shots = 256, seed = 42)
            assertEquals("Expected 100% data recovery for ${preset.name}", 100.0, rep.injectedDataRecoveryPct, 1e-6)
            assertEquals(100.0, rep.controlDataRecoveryPct, 1e-6)
            assertEquals("00", rep.controlSyndromeBits)
            assertNotEquals("00", rep.injectedSyndromeBits)
        }

        val firstTry = HorusQuantumOptimizer.evaluateEmployeeRuleRegister(
            booleanArrayOf(true, true, true, false, true, false, false) // 1110100
        )
        assertEquals("try_literal", firstTry.actionToken)

        val practiced = HorusQuantumOptimizer.evaluateEmployeeRuleRegister(
            booleanArrayOf(true, true, true, true, true, true, false) // 1111110
        )
        assertEquals("try_symbol_scoped_edit", practiced.actionToken)

        val outOfScope = HorusQuantumOptimizer.evaluateEmployeeRuleRegister(
            booleanArrayOf(true, true, false, false, true, false, false) // 1100100
        )
        assertEquals("block_out_of_scope_target", outOfScope.actionToken)

        val verified = HorusQuantumOptimizer.evaluateEmployeeRuleRegister(
            booleanArrayOf(true, true, true, true, true, false, true) // 1111101
        )
        assertEquals("deliver_verified_outcome", verified.actionToken)
    }
}
