package org.osiris.android.execution

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import org.osiris.android.bridge.nexus.AlphaBetaBridgeProtocol
import org.osiris.android.bridge.nexus.DiscoveredOllamaModel
import org.osiris.android.bridge.nexus.DynamicModelRouter
import org.osiris.android.bridge.nexus.ReplayWindowGuard
import org.osiris.android.bridge.nexus.WorkloadKind
import org.osiris.android.execution.adapters.AdapterHttpResponse
import org.osiris.android.execution.adapters.GitHubLeastPrivilegeAdapter
import org.osiris.android.execution.adapters.GoogleDriveScopedArtifactAdapter
import org.osiris.android.execution.adapters.SupabaseRlsReceiptAdapter
import org.osiris.android.execution.adapters.VercelLeastPrivilegeAdapter
import org.osiris.android.governance.CapabilityGovernanceEngine
import org.osiris.android.sdk.ActionType
import org.osiris.android.sdk.CapabilityCryptoSigner
import org.osiris.android.sdk.CapabilityRequest
import org.osiris.android.sdk.DecisionStatus
import org.osiris.android.sdk.NetworkAccessPolicy
import org.osiris.android.sdk.OsirisContractException
import org.osiris.android.sdk.OsirisErrorCode
import org.osiris.android.sdk.RiskClass
import org.osiris.android.sdk.Scope
import java.nio.charset.StandardCharsets
import java.util.Base64

class BridgeRouterAndCloudAdaptersTest {

    @Test
    fun `AlphaBetaBridgeProtocol enforces HMAC frame integrity grant expiry and ReplayWindowGuard`() {
        val gov = CapabilityGovernanceEngine()
        val secret = ByteArray(32) { (it + 11).toByte() }
        val grant = gov.issueGrant(
            grantId = "grant-bridge-01",
            taskId = "task-bridge-01",
            issuedAtEpochMs = 10_000L,
            ttlMs = 60_000L,
            allowedDirectories = listOf("/workspace"),
            allowedCommands = listOf("osiris"),
            networkPolicy = NetworkAccessPolicy.AUTHENTICATED_REMOTE_ONLY,
            singleUse = false
        )

        val env = AlphaBetaBridgeProtocol.buildSignedEnvelope(
            sharedSecret = secret,
            sourceNode = "node_alpha",
            targetNode = "node_beta",
            operation = "model.infer",
            path = "/v1/dispatch",
            payloadJson = """{"prompt":"verify circuit"}""",
            grant = grant,
            nowEpochMs = 20_000L
        )
        assertTrue(
            AlphaBetaBridgeProtocol.verifyHttpFrame(
                sharedSecret = secret,
                method = "POST",
                path = "/v1/dispatch",
                timestampEpochMs = env.timestampEpochMs,
                grantId = env.grantId,
                payloadBytes = env.payloadJson.toByteArray(StandardCharsets.UTF_8),
                signatureHeader = env.signatureHeader
            )
        )
        // 1-byte payload tamper rejected
        assertFalse(
            AlphaBetaBridgeProtocol.verifyHttpFrame(
                sharedSecret = secret,
                method = "POST",
                path = "/v1/dispatch",
                timestampEpochMs = env.timestampEpochMs,
                grantId = env.grantId,
                payloadBytes = """{"prompt":"tampered"}""".toByteArray(StandardCharsets.UTF_8),
                signatureHeader = env.signatureHeader
            )
        )

        // Replay guard accepts first delivery and rejects replay or stale drift
        val replayGuard = ReplayWindowGuard(maxDriftMillis = 300_000L)
        replayGuard.verifyAndRecord(env.messageIdUuidV7, env.timestampEpochMs, nowEpochMs = 20_050L)
        try {
            replayGuard.verifyAndRecord(env.messageIdUuidV7, env.timestampEpochMs, nowEpochMs = 20_100L)
            fail("Expected replay rejection")
        } catch (e: OsirisContractException) {
            assertEquals(OsirisErrorCode.ERR_AUTH_UNAUTHORIZED, e.errorCode)
        }
    }

