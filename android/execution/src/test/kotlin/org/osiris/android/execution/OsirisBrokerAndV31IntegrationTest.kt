package org.osiris.android.execution

import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.osiris.android.bridge.bluetooth.BluetoothCompanionBridge
import org.osiris.android.bridge.bluetooth.BluetoothCompanionDirective
import org.osiris.android.execution.adapters.AdapterHttpResponse
import org.osiris.android.execution.training.BehavioralClipTrainer
import org.osiris.android.execution.training.ClipTrainingStatus
import org.osiris.android.sdk.BrokerAdvanceStepSpec
import org.osiris.android.sdk.BrokerEnhanceRequest
import org.osiris.android.sdk.BrokerGapDisposition
import org.osiris.android.sdk.BrokerSurfaceTrust
import org.osiris.android.sdk.BrokerTierId
import org.osiris.android.sdk.ExecutionClassLabel
import org.osiris.android.sdk.OsirisErrorCode
import java.nio.charset.StandardCharsets
import java.security.MessageDigest
import java.util.zip.CRC32
import kotlin.random.Random

class OsirisBrokerAndV31IntegrationTest {

    @Test
    fun `Wave 1 - EdgeBridgeSignedClient signs Ed25519 requests verifies osiris_attestation and never calls raw 11434`() = runBlocking {
        val bridgeServerIdentity = BrokerEd25519Crypto.generateEphemeral()
        val clientIdentity = BrokerEd25519Crypto.generateEphemeral()
        val requestedUrls = mutableListOf<String>()

        val transport = BrokerLoopbackHttpTransport { method, url, headers, bodyBytes, _, _ ->
            requestedUrls += "$method $url"
            assertFalse("Broker must NEVER call raw Ollama :11434", url.contains(":11434"))
            when {
                url.endsWith("/readyz") -> BrokerHttpResponse(
                    200,
                    """{"status":"READY","chain_valid":true,"rows":14,"head_hash":"${"a".repeat(64)}","enrolled_keys":1,"model_loaded":true,"active_model":"gemma3:1b","backend":"On-Device Ollama Loopback (:11434 -> gemma3:1b)"}"""
                )
                url.endsWith("/v1/node/identity") -> BrokerHttpResponse(
                    200,
                    """{"schema":"osiris.edge-identity.v1","node_id":"node_alpha_fold8","public_key_b64":"${bridgeServerIdentity.publicKeyB64}"}"""
                )
                url.endsWith("/v1/chat/completions") -> {
                    val ts = headers["X-Timestamp"] ?: error("Missing X-Timestamp")
                    val sig = headers["X-Signature-Ed25519"] ?: error("Missing X-Signature-Ed25519")
                    val body = bodyBytes ?: error("Missing body")
                    val verifyMsg = ts.toByteArray(StandardCharsets.UTF_8) + ".".toByteArray() + body
                    assertTrue(
                        "Edge Bridge must verify broker client's Ed25519 request signature",
                        BrokerEd25519Crypto.verifyBase64(clientIdentity.publicKeyB64, verifyMsg, sig)
                    )

                    val chunk = """{"choices":[{"delta":{"content":"Hi team, Quantum Agent Lab saved verified 1,024-shot simulation receipts. Our phase lock hit 51.843 deg."}}]}"""
                    val reqSha = Rfc8785Jcs.sha256Hex(body)
                    val respSha = Rfc8785Jcs.sha256Hex((chunk + "\n").toByteArray(StandardCharsets.UTF_8))
                    val attFields = linkedMapOf<String, JsonPrimitive>(
                        "chunks" to JsonPrimitive(1),
                        "issued_at" to JsonPrimitive(1_800_000_005L),
                        "ledger_row_hash" to JsonPrimitive("b".repeat(64)),
                        "node_fingerprint_sha256" to JsonPrimitive(bridgeServerIdentity.fingerprintSha256),
                        "node_id" to JsonPrimitive("node_alpha_fold8"),
                        "request_sha256" to JsonPrimitive(reqSha),
                        "request_timestamp" to JsonPrimitive(ts),
                        "response_sha256" to JsonPrimitive(respSha),
                        "schema" to JsonPrimitive("osiris.edge-attestation.v1")
                    )
                    val canonicalAtt = BrokerEd25519Crypto.jcsCanonicalizeElement(JsonObject(attFields))
                    val attSig = bridgeServerIdentity.signBase64(
                        ("OSIRIS-EDGE-ATTESTATION-V1.$canonicalAtt").toByteArray(StandardCharsets.UTF_8)
                    )
                    val attJson = canonicalAtt.removeSuffix("}") + ",\"signature_b64\":\"$attSig\"}"
                    val sse = "data: $chunk\n\ndata: {\"osiris_attestation\":$attJson}\n\ndata: [DONE]\n\n"
                    BrokerHttpResponse(200, sse)
                }
                else -> BrokerHttpResponse(404, "{}")
            }
        }

        val chain = InMemoryReceiptChainStore()
        val edgeClient = EdgeBridgeSignedClient(
            clientKeyPair = clientIdentity,
            transport = transport,
            epochSecondsProvider = { 1_800_000_000L }
        )
        val broker = OsirisBrokerEngine(
            edgeBridgeClient = edgeClient,
            betaClient = BetaB10ChallengeClient(transport = { _, _, _, _, _, _ -> BrokerHttpResponse(-1, "") }),
            chainStore = chain
        )

        val secretInputDraft = "Hi team, check our 1024-shot QAL run!"
        val res = broker.enhance(
            BrokerEnhanceRequest(
                rawDraftOrPrompt = secretInputDraft,
                presetWireId = "outreach_exec",
                targetPackage = "com.linkedin.android"
            )
        )

        assertTrue(res.succeeded)
        assertEquals(BrokerTierId.TIER2_ALPHA_EDGE_BRIDGE_8080, res.answeringTier)
        assertEquals("gemma3:1b", res.modelUsed)
        assertEquals(ExecutionClassLabel.EDGE_MOBILE, res.executionClass)
        assertFalse(res.hardware)
        // Refuted 51.843 sentence from model output was automatically scrubbed and listed in droppedClaims!
        assertEquals("Hi team, Quantum Agent Lab saved verified 1,024-shot simulation receipts.", res.reviewedInsertText)
        assertEquals(1, res.droppedClaims.size)
        assertTrue(res.droppedClaims.single().contains("51.843"))

        // NEXUS Invariant 6: Receipt holds hashes ONLY, never raw user draft or output prose!
        assertEquals(1, chain.records().size)
        val rawReceiptLine = chain.records().single()
        assertFalse("Receipt must NEVER contain raw user text", rawReceiptLine.contains("check our 1024-shot"))
        assertFalse("Receipt must NEVER contain rewritten prose", rawReceiptLine.contains("Hi team"))
        assertTrue(rawReceiptLine.contains("\"signer_kind\":\"SOFTWARE_ED25519\""))
        assertTrue(rawReceiptLine.contains("\"hardware_backed\":false"))
    }

