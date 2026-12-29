package org.osiris.android.sdk

import kotlinx.serialization.Serializable
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import java.io.EOFException
import java.io.IOException
import java.net.ConnectException
import java.net.HttpURLConnection
import java.net.Inet4Address
import java.net.InetSocketAddress
import java.net.NetworkInterface
import java.net.NoRouteToHostException
import java.net.Proxy
import java.net.Socket
import java.net.SocketTimeoutException
import java.net.URL
import java.net.URLEncoder
import java.security.MessageDigest
import java.security.SecureRandom
import java.security.cert.CertificateException
import java.security.cert.X509Certificate
import java.util.UUID
import java.util.concurrent.Executors
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec
import javax.net.ssl.HttpsURLConnection
import javax.net.ssl.SSLContext
import javax.net.ssl.SSLSocket
import javax.net.ssl.X509TrustManager

const val HORUS_LINK_PORT = 8776
const val HORUS_LOCAL_PORT = 8775
const val OLLAMA_LOCAL_PORT = 11434
private const val LOOPBACK_IPV4 = "127.0.0.1"

@Serializable
enum class SubstrateRoutingMode {
    AUTO_CAPABILITY,
    NODE_BETA_WORKSTATION,
    NODE_ALPHA_LOCAL_ONLY
}

@Serializable
enum class WorkloadCapability {
    LIGHTWEIGHT_TEXT_OR_CHAT,
    DUAL_MODEL_ANALYSIS,
    REPOSITORY_ENGINEERING,
    QUANTUM_SIMULATION,
    DAILY_BRIEF_TELEMETRY
}

@Serializable
data class HorusNodeEndpoint(
    val host: String,
    val port: Int,
    val token: String,
    val fingerprint: String? = null,
    val nodeLabel: String = if (fingerprint != null) "Node Beta (PC)" else "Node Alpha (Phone)"
) {
    val paired: Boolean get() = !fingerprint.isNullOrBlank()

    fun openConnection(path: String, connectTimeoutMs: Int = 4_500): HttpURLConnection {
        val scheme = if (paired) "https" else "http"
        val conn = URL("$scheme://$host:$port$path").openConnection(Proxy.NO_PROXY) as HttpURLConnection
        if (conn is HttpsURLConnection) {
            val fp = requireNotNull(fingerprint) { "Paired TLS endpoint requires a certificate fingerprint" }
            conn.sslSocketFactory = HorusTlsPinning.pinnedContext(fp).socketFactory
            conn.setHostnameVerifier { _, _ -> true }
        }
        conn.instanceFollowRedirects = false
        conn.connectTimeout = connectTimeoutMs
        // Python's BaseHTTPRequestHandler uses single-request HTTP/1.0 connections; explicit close
        // prevents Android's OkHttp pool from reusing a half-closed socket ("unexpected end of stream").
        conn.setRequestProperty("Connection", "close")
        if (token.isNotBlank()) {
            conn.setRequestProperty("Authorization", "Bearer $token")
        }
        return conn
    }
}

@Serializable
data class OfflineMissionDraft(
    val draftId: String,
    val dedupKey: String,
    val title: String,
    val objective: String,
    val kind: String = "engineering",
    val sourceSurface: String = "android_offline",
    val constraints: List<String> = emptyList(),
    val acceptanceCriteria: List<String> = emptyList(),
    val createdAtEpochMs: Long
)

@Serializable
data class SubstrateRouteDecision(
    val target: ExecutionAdapterType,
    val endpoint: HorusNodeEndpoint?,
    val useDirectLocalOllama: Boolean = false,
    val queuedOffline: Boolean = false,
    val reason: String
)

class HorusApiException(val status: Int, val code: String, message: String) : IOException(message)

object HorusTlsPinning {
    fun sha256Hex(bytes: ByteArray): String =
        MessageDigest.getInstance("SHA-256").digest(bytes).joinToString("") { "%02x".format(it) }

    fun hmacSha256Hex(secret: String, message: String): String {
        val mac = Mac.getInstance("HmacSHA256")
        mac.init(SecretKeySpec(secret.toByteArray(Charsets.UTF_8), "HmacSHA256"))
        return mac.doFinal(message.toByteArray(Charsets.UTF_8)).joinToString("") { "%02x".format(it) }
    }

    fun pinnedContext(expectedFingerprint: String): SSLContext {
        val trust = object : X509TrustManager {
            override fun checkServerTrusted(chain: Array<out X509Certificate>, authType: String) {
                if (chain.isEmpty() || sha256Hex(chain.first().encoded) != expectedFingerprint.lowercase()) {
                    throw CertificateException("Certificate fingerprint mismatch: not the paired HORUS workstation")
                }
            }

            override fun checkClientTrusted(chain: Array<out X509Certificate>, authType: String) {
                throw CertificateException("Client certificates unused")
            }

            override fun getAcceptedIssuers(): Array<X509Certificate> = emptyArray()
        }
        return SSLContext.getInstance("TLS").apply { init(null, arrayOf(trust), null) }
    }