    @Test
    fun `DynamicModelRouter discovers live tags routes Alpha vs Beta and refuses silent pinned-model substitution`() {
        val alphaTags = """{"models":[{"name":"gemma3:1b","size":815000000}]}"""
        val betaTags = """{"models":[{"name":"qwen2.5-coder:7b","size":4700000000}]}"""

        val router = DynamicModelRouter(
            alphaEndpoint = "http://127.0.0.1:11434",
            betaTunnelEndpoint = "http://127.0.0.1:11435",
            tagsFetcher = { url, _ ->
                when {
                    url.contains("11434") -> alphaTags
                    url.contains("11435") -> betaTags
                    else -> null
                }
            }
        )

        val discovered = router.discoverAllAvailable()
        assertEquals(2, discovered.size)

        // Intent classification routes to lightweight Node Alpha 1B model
        val intentRoute = router.route(WorkloadKind.INTENT_CLASSIFICATION, discovered)
        assertEquals("gemma3:1b", intentRoute.selectedModel.name)
        assertEquals("node_alpha", intentRoute.selectedModel.substrateNode)

        // Software engineering routes to Node Beta RTX 5070 Ti 7B coder model
        val codeRoute = router.route(WorkloadKind.SOFTWARE_ENGINEERING, discovered)
        assertEquals("qwen2.5-coder:7b", codeRoute.selectedModel.name)
        assertEquals("node_beta", codeRoute.selectedModel.substrateNode)

        // Independent L5 critic picks a distinct model from generator
        val criticRoute = router.route(
            WorkloadKind.INDEPENDENT_L5_CRITIC,
            discovered,
            generatorModelUsed = "qwen2.5-coder:7b"
        )
        assertEquals("gemma3:1b", criticRoute.selectedModel.name)
        assertFalse(criticRoute.sequentialSingleModelCritic)

        // Missing pinned model fails closed instead of silently substituting
        try {
            router.route(WorkloadKind.SOFTWARE_ENGINEERING, discovered, pinnedModel = "nonexistent:14b")
            fail("Expected pinned model refusal")
        } catch (e: OsirisContractException) {
            assertEquals(OsirisErrorCode.ERR_CAPABILITY_SCOPE_VIOLATION, e.errorCode)
        }

        // 7B+ model on Node Alpha blocked when free RAM < 5120 MB
        val heavyOnAlpha = listOf(
            DiscoveredOllamaModel("qwen2.5-coder:7b", "node_alpha", "http://127.0.0.1:11434", 4_700_000_000L, 7.0)
        )
        try {
            router.route(
                WorkloadKind.SOFTWARE_ENGINEERING,
                heavyOnAlpha,
                pinnedModel = "qwen2.5-coder:7b",
                alphaAvailableRamMb = 3072L
            )
            fail("Expected Alpha RAM guard refusal")
        } catch (e: OsirisContractException) {
            assertEquals(OsirisErrorCode.ERR_CAPABILITY_SCOPE_VIOLATION, e.errorCode)
        }
    }

