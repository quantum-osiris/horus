package org.osiris.android.execution.remote

import java.io.BufferedReader
import java.io.InputStreamReader
import java.net.HttpURLConnection
import java.net.URL
import java.nio.charset.StandardCharsets
import java.security.MessageDigest
import java.security.cert.CertificateException
import java.security.cert.X509Certificate
import java.util.Date
import javax.net.ssl.HttpsURLConnection
import javax.net.ssl.SSLContext
import javax.net.ssl.X509TrustManager

/**
 * One dispatchable request to an authenticated remote worker (Node Beta / cloud worker).
 *
 * [expectedCertSha256Pin] is the lowercase or uppercase hex SHA-256 of the worker's leaf
 * certificate DER bytes. The pin is the trust anchor: a chain that does not present that
 * exact leaf is refused before any request byte is written.
 */
data class RemoteWorkerRequest(
    val url: String,
    val bearerToken: String,
    val expectedCertSha256Pin: String,
    val payloadJson: ByteArray,
    val idempotencyKey: String,
    val executionId: String = "",
    val connectTimeoutMs: Int = 5_000,
    val readTimeoutMs: Int = 120_000
) {
    override fun equals(other: Any?): Boolean =
        other is RemoteWorkerRequest &&
            url == other.url &&
            bearerToken == other.bearerToken &&
            expectedCertSha256Pin == other.expectedCertSha256Pin &&
            payloadJson.contentEquals(other.payloadJson) &&
            idempotencyKey == other.idempotencyKey &&
            executionId == other.executionId &&
            connectTimeoutMs == other.connectTimeoutMs &&
            readTimeoutMs == other.readTimeoutMs

    override fun hashCode(): Int {
        var result = url.hashCode()
        result = 31 * result + bearerToken.hashCode()
        result = 31 * result + expectedCertSha256Pin.hashCode()
        result = 31 * result + payloadJson.contentHashCode()
        result = 31 * result + idempotencyKey.hashCode()
        result = 31 * result + executionId.hashCode()
        return result
    }
}

/**
 * Raw transport outcome. A non-2xx [statusCode] is a normal result here, not an exception:
 * the adapter decides what a rejection means for the execution state.
 *
 * [transported] distinguishes "the worker answered" from "no request completed" (DNS, TLS,
 * timeout, connection reset). When [transported] is false the caller must treat the effect
 * outcome as unknown, never as success.
 */
data class RemoteWorkerResponse(
    val statusCode: Int,
    val body: ByteArray,
    val transported: Boolean,
    val errorDetail: String? = null
) {
    val isSuccess: Boolean get() = transported && statusCode in 200..299

    override fun equals(other: Any?): Boolean =
        other is RemoteWorkerResponse &&
            statusCode == other.statusCode &&
            body.contentEquals(other.body) &&
            transported == other.transported &&
            errorDetail == other.errorDetail

    override fun hashCode(): Int {
        var result = statusCode
        result = 31 * result + body.contentHashCode()
        result = 31 * result + transported.hashCode()
        return result
    }
}

/** Seam that tests replace with an offline double; production uses [HttpsPinnedTransport]. */
fun interface RemoteWorkerTransport {
    fun dispatch(request: RemoteWorkerRequest): RemoteWorkerResponse
}

/**
 * Production HTTPS transport with leaf-certificate pinning.
 *
 * Trust model: the SHA-256 pin is the authority. The presented chain is not delegated to the
 * platform trust store, because an internal worker commonly uses a self-signed or privately
 * issued certificate. Certificate validity dates are still enforced, and the hostname is
 * verified by the platform default verifier (it is never disabled).
 */
object HttpsPinnedTransport : RemoteWorkerTransport {

    override fun dispatch(request: RemoteWorkerRequest): RemoteWorkerResponse {
        if (!request.url.startsWith("https://")) {
            return RemoteWorkerResponse(
                statusCode = 0,
                body = ByteArray(0),
                transported = false,
                errorDetail = "refused: url is not https"
            )
        }
        val pin = request.expectedCertSha256Pin.trim()
        if (!PIN_HEX.matches(pin)) {
            return RemoteWorkerResponse(
                statusCode = 0,
                body = ByteArray(0),
                transported = false,
                errorDetail = "refused: certificate pin must be 64 hex characters"
            )
        }
        return try {
            val context = SSLContext.getInstance("TLS").apply {
                init(null, arrayOf(PinnedTrustManager(pin)), java.security.SecureRandom())
            }
            val conn = (URL(request.url).openConnection() as HttpsURLConnection).apply {
                sslSocketFactory = context.socketFactory
                requestMethod = "POST"
                connectTimeout = request.connectTimeoutMs
                readTimeout = request.readTimeoutMs
                useCaches = false
                instanceFollowRedirects = false
                doOutput = true
                setFixedLengthStreamingMode(request.payloadJson.size)
                setRequestProperty("Content-Type", "application/json; charset=utf-8")
                setRequestProperty("Accept", "application/json")
                setRequestProperty("Authorization", "Bearer ${request.bearerToken}")
                setRequestProperty("Idempotency-Key", request.idempotencyKey)
                setRequestProperty("User-Agent", "OSIRIS-Android/1.0")
            }
            try {
                conn.outputStream.use { it.write(request.payloadJson) }
                val code = conn.responseCode
                val stream = if (code in 200..299) conn.inputStream else (conn.errorStream ?: conn.inputStream)
                val text = stream?.let {
                    BufferedReader(InputStreamReader(it, StandardCharsets.UTF_8)).use { r -> r.readText() }
                }.orEmpty()
                RemoteWorkerResponse(
                    statusCode = code,
                    body = text.toByteArray(StandardCharsets.UTF_8),
                    transported = true
                )
            } finally {
                conn.disconnect()
            }
        } catch (e: Throwable) {
            RemoteWorkerResponse(
                statusCode = 0,
                body = ByteArray(0),
                transported = false,
                errorDetail = "${e.javaClass.simpleName}: ${e.message ?: "dispatch failed"}"
            )
        }
    }

    private val PIN_HEX = Regex("^[0-9a-fA-F]{64}$")

    internal fun sha256Hex(bytes: ByteArray): String =
        MessageDigest.getInstance("SHA-256").digest(bytes).joinToString("") { "%02x".format(it) }

    /** Accepts exactly one leaf whose DER SHA-256 equals the pin, and rejects expired certificates. */
    internal class PinnedTrustManager(private val expectedPinHex: String) : X509TrustManager {
        override fun checkClientTrusted(chain: Array<out X509Certificate>?, authType: String?) {
            throw CertificateException("client certificates are not accepted")
        }

        override fun checkServerTrusted(chain: Array<out X509Certificate>?, authType: String?) {
            val leaf = chain?.firstOrNull()
                ?: throw CertificateException("server presented no certificate")
            val now = Date()
            if (now.before(leaf.notBefore)) throw CertificateException("server certificate is not yet valid")
            if (now.after(leaf.notAfter)) throw CertificateException("server certificate has expired")
            val actual = sha256Hex(leaf.encoded)
            if (!actual.equals(expectedPinHex, ignoreCase = true)) {
                throw CertificateException(
                    "server certificate pin mismatch: presented sha256=$actual"
                )
            }
        }

        override fun getAcceptedIssuers(): Array<X509Certificate> = emptyArray()
    }
}
