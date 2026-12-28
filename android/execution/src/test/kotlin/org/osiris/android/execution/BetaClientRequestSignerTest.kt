package org.osiris.android.execution

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.osiris.android.sdk.DispatchOutcome
import org.osiris.android.sdk.ExecutionAdapterType
import org.osiris.android.sdk.OsirisTaskIntent
import java.io.File
import java.nio.charset.StandardCharsets

class BetaClientRequestSignerTest {

    private val executeUrl = "http://127.0.0.1:8790/v1/cli/execute"

    private fun hex(s: String) = s.chunked(2).map { it.toInt(16).toByte() }.toByteArray()

    private fun fixedKeyPair(): BrokerEd25519Crypto.BrokerEd25519KeyPair {
        val file = File.createTempFile("beta-signer", ".key").apply { deleteOnExit() }
        val seed = ByteArray(32) { it.toByte() }
        val pub = hex("03a107bff3ce10be1d70dd18e74bc09967e4d6309ba50d5f1ddc8664125531b8")
        file.writeBytes(seed + pub)
        return BrokerEd25519Crypto.loadOrCreate(file)
    }

    private fun dispatchWith(
        signer: BetaClientRequestSigner?,
        status: Int,
        body: String,
        onPost: (String, String, Map<String, String>) -> Unit = { _, _, _ -> }
    ): DispatchOutcome {
        val coordinator = NexusDispatchCoordinator(
            httpClient = { method, url, bodyJson, _, _, headers ->
                if (method == "POST") {
                    onPost(url, bodyJson.orEmpty(), headers)
                    LoopbackHttpResult(status, body)
                } else {
                    assertTrue("GET probes carry no client signature", headers.isEmpty())
                    null
                }
            },
            betaRequestSigner = signer
        )
        val intent = testIntent()
        return coordinator.dispatchConfirmedIntent(intent, "ab".repeat(32), ByteArray(32) { 7 })
    }

    private fun testIntent() = OsirisTaskIntent(
        taskId = "task-sign-001",
        createdAtEpochMs = 1_796_934_000_000L,
        title = "signing test",
        promptBody = "/status",
        adapterTarget = ExecutionAdapterType.NODE_BETA_REMOTE
    )

    /** Vector produced by `sign_client_request_headers` in osiris-cli `mobile_cli_worker.py` (seed = bytes 0..31). */
    @Test
    fun `matches the signature the Python worker computes for the same request`() {
        val signer = BetaClientRequestSigner(fixedKeyPair(), { 1796934000L }, { "nonce-0001-golden" })
        val body = "{\"command\":\"/status\",\"note\":\"café ✓\"}".toByteArray(StandardCharsets.UTF_8)
        assertEquals(
            mapOf(
                "X-OSIRIS-Client-Key-Id" to "osiris-android-56475aa75463474c",
                "X-OSIRIS-Timestamp" to "1796934000",
                "X-OSIRIS-Nonce" to "nonce-0001-golden",
                "X-OSIRIS-Signature-Ed25519" to
                    "QTGeIkW0ynmItvofg0g8aKYxSQK4hYt/iyUuB8TzrTQ8wMhnSQ2UllIcdINLToDUVbmebdu2aS4n75hk44x7DQ=="
            ),
            signer.headersFor("POST", executeUrl, body)
        )
    }

    @Test
    fun `the code shown to the operator is the key's own fingerprint`() {
        assertEquals("5647 5aa7 5463 474c", BetaClientRequestSigner(fixedKeyPair()).shortCode)
    }

    @Test
    fun `each request gets a fresh nonce`() {
        val signer = BetaClientRequestSigner(BrokerEd25519Crypto.generateEphemeral())
        val a = signer.headersFor("POST", executeUrl, ByteArray(0))
        val b = signer.headersFor("POST", executeUrl, ByteArray(0))
        assertNotEquals(a["X-OSIRIS-Nonce"], b["X-OSIRIS-Nonce"])
        assertTrue(Regex("^[A-Za-z0-9._:-]{8,128}$").matches(a.getValue("X-OSIRIS-Nonce")))
    }