    fun presentedFingerprint(host: String, port: Int, connectTimeoutMs: Int = 1_200): String? {
        val observer = object : X509TrustManager {
            override fun checkServerTrusted(chain: Array<out X509Certificate>, authType: String) {}
            override fun checkClientTrusted(chain: Array<out X509Certificate>, authType: String) {
                throw CertificateException()
            }
            override fun getAcceptedIssuers(): Array<X509Certificate> = emptyArray()
        }
        return runCatching {
            val ctx = SSLContext.getInstance("TLS").apply { init(null, arrayOf(observer), null) }
            Socket().use { raw ->
                raw.connect(InetSocketAddress(host, port), connectTimeoutMs)
                raw.soTimeout = 3_500
                (ctx.socketFactory.createSocket(raw, host, port, true) as SSLSocket).use { tls ->
                    tls.startHandshake()
                    sha256Hex((tls.session.peerCertificates.first() as X509Certificate).encoded)
                }
            }
        }.getOrNull()
    }
}

object HorusDiscovery {
    fun subnetHosts(ownIp: String, prefixLength: Int): List<String> {
        val bits = prefixLength.coerceIn(22, 30)
        val parts = ownIp.split('.')
        if (parts.size != 4) return emptyList()
        val address = parts.fold(0L) { acc, part -> (acc shl 8) or (part.toLongOrNull() ?: return emptyList()) }
        val mask = (0xFFFFFFFFL shl (32 - bits)) and 0xFFFFFFFFL
        val network = address and mask
        val broadcast = network or (mask xor 0xFFFFFFFFL)
        return (network + 1 until broadcast)
            .filter { it != address }
            .map { "${it shr 24 and 255}.${it shr 16 and 255}.${it shr 8 and 255}.${it and 255}" }
    }

    fun nearbyLinkHosts(port: Int = HORUS_LINK_PORT): List<String> {
        val interfaces = runCatching { NetworkInterface.getNetworkInterfaces()?.toList().orEmpty() }.getOrDefault(emptyList())
        val localNetworks = interfaces.asSequence()
            .filter { runCatching { it.isUp && !it.isLoopback }.getOrDefault(false) }
            .filter { it.name.startsWith("wlan") || it.name.startsWith("swlan") || it.name.startsWith("ap") || it.name.startsWith("rndis") }
            .flatMap { it.interfaceAddresses.asSequence() }
            .filter { it.address is Inet4Address && it.address.isSiteLocalAddress }
            .mapNotNull { ia -> ia.address.hostAddress?.let { it to ia.networkPrefixLength.toInt() } }
            .toList()
        if (localNetworks.isEmpty()) return emptyList()
        val pool = Executors.newFixedThreadPool(48)
        return try {
            localNetworks.flatMap { (own, prefix) -> subnetHosts(own, prefix) }
                .distinct()
                .map { host ->
                    host to pool.submit<Boolean> {
                        runCatching {
                            Socket().use { it.connect(InetSocketAddress(host, port), 450) }
                            true
                        }.getOrDefault(false)
                    }
                }
                .filter { runCatching { it.second.get() }.getOrDefault(false) }
                .map { it.first }
        } finally {
            pool.shutdownNow()
        }
    }

    fun candidateHosts(port: Int = HORUS_LINK_PORT): Sequence<String> =
        sequenceOf(LOOPBACK_IPV4) + sequence { yieldAll(nearbyLinkHosts(port)) }

    fun rediscoverPairedEndpoint(old: HorusNodeEndpoint): HorusNodeEndpoint? {
        val expected = old.fingerprint ?: return null
        return candidateHosts(old.port)
            .firstOrNull { HorusTlsPinning.presentedFingerprint(it, old.port) == expected }
            ?.let { old.copy(host = it) }
    }

