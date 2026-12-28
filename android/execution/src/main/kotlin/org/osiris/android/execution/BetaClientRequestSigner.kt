package org.osiris.android.execution

import java.net.URI
import java.nio.charset.StandardCharsets
import java.util.Base64
import java.util.UUID

/**
 * Signs requests to the Node Beta CLI worker (`127.0.0.1:8790`), which refuses unsigned or unpinned clients (SEC-010).
 *
 * The preimage must match `_client_request_preimage` in osiris-cli `osiris_cli/mobile_cli_worker.py` byte for byte:
 * `OSIRIS-BETA-CLIENT-REQ-V1 || 0x00 || METHOD \n PATH \n TIMESTAMP_S \n NONCE \n hex(SHA-256(body))`.
 *
 * The worker accepts [keyId] only when its operator has allowed [publicKeyB64] under that id in
 * `~/.osiris/keys/trusted_clients.json` (`horus worker allow <code>`). This class never enrolls itself:
 * sending the public key ([HEADER_PUBLIC_KEY]) only lets the worker list the phone as waiting.
 */
class BetaClientRequestSigner(
    private val keyPair: BrokerEd25519Crypto.BrokerEd25519KeyPair,
    private val epochSecondsProvider: () -> Long = { System.currentTimeMillis() / 1000L },
    private val nonceProvider: () -> String = { UUID.randomUUID().toString() }
) {
    companion object {
        const val SIGNING_DOMAIN = "OSIRIS-BETA-CLIENT-REQ-V1"
        const val HEADER_KEY_ID = "X-OSIRIS-Client-Key-Id"
        const val HEADER_TIMESTAMP = "X-OSIRIS-Timestamp"
        const val HEADER_NONCE = "X-OSIRIS-Nonce"
        const val HEADER_SIGNATURE = "X-OSIRIS-Signature-Ed25519"
        const val HEADER_PUBLIC_KEY = "X-OSIRIS-Client-Pubkey-Ed25519"
        const val BETA_WORKER_PORT = 8790

        private val LOOPBACK_HOSTS = setOf("127.0.0.1", "localhost")

        /** Node Beta's own Tailscale address: the only off-device host the worker client may call. */
        const val BETA_TAILNET_HOST = "100.116.225.71"

        fun isBetaWorkerUrl(url: String): Boolean {
            val uri = runCatching { URI(url) }.getOrNull() ?: return false
            return uri.scheme == "http" && (uri.host in LOOPBACK_HOSTS || uri.host == BETA_TAILNET_HOST) &&
                uri.port == BETA_WORKER_PORT
        }
    }

    val publicKeyB64: String get() = keyPair.publicKeyB64
    val keyId: String = "osiris-android-${keyPair.fingerprintSha256.take(16)}"

    /** The part of [keyId] the operator compares with the PC, e.g. "5647 5aa7 5463 474c". */
    val shortCode: String get() = keyId.takeLast(16).chunked(4).joinToString(" ")

    /** Headers for one request. Each call uses a fresh nonce, so a retry must call this again. */
    fun headersFor(method: String, url: String, body: ByteArray): Map<String, String> {
        require(isBetaWorkerUrl(url)) { "BetaClientRequestSigner only signs for the Node Beta worker, not '$url'" }
        val path = URI(url).rawPath
        val timestamp = epochSecondsProvider().toString()
        val nonce = nonceProvider()
        val message = "${method.uppercase()}\n$path\n$timestamp\n$nonce\n${Rfc8785Jcs.sha256Hex(body)}"
        val preimage = SIGNING_DOMAIN.toByteArray(StandardCharsets.US_ASCII) +
            byteArrayOf(0) +
            message.toByteArray(StandardCharsets.UTF_8)
        return mapOf(
            HEADER_KEY_ID to keyId,
            HEADER_TIMESTAMP to timestamp,
            HEADER_NONCE to nonce,
            HEADER_SIGNATURE to Base64.getEncoder().encodeToString(keyPair.sign(preimage))
        )
    }
}

/** A [FixedLengthLoopbackPoster] that signs requests to the Node Beta worker and leaves every other endpoint unsigned. */
class SignedBetaLoopbackPoster(
    private val requestSigner: BetaClientRequestSigner,
    /** HORUS worker bearer token; sent to the β worker only, never to other hosts. */
    private val bearerToken: String = "",
    private val send: (String, ByteArray, Int, Int, Map<String, String>) -> LoopbackHttpResult =
        DefaultFixedLengthLoopbackPoster::postJsonWithHeaders
) : FixedLengthLoopbackPoster {
    override fun postJson(
        endpointUrl: String,
        payloadBytes: ByteArray,
        connectTimeoutMs: Int,
        readTimeoutMs: Int
    ): LoopbackHttpResult {
        val headers = if (BetaClientRequestSigner.isBetaWorkerUrl(endpointUrl)) {
            requestSigner.headersFor("POST", endpointUrl, payloadBytes) +
                mapOf(BetaClientRequestSigner.HEADER_PUBLIC_KEY to requestSigner.publicKeyB64) +
                (if (bearerToken.isNotBlank()) mapOf("Authorization" to "Bearer $bearerToken") else emptyMap())
        } else {
            emptyMap()
        }
        return send(endpointUrl, payloadBytes, connectTimeoutMs, readTimeoutMs, headers)
    }
}