    @Test
    fun `refuses to sign for anything but the loopback worker`() {
        val signer = BetaClientRequestSigner(BrokerEd25519Crypto.generateEphemeral())
        for (url in listOf(
            "http://127.0.0.1:8080/v1/chat/completions",
            "http://192.168.1.5:8790/v1/cli/execute",
            "https://127.0.0.1:8790/v1/cli/execute",
            "http://127.0.0.1.evil.example:8790/v1/cli/execute"
        )) {
            assertFalse(url, BetaClientRequestSigner.isBetaWorkerUrl(url))
            assertTrue(url, runCatching { signer.headersFor("POST", url, ByteArray(0)) }.isFailure)
        }
    }

    @Test
    fun `CLI dispatch signs the exact body it sends`() {
        val keyPair = BrokerEd25519Crypto.generateEphemeral()
        var posts = 0
        dispatchWith(BetaClientRequestSigner(keyPair), 503, "") { url, body, headers ->
            posts++
            assertEquals(executeUrl, url)
            val digest = Rfc8785Jcs.sha256Hex(body.toByteArray(StandardCharsets.UTF_8))
            val message = "POST\n/v1/cli/execute\n${headers["X-OSIRIS-Timestamp"]}\n${headers["X-OSIRIS-Nonce"]}\n$digest"
            val preimage = "OSIRIS-BETA-CLIENT-REQ-V1".toByteArray() + byteArrayOf(0) + message.toByteArray()
            assertTrue(
                BrokerEd25519Crypto.verifyBase64(
                    keyPair.publicKeyB64, preimage, headers.getValue("X-OSIRIS-Signature-Ed25519")
                )
            )
        }
        assertEquals(1, posts)
    }

    @Test
    fun `a refused key is reported as refused, not as an offline tunnel`() {
        val signer = BetaClientRequestSigner(BrokerEd25519Crypto.generateEphemeral())
        for ((status, error) in listOf(401 to "CLIENT_AUTH_REQUIRED", 403 to "CLIENT_KEY_UNPINNED")) {
            val outcome = dispatchWith(signer, status, "{\"ok\":false,\"error\":\"$error\"}")
            assertFalse(outcome.ok)
            assertTrue(outcome.queuedOffline)
            assertTrue(outcome.errorSummary.orEmpty(), outcome.errorSummary.orEmpty().contains(error))
            assertFalse(outcome.errorSummary.orEmpty().contains("Tunnels offline"))
        }
    }

    @Test
    fun `grounded enhance is signed`() {
        val signer = BetaClientRequestSigner(BrokerEd25519Crypto.generateEphemeral())
        var signed = false
        val client = BetaB10ChallengeClient(
            transport = { method, url, headers, _, _, _ ->
                if (method == "POST") {
                    signed = headers["X-OSIRIS-Client-Key-Id"] == signer.keyId
                    BrokerHttpResponse(503, "")
                } else {
                    val challenge = url.substringAfter("challenge=")
                    BrokerHttpResponse(200, "{\"challenge\":\"$challenge\",\"models\":[]}")
                }
            },
            requestSigner = signer
        )
        client.sendGroundedEnhance("draft", "outreach_exec", "", "", allowUnpinnedPerRequest = true)
        assertTrue(signed)
    }

    @Test
    fun `poster signs worker requests only`() {
        val signer = BetaClientRequestSigner(BrokerEd25519Crypto.generateEphemeral())
        val seen = mutableMapOf<String, Map<String, String>>()
        val poster = SignedBetaLoopbackPoster(signer) { url, _, _, _, headers ->
            seen[url] = headers
            LoopbackHttpResult(200, "{}")
        }
        val alphaUrl = "http://127.0.0.1:8080/v1/chat/completions"
        poster.postJson(executeUrl, "{}".toByteArray(), 1, 1)
        poster.postJson(alphaUrl, "{}".toByteArray(), 1, 1)
        assertEquals(signer.keyId, seen.getValue(executeUrl)["X-OSIRIS-Client-Key-Id"])
        // Lets the PC list this phone as waiting for approval; goes to the worker only.
        assertEquals(signer.publicKeyB64, seen.getValue(executeUrl)["X-OSIRIS-Client-Pubkey-Ed25519"])
        assertTrue(seen.getValue(alphaUrl).isEmpty())
    }
}