    fun pairWithWorkstation(code: String, explicitHost: String = "", deviceName: String = "Galaxy-Fold"): HorusNodeEndpoint {
        val plain = code.uppercase().filter { it.isLetterOrDigit() }
        if (plain.length != 12) throw IOException("Enter the 12-character code shown by /pair on your PC.")
        val hosts = if (explicitHost.isBlank()) candidateHosts(HORUS_LINK_PORT) else sequenceOf(explicitHost.trim())
        var lastError = "No HORUS workstation answered. Check USB cable (horus up --phone) or /pair on the PC."
        val json = Json { ignoreUnknownKeys = true }

        for (host in hosts) {
            val fp = HorusTlsPinning.presentedFingerprint(host, HORUS_LINK_PORT) ?: continue
            val nonce = ByteArray(16).also { SecureRandom().nextBytes(it) }.joinToString("") { "%02x".format(it) }
            val clientProof = HorusTlsPinning.hmacSha256Hex(plain, "client|$nonce|$fp")
            val candidate = HorusNodeEndpoint(host, HORUS_LINK_PORT, "", fp, "Node Beta ($host)")
            val http = candidate.openConnection("/pair", connectTimeoutMs = 5_000)
            try {
                http.requestMethod = "POST"
                http.doOutput = true
                http.readTimeout = 10_000
                http.setRequestProperty("Content-Type", "application/json")
                val payload = buildJsonObject {
                    put("nonce", nonce)
                    put("name", deviceName)
                    put("proof", clientProof)
                }.toString()
                http.outputStream.use { it.write(payload.toByteArray(Charsets.UTF_8)) }
                val ok = http.responseCode == 200
                val raw = (if (ok) http.inputStream else http.errorStream)?.bufferedReader()?.use { it.readText() }.orEmpty()
                val obj = runCatching { json.parseToJsonElement(raw).jsonObject }.getOrDefault(JsonObject(emptyMap()))
                if (!ok) {
                    lastError = obj.str("error").ifBlank { "HTTP ${http.responseCode}" }
                } else {
                    val expectedServerProof = HorusTlsPinning.hmacSha256Hex(plain, "server|$nonce|$fp")
                    if (obj.str("proof") != expectedServerProof) {
                        lastError = "Workstation proof mismatch; refusing unverified peer."
                    } else {
                        val token = obj.str("token")
                        if (token.isNotBlank()) {
                            return candidate.copy(token = token)
                        }
                    }
                }
            } finally {
                http.disconnect()
            }
        }
        throw IOException(lastError)
    }

    fun isTcpOpen(host: String = LOOPBACK_IPV4, port: Int, timeoutMs: Int = 500): Boolean =
        runCatching {
            Socket().use { it.connect(InetSocketAddress(host, port), timeoutMs) }
            true
        }.getOrDefault(false)
}

/**
 * Capability-based Alpha/Beta substrate router.
 * Never falls back to paid or cloud services. Preserves offline drafts when disconnected.
 */
object HorusSubstrateRouter {
    fun decide(
        mode: SubstrateRoutingMode,
        capability: WorkloadCapability,
        betaEndpoint: HorusNodeEndpoint?,
        betaReachable: Boolean,
        alphaHorusEndpoint: HorusNodeEndpoint?,
        alphaHorusReachable: Boolean,
        alphaOllamaReachable: Boolean,
    ): SubstrateRouteDecision {
        return when (mode) {
            SubstrateRoutingMode.NODE_ALPHA_LOCAL_ONLY -> {
                when {
                    alphaHorusEndpoint != null && alphaHorusReachable ->
                        SubstrateRouteDecision(
                            target = ExecutionAdapterType.NODE_ALPHA_LOCAL,
                            endpoint = alphaHorusEndpoint,
                            reason = "Local-only policy: using Termux HORUS on Node Alpha"
                        )
                    capability == WorkloadCapability.LIGHTWEIGHT_TEXT_OR_CHAT && alphaOllamaReachable ->
                        SubstrateRouteDecision(
                            target = ExecutionAdapterType.NODE_ALPHA_LOCAL,
                            endpoint = null,
                            useDirectLocalOllama = true,
                            reason = "Local-only policy: using on-device Termux Ollama (127.0.0.1:11434)"
                        )
                    else ->
                        SubstrateRouteDecision(
                            target = ExecutionAdapterType.NODE_ALPHA_LOCAL,
                            endpoint = null,
                            queuedOffline = true,
                            reason = "Local-only policy: start HORUS or Ollama in Termux on Fold 8; draft preserved locally"
                        )
                }
            }

            SubstrateRoutingMode.NODE_BETA_WORKSTATION -> {
                if (betaEndpoint != null && betaReachable) {
                    SubstrateRouteDecision(
                        target = ExecutionAdapterType.NODE_BETA_REMOTE,
                        endpoint = betaEndpoint,
                        reason = "Pinned to Node Beta workstation (${betaEndpoint.host}:${betaEndpoint.port})"
                    )
                } else {
                    SubstrateRouteDecision(
                        target = ExecutionAdapterType.NODE_BETA_REMOTE,
                        endpoint = null,
                        queuedOffline = true,
                        reason = "Node Beta unreachable; work preserved in local offline queue (no cloud fallback)"
                    )
                }
            }

            SubstrateRoutingMode.AUTO_CAPABILITY -> {
                val prefersBeta = capability in setOf(
                    WorkloadCapability.REPOSITORY_ENGINEERING,
                    WorkloadCapability.QUANTUM_SIMULATION,
                    WorkloadCapability.DUAL_MODEL_ANALYSIS,
                    WorkloadCapability.DAILY_BRIEF_TELEMETRY
                )
                when {
                    prefersBeta && betaEndpoint != null && betaReachable ->
                        SubstrateRouteDecision(
                            target = ExecutionAdapterType.NODE_BETA_REMOTE,
                            endpoint = betaEndpoint,
                            reason = "Auto capability: heavy engineering/research routed to Node Beta RTX 5070 Ti"
                        )
                    !prefersBeta && alphaHorusEndpoint != null && alphaHorusReachable ->
                        SubstrateRouteDecision(
                            target = ExecutionAdapterType.NODE_ALPHA_LOCAL,
                            endpoint = alphaHorusEndpoint,
                            reason = "Auto capability: low-latency chat routed to local Node Alpha HORUS"
                        )
                    betaEndpoint != null && betaReachable ->
                        SubstrateRouteDecision(
                            target = ExecutionAdapterType.NODE_BETA_REMOTE,
                            endpoint = betaEndpoint,
                            reason = "Auto capability: routed to connected Node Beta"
                        )
                    alphaHorusEndpoint != null && alphaHorusReachable ->
                        SubstrateRouteDecision(
                            target = ExecutionAdapterType.NODE_ALPHA_LOCAL,
                            endpoint = alphaHorusEndpoint,
                            reason = "Auto capability: Node Beta offline; seamlessly routed to Node Alpha Termux HORUS"
                        )
                    capability == WorkloadCapability.LIGHTWEIGHT_TEXT_OR_CHAT && alphaOllamaReachable ->
                        SubstrateRouteDecision(
                            target = ExecutionAdapterType.NODE_ALPHA_LOCAL,
                            endpoint = null,
                            useDirectLocalOllama = true,
                            reason = "Auto capability: using on-device Termux Ollama while HORUS servers are offline"
                        )
                    else ->
                        SubstrateRouteDecision(
                            target = ExecutionAdapterType.NODE_ALPHA_LOCAL,
                            endpoint = null,
                            queuedOffline = true,
                            reason = "Offline mode: neither Node Beta nor local Termux HORUS answered; draft safely queued"
                        )
                }
            }
        }
    }
}

