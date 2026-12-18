package org.osiris.android.governance

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import org.osiris.android.sdk.NetworkAccessPolicy
import org.osiris.android.sdk.OsirisContractException
import org.osiris.android.sdk.OsirisErrorCode

class Sprint1FirewallsAndLadderTest {

    @Test
    fun `SYS-024 Claims Firewall blocks refuted constants and simulator-as-hardware substitution`() {
        val thetaVerdict = ClaimsFirewallSys024.evaluate(
            content = "Verified physical lock theta_lock = 51.843 deg on substrate",
            declaredProvenance = ProvenanceClass.LOCAL_MEASURED
        )
        assertFalse(thetaVerdict.passed)
        assertTrue(thetaVerdict.violations.first().contains("51.843"))

        val fmaxVerdict = ClaimsFirewallSys024.evaluate(
            content = "Achieved F_max = 0.97871 and Phi = 0.7734",
            declaredProvenance = ProvenanceClass.LOCAL_MEASURED
        )
        assertFalse(fmaxVerdict.passed)
        assertEquals(2, fmaxVerdict.violations.size)

        val simAsHw = ClaimsFirewallSys024.evaluate(
            content = "counts: 11000=1024",
            declaredProvenance = ProvenanceClass.HARDWARE_ATTESTED,
            backendIdentifier = "H2-1SC",
            claimsHardwareTrue = true
        )
        assertFalse(simAsHw.passed)

        val cleanSim = ClaimsFirewallSys024.evaluate(
            content = "AdaptiveQEC counts: 11000=1024 (seed=42)",
            declaredProvenance = ProvenanceClass.SIMULATED,
            backendIdentifier = "statevector",
            claimsHardwareTrue = false
        )
        assertTrue(cleanSim.passed)
    }

    @Test
    fun `SYS-025 AST Firewall rejects exec eval shell-chaining secrets and code stubs`() {
        val execVerdict = AstFirewallSys025.evaluateCodePayload("def f():\n    eval('1+1')\n")
        assertFalse(execVerdict.passed)

        val stubVerdict = AstFirewallSys025.evaluateCodePayload("def compute_syndrome(x):\n    pass\n")
        assertFalse(stubVerdict.passed)

        val argvChain = AstFirewallSys025.evaluateCommandArgv("python3", listOf("-m", "pytest && cat ~/.env"))
        assertFalse(argvChain.passed)

        assertTrue(AstFirewallSys025.isForbiddenSecretPath("/home/osiris/.env.production"))
        assertTrue(AstFirewallSys025.isForbiddenSecretPath("keys/edge_ed25519_private.key"))
        assertTrue(AstFirewallSys025.isForbiddenSecretPath("vault/master.age"))
        assertFalse(AstFirewallSys025.isForbiddenSecretPath("workspace/adaptive_qec.dna"))
    }

    @Test
    fun `L0-L8 Governance Ladder never lets model output authorize execution or bypass failed sandbox`() {
        val gov = CapabilityGovernanceEngine()
        val ladder = GovernanceLadderL0ToL8(gov)
        val grant = gov.issueGrant(
            grantId = "grant-l0-l8-1",
            taskId = "task-l0-l8-1",
            issuedAtEpochMs = 1_000L,
            ttlMs = 30_000L,
            allowedDirectories = listOf("/tmp"),
            allowedCommands = listOf("python3"),
            networkPolicy = NetworkAccessPolicy.OFFLINE_ONLY,
            singleUse = false
        )

        // 1. Model-proposed payload without independent L5 critic -> BLOCKED at L5
        val unreviewedModelInput = GovernanceGateInput(
            taskId = "task-l0-l8-1",
            rawPayload = "organism Bell { gene entangle() on q0, q1 { helix q0; bond q0, q1; } }",
            committedLiteralPreview = "organism Bell { gene entangle() on q0, q1 { helix q0; bond q0, q1; } }",
            isSensitiveField = false,
            explicitUserInitiated = true,
            proposedByModel = true,
            independentCriticApproved = false,
            sandboxReady = true,
            grant = grant,
            targetContext = ActionTargetContext("task-l0-l8-1", "/tmp", "python3", false),
            nowEpochMs = 2_000L
        )
        val resL5 = ladder.evaluateAll(unreviewedModelInput)
        assertFalse(resL5.authorized)
        assertEquals(GovernanceLayer.L5_INDEPENDENT_CRITIC, resL5.blockedAtLayer)

        // 2. Sandbox probe failed -> BLOCKED at L7 (never falls back to unsandboxed execution)
        val failedSandboxInput = unreviewedModelInput.copy(
            independentCriticApproved = true,
            sandboxReady = false
        )
        val resL7 = ladder.evaluateAll(failedSandboxInput)
        assertFalse(resL7.authorized)
        assertEquals(GovernanceLayer.L7_SANDBOX_CONFINEMENT, resL7.blockedAtLayer)

        // 3. Literal mutation between raw payload and preview -> BLOCKED at L2
        val mutatedLiteralInput = unreviewedModelInput.copy(
            rawPayload = "echo \$HOME `id` dna::}{::lang",
            committedLiteralPreview = "echo /home/user uid=1000 dna::}{::lang",
            independentCriticApproved = true
        )
        val resL2 = ladder.evaluateAll(mutatedLiteralInput)
        assertFalse(resL2.authorized)
        assertEquals(GovernanceLayer.L2_LITERAL_IDENTIFIER_INTEGRITY, resL2.blockedAtLayer)

        // 4. All L0-L8 deterministic gates satisfied -> AUTHORIZED
        val validInput = unreviewedModelInput.copy(independentCriticApproved = true)
        val resOk = ladder.evaluateAll(validInput)
        assertTrue(resOk.authorized)
        assertEquals(9, resOk.passedLayers.size)
    }
}