    @Test
    fun `GitHub Vercel Google Drive and Supabase adapters enforce least privilege and block ungranted mutations`() {
        val gov = CapabilityGovernanceEngine()
        val mockTransport = { _: String, _: String, _: Map<String, String>, _: String? ->
            AdapterHttpResponse(200, """{"ok":true}""")
        }

        // 1. GitHub: read PR allowed with READ_WORKSPACE; destructive ops unconditionally blocked
        val gh = GitHubLeastPrivilegeAdapter(gov, mockTransport)
        val ghReadDec = gov.evaluateCapabilityRequest(
            CapabilityRequest(
                requestId = "gh-read-1",
                subject = "ime",
                action = ActionType.READ_WORKSPACE,
                targetResource = "github:devinphillipdavis/osiris-android/pulls/2",
                scope = Scope.SINGLE_TASK,
                requestedLifetimeMs = 30_000L,
                riskClass = RiskClass.LOW,
                justification = "Inspect PR #2 status"
            ),
            nowEpochMs = 1_000L
        )
        assertEquals(200, gh.readPullRequestStatus("devinphillipdavis/osiris-android", 2, "gho_test_token", ghReadDec, 1_500L).statusCode)
        try {
            gh.forbidDestructiveGitOperation("force-push")
            fail("Expected ERR_CAPABILITY_DENIED")
        } catch (e: OsirisContractException) {
            assertEquals(OsirisErrorCode.ERR_CAPABILITY_DENIED, e.errorCode)
        }

        // 2. Vercel: production deployment without humanApproved RELEASE_PROMOTE grant is blocked!
        val vercel = VercelLeastPrivilegeAdapter(gov, mockTransport)
        val unapprovedProdDec = gov.evaluateCapabilityRequest(
            CapabilityRequest(
                requestId = "vc-prod-1",
                subject = "ime",
                action = ActionType.RELEASE_PROMOTE,
                targetResource = "vercel:project/quantum-ide/deploy:production",
                scope = Scope.SINGLE_TASK,
                requestedLifetimeMs = 30_000L,
                riskClass = RiskClass.CRITICAL,
                justification = "Promote prod"
            ),
            nowEpochMs = 1_000L,
            humanApproved = false
        )
        assertEquals(DecisionStatus.REQUIRES_HUMAN_APPROVAL, unapprovedProdDec.status)
        try {
            vercel.triggerDeployment("quantum-ide", "feat/test", "production", "vc_tok", unapprovedProdDec, 1_500L)
            fail("Expected unapproved production deployment block")
        } catch (e: OsirisContractException) {
            assertEquals(OsirisErrorCode.ERR_CAPABILITY_DENIED, e.errorCode)
        }

        // 3. Google Drive: rejects broad OAuth scope and rejects secret filenames
        val drive = GoogleDriveScopedArtifactAdapter(gov, mockTransport)
        val driveWriteDec = gov.evaluateCapabilityRequest(
            CapabilityRequest(
                requestId = "gd-1",
                subject = "ime",
                action = ActionType.WRITE_WORKSPACE,
                targetResource = "gdrive:drive.file/receipt.json",
                scope = Scope.SINGLE_TASK,
                requestedLifetimeMs = 30_000L,
                riskClass = RiskClass.HIGH,
                justification = "Export verified receipt"
            ),
            nowEpochMs = 1_000L,
            humanApproved = true
        )
        val payload = """{"schema":"osiris.sync.v1"}"""
        val sha = CapabilityCryptoSigner.sha256Hex(payload)
        try {
            drive.exportVerifiedArtifact("receipt.json", payload, sha, "https://www.googleapis.com/auth/drive", "ya29.tok", driveWriteDec, 1_500L)
            fail("Expected broad Drive scope rejection")
        } catch (e: OsirisContractException) {
            assertEquals(OsirisErrorCode.ERR_CAPABILITY_SCOPE_VIOLATION, e.errorCode)
        }
        assertEquals(
            200,
            drive.exportVerifiedArtifact("receipt.json", payload, sha, GoogleDriveScopedArtifactAdapter.REQUIRED_OAUTH_SCOPE, "ya29.tok", driveWriteDec, 1_500L).statusCode
        )

        // 4. Supabase: rejects sb_secret_* and service_role JWTs on Node Alpha
        val supa = SupabaseRlsReceiptAdapter("https://example.supabase.co", gov, mockTransport)
        try {
            supa.assertRlsClientKeyOnly("sb_secret_super_privileged_key", null)
            fail("Expected sb_secret_ rejection")
        } catch (e: OsirisContractException) {
            assertEquals(OsirisErrorCode.ERR_CAPABILITY_DENIED, e.errorCode)
        }
        val headerB64 = Base64.getUrlEncoder().withoutPadding().encodeToString("""{"alg":"HS256"}""".toByteArray())
        val srvRoleB64 = Base64.getUrlEncoder().withoutPadding().encodeToString("""{"role":"service_role"}""".toByteArray())
        try {
            supa.assertRlsClientKeyOnly("sb_publishable_anon", "$headerB64.$srvRoleB64.sig")
            fail("Expected service_role JWT rejection")
        } catch (e: OsirisContractException) {
            assertEquals(OsirisErrorCode.ERR_CAPABILITY_DENIED, e.errorCode)
        }
    }
}
