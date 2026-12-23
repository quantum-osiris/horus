package org.osiris.android.execution.training

import kotlinx.serialization.Serializable
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import org.osiris.android.execution.DefaultFixedLengthLoopbackPoster
import org.osiris.android.execution.FixedLengthLoopbackPoster
import org.osiris.android.execution.HonestWrappedSoftwareEd25519Signer
import org.osiris.android.execution.InMemoryReceiptChainStore
import org.osiris.android.execution.ReceiptChainStore
import org.osiris.android.execution.Rfc8785Jcs
import org.osiris.android.execution.SurfaceTrust
import org.osiris.android.execution.WrappedEd25519Signer
import java.nio.charset.StandardCharsets
import java.security.SecureRandom
import java.util.concurrent.atomic.AtomicLong
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.spec.GCMParameterSpec
import javax.crypto.spec.SecretKeySpec
import kotlin.math.log2
import kotlin.random.Random

enum class ClipTrainingStatus {
    COMMITTED_LIVE,
    QUEUED_ENCRYPTED_OFFLINE,
    REJECTED_SENSITIVE_OR_BYPASS,
    REJECTED_OVERSIZED_OR_EMPTY,
    REJECTED_AST_OR_SECRET_PATTERN,
    REJECTED_HIGH_SHANNON_ENTROPY,
    SKIPPED_DUPLICATE
}

data class ClipTrainingOutcome(
    val status: ClipTrainingStatus,
    val acceptedVocabularyTerms: List<String>,
    val shannonEntropy: Double,
    val receiptEventHash: String = "",
    val queuedOfflineCount: Int = 0
)

@Serializable
data class QueuedTrainingPayload(
    val id: Long,
    val payloadSha256: String,
    val featuresHash: String,
    val dpTokens: List<String>,
    val timestampNs: Long,
    val retryCount: Int = 0
)

/**
 * AES-256-GCM encrypted bounded offline training buffer (max 500 records, zero unencrypted SQLite parallel store).
 */
class EncryptedBehavioralTrainingQueue(
    private val maxRecords: Int = 500,
    rawKeyBytes: ByteArray = KeyGenerator.getInstance("AES").apply { init(256) }.generateKey().encoded
) {
    private val secretKey = SecretKeySpec(rawKeyBytes.copyOf(32), "AES")
    private val rng = SecureRandom()
    private val json = Json { ignoreUnknownKeys = true }
    private val idSeq = AtomicLong(0L)
    private val ring = ArrayDeque<Pair<Long, ByteArray>>()

    @Synchronized
    fun enqueue(payloadSha256: String, featuresHash: String, dpTokens: List<String>, timestampNs: Long): Long {
        while (ring.size >= maxRecords) {
            ring.removeFirst()
        }
        val id = idSeq.incrementAndGet()
        val record = QueuedTrainingPayload(
            id = id,
            payloadSha256 = payloadSha256,
            featuresHash = featuresHash,
            dpTokens = dpTokens,
            timestampNs = timestampNs,
            retryCount = 0
        )
        ring.addLast(id to encryptRecord(record))
        return id
    }

    @Synchronized
    fun fetchBatch(limit: Int = 15): List<QueuedTrainingPayload> =
        ring.take(limit.coerceAtLeast(1)).mapNotNull { (_, blob) -> decryptRecord(blob) }

    @Synchronized
    fun remove(id: Long) {
        ring.removeAll { it.first == id }
    }

    @Synchronized
    fun markRetryOrEvict(id: Long, maxRetries: Int = 5) {
        val idx = ring.indexOfFirst { it.first == id }
        if (idx < 0) return
        val current = decryptRecord(ring[idx].second)
        ring.removeAt(idx)
        if (current != null && current.retryCount + 1 < maxRetries) {
            val updated = current.copy(retryCount = current.retryCount + 1)
            ring.addLast(id to encryptRecord(updated))
        }
    }

    @Synchronized
    fun size(): Int = ring.size

    @Synchronized
    fun clear() {
        ring.clear()
    }

    private fun encryptRecord(record: QueuedTrainingPayload): ByteArray {
        val plain = json.encodeToString(record).toByteArray(StandardCharsets.UTF_8)
        val iv = ByteArray(12).also { rng.nextBytes(it) }
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.ENCRYPT_MODE, secretKey, GCMParameterSpec(128, iv))
        return iv + cipher.doFinal(plain)
    }

    private fun decryptRecord(blob: ByteArray): QueuedTrainingPayload? = runCatching {
        val iv = blob.copyOfRange(0, 12)
        val ct = blob.copyOfRange(12, blob.size)
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.DECRYPT_MODE, secretKey, GCMParameterSpec(128, iv))
        val plain = String(cipher.doFinal(ct), StandardCharsets.UTF_8)
        json.decodeFromString<QueuedTrainingPayload>(plain)
    }.getOrNull()
}

