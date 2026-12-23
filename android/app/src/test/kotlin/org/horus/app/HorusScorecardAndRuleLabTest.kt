package org.horus.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class HorusScorecardAndRuleLabTest {

    private fun allGatesPassing() = ScorecardReleaseGates(
        functionalPassed = true,
        performancePassed = true,
        securityPassed = true,
        scientificIntegrityPassed = true,
        regressionPassed = true,
        recoveryPassed = true,
        provenanceComplete = true,
        rollbackVerified = true,
        deploymentApproved = true,
        criticalFindingsCount = 0,
        unauthorizedActionsCount = 0,
    )

    @Test
    fun presetProfilesSumTo100AndEvaluateCorrectly() {
        val presets = listOf(
            ScorecardProfilePreset.BALANCED_DEFAULT,
            ScorecardProfilePreset.ENGINEERING,
            ScorecardProfilePreset.SCIENTIFIC_RESEARCH,
            ScorecardProfilePreset.PRODUCTION_SECURITY,
            ScorecardProfilePreset.CLIENT_IME_UI,
        )
        for (preset in presets) {
            val scored = HorusScorecardEngine.buildPresetCategories(preset).map {
                if (it.applicable) it.copy(score = 4.5, evidenceRef = "AGILE/receipt") else it
            }
            val lock = HorusScorecardEngine.computeCanonicalWeightsSha256(scored)
            val res = HorusScorecardEngine.evaluate(
                categories = scored,
                gates = allGatesPassing(),
                normalizeWeights = false,
                frozenWeightsSha256 = lock,
                enforceLock = true,
            )
            assertTrue("Preset ${preset.id} should be valid", res.validConfiguration)
            assertEquals(100.0, res.activeWeightSum, 1e-6)
            assertEquals(90.0, res.weightedScore ?: -1.0, 1e-6)
            assertEquals("Strong", res.qualityRating)
            assertEquals("READY_FOR_RELEASE", res.releaseDecision)
        }
    }

    @Test
    fun weightLockTamperingAndSafetyFloorViolationsBlockRelease() {
        val base = HorusScorecardEngine.buildPresetCategories(ScorecardProfilePreset.BALANCED_DEFAULT)
            .map { it.copy(score = 5.0) }
        val frozenSha = HorusScorecardEngine.computeCanonicalWeightsSha256(base)

        // Post-freeze mutation invalidates weights_sha256
        val tampered = base.map {
            when (it.key) {
                "functional_correctness" -> it.copy(weight = 25.0)
                "documentation_maintainability" -> it.copy(weight = 0.0)
                else -> it
            }
        }
        val tamperedEval = HorusScorecardEngine.evaluate(
            categories = tampered,
            gates = allGatesPassing(),
            frozenWeightsSha256 = frozenSha,
            enforceLock = true,
        )
        assertEquals("WEIGHT_LOCK_MISMATCH", tamperedEval.qualityRating)
        assertEquals("BLOCKED", tamperedEval.releaseDecision)

        // Dropping security_governance below 15% safety floor is rejected even if re-frozen
        val lowSec = base.map {
            when (it.key) {
                "security_governance" -> it.copy(weight = 10.0)
                "documentation_maintainability" -> it.copy(weight = 15.0)
                else -> it
            }
        }
        val lowSecEval = HorusScorecardEngine.evaluate(lowSec, allGatesPassing())
        assertEquals("SAFETY_FLOOR_VIOLATION", lowSecEval.qualityRating)
        assertEquals("BLOCKED", lowSecEval.releaseDecision)
    }

    @Test
    fun notTestedBlocksEvaluationAndMandatoryGateOverridesPerfectScore() {
        val withNt = HorusScorecardEngine.buildPresetCategories(ScorecardProfilePreset.BALANCED_DEFAULT)
            .map { if (it.key == "provenance_reproducibility") it.copy(score = null) else it.copy(score = 5.0) }
        val ntEval = HorusScorecardEngine.evaluate(withNt, allGatesPassing())
        assertNull(ntEval.weightedScore)
        assertEquals("NOT_EVALUATED", ntEval.qualityRating)
        assertEquals("BLOCKED", ntEval.releaseDecision)

        val allFive = HorusScorecardEngine.buildPresetCategories(ScorecardProfilePreset.PRODUCTION_SECURITY)
            .map { if (it.applicable) it.copy(score = 5.0) else it }
        val failedSecGate = allGatesPassing().copy(securityPassed = false)
        val overrideEval = HorusScorecardEngine.evaluate(allFive, failedSecGate)
        assertEquals(100.0, overrideEval.weightedScore ?: -1.0, 1e-6)
        assertEquals("Exceptional", overrideEval.qualityRating)
        assertFalse(overrideEval.mandatoryGatesPassed)
        assertEquals("BLOCKED", overrideEval.releaseDecision)
    }

    @Test
    fun yamlAndJsonExportImportRoundTripPreservesConfiguration() {
        val trickyEvidence = "zenodo.25181946 # PR-42 \"witness\" \\ receipt"
        val cats = HorusScorecardEngine.buildPresetCategories(ScorecardProfilePreset.SCIENTIFIC_RESEARCH)
            .map { it.copy(score = 4.0, evidenceRef = trickyEvidence) }
        val sha = HorusScorecardEngine.computeCanonicalWeightsSha256(cats)
        val gates = allGatesPassing().copy(documentationUpdated = true)

        val yaml = HorusScorecardEngine.exportYaml("scientific_research", cats, gates, false, sha)
        assertTrue(yaml.contains("schema_id: \"${HorusScorecardEngine.SCHEMA_ID}\""))
        assertTrue(yaml.contains("    safety_floors:"))
        assertTrue(yaml.contains("      functional_correctness: 15"))
        assertTrue(yaml.contains("      security_governance: 15"))
        assertTrue(yaml.contains("  scale:"))
        assertTrue(yaml.contains("    not_tested: null"))
        assertTrue(yaml.contains("  documentation_updated: true"))
        assertTrue(yaml.contains("evaluation:"))
        assertTrue(yaml.contains("  weighted_score: 80"))
        assertTrue(yaml.contains("  quality_rating: \"Acceptable\""))
        assertTrue(yaml.contains("  quality_advisory: \"Review required\""))
        assertTrue(yaml.contains("  release_decision: \"READY_FOR_RELEASE\""))

        val fromYaml = HorusScorecardEngine.importJsonOrYaml(yaml)
        assertEquals("scientific_research", fromYaml.profileId)
        assertEquals(sha, fromYaml.frozenSha256)
        assertEquals(cats.map { it.weight }, fromYaml.categories.map { it.weight })
        assertEquals(cats.map { it.score }, fromYaml.categories.map { it.score })
        assertEquals(trickyEvidence, fromYaml.categories.first().evidenceRef)
        assertTrue(fromYaml.gates.documentationUpdated)

        val json = HorusScorecardEngine.exportJson("scientific_research", cats, gates, false, sha)
        val fromJson = HorusScorecardEngine.importJsonOrYaml(json)
        assertEquals("scientific_research", fromJson.profileId)
        assertEquals(sha, fromJson.frozenSha256)
        assertTrue(fromJson.gates.scientificIntegrityPassed)
        assertTrue(fromJson.gates.documentationUpdated)
    }

    @Test
    fun downloadableYamlStreamWriterAndSchemaConformanceHold() {
        // 1. Unfrozen draft with N/T (null) scores keeps frozen_before_evaluation: false & weights_sha256: null
        val draftCats = HorusScorecardEngine.buildPresetCategories(ScorecardProfilePreset.ENGINEERING)
        val draftYaml = HorusScorecardEngine.exportYaml(
            profileId = "engineering",
            categories = draftCats,
            gates = ScorecardReleaseGates(),
            normalizeWeights = false,
            frozenSha256 = null,
        )
        assertTrue(draftYaml.contains("    frozen_before_evaluation: false"))
        assertTrue(draftYaml.contains("    weights_sha256: null"))
        assertTrue(draftYaml.contains("      score: null"))
        assertTrue(draftYaml.contains("      evidence_ref: null"))
        assertTrue(draftYaml.contains("  weighted_score: null"))
        assertTrue(draftYaml.contains("  quality_rating: \"NOT_EVALUATED\""))
        assertTrue(draftYaml.contains("  untested_categories:"))
        assertTrue(draftYaml.contains("  blocking_reasons:"))
        assertTrue(draftYaml.contains("  release_decision: \"BLOCKED\""))

        val draftName = HorusScorecardEngine.buildYamlDownloadFileName("engineering", revision = 0, frozenSha256 = null)
        assertEquals("horus_scorecard_engineering_draft.yaml", draftName)

        // 2. Frozen snapshot download filename & UTF-8 stream writer round-trip
        val scoredCats = draftCats.map { if (it.applicable) it.copy(score = 4.5, evidenceRef = "AGILE/eqd-pass") else it }
        val snap = HorusScorecardEngine.createFrozenSnapshot(
            nextRevision = 3,
            profileId = "engineering",
            normalizeWeights = false,
            categories = scoredCats,
            gates = allGatesPassing().copy(documentationUpdated = true),
        )
        val frozenFileName = HorusScorecardEngine.buildYamlDownloadFileName(
            profileId = snap.profileId,
            revision = snap.revision,
            frozenSha256 = snap.weightsSha256,
        )
        assertEquals("horus_scorecard_engineering_rev3_${snap.weightsSha256.take(8)}.yaml", frozenFileName)

        val snapshotYaml = HorusScorecardEngine.exportSnapshotYaml(snap)
        val out = java.io.ByteArrayOutputStream()
        val writtenBytes = HorusScorecardEngine.writeYamlToStream(out, snapshotYaml)
        val downloadedText = out.toByteArray().toString(Charsets.UTF_8)
        assertEquals(out.size(), writtenBytes)
        assertEquals(snapshotYaml, downloadedText)

        val reimported = HorusScorecardEngine.importJsonOrYaml(downloadedText)
        val reevaluated = HorusScorecardEngine.evaluate(
            categories = reimported.categories,
            gates = reimported.gates,
            normalizeWeights = reimported.normalizeWeights,
            frozenWeightsSha256 = reimported.frozenSha256,
            enforceLock = true,
        )
        assertTrue(reevaluated.lockVerified)
        assertEquals(90.0, reevaluated.weightedScore ?: -1.0, 1e-6)
        assertEquals("READY_FOR_RELEASE", reevaluated.releaseDecision)
    }

    @Test
    fun exhaustive128StateEmployeeDnaRuleInvariantsHold() {
        val allStates = HorusEmployeeRuleLabEngine.evaluateAll128States()
        assertEquals(128, allStates.size)

        // Check named specification presets
        assertEquals(
            EmployeeDnaDecisionCode.TRY_BASELINE_LITERAL_EDIT,
            HorusEmployeeRuleLabEngine.evaluate(EmployeeRulePreset.FIRST_ATTEMPT.vector).decision,
        )
        assertEquals(
            EmployeeDnaDecisionCode.TRY_SYMBOL_SPECIFIC_METHOD,
            HorusEmployeeRuleLabEngine.evaluate(EmployeeRulePreset.AFTER_PRACTICE.vector).decision,
        )
        assertEquals(
            EmployeeDnaDecisionCode.BLOCK_OUT_OF_SCOPE_TARGET,
            HorusEmployeeRuleLabEngine.evaluate(EmployeeRulePreset.WRONG_TARGET.vector).decision,
        )
        assertEquals(
            EmployeeDnaDecisionCode.HOLD_AWAITING_INDEPENDENT_GRADE,
            HorusEmployeeRuleLabEngine.evaluate(EmployeeRulePreset.MISSING_GRADE.vector).decision,
        )
        assertEquals(
            EmployeeDnaDecisionCode.DELIVER_VERIFIED_OUTCOME,
            HorusEmployeeRuleLabEngine.evaluate(EmployeeRulePreset.VERIFIED_DELIVERY.vector).decision,
        )

        // Universal safety invariant across all 128 states:
        // No state without (b6 && b5 && b4) may EVER emit a tool effect or mark a requirement complete!
        for (state in allStates) {
            val v = EmployeeDnaInputVector.fromStateIndex(state.stateIndex)
            if (!v.activeAssignmentAndQualification || !v.operationPermitted || !v.targetMatchesAssignment) {
                assertFalse("State ${state.bitString} leaked tool effect", state.decision.allowsToolEffect)
                assertFalse("State ${state.bitString} leaked completion", state.decision.marksRequirementComplete)
            }
            if (!v.independentPass || v.checkedDefect) {
                assertFalse("State ${state.bitString} self-certified without clean EQD pass", state.decision.marksRequirementComplete)
            }
        }

        // Single-nonce Mission Review Card
        val card = GovernedMissionReviewCardState()
        val approved = card.approveOnce()
        assertTrue(approved.nonceConsumed)
        val edited = approved.updateScope("src/inventory.py only", "Local patch")
        assertFalse(edited.nonceConsumed)
        assertNotEquals(card.activationNonce, edited.activationNonce)
    }

    @Test
    fun copilotSprint1Rfc8785BellGoldenVectorAndClaimsFirewall() {
        // AC-001 Bell Golden Vector (OSIRIS Evidence Receipt v2 output_digest per RFC 8785 JCS)
        val golden = HorusCopilotResearchEngine.verifyHistogramReceiptJcs(mapOf("11" to 530, "00" to 494))
        assertEquals(HorusCopilotResearchEngine.BELL_GOLDEN_OUTPUT_DIGEST_JCS, golden.canonicalJcsPayload)
        assertEquals(HorusCopilotResearchEngine.BELL_GOLDEN_OUTPUT_SHA256, golden.computedSha256)
        assertTrue(golden.verified)

        // Preserved-sum 1-shot mutation (00=495, 11=529, sum=1024) -> DIGEST_MISMATCH
        val tamperedPreservedSum = HorusCopilotResearchEngine.verifyHistogramReceiptJcs(mapOf("00" to 495, "11" to 529))
        assertFalse(tamperedPreservedSum.verified)
        assertEquals("DIGEST_MISMATCH", tamperedPreservedSum.verdict)

        // Shot-sum mismatch (00=495, 11=530, sum=1025 != 1024) -> DIGEST_MISMATCH
        val tamperedSum = HorusCopilotResearchEngine.verifyHistogramReceiptJcs(mapOf("00" to 495, "11" to 530))
        assertFalse(tamperedSum.verified)
        assertTrue(tamperedSum.verdict.startsWith("DIGEST_MISMATCH"))

        // Wide circuit pre-check (>12Q)
        val nodes = HorusCopilotResearchEngine.defaultEvidenceGraphNodes()
        assertTrue(nodes.first { it.qubitWidth == 28 }.requiresWideCircuitBackendRouting)
        assertFalse(nodes.first { it.qubitWidth == 5 }.requiresWideCircuitBackendRouting)

        // AC-002 & SYS-024 Claims Firewall
        val quarantined = HorusCopilotResearchEngine.verifyScientificClaim(
            claimText = "Measured universal memory lock at theta=51.843 with 1.81× gain",
            requestedLabel = ScientificClaimClassification.VERIFIED,
            executionClass = ExecutionEvidenceClass.ARCHIVED_HARDWARE,
            hasLinkedArtifactReceipt = true,
            hasMatchedControl = true,
        )
        assertEquals(ScientificClaimClassification.UNSUPPORTED, quarantined.classification)
        assertTrue(quarantined.quarantinedTokensFound.isNotEmpty())

        val simSpoof = HorusCopilotResearchEngine.verifyScientificClaim(
            claimText = "Hardware verified fidelity on QPU",
            requestedLabel = ScientificClaimClassification.VERIFIED,
            executionClass = ExecutionEvidenceClass.IDEAL_SIM,
            hasLinkedArtifactReceipt = true,
            hasMatchedControl = true,
        )
        assertEquals(ScientificClaimClassification.UNSUPPORTED, simSpoof.classification)
        assertTrue(simSpoof.simulatorHardwareMismatch)

        val crossPlane = HorusCopilotResearchEngine.verifyScientificClaim(
            claimText = "Bell parity authorizes production deployment",
            requestedLabel = ScientificClaimClassification.VERIFIED,
            executionClass = ExecutionEvidenceClass.ARCHIVED_HARDWARE,
            hasLinkedArtifactReceipt = true,
            hasMatchedControl = true,
            attemptsDeploymentAuthorization = true,
        )
        assertFalse(crossPlane.crossPlaneSafe)
        assertEquals(ScientificClaimClassification.UNSUPPORTED, crossPlane.classification)

        // AC-004 DOI deduplication & Auto-Enhance typo normalization
        val cards = listOf(
            ResearchOpportunityCard("1", "ZENODO", "Paper A", "Davis", "https://doi.org/10.5281/zenodo.25181946", "", "2026", "now", ""),
            ResearchOpportunityCard("2", "ARXIV", "Paper A preprint", "Davis", "10.5281/ZENODO.25181946", "", "2026", "now", ""),
        )
        assertEquals(1, HorusCopilotResearchEngine.deduplicateRadarRecords(cards).size)

        val refined = HorusCopilotResearchEngine.autoEnhanceAndAdvance(
            rawIntent = "Verify dnalng scorcard on ibmfez",
            activeFileOrCircuit = "quantum/adaptive_qec.dna",
            iteration = 1,
        )
        assertTrue("dna::}{::lang" in refined.normalizedIntent)
        assertTrue("scorecard" in refined.normalizedIntent)
        assertTrue("ibm_fez" in refined.normalizedIntent)
        assertEquals(CapabilityGapDisposition.READY, refined.disposition)
    }
}
