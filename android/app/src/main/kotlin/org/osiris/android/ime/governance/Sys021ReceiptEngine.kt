package org.osiris.android.ime.governance

import android.content.Context
import android.os.Build
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyInfo
import android.security.keystore.KeyProperties
import org.bouncycastle.crypto.generators.Ed25519KeyPairGenerator
import org.bouncycastle.crypto.params.Ed25519KeyGenerationParameters
import org.bouncycastle.crypto.params.Ed25519PrivateKeyParameters
import org.bouncycastle.crypto.signers.Ed25519Signer
import org.osiris.android.ime.privacy.SurfaceTrust
import java.io.File
import java.nio.ByteBuffer
import java.nio.charset.StandardCharsets
import java.security.KeyStore
import java.security.MessageDigest
import java.security.SecureRandom
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.SecretKeyFactory
import javax.crypto.spec.GCMParameterSpec

class GovernancePolicyException(val httpStatus: Int, message: String) : Exception(message)

data class SanitizedPayload(
    val cleanText: String,
    val strippedControlCount: Int,
    val mixedScriptHomoglyphFlag: Boolean
)

object Sys021TextSanitizer {

    private fun isTrojanBidi(cp: Int): Boolean =
        (cp in 0x202A..0x202E) || (cp in 0x2066..0x2069)

    private fun isZeroWidth(cp: Int): Boolean =
        (cp in 0x200B..0x200F) || cp == 0xFEFF

    private fun isForbiddenControl(cp: Int): Boolean =
        (cp in 0x00..0x08) || cp == 0x0B || cp == 0x0C || (cp in 0x0E..0x1F) ||
            cp == 0x7F || (cp in 0x80..0x9F)

    /**
     * ACT-08: commit-safe text. In a terminal (PTY) editor, an embedded CR/LF
     * inside commitText() is delivered to the shell as Enter and would EXECUTE
     * the line — so terminal-context commit strips CR/LF in addition to all
     * forbidden control chars (ESC/CSI included). Prose editors keep newlines
     * (a newline there is inert). This is a structural control, not a
     * string-matching filter on command content.
     */
    fun sanitizeForCommit(raw: String, terminalContext: Boolean): String {
        val base = sanitize(raw).cleanText
        return if (terminalContext) {
            base.filter { it != '\n' && it != '\r' }
        } else {
            base
        }
    }

    fun sanitize(raw: String): SanitizedPayload {
        val normalized = raw.replace("\r\n", "\n").replace('\r', '\n')
        val sb = StringBuilder(normalized.length)
        var stripped = 0

        var i = 0
        while (i < normalized.length) {
            val cp = normalized.codePointAt(i)
            val charCount = Character.charCount(cp)
            if (isTrojanBidi(cp) || isZeroWidth(cp) || isForbiddenControl(cp)) {
                stripped++
            } else {
                sb.appendCodePoint(cp)
            }
            i += charCount
        }

        val cleaned = sb.toString()
        return SanitizedPayload(
            cleanText = cleaned,
            strippedControlCount = stripped,
            mixedScriptHomoglyphFlag = hasMixedScriptToken(cleaned)
        )
    }

    private fun hasMixedScriptToken(text: String): Boolean {
        val tokens = text.split(Regex("\\s+"))
        for (token in tokens) {
            var hasLatin = false
            var hasCyrillicOrGreek = false
            var idx = 0
            while (idx < token.length) {
                val cp = token.codePointAt(idx)
                when (Character.UnicodeScript.of(cp)) {
                    Character.UnicodeScript.LATIN -> hasLatin = true
                    Character.UnicodeScript.CYRILLIC,
                    Character.UnicodeScript.GREEK -> hasCyrillicOrGreek = true
                    else -> Unit
                }
                if (hasLatin && hasCyrillicOrGreek) return true
                idx += Character.charCount(cp)
            }
        }
        return false
    }
}

object Rfc8785Jcs {