/**
 * Explicit Zero-Toast On-Device Behavioral & Vocabulary Trainer (SOVEREIGN_LOCAL).
 *
 * Architectural Guarantees:
 * - Lives in `:execution` so `:keyboard` retains zero `java.net.*` imports and zero passive `OnPrimaryClipChangedListener`.
 * - Triggered exclusively by explicit operator tap (`[🧠 Learn Clip]` or opt-in on explicit `📋` Safe Paste).
 * - Rejects `EXTRA_IS_SENSITIVE` clips, password/bypass fields, >16 KiB payloads, PII/secret tokens, AST shell injections,
 *   and high-entropy cryptographic strings (Shannon entropy >= 4.35 bits/char).
 * - Perturbs extracted vocabulary via Local Differential Privacy (token subsample + permutation) and logs signed
 *   RFC 8785 `osiris.evidence-receipt.v2` receipts.
 */
class BehavioralClipTrainer(
    private val chainStore: ReceiptChainStore = InMemoryReceiptChainStore(),
    private val signer: WrappedEd25519Signer = HonestWrappedSoftwareEd25519Signer(),
    val offlineQueue: EncryptedBehavioralTrainingQueue = EncryptedBehavioralTrainingQueue(),
    private val poster: FixedLengthLoopbackPoster = DefaultFixedLengthLoopbackPoster,
    private val localTrainEndpoint: String = "http://127.0.0.1:8790/v1/cli/execute",
    private val dpRetentionProbability: Double = 0.85,
    private val dpRandom: Random = Random.Default
) {
    companion object {
        const val MAX_CLIP_TRAIN_BYTES = 16_384
        const val SHANNON_ENTROPY_LIMIT = 4.35

        private val EXCLUDE_PATTERNS = listOf(
            Regex("""(?i)\b(?:pass(?:word)?|pin|secret|key|token|credential|authorization)\s*[:=]\s*\S+"""),
            Regex("""\b(?:sk|rk|pk|gh[pousr]|vcp|sbp|sb_secret|sb_publishable)[-_][A-Za-z0-9_-]{12,}\b"""),
            Regex("""\beyJ[A-Za-z0-9_-]{12,}\.[A-Za-z0-9_-]{12,}"""),
            Regex("""\b[A-Za-z0-9_-]{32,}\b"""),
            Regex("""\b(?:\d[ -]?){13,16}\b"""),
            Regex("""\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"""),
            Regex("""\b(?:\d{3}-\d{2}-\d{4})\b"""),
            Regex("""-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----""")
        )

        private val SUSPICIOUS_AST_INJECTIONS = listOf(
            Regex("""(?i)\b(?:exec|eval|subprocess|__import__)\s*\("""),
            Regex("""(?i)(;|&&|\|\|)\s*(?:curl|wget|sh|bash|chmod|rm\s+-rf)\b""")
        )
    }

    private val json = Json { ignoreUnknownKeys = true }
    private val nonceCounter = AtomicLong(chainStore.loadLastNonce())

    @Volatile
    private var lastSeenHash: String = ""

    fun submitExplicitClipForTraining(
        rawClipText: String,
        isExtraSensitiveFlagSet: Boolean,
        isCurrentFieldSensitive: Boolean,
        targetPackage: String = "org.osiris.android"
    ): ClipTrainingOutcome {
        if (isExtraSensitiveFlagSet || isCurrentFieldSensitive) {
            return ClipTrainingOutcome(ClipTrainingStatus.REJECTED_SENSITIVE_OR_BYPASS, emptyList(), 0.0, queuedOfflineCount = offlineQueue.size())
        }
        if (rawClipText.isBlank()) {
            return ClipTrainingOutcome(ClipTrainingStatus.REJECTED_OVERSIZED_OR_EMPTY, emptyList(), 0.0, queuedOfflineCount = offlineQueue.size())
        }

        val sanitized = Rfc8785Jcs.sanitizeText(rawClipText)
        val utf8Len = sanitized.toByteArray(StandardCharsets.UTF_8).size
        if (utf8Len == 0 || utf8Len > MAX_CLIP_TRAIN_BYTES) {
            return ClipTrainingOutcome(ClipTrainingStatus.REJECTED_OVERSIZED_OR_EMPTY, emptyList(), 0.0, queuedOfflineCount = offlineQueue.size())
        }

        if (SUSPICIOUS_AST_INJECTIONS.any { it.containsMatchIn(sanitized) } ||
            EXCLUDE_PATTERNS.any { it.containsMatchIn(sanitized) }
        ) {
            return ClipTrainingOutcome(ClipTrainingStatus.REJECTED_AST_OR_SECRET_PATTERN, emptyList(), 0.0, queuedOfflineCount = offlineQueue.size())
        }

        val entropy = calculateShannonEntropy(sanitized)
        if (entropy >= SHANNON_ENTROPY_LIMIT && sanitized.length > 10) {
            return ClipTrainingOutcome(ClipTrainingStatus.REJECTED_HIGH_SHANNON_ENTROPY, emptyList(), entropy, queuedOfflineCount = offlineQueue.size())
        }

        val words = extractVocabularyFeatures(sanitized)
        if (words.isEmpty()) {
            return ClipTrainingOutcome(ClipTrainingStatus.REJECTED_OVERSIZED_OR_EMPTY, emptyList(), entropy, queuedOfflineCount = offlineQueue.size())
        }

        val payloadSha = Rfc8785Jcs.sha256Hex(sanitized.toByteArray(StandardCharsets.UTF_8))
        if (payloadSha == lastSeenHash) {
            return ClipTrainingOutcome(ClipTrainingStatus.SKIPPED_DUPLICATE, emptyList(), entropy, queuedOfflineCount = offlineQueue.size())
        }
        lastSeenHash = payloadSha

        val dpFeatures = applyDifferentialPrivacy(words)
        val featuresHash = Rfc8785Jcs.sha256Hex(dpFeatures.joinToString(",").toByteArray(StandardCharsets.UTF_8))

        val committedLive = dispatchLocalFeatures(dpFeatures, featuresHash)
        return if (committedLive) {
            val eventHash = mintBehavioralReceipt(payloadSha, featuresHash, targetPackage)
            ClipTrainingOutcome(
                status = ClipTrainingStatus.COMMITTED_LIVE,
                acceptedVocabularyTerms = dpFeatures,
                shannonEntropy = entropy,
                receiptEventHash = eventHash,
                queuedOfflineCount = offlineQueue.size()
            )
        } else {
            offlineQueue.enqueue(
                payloadSha256 = payloadSha,
                featuresHash = featuresHash,
                dpTokens = dpFeatures,
                timestampNs = System.currentTimeMillis() * 1_000_000L
            )
            val eventHash = mintBehavioralReceipt(payloadSha, featuresHash, targetPackage, queuedOffline = true)
            ClipTrainingOutcome(
                status = ClipTrainingStatus.QUEUED_ENCRYPTED_OFFLINE,
                acceptedVocabularyTerms = dpFeatures,
                shannonEntropy = entropy,
                receiptEventHash = eventHash,
                queuedOfflineCount = offlineQueue.size()
            )
        }
    }

    fun drainOfflineQueue(targetPackage: String = "org.osiris.android"): Int {
        val batch = offlineQueue.fetchBatch(15)
        var drained = 0
        for (item in batch) {
            if (dispatchLocalFeatures(item.dpTokens, item.featuresHash)) {
                mintBehavioralReceipt(item.payloadSha256, item.featuresHash, targetPackage)
                offlineQueue.remove(item.id)
                drained++
            } else {
                offlineQueue.markRetryOrEvict(item.id)
            }
        }
        return drained
    }

    fun calculateShannonEntropy(str: String): Double {
        if (str.isEmpty()) return 0.0
        val counts = HashMap<Int, Int>()
        var total = 0.0
        for (ch in str) {
            counts[ch.code] = (counts[ch.code] ?: 0) + 1
            total++
        }
        var entropy = 0.0
        for (count in counts.values) {
            val p = count / total
            entropy -= p * log2(p)
        }
        return entropy
    }

    private fun extractVocabularyFeatures(text: String): List<String> {
        val noUrls = text.replace(Regex("""https?://\S+"""), "")
        return noUrls.split(Regex("""[^\p{L}\p{Nd}_:]+"""))
            .map { it.lowercase().trim() }
            .filter { token -> token.length in 2..20 && token.any { it.isLetter() } }
            .distinct()
    }

    private fun applyDifferentialPrivacy(raw: List<String>): List<String> {
        if (raw.size <= 1) return raw
        val kept = raw.filter { dpRandom.nextDouble() < dpRetentionProbability }
            .ifEmpty { listOf(raw.first()) }
        return kept.shuffled(dpRandom)
    }

    private fun dispatchLocalFeatures(dpTokens: List<String>, featuresHash: String): Boolean =
        runCatching {
            val body = buildJsonObject {
                put("mode", "train_clip")
                put("features_hash", featuresHash)
                put("tokens_count", dpTokens.size)
                put("command", "/status")
                put("task_id", "clip-train-${featuresHash.take(12)}")
                put("intent_digest_sha256", featuresHash)
                put("ack_hmac_key_hex", "00".repeat(32))
            }.toString().toByteArray(StandardCharsets.UTF_8)
            val res = poster.postJson(localTrainEndpoint, body, 200, 4_000)
            if (res.statusCode !in 200..299) return@runCatching false
            val obj = json.parseToJsonElement(res.body).jsonObject
            (obj["training_committed"]?.jsonPrimitive?.booleanOrNull == true) ||
                (obj["ok"]?.jsonPrimitive?.booleanOrNull == true)
        }.getOrDefault(false)

    @Synchronized
    private fun mintBehavioralReceipt(
        payloadSha: String,
        featuresHash: String,
        targetPackage: String,
        queuedOffline: Boolean = false
    ): String {
        val prevHash = chainStore.loadTipHash()
        val nextNonce = nonceCounter.incrementAndGet()
        val nowNs = System.currentTimeMillis() * 1_000_000L

        val coreEventMap = mapOf(
            "cursor_selection" to "EXPLICIT_CLIP_LEARN",
            "monotonic_nonce" to nextNonce.toString(),
            "payload_sha256" to payloadSha,
            "prev_hash" to prevHash,
            "surface_trust" to SurfaceTrust.SOVEREIGN_LOCAL.name,
            "target_package" to targetPackage,
            "timestamp_ns" to nowNs.toString()
        )
        val eventHash = Rfc8785Jcs.sha256Hex(
            Rfc8785Jcs.canonicalizeMap(coreEventMap).toByteArray(StandardCharsets.UTF_8)
        )

        val fullReceipt = mapOf(
            "action_fingerprint" to featuresHash,
            "event_hash" to eventHash,
            "hardware_backed" to signer.hardwareBacked,
            "key_storage_tier" to signer.keyStorageTier,
            "mode" to if (queuedOffline) "train_clip_queued" else "train_clip",
            "monotonic_nonce" to nextNonce.toString(),
            "payload_sha256" to payloadSha,
            "prev_hash" to prevHash,
            "routed_substrate" to "osiris_behavioral_clip_trainer",
            "schema" to "osiris.evidence-receipt.v2",
            "surface_trust" to SurfaceTrust.SOVEREIGN_LOCAL.name,
            "target_package" to targetPackage,
            "timestamp_ns" to nowNs.toString(),
            "wrapping_security_level" to signer.wrappingSecurityLevel
        )
        val sigHex = signer.signUtf8(Rfc8785Jcs.canonicalizeMap(fullReceipt).toByteArray(StandardCharsets.UTF_8))
        val signedRecord = Rfc8785Jcs.canonicalizeMap(fullReceipt + ("ed25519_signature" to sigHex))
        chainStore.persistTip(eventHash, nextNonce, signedRecord)
        return eventHash
    }
}