    @Test
    fun `Wave 1 - Enhance always answers with honest tier failure when Edge Bridge has no model and dead adb reverse on 8790 returns EOF`() = runBlocking {
        // Simulate dead `adb reverse tcp:8790` (EOF / statusCode -1) AND Edge Bridge :8080 reporting 503 NO_LOCAL_MODEL_LOADED
        val transport = BrokerLoopbackHttpTransport { _, url, _, _, _, _ ->
            when {
                url.contains(":8790") -> BrokerHttpResponse(-1, "", "EOFException: adb reverse tunnel dead")
                url.endsWith("/readyz") -> BrokerHttpResponse(
                    200,
                    """{"status":"READY","chain_valid":true,"rows":14,"head_hash":"${"c".repeat(64)}","enrolled_keys":1,"model_loaded":false,"active_model":"none","backend":"no model"}"""
                )
                url.endsWith("/v1/node/identity") -> BrokerHttpResponse(
                    200,
                    """{"public_key_b64":"${BrokerEd25519Crypto.generateEphemeral().publicKeyB64}"}"""
                )
                url.endsWith("/v1/chat/completions") -> BrokerHttpResponse(
                    503,
                    """{"error":"No local model loaded on Edge Bridge (stage a .litertlm bundle or start Termux Ollama gemma3:1b)","error_code":"NO_LOCAL_MODEL_LOADED","model_loaded":false,"backend":"no model"}"""
                )
                else -> BrokerHttpResponse(404, "{}")
            }
        }

        val betaIdentity = BrokerEd25519Crypto.generateEphemeral()
        val broker = OsirisBrokerEngine(
            edgeBridgeClient = EdgeBridgeSignedClient(transport = transport),
            betaClient = BetaB10ChallengeClient(transport = transport),
            pinnedBetaPubkeyProvider = { betaIdentity.publicKeyB64 }
        )

        // 1. Route health does NOT false-positive Beta as reachable when adb reverse returns EOF!
        val health = broker.probeRouteHealth(forceBetaChallenge = true)
        assertFalse("Dead adb reverse listener must NOT report Beta online", health.betaVerifiedOnline)
        assertEquals("no model", health.edgeBridgeModel)
        assertFalse(health.edgeBridgeModelLoaded)

        // 2. Enhance fails honestly and names Tier 2 + NO_LOCAL_MODEL_LOADED (never empty string!)
        val res = broker.enhance(
            BrokerEnhanceRequest(rawDraftOrPrompt = "You", presetWireId = "outreach_exec", preferBetaTunnel = true)
        )
        assertFalse(res.succeeded)
        assertEquals("", res.reviewedInsertText)
        val shown = res.nonEmptyStatusOrOutput()
        assertTrue(shown.isNotBlank())
        assertTrue("Expected failure diagnostic to name Edge Bridge / no local model, got: $shown", shown.contains("no local model", ignoreCase = true))
    }