object OfflineDraftCodec {
    private val json = Json { ignoreUnknownKeys = true; encodeDefaults = true }

    fun encodeList(drafts: List<OfflineMissionDraft>): String = json.encodeToString(drafts)

    fun decodeList(raw: String): List<OfflineMissionDraft> =
        if (raw.isBlank()) emptyList() else runCatching { json.decodeFromString<List<OfflineMissionDraft>>(raw) }.getOrDefault(emptyList())
}

/**
 * Shared client for the authoritative HORUS runtime (`/api/sessions`, `/api/brief`, `/api/missions`,
 * `/api/dual-infer`, `/api/repos/...`, `/api/research/...`, `/api/workforce/overview`, and local Alpha Ollama).
 */
class HorusRuntimeSdk(
    @Volatile var endpoint: HorusNodeEndpoint,
    private val onEndpointRediscovered: (HorusNodeEndpoint) -> Unit = {},
) {
    private val json = Json { ignoreUnknownKeys = true }

    private fun request(method: String, path: String, body: JsonObject? = null, readTimeoutMs: Int = 45_000): JsonObject {
        return try {
            execute(method, path, body, readTimeoutMs)
        } catch (e: EOFException) {
            if (method == "GET") execute(method, path, body, readTimeoutMs) else throw e
        } catch (e: ConnectException) {
            retryAfterRediscovery(method, path, body, readTimeoutMs, e, neverDelivered = true)
        } catch (e: NoRouteToHostException) {
            retryAfterRediscovery(method, path, body, readTimeoutMs, e, neverDelivered = true)
        } catch (e: SocketTimeoutException) {
            retryAfterRediscovery(method, path, body, readTimeoutMs, e, neverDelivered = false)
        } catch (e: IOException) {
            if (method == "GET" && "unexpected end of stream" in (e.message ?: "").lowercase()) {
                execute(method, path, body, readTimeoutMs)
            } else {
                throw e
            }
        }
    }

    private fun retryAfterRediscovery(
        method: String,
        path: String,
        body: JsonObject?,
        readTimeoutMs: Int,
        cause: IOException,
        neverDelivered: Boolean,
    ): JsonObject {
        if (!endpoint.paired || (method == "POST" && !neverDelivered)) throw cause
        val updated = HorusDiscovery.rediscoverPairedEndpoint(endpoint)
            ?: throw IOException("Cannot reach Node Beta. Check USB cable (horus up --phone) or Wi-Fi link.")
        endpoint = updated
        onEndpointRediscovered(updated)
        return execute(method, path, body, readTimeoutMs)
    }

    private fun execute(method: String, path: String, body: JsonObject?, readTimeoutMs: Int): JsonObject {
        val conn = endpoint.openConnection(path)
        try {
            conn.requestMethod = method
            conn.readTimeout = readTimeoutMs
            if (body != null) {
                conn.doOutput = true
                conn.setRequestProperty("Content-Type", "application/json; charset=utf-8")
                conn.outputStream.use { it.write(body.toString().toByteArray(Charsets.UTF_8)) }
            }
            val code = conn.responseCode
            val ok = code in 200..299
            val raw = (if (ok) conn.inputStream else conn.errorStream)?.bufferedReader()?.use { it.readText() }.orEmpty()
            val parsed = if (raw.trimStart().startsWith("{")) {
                runCatching { json.parseToJsonElement(raw).jsonObject }.getOrDefault(JsonObject(emptyMap()))
            } else {
                JsonObject(emptyMap())
            }
            if (!ok) {
                throw HorusApiException(
                    status = code,
                    code = parsed.str("code").ifBlank { "HTTP_$code" },
                    message = parsed.str("error").ifBlank { "HORUS returned HTTP $code" }
                )
            }
            return parsed
        } finally {
            conn.disconnect()
        }
    }

    // -- Sessions & Checkpoint/Resume --

    fun sessions(): JsonObject = request("GET", "/api/sessions")

    fun createSession(repo: String = "", model: String = "", engine: String = ""): JsonObject =
        request("POST", "/api/sessions", buildJsonObject {
            if (repo.isNotBlank()) put("repo", repo)
            if (model.isNotBlank()) put("model", model)
            if (engine.isNotBlank()) put("engine", engine)
        })

    fun session(sessionId: String): JsonObject = request("GET", "/api/sessions/$sessionId")

    fun events(sessionId: String, after: Int, liveLen: Int, waitSeconds: Int = 15): JsonObject =
        request("GET", "/api/sessions/$sessionId/events?after=$after&live=$liveLen&wait=$waitSeconds", readTimeoutMs = (waitSeconds + 15) * 1000)

    fun sendMessage(
        sessionId: String,
        text: String,
        task: Boolean = false,
        requestId: String = UUID.randomUUID().toString().replace("-", ""),
    ): JsonObject = request(
        "POST",
        "/api/sessions/$sessionId/messages",
        buildJsonObject {
            put("text", text)
            put("kind", if (task) "task" else "chat")
            put("request_id", requestId)
        }
    )

    fun checkpoint(sessionId: String, label: String = "mobile"): JsonObject =
        request("POST", "/api/sessions/$sessionId/checkpoint", buildJsonObject { put("label", label) })

    fun resume(sessionId: String, acceptCurrentFiles: Boolean = false): JsonObject =
        request("POST", "/api/sessions/$sessionId/resume", buildJsonObject {
            put("request_id", UUID.randomUUID().toString().replace("-", ""))
            put("accept_current_files", acceptCurrentFiles)
        })

    fun cancel(sessionId: String): JsonObject =
        request("POST", "/api/sessions/$sessionId/cancel", buildJsonObject {})

    fun diff(sessionId: String): JsonObject =
        request("GET", "/api/sessions/$sessionId/diff")

    // -- Daily Brief --

    fun dailyBrief(period: String = ""): JsonObject {
        val q = if (period.isNotBlank()) "?period=${enc(period)}" else ""
        return request("GET", "/api/brief$q", readTimeoutMs = 15_000)
    }

    fun summarizeBrief(period: String = "", model: String = ""): JsonObject =
        request("POST", "/api/brief/summarize", buildJsonObject {
            if (period.isNotBlank()) put("period", period)
            val cleanModel = sanitizeModelTag(model)
            if (cleanModel.isNotBlank()) put("model", cleanModel)
        }, readTimeoutMs = 90_000)

    fun upsertBriefNote(title: String, kind: String = "priority", due: String = "", done: Boolean = false, id: String = ""): JsonObject =
        request("POST", "/api/brief/notes", buildJsonObject {
            if (id.isNotBlank()) put("id", id)
            put("title", title)
            put("kind", kind)
            put("due", due)
            put("done", done)
        })

    fun deleteBriefNote(id: String): JsonObject =
        request("POST", "/api/brief/notes", buildJsonObject {
            put("action", "delete")
            put("id", id)
        })

    // -- Models, Single Inference & Dual Intelligence --

    fun models(): JsonObject = request("GET", "/api/models", readTimeoutMs = 10_000)

    fun infer(prompt: String, systemPrompt: String = "", model: String = "", maxTokens: Int = 600): JsonObject =
        request("POST", "/api/infer", buildJsonObject {
            put("prompt", prompt)
            if (systemPrompt.isNotBlank()) put("system_prompt", systemPrompt)
            val cleanModel = sanitizeModelTag(model)
            if (cleanModel.isNotBlank()) put("model", cleanModel)
            put("max_tokens", maxTokens)
            put("allow_gpu_contend", true)
        }, readTimeoutMs = 120_000)

    fun dualInfer(prompt: String, modelA: String = "", modelB: String = "", systemPrompt: String = ""): JsonObject =
        request("POST", "/api/dual-infer", buildJsonObject {
            put("prompt", prompt)
            val cleanA = sanitizeModelTag(modelA)
            val cleanB = sanitizeModelTag(modelB)
            if (cleanA.isNotBlank()) put("model_a", cleanA)
            if (cleanB.isNotBlank()) put("model_b", cleanB)
            if (systemPrompt.isNotBlank()) put("system_prompt", systemPrompt)
        }, readTimeoutMs = 180_000)

    // -- Missions (Conversation -> Persistent Execution Pipeline) --

    fun missions(includeArchived: Boolean = false): JsonObject {
        val q = if (includeArchived) "?include_archived=1" else ""
        return request("GET", "/api/missions$q")
    }

    fun missionAction(missionId: String, action: String): JsonObject =
        request("POST", "/api/missions/action", buildJsonObject {
            put("mission_id", missionId)
            put("action", action)
        })

    fun promoteMission(
        title: String,
        objective: String,
        kind: String = "engineering",
        sourceSurface: String = "android",
        originSessionId: String = "",
        repo: String = "",
        constraints: List<String> = emptyList(),
        acceptanceCriteria: List<String> = emptyList(),
        writeTargets: List<String> = emptyList(),
        dedupKey: String = "",
        executeNow: Boolean = false,
    ): JsonObject = request("POST", "/api/missions/promote", buildJsonObject {
        put("title", title)
        put("objective", objective)
        put("kind", kind)
        put("source_surface", sourceSurface)
        if (originSessionId.isNotBlank()) put("origin_session_id", originSessionId)
        if (repo.isNotBlank()) put("repo", repo)
        if (dedupKey.isNotBlank()) put("dedup_key", dedupKey)
        put("execute_now", executeNow)
        put("constraints", buildJsonArray { constraints.forEach { add(JsonPrimitive(it)) } })
        put("acceptance_criteria", buildJsonArray { acceptanceCriteria.forEach { add(JsonPrimitive(it)) } })
        put("write_targets", buildJsonArray { writeTargets.forEach { add(JsonPrimitive(it)) } })
    })

    // -- Developer Repo & File Browser --

    fun repoTree(repo: String = "", dir: String = ""): JsonObject =
        request("GET", "/api/repos/tree?repo=${enc(repo)}&dir=${enc(dir)}")

    fun repoFile(repo: String = "", path: String): JsonObject =
        request("GET", "/api/repos/file?repo=${enc(repo)}&path=${enc(path)}")

    // -- Research & DNA-Lang Quantum Simulation --

    // The phone can prepare a quote, never authorize or submit a job. Only the
    // pinned workstation or authenticated local HORUS may receive the QASM.
    private fun labPath(): String {
        val node = endpoint
        require(node.token.isNotBlank() && (node.paired || node.host == LOOPBACK_IPV4))
        return "/api/research/open-quantum"
    }

    fun openQuantumCatalog(): JsonObject = request("GET", labPath())

    fun openQuantumPreview(backend: String, shots: Int, qasm: String, sourceSha256: String): JsonObject {
        require(UUID.fromString(backend).toString() == backend && shots in 1..4096)
        require(qasm.toByteArray().size in 1..65536 && sourceSha256.matches(Regex("[a-f0-9]{64}")))
        return request("POST", labPath(), buildJsonObject {
            put("backend", backend)
            put("shots", shots)
            put("qasm", qasm)
            put("sourceSha256", sourceSha256)
            put("upload", true)
        }, readTimeoutMs = 90_000)
    }

    fun openQuantumStatus(requestId: String): JsonObject {
        require(UUID.fromString(requestId).toString() == requestId)
        return request("GET", "${labPath()}/$requestId")
    }

    fun researchExperiments(id: String = ""): JsonObject {
        val q = if (id.isNotBlank()) "?id=${enc(id)}" else ""
        return request("GET", "/api/research/experiments$q")
    }

    fun compileDna(circuit: String = "bell", sourceDna: String = ""): JsonObject =
        request("POST", "/api/research/circuit", buildJsonObject {
            put("circuit", circuit)
            if (sourceDna.isNotBlank()) put("source_dna", sourceDna)
        }, readTimeoutMs = 60_000)

    fun simulateDna(
        circuit: String = "bell",
        sourceDna: String = "",
        shots: Int = 1000,
        seed: Int? = 7,
        question: String = "",
        hypothesis: String = "",
    ): JsonObject = request("POST", "/api/research/simulate", buildJsonObject {
        put("circuit", circuit)
        if (sourceDna.isNotBlank()) put("source_dna", sourceDna)
        put("shots", shots)
        if (seed != null) put("seed", seed)
        if (question.isNotBlank()) put("question", question)
        if (hypothesis.isNotBlank()) put("hypothesis", hypothesis)
    }, readTimeoutMs = 90_000)

    fun rerunExperiment(experimentId: String): JsonObject =
        request("POST", "/api/research/rerun", buildJsonObject {
            put("experiment_id", experimentId)
        }, readTimeoutMs = 90_000)

    // -- System-Wide HORUS Capture & Text -> dna::}{::lang Compiler --

    fun listCaptures(limit: Int = 20): JsonObject =
        request("GET", "/api/capture/list?limit=$limit")

    fun resolveCapture(
        text: String,
        targetMode: String = "dna_circuit",
        sourceSurface: String = "horus_android",
        simulate: Boolean = false,
        createMission: Boolean = false,
        shots: Int = 512,
        seed: Int = 7,
        model: String = "",
    ): JsonObject = request("POST", "/api/capture/resolve", buildJsonObject {
        put("text", text)
        put("target_mode", targetMode)
        put("source_surface", sourceSurface)
        put("simulate", simulate)
        put("create_mission", createMission)
        put("shots", shots)
        put("seed", seed)
        val cleanModel = sanitizeModelTag(model)
        if (cleanModel.isNotBlank()) put("model", cleanModel)
    }, readTimeoutMs = 90_000)

    // -- Workforce, THOTH, EQD & Sandboxed Terminal --

    fun workforceOverview(): JsonObject = request("GET", "/api/workforce/overview")

    fun workforceAction(action: String, repo: String = "", agentId: String = "", taskId: String = ""): JsonObject =
        request("POST", "/api/workforce/action", buildJsonObject {
            put("action", action)
            if (repo.isNotBlank()) put("repo", repo)
            if (agentId.isNotBlank()) put("agent_id", agentId)
            if (taskId.isNotBlank()) put("task_id", taskId)
        }, readTimeoutMs = 90_000)

    fun terminalExec(command: String, repo: String = "", sessionId: String = ""): JsonObject =
        request("POST", "/api/terminal/exec", buildJsonObject {
            put("command", command)
            if (repo.isNotBlank()) put("repo", repo)
            if (sessionId.isNotBlank()) put("session_id", sessionId)
        }, readTimeoutMs = 30_000)

    private fun enc(v: String): String = URLEncoder.encode(v, "UTF-8")

    companion object {
        private val MODEL_TAG_REGEX = Regex("^[A-Za-z0-9][A-Za-z0-9._:/-]{0,71}$")

        fun sanitizeModelTag(raw: String?): String {
            val trimmed = raw?.trim().orEmpty()
            return if (trimmed.isNotEmpty() && MODEL_TAG_REGEX.matches(trimmed)) trimmed else ""
        }
        /** Direct loopback Termux Ollama helper on Fold 8 (127.0.0.1:11434; zero external network). */
        fun localAlphaOllamaTags(port: Int = OLLAMA_LOCAL_PORT): List<String> = runCatching {
            val conn = URL("http://$LOOPBACK_IPV4:$port/api/tags").openConnection(Proxy.NO_PROXY) as HttpURLConnection
            conn.connectTimeout = 800
            conn.readTimeout = 2_000
            try {
                if (conn.responseCode !in 200..299) return emptyList()
                val raw = conn.inputStream.bufferedReader().use { it.readText() }
                val root = Json.parseToJsonElement(raw).jsonObject
                root.arr("models").mapNotNull { it.str("name").takeIf { n -> n.isNotBlank() } }
            } finally {
                conn.disconnect()
            }
        }.getOrDefault(emptyList())

        fun localAlphaOllamaGenerate(
            prompt: String,
            systemPrompt: String = "",
            model: String = "",
            port: Int = OLLAMA_LOCAL_PORT,
        ): String {
            val safeModel = sanitizeModelTag(model)
            val chosen = safeModel.ifBlank { localAlphaOllamaTags(port).firstOrNull().orEmpty() }
            if (chosen.isBlank()) throw IOException("No local Ollama model is running in Termux on this phone.")
            val conn = URL("http://$LOOPBACK_IPV4:$port/api/generate").openConnection(Proxy.NO_PROXY) as HttpURLConnection
            conn.connectTimeout = 2_000
            conn.readTimeout = 90_000
            conn.requestMethod = "POST"
            conn.doOutput = true
            conn.setRequestProperty("Content-Type", "application/json")
            try {
                val payload = buildJsonObject {
                    put("model", chosen)
                    put("prompt", prompt)
                    if (systemPrompt.isNotBlank()) put("system", systemPrompt)
                    put("stream", false)
                }.toString()
                conn.outputStream.use { it.write(payload.toByteArray(Charsets.UTF_8)) }
                if (conn.responseCode !in 200..299) {
                    throw IOException("Local Termux Ollama answered HTTP ${conn.responseCode}")
                }
                val raw = conn.inputStream.bufferedReader().use { it.readText() }
                return Json.parseToJsonElement(raw).jsonObject.str("response").trim()
            } finally {
                conn.disconnect()
            }
        }

        /** Offline deterministic natural-language -> valid `dna::}{::lang` organism generator. */
        fun offlineSynthesizeDna(text: String): String {
            val low = text.lowercase()
            val cleanNote = text.lineSequence().firstOrNull().orEmpty().trim().take(72)
            val qubitMatch = Regex("\\b(\\d{1,2})\\s*(?:-|\\s)?(?:qubit|qubits|wire|wires|q)\\b").find(low)
            val n = qubitMatch?.groupValues?.getOrNull(1)?.toIntOrNull()?.coerceIn(2, 8)
                ?: if ("ghz" in low) 4 else 2
            return when {
                "syndrome" in low || "repetition" in low || "qec" in low || "bit-flip" in low ->
                    "// Offline dna::}{::lang synthesis: $cleanNote\n" +
                        "organism CaptureRepSyndromeD3 {\n" +
                        "  gene cycle() on d0, d1, d2, a0, a1 {\n" +
                        "    helix d0;\n" +
                        "    bond d0, d1;\n" +
                        "    bond d0, d2;\n" +
                        "    echo(X) d1;\n" +
                        "    bond d0, a0;\n" +
                        "    bond d1, a0;\n" +
                        "    bond d1, a1;\n" +
                        "    bond d2, a1;\n" +
                        "    cleave a0 -> sa0;\n" +
                        "    cleave a1 -> sa1;\n" +
                        "    cleave d0 -> cd0;\n" +
                        "    cleave d1 -> cd1;\n" +
                        "    cleave d2 -> cd2;\n" +
                        "  }\n" +
                        "  genome { cycle() @ [0, 1, 2, 3, 4]; }\n" +
                        "}"
                "ghz" in low || n >= 3 -> {
                    val k = maxOf(3, n)
                    val wires = (0 until k).joinToString(", ") { "q$it" }
                    val bonds = (0 until k - 1).joinToString("\n    ") { "bond q$it, q${it + 1};" }
                    val cleaves = (0 until k).joinToString("\n    ") { "cleave q$it -> c$it;" }
                    val idx = (0 until k).joinToString(", ")
                    "// Offline dna::}{::lang synthesis: $cleanNote\n" +
                        "organism CaptureGHZ$k {\n" +
                        "  gene ghz() on $wires {\n" +
                        "    helix q0;\n" +
                        "    $bonds\n" +
                        "    $cleaves\n" +
                        "  }\n" +
                        "  genome { ghz() @ [$idx]; }\n" +
                        "}"
                }
                else ->
                    "// Offline dna::}{::lang synthesis: $cleanNote\n" +
                        "organism CaptureBell {\n" +
                        "  gene bell_pair() on a, b {\n" +
                        "    helix a;\n" +
                        "    bond a, b;\n" +
                        "    cleave a -> ca;\n" +
                        "    cleave b -> cb;\n" +
                        "  }\n" +
                        "  genome { bell_pair() @ [0, 1]; }\n" +
                        "}"
            }
        }
    }
}