    fun canonicalize(value: Any?): String = when (value) {
        null -> "null"
        is Boolean -> if (value) "true" else "false"
        is Int, is Long, is Short, is Byte -> value.toString()
        is Double -> formatEcmaNumber(value)
        is Float -> formatEcmaNumber(value.toDouble())
        is String -> encodeString(value)
        is List<*> -> value.joinToString(prefix = "[", postfix = "]", separator = ",") {
            canonicalize(it)
        }
        is Map<*, *> -> {
            val entries = value.entries.map { (k, v) ->
                val keyStr = k as? String
                    ?: throw IllegalArgumentException("RFC 8785 requires String keys")
                keyStr to v
            }
            if (entries.map { it.first }.distinct().size != entries.size) {
                throw IllegalArgumentException("RFC 8785 rejects duplicate object keys")
            }
            entries.sortedWith { a, b -> a.first.compareTo(b.first) }
                .joinToString(prefix = "{", postfix = "}", separator = ",") { (k, v) ->
                    "${encodeString(k)}:${canonicalize(v)}"
                }
        }
        else -> throw IllegalArgumentException("Unsupported JCS type: ${value::class.java.name}")
    }

    private fun formatEcmaNumber(d: Double): String {
        require(d.isFinite()) { "RFC 8785 forbids NaN or Infinity" }
        if (d == 0.0) return "0"
        val asLong = d.toLong()
        if (d == asLong.toDouble()) return asLong.toString()
        return java.math.BigDecimal.valueOf(d).stripTrailingZeros().toPlainString()
    }

    private fun encodeString(s: String): String {
        val sb = StringBuilder(s.length + 8)
        sb.append('"')
        for (ch in s) {
            when (ch) {
                '"' -> sb.append("\\\"")
                '\\' -> sb.append("\\\\")
                '\b' -> sb.append("\\b")
                '\u000C' -> sb.append("\\f")
                '\n' -> sb.append("\\n")
                '\r' -> sb.append("\\r")
                '\t' -> sb.append("\\t")
                '\u0085', '\u2028', '\u2029' -> sb.append("\\u%04x".format(ch.code))
                else -> if (ch.code < 0x20) {
                    sb.append("\\u%04x".format(ch.code))
                } else {
                    sb.append(ch)
                }
            }
        }
        sb.append('"')
        return sb.toString()
    }

    fun sha256Hex(utf8Text: String): String =
        sha256Hex(utf8Text.toByteArray(StandardCharsets.UTF_8))

    fun sha256Hex(bytes: ByteArray): String =
        MessageDigest.getInstance("SHA-256")
            .digest(bytes)
            .joinToString("") { "%02x".format(it) }
}

data class KeystoreAttestationInfo(
    val wrappingKeySecurityLevel: String,
    val signingKeyStorageTier: String = "APP_PRIVATE_SOFTWARE_ED25519",
    val hardwareBackedSigningKey: Boolean = false,
    val publicKeyHex: String
)

class SovereignEd25519Vault(private val context: Context) {

    companion object {
        private const val ANDROID_KEYSTORE = "AndroidKeyStore"
        private const val WRAP_KEY_ALIAS = "osiris_ime_ed25519_wrap_v1"
        private const val VAULT_FILENAME = "osiris_ed25519_seed.wrapped"
    }

    private var cachedPrivateKey: Ed25519PrivateKeyParameters? = null
    private var cachedWrapSecurityLevel: String = "SOFTWARE"

    @Synchronized
    fun ensureInitialized(): KeystoreAttestationInfo {
        val priv = cachedPrivateKey ?: loadOrGenerateWrappedSeed().also { cachedPrivateKey = it }
        val pubHex = priv.generatePublicKey().encoded.joinToString("") { "%02x".format(it) }
        return KeystoreAttestationInfo(
            wrappingKeySecurityLevel = cachedWrapSecurityLevel,
            signingKeyStorageTier = "APP_PRIVATE_SOFTWARE_ED25519",
            hardwareBackedSigningKey = false,
            publicKeyHex = pubHex
        )
    }

    @Synchronized
    fun signUtf8(canonicalJcs: String): String {
        val priv = cachedPrivateKey ?: loadOrGenerateWrappedSeed().also { cachedPrivateKey = it }
        val bytes = canonicalJcs.toByteArray(StandardCharsets.UTF_8)
        val signer = Ed25519Signer()
        signer.init(true, priv)
        signer.update(bytes, 0, bytes.size)
        return signer.generateSignature().joinToString("") { "%02x".format(it) }
    }

    @Synchronized
    fun zeroMemoryCache() {
        cachedPrivateKey = null
    }

