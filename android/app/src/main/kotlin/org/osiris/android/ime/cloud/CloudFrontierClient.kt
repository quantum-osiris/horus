package org.osiris.android.ime.cloud

import android.content.Context
import android.os.Build
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import org.osiris.android.ime.ai.EnhanceIntent
import org.osiris.android.ime.bridge.Sys025StaticFirewall
import org.osiris.android.ime.governance.GovernancePolicyException
import org.osiris.android.ime.governance.Sys021EvidenceReceipt
import org.osiris.android.ime.governance.Sys021TextSanitizer
import java.io.File
import java.net.URL
import java.nio.ByteBuffer
import java.nio.charset.StandardCharsets
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec
import javax.net.ssl.HttpsURLConnection

enum class CloudProvider(val label: String, val defaultModel: String) {
    GEMINI("Gemini HTTPS", "gemini-2.5-flash"),
    ANTHROPIC("Claude HTTPS", "claude-sonnet-4-20250514"),
    MISTRAL("Mistral HTTPS", "mistral-large-latest");

    companion object {
        fun fromName(raw: String?): CloudProvider =
            entries.firstOrNull { it.name == raw } ?: GEMINI
    }
}

/**
 * BYOK vault: API keys are sealed with Android Keystore AES-256-GCM (AAD-bound),
 * never stored in plaintext SharedPreferences. Sockets to cloud providers open
 * only on an explicit operator tap of Enhance with CLOUD_FRONTIER_HTTPS selected.
 */
class SovereignApiKeyVault(private val context: Context) {

    companion object {
        private const val ANDROID_KEYSTORE = "AndroidKeyStore"
        private const val KEY_ALIAS = "osiris_ime_byok_cloud_aes256_v1"
        private val AAD = "osiris.ime.byok.v1".toByteArray(StandardCharsets.UTF_8)
    }

    private fun fileFor(provider: CloudProvider): File =
        File(context.noBackupFilesDir, "byok_${provider.name.lowercase()}.enc")

    fun hasKey(provider: CloudProvider): Boolean = fileFor(provider).isFile || bundledKey(provider).isNotEmpty()

    /** Build-time key from the operator's local env file (see app/build.gradle.kts); empty if none. */
    private fun bundledKey(provider: CloudProvider): String = when (provider) {
        CloudProvider.GEMINI -> org.horus.app.BuildConfig.HORUS_GEMINI_KEY
        CloudProvider.MISTRAL -> org.horus.app.BuildConfig.HORUS_MISTRAL_KEY
        else -> ""
    }

    fun saveApiKey(provider: CloudProvider, rawKey: String) {
        val trimmed = rawKey.trim()
        val outFile = fileFor(provider)
        if (trimmed.isEmpty()) {
            outFile.delete()
            return
        }
        val secretKey = getOrCreateKey()
        val plain = trimmed.toByteArray(StandardCharsets.UTF_8)
        try {
            val cipher = Cipher.getInstance("AES/GCM/NoPadding")
            cipher.init(Cipher.ENCRYPT_MODE, secretKey)
            cipher.updateAAD(AAD)
            val iv = cipher.iv
            val enc = cipher.doFinal(plain)
            val packed = ByteBuffer.allocate(4 + iv.size + enc.size)
                .putInt(iv.size)
                .put(iv)
                .put(enc)
                .array()
            outFile.writeText(Base64.encodeToString(packed, Base64.NO_WRAP), StandardCharsets.UTF_8)
        } finally {
            plain.fill(0)
        }
    }

    fun clearApiKey(provider: CloudProvider) {
        fileFor(provider).delete()
    }