    @Test
    fun `Wave 1 - BetaB10ChallengeClient verifies signed Ed25519 challenge and rejects wrong pinned key`() {
        val realBetaKey = BrokerEd25519Crypto.generateEphemeral()
        val wrongPinnedKey = BrokerEd25519Crypto.generateEphemeral()

        val betaTransport = BrokerLoopbackHttpTransport { _, url, _, _, _, _ ->
            val challenge = url.substringAfter("challenge=")
            val bodyMap = linkedMapOf<String, Any>(
                "challenge" to challenge,
                "execution_class" to "CLASSICAL_SIMULATOR",
                "hardware" to false,
                "hardware_backed_key" to false,
                "key_storage_tier" to "OSIRIS_HOME_SOFTWARE_ED25519",
                "models" to listOf("qwen2.5-coder:7b"),
                "node_id" to "node_beta_rtx5070ti",
                "ollama_online" to true,
                "schema" to "osiris.cli-worker.v2",
                "status" to "ONLINE",
                "timestamp_ms" to 1_800_000_000_000L,
                "worker_fingerprint_sha256" to realBetaKey.fingerprintSha256,
                "worker_pubkey_ed25519_b64" to realBetaKey.publicKeyB64
            )
            val jcs = Rfc8785Jcs.canonicalizeMap(bodyMap)
            val sigB64 = realBetaKey.signBase64(("OSIRIS-BETA-HEALTH-V1.$jcs").toByteArray(StandardCharsets.UTF_8))
            val fullJson = jcs.removeSuffix("}") + ",\"signing_domain\":\"OSIRIS-BETA-HEALTH-V1\",\"worker_signature_ed25519_b64\":\"$sigB64\"}"
            BrokerHttpResponse(200, fullJson)
        }

        val client = BetaB10ChallengeClient(transport = betaTransport)
        val okStatus = client.probeAndVerify(realBetaKey.publicKeyB64)
        assertTrue(okStatus.httpReachable)
        assertTrue(okStatus.signatureVerified)
        assertEquals("VERIFIED_B10_ED25519", okStatus.statusReason)

        val badKeyStatus = client.probeAndVerify(wrongPinnedKey.publicKeyB64)
        assertFalse(badKeyStatus.signatureVerified)
        assertEquals("PINNED_PUBKEY_MISMATCH", badKeyStatus.statusReason)
    }