    private fun loadOrGenerateWrappedSeed(): Ed25519PrivateKeyParameters {
        val wrapKey = getOrCreateWrappingSecretKey()
        cachedWrapSecurityLevel = inspectWrappingSecurityLevel(wrapKey)

        val vaultFile = File(context.noBackupFilesDir, VAULT_FILENAME)
        if (vaultFile.exists()) {
            val blob = vaultFile.readBytes()
            val bb = ByteBuffer.wrap(blob)
            val ivLen = bb.int
            val iv = ByteArray(ivLen).also { bb.get(it) }
            val cipherBytes = ByteArray(bb.remaining()).also { bb.get(it) }

            val cipher = Cipher.getInstance("AES/GCM/NoPadding")
            cipher.init(Cipher.DECRYPT_MODE, wrapKey, GCMParameterSpec(128, iv))
            val seed = cipher.doFinal(cipherBytes)
            return try {
                Ed25519PrivateKeyParameters(seed, 0)
            } finally {
                seed.fill(0)
            }
        }

        val gen = Ed25519KeyPairGenerator()
        gen.init(Ed25519KeyGenerationParameters(SecureRandom()))
        val pair = gen.generateKeyPair()
        val priv = pair.private as Ed25519PrivateKeyParameters
        val rawSeed = priv.encoded

        try {
            val cipher = Cipher.getInstance("AES/GCM/NoPadding")
            cipher.init(Cipher.ENCRYPT_MODE, wrapKey)
            val iv = cipher.iv
            val encrypted = cipher.doFinal(rawSeed)

            val out = ByteBuffer.allocate(4 + iv.size + encrypted.size)
                .putInt(iv.size)
                .put(iv)
                .put(encrypted)
                .array()
            vaultFile.writeBytes(out)
        } finally {
            rawSeed.fill(0)
        }
        return priv
    }

    private fun getOrCreateWrappingSecretKey(): SecretKey {
        val ks = KeyStore.getInstance(ANDROID_KEYSTORE).apply { load(null) }
        (ks.getKey(WRAP_KEY_ALIAS, null) as? SecretKey)?.let { return it }

        return try {
            generateAesGcmKey(requestStrongBox = true)
        } catch (_: Exception) {
            generateAesGcmKey(requestStrongBox = false)
        }
    }

    private fun generateAesGcmKey(requestStrongBox: Boolean): SecretKey {
        val kg = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, ANDROID_KEYSTORE)
        val builder = KeyGenParameterSpec.Builder(
            WRAP_KEY_ALIAS,
            KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT
        )
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
            .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
            .setKeySize(256)

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P && requestStrongBox) {
            builder.setIsStrongBoxBacked(true)
        }
        kg.init(builder.build())
        return kg.generateKey()
    }

    private fun inspectWrappingSecurityLevel(secretKey: SecretKey): String {
        return try {
            val factory = SecretKeyFactory.getInstance(secretKey.algorithm, ANDROID_KEYSTORE)
            val keyInfo = factory.getKeySpec(secretKey, KeyInfo::class.java) as KeyInfo
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                when (keyInfo.securityLevel) {
                    KeyProperties.SECURITY_LEVEL_STRONGBOX -> "STRONGBOX"
                    KeyProperties.SECURITY_LEVEL_TRUSTED_ENVIRONMENT -> "TRUSTED_ENVIRONMENT"
                    else -> "SOFTWARE"
                }
            } else {
                @Suppress("DEPRECATION")
                if (keyInfo.isInsideSecureHardware) "TRUSTED_ENVIRONMENT" else "SOFTWARE"
            }
        } catch (_: Exception) {
            "SOFTWARE"
        }
    }
}

data class Sys021EvidenceReceipt(
    val schema: String = "osiris.evidence-receipt.v2",
    val prevHash: String,
    val eventHash: String,
    val timestampNs: String,
    val monotonicNonce: String,
    val surfaceTrust: String,
    val targetPackage: String,
    val cursorSelection: String,
    val mode: String,
    val payloadSha256: String,
    val signatureEd25519Hex: String,
    val signerPubKeyHex: String,
    val keyStorageTier: String,
    val hardwareBacked: Boolean,
    val canonicalJcsRecord: String
)