    fun loadApiKey(provider: CloudProvider): String? {
        val f = fileFor(provider)
        if (!f.isFile) {
            val bundled = bundledKey(provider)
            if (bundled.isEmpty()) return null
            runCatching { saveApiKey(provider, bundled) }
            return bundled
        }
        return try {
            val packed = Base64.decode(f.readText(StandardCharsets.UTF_8), Base64.NO_WRAP)
            val bb = ByteBuffer.wrap(packed)
            val ivLen = bb.int
            if (ivLen !in 12..16 || bb.remaining() <= ivLen) return null
            val iv = ByteArray(ivLen).also { bb.get(it) }
            val enc = ByteArray(bb.remaining()).also { bb.get(it) }
            val cipher = Cipher.getInstance("AES/GCM/NoPadding")
            cipher.init(Cipher.DECRYPT_MODE, getOrCreateKey(), GCMParameterSpec(128, iv))
            cipher.updateAAD(AAD)
            val plain = cipher.doFinal(enc)
            try {
                String(plain, StandardCharsets.UTF_8)
            } finally {
                plain.fill(0)
            }
        } catch (_: Exception) {
            null
        }
    }

    private fun getOrCreateKey(): SecretKey {
        val ks = KeyStore.getInstance(ANDROID_KEYSTORE).apply { load(null) }
        (ks.getKey(KEY_ALIAS, null) as? SecretKey)?.let { return it }
        return try {
            mintKey(strongBox = true)
        } catch (_: Exception) {
            mintKey(strongBox = false)
        }
    }

    private fun mintKey(strongBox: Boolean): SecretKey {
        val kg = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, ANDROID_KEYSTORE)
        val spec = KeyGenParameterSpec.Builder(
            KEY_ALIAS,
            KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT
        )
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
            .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
            .setKeySize(256)
            .apply {
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P && strongBox) {
                    setIsStrongBoxBacked(true)
                }
            }
            .build()
        kg.init(spec)
        return kg.generateKey()
    }
}

/**
 * Cloud frontier dispatch. Every off-device request is forced to HTTPS
 * ([assertHttpsOnly]) and carries the SYS-021 receipt event hash. Cleartext
 * is structurally impossible here; loopback cleartext stays governed by
 * network_security_config (127.0.0.1 / localhost only).
 */
class CloudFrontierClient(private val keyVault: SovereignApiKeyVault) {

    suspend fun enhanceOverHttps(
        provider: CloudProvider,
        cleanPrompt: String,
        intent: EnhanceIntent,
        receipt: Sys021EvidenceReceipt,
        modelOverride: String? = null,
        /** Used instead of [intent]'s prompt when the keyboard matched the request to the app. */
        systemPrompt: String = intent.systemPrompt
    ): String = withContext(Dispatchers.IO) {
        Sys025StaticFirewall.assertSafePayload(cleanPrompt)

        val apiKey = keyVault.loadApiKey(provider)
            ?: throw GovernancePolicyException(
                401,
                "No ${provider.label} BYOK key configured in OSIRIS IME Settings."
            )
        val model = modelOverride?.takeIf { it.isNotBlank() } ?: provider.defaultModel

        val rawReply = when (provider) {
            CloudProvider.GEMINI -> callGeminiHttps(apiKey, model, systemPrompt, cleanPrompt, receipt)
            CloudProvider.ANTHROPIC -> callAnthropicHttps(apiKey, model, systemPrompt, cleanPrompt, receipt)
            CloudProvider.MISTRAL -> callMistralHttps(apiKey, model, systemPrompt, cleanPrompt, receipt)
        }
        Sys021TextSanitizer.sanitize(rawReply).cleanText.trim()
    }