    @Test
    fun `Wave 3B - QuantumAgentLabClient verifies RFC 8785 evidence-receipt-v2 on phone and refuses tampered receipts with ERR_UNVERIFIED_RECEIPT_RESULT`() = runBlocking {
        val validReceiptMap = linkedMapOf<String, Any>(
            "backend" to "statevector_ts",
            "execution_class" to "CLASSICAL_SIMULATOR",
            "hardware" to false,
            "schema" to "osiris.evidence-receipt.v2",
            "seed" to 42,
            "shots" to 1024
        )
        val validJcs = Rfc8785Jcs.canonicalizeMap(validReceiptMap)
        val validSha = Rfc8785Jcs.sha256Hex(validJcs.toByteArray(StandardCharsets.UTF_8))

        var tamperDigest = false
        val qal = QuantumAgentLabClient(
            baseUrl = "https://www.quantumagentlab.com",
            tlsTransport = { method, url, headers, _ ->
                when {
                    method == "GET" && url.contains("/api/osiris/benchmarks") -> {
                        assertTrue(headers["Authorization"]!!.startsWith("Bearer "))
                        AdapterHttpResponse(
                            200,
                            """{"ok":true,"runs":[{"id":"03dd520b-399d-483d-908a-daca68a1805c","title":"Bell Parity","source_sha256":"d647a5b399887766554433221100aabbccddeeff0011223344556677889900aa","shots":1024,"evidence_class":"SIMULATED","published_disposition_id":"disp-pub-01"}]}"""
                        )
                    }
                    method == "POST" && url.contains("/api/osiris/substrate/dispatch") -> {
                        val reportedSha = if (tamperDigest) "0".repeat(64) else validSha
                        AdapterHttpResponse(
                            200,
                            """{"ok":true,"receiptBundle":{"receipt":$validJcs,"receiptDigestSha256":"$reportedSha","counts":{"00":494,"11":530}}}"""
                        )
                    }
                    else -> AdapterHttpResponse(404, "{}")
                }
            }
        )

        val citations = qal.fetchBenchmarks(
            orgId = "03dd520b-399d-483d-908a-daca68a1805c",
            bearerJwt = "hdr123.pay456.sig789"
        )
        assertEquals(1, citations.size)
        assertTrue(citations.single().formatCitationText().contains("QAL run 03dd520b…"))
        assertEquals("https://www.quantumagentlab.com/verify/disp-pub-01", citations.single().publicProofUrlOrNull())

        val broker = OsirisBrokerEngine(qalClient = qal)
        val okSim = broker.runQasmOnQalSimulator(
            qasmSource = "OPENQASM 3.0; qubit[2] q; h q[0]; cx q[0], q[1];",
            explicitUserTap = true
        )
        assertTrue(okSim.ok)
        assertEquals(validSha, okSim.receiptSha256)
        assertTrue(okSim.formatInsertableSummary().contains("00: 494"))

        // Tamper receipt digest -> MUST fail closed with ERR_UNVERIFIED_RECEIPT_RESULT!
        tamperDigest = true
        val tamperedSim = broker.runQasmOnQalSimulator(
            qasmSource = "OPENQASM 3.0; qubit[2] q; h q[0]; cx q[0], q[1];",
            explicitUserTap = true
        )
        assertFalse(tamperedSim.ok)
        assertEquals(OsirisErrorCode.ERR_UNVERIFIED_RECEIPT_RESULT, tamperedSim.errorCode)
    }

    @Test
    fun `Preserved execution suite - AutoAdvance Invariant 7 guard BehavioralClipTrainer and BluetoothCompanionBridge`() = runBlocking {
        val broker = OsirisBrokerEngine()

        // Mutating verb in Auto Advance is blocked by Invariant 7
        val blocked = broker.runBoundedAutoAdvance(
            proposedSteps = listOf(BrokerAdvanceStepSpec(1, "Push", "git push", "git push")),
            surfaceTrust = BrokerSurfaceTrust.SOVEREIGN_LOCAL,
            preferBetaTunnel = false
        )
        assertFalse(blocked.succeeded)
        assertEquals(BrokerGapDisposition.BLOCKED, blocked.steps.single().disposition)

        // BehavioralClipTrainer + BluetoothCompanionBridge preserved assertions
        val trainer = BehavioralClipTrainer(
            chainStore = InMemoryReceiptChainStore(),
            poster = { _, _, _, _ -> LoopbackHttpResult(200, """{"training_committed":true}""") },
            dpRetentionProbability = 1.0,
            dpRandom = Random(42)
        )
        assertEquals(
            ClipTrainingStatus.REJECTED_SENSITIVE_OR_BYPASS,
            trainer.submitExplicitClipForTraining("prose", isExtraSensitiveFlagSet = true, isCurrentFieldSensitive = false).status
        )
        val payload = "/ledger".toByteArray(StandardCharsets.UTF_8)
        val crc = CRC32().apply { update(payload) }.value
        val sha = MessageDigest.getInstance("SHA-256").digest(payload)
        assertEquals(
            BluetoothCompanionDirective.StageCliSlashIntent("/ledger"),
            BluetoothCompanionBridge.verifyAndDecodeBleCommandFrame(payload, crc, sha)
        )
        assertNotNull(sha)
    }
}