// Clean JsonObject helper extensions usable across :sdk, :app, and :keyboard
fun JsonObject.str(key: String, default: String = ""): String =
    (this[key] as? JsonPrimitive)?.takeUnless { it is JsonNull }?.contentOrNull ?: default

fun JsonObject.int(key: String, default: Int = 0): Int =
    (this[key] as? JsonPrimitive)?.intOrNull ?: default

fun JsonObject.double(key: String, default: Double = 0.0): Double =
    (this[key] as? JsonPrimitive)?.doubleOrNull ?: default

fun JsonObject.bool(key: String, default: Boolean = false): Boolean =
    (this[key] as? JsonPrimitive)?.booleanOrNull ?: default

fun JsonObject.obj(key: String): JsonObject =
    (this[key] as? JsonObject) ?: JsonObject(emptyMap())

fun JsonObject.arr(key: String): List<JsonObject> =
    (this[key] as? JsonArray)?.mapNotNull { it as? JsonObject } ?: emptyList()

fun JsonObject.strList(key: String): List<String> =
    (this[key] as? JsonArray)?.mapNotNull { (it as? JsonPrimitive)?.contentOrNull } ?: emptyList()

fun JsonElement.asObjOrEmpty(): JsonObject = (this as? JsonObject) ?: JsonObject(emptyMap())