class Sys021ReceiptLedger(
    context: Context,
    private val vault: SovereignEd25519Vault
) {
    private val ledgerFile = File(context.noBackupFilesDir, "ime_receipt_ledger.jsonl")
    private val tipStateFile = File(context.noBackupFilesDir, "ime_receipt_tip.state")

    companion object {
        private val GENESIS_HASH = "0".repeat(64)
    }

    @Synchronized
    fun mintReceipt(
        surfaceTrust: SurfaceTrust,
        externalSurfaceLabel: String? = null,
        targetPackage: String,
        selectionStart: Int,
        selectionEnd: Int,
        mode: String,
        mutatesGovernance: Boolean = false,
        sanitizedPayloadText: String,
        requestedNonceOverride: Long? = null
    ): Sys021EvidenceReceipt {
        val trustLabel = externalSurfaceLabel ?: surfaceTrust.name

        if (trustLabel == "UNTRUSTED_EXTERNAL" && (mode == "advance" || mutatesGovernance)) {
            throw GovernancePolicyException(
                403,
                "FORBIDDEN: UNTRUSTED_EXTERNAL surface cannot invoke mode=$mode or mutate governance"
            )
        }

        val (lastNonce, prevHash) = readTipState()
        val nextNonce = requestedNonceOverride ?: (lastNonce + 1L)
        if (nextNonce <= lastNonce) {
            throw GovernancePolicyException(
                401,
                "NONCE_REPLAY_DETECTED: candidate=$nextNonce <= persisted=$lastNonce"
            )
        }

        val epochMs = System.currentTimeMillis()
        val subMsNs = System.nanoTime() % 1_000_000L
        val timestampNsStr = ((epochMs * 1_000_000L) + subMsNs.coerceAtLeast(0L)).toString()
        val nonceStr = nextNonce.toString()
        val cursorSpan = "$selectionStart:$selectionEnd"
        val payloadSha = Rfc8785Jcs.sha256Hex(sanitizedPayloadText)

        val eventPreimage = mapOf(
            "prev_hash" to prevHash,
            "timestamp_ns" to timestampNsStr,
            "monotonic_nonce" to nonceStr,
            "surface_trust" to trustLabel,
            "target_package" to targetPackage,
            "cursor_selection" to cursorSpan,
            "payload_sha256" to payloadSha
        )
        val eventPreimageJcs = Rfc8785Jcs.canonicalize(eventPreimage)
        val eventHash = Rfc8785Jcs.sha256Hex(eventPreimageJcs)

        val attestation = vault.ensureInitialized()
        val signatureHex = vault.signUtf8(eventPreimageJcs)

        val fullRecordMap = mapOf(
            "schema" to "osiris.evidence-receipt.v2",
            "prev_hash" to prevHash,
            "event_hash" to eventHash,
            "timestamp_ns" to timestampNsStr,
            "monotonic_nonce" to nonceStr,
            "surface_trust" to trustLabel,
            "target_package" to targetPackage,
            "cursor_selection" to cursorSpan,
            "mode" to mode,
            "mutates_governance" to mutatesGovernance,
            "payload_sha256" to payloadSha,
            "signature_ed25519" to signatureHex,
            "signer_pubkey_ed25519" to attestation.publicKeyHex,
            "key_storage_tier" to attestation.signingKeyStorageTier,
            "wrapping_security_level" to attestation.wrappingKeySecurityLevel,
            "hardware_backed" to attestation.hardwareBackedSigningKey
        )
        val canonicalLine = Rfc8785Jcs.canonicalize(fullRecordMap)

        ledgerFile.appendText("$canonicalLine\n", StandardCharsets.UTF_8)
        writeTipState(nextNonce, eventHash)

        return Sys021EvidenceReceipt(
            prevHash = prevHash,
            eventHash = eventHash,
            timestampNs = timestampNsStr,
            monotonicNonce = nonceStr,
            surfaceTrust = trustLabel,
            targetPackage = targetPackage,
            cursorSelection = cursorSpan,
            mode = mode,
            payloadSha256 = payloadSha,
            signatureEd25519Hex = signatureHex,
            signerPubKeyHex = attestation.publicKeyHex,
            keyStorageTier = attestation.signingKeyStorageTier,
            hardwareBacked = attestation.hardwareBackedSigningKey,
            canonicalJcsRecord = canonicalLine
        )
    }

    private fun readTipState(): Pair<Long, String> {
        if (!tipStateFile.exists()) return 0L to GENESIS_HASH
        val parts = tipStateFile.readText(StandardCharsets.UTF_8).trim().split("|")
        if (parts.size != 2) return 0L to GENESIS_HASH
        return (parts[0].toLongOrNull() ?: 0L) to parts[1]
    }

    private fun writeTipState(nonce: Long, eventHash: String) {
        tipStateFile.writeText("$nonce|$eventHash", StandardCharsets.UTF_8)
    }
}