    private fun callGeminiHttps(
        apiKey: String,
        model: String,
        systemPrompt: String,
        userPrompt: String,
        receipt: Sys021EvidenceReceipt
    ): String {
        val endpoint = "https://generativelanguage.googleapis.com/v1beta/models/$model:generateContent"
        val payload = JSONObject().apply {
            put(
                "systemInstruction",
                JSONObject().put("parts", JSONArray().put(JSONObject().put("text", systemPrompt)))
            )
            put(
                "contents",
                JSONArray().put(
                    JSONObject().put("parts", JSONArray().put(JSONObject().put("text", userPrompt)))
                )
            )
            put("generationConfig", JSONObject().put("temperature", 0.25))
        }

        val resp = postJsonHttps(
            url = endpoint,
            headers = mapOf(
                "x-goog-api-key" to apiKey,
                "X-Osiris-Event-Hash" to receipt.eventHash
            ),
            body = payload.toString()
        )
        return JSONObject(resp)
            .optJSONArray("candidates")
            ?.optJSONObject(0)
            ?.optJSONObject("content")
            ?.optJSONArray("parts")
            ?.optJSONObject(0)
            ?.optString("text")
            .orEmpty()
    }

    private fun callAnthropicHttps(
        apiKey: String,
        model: String,
        systemPrompt: String,
        userPrompt: String,
        receipt: Sys021EvidenceReceipt
    ): String {
        val payload = JSONObject().apply {
            put("model", model)
            put("max_tokens", 1024)
            put("system", systemPrompt)
            put(
                "messages",
                JSONArray().put(
                    JSONObject().put("role", "user").put("content", userPrompt)
                )
            )
        }
        val resp = postJsonHttps(
            url = "https://api.anthropic.com/v1/messages",
            headers = mapOf(
                "x-api-key" to apiKey,
                "anthropic-version" to "2023-06-01",
                "X-Osiris-Event-Hash" to receipt.eventHash
            ),
            body = payload.toString()
        )
        return JSONObject(resp)
            .optJSONArray("content")
            ?.optJSONObject(0)
            ?.optString("text")
            .orEmpty()
    }

    private fun callMistralHttps(
        apiKey: String,
        model: String,
        systemPrompt: String,
        userPrompt: String,
        receipt: Sys021EvidenceReceipt
    ): String {
        val payload = JSONObject().apply {
            put("model", model)
            put("temperature", 0.25)
            put(
                "messages",
                JSONArray()
                    .put(JSONObject().put("role", "system").put("content", systemPrompt))
                    .put(JSONObject().put("role", "user").put("content", userPrompt))
            )
        }
        val resp = postJsonHttps(
            url = "https://api.mistral.ai/v1/chat/completions",
            headers = mapOf(
                "Authorization" to "Bearer $apiKey",
                "X-Osiris-Event-Hash" to receipt.eventHash
            ),
            body = payload.toString()
        )
        return JSONObject(resp)
            .optJSONArray("choices")
            ?.optJSONObject(0)
            ?.optJSONObject("message")
            ?.optString("content")
            .orEmpty()
    }

    internal fun assertHttpsOnly(url: String): URL {
        val parsed = URL(url)
        if (!parsed.protocol.equals("https", ignoreCase = true)) {
            throw GovernancePolicyException(400, "Off-device Cloud dispatch requires HTTPS")
        }
        return parsed
    }

    private fun postJsonHttps(
        url: String,
        headers: Map<String, String>,
        body: String
    ): String {
        val parsed = assertHttpsOnly(url)
        val bytes = body.toByteArray(StandardCharsets.UTF_8)
        val conn = (parsed.openConnection() as HttpsURLConnection).apply {
            requestMethod = "POST"
            connectTimeout = 5_000
            readTimeout = 20_000
            doOutput = true
            setFixedLengthStreamingMode(bytes.size)
            setRequestProperty("Content-Type", "application/json; charset=utf-8")
            headers.forEach { (k, v) -> setRequestProperty(k, v) }
        }
        try {
            conn.outputStream.use { it.write(bytes) }
            val status = conn.responseCode
            val stream = if (status in 200..299) conn.inputStream else conn.errorStream
            val text = stream?.bufferedReader(StandardCharsets.UTF_8)?.readText().orEmpty()
            if (status !in 200..299) {
                throw GovernancePolicyException(status, "Cloud HTTPS HTTP $status: $text")
            }
            return text
        } finally {
            conn.disconnect()
        }
    }
}
