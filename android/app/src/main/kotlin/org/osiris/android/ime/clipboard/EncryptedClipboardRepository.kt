package org.osiris.android.ime.clipboard

import android.content.ClipDescription
import android.content.ClipboardManager
import android.content.Context
import android.os.Build
import android.os.PersistableBundle
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyInfo
import android.security.keystore.KeyProperties
import android.util.Base64
import androidx.datastore.core.DataStore
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.booleanPreferencesKey
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.emptyPreferences
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.datastore.preferences.preferencesDataStore
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.catch
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import org.json.JSONArray
import org.json.JSONObject
import org.osiris.android.ime.governance.Sys021TextSanitizer
import org.osiris.android.ime.privacy.PrivacyDecision
import java.io.IOException
import java.nio.ByteBuffer
import java.nio.charset.StandardCharsets
import java.security.KeyStore
import java.util.UUID
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.SecretKeyFactory
import javax.crypto.spec.GCMParameterSpec

val Context.osirisClipboardDataStore: DataStore<Preferences> by preferencesDataStore(
    name = "osiris_ime_encrypted_clipboard_v1"
)

data class ClipboardItem(
    val id: String,
    val text: String,
    val label: String? = null,
    val createdAtEpochMs: Long,
    val pinned: Boolean
)

data class ClipboardDrawerState(
    val optInEnabled: Boolean = false,
    val strictZeroOnEveryFieldExit: Boolean = false,
    val keystoreTierLabel: String = "UNINITIALIZED",
    val ephemeralItems: List<ClipboardItem> = emptyList(),
    val pinnedSnippets: List<ClipboardItem> = emptyList(),
    val statusBanner: String? = null
)

class EncryptedClipboardRepository(
    private val appContext: Context,
    private val dataStore: DataStore<Preferences>,
    private val scope: CoroutineScope
) {
    companion object {
        private const val ANDROID_KEYSTORE = "AndroidKeyStore"
        private const val KEY_ALIAS = "osiris_ime_clipboard_aes256_v1"
        private val AAD_BYTES =
            "osiris.ime.pinned-snippets.v1".toByteArray(StandardCharsets.UTF_8)

        private const val MAX_EPHEMERAL_ITEMS = 6
        private const val MAX_PINNED_ITEMS = 24
        private const val MAX_ITEM_CHARS = 4_096
        private const val EPHEMERAL_TTL_MS = 15 * 60 * 1_000L
        private const val EXTRA_IS_SENSITIVE_KEY = "android.content.extra.IS_SENSITIVE"

        fun isClipDescriptionSensitive(description: ClipDescription?): Boolean {
            if (description == null) return false
            val extras: PersistableBundle = description.extras ?: return false
            val key = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                ClipDescription.EXTRA_IS_SENSITIVE
            } else {
                EXTRA_IS_SENSITIVE_KEY
            }
            return extras.getBoolean(key, false)
        }
    }

    private object Keys {
        val OPT_IN_ENABLED = booleanPreferencesKey("clipboard_opt_in_enabled")
        val STRICT_FIELD_EXIT_PURGE = booleanPreferencesKey("strict_zero_on_field_exit")
        val ENCRYPTED_PINS_BLOB = stringPreferencesKey("encrypted_pinned_snippets_b64")
    }

    private val ephemeralLock = Any()
    private val ephemeralBuffer = ArrayDeque<ClipboardItem>()

    private val _state = MutableStateFlow(ClipboardDrawerState())
    val state: StateFlow<ClipboardDrawerState> = _state.asStateFlow()

    init {
        scope.launch {
            dataStore.data
                .catch { e -> if (e is IOException) emit(emptyPreferences()) else throw e }
                .collect { prefs ->
                    val optedIn = prefs[Keys.OPT_IN_ENABLED] ?: false
                    val strictExit = prefs[Keys.STRICT_FIELD_EXIT_PURGE] ?: false
                    val blob = prefs[Keys.ENCRYPTED_PINS_BLOB]

                    val (tier, pins) = if (optedIn) {
                        val key = getOrCreateAesKey()
                        val detectedTier = inspectKeySecurityLevel(key)
                        val decodedPins = if (!blob.isNullOrBlank()) {
                            decryptPinnedList(key, blob)
                        } else {
                            emptyList()
                        }
                        detectedTier to decodedPins
                    } else {
                        purgeVolatileEphemeral(null)
                        "LOCKED" to emptyList()
                    }

                    _state.update { cur ->
                        cur.copy(
                            optInEnabled = optedIn,
                            strictZeroOnEveryFieldExit = strictExit,
                            keystoreTierLabel = tier,
                            pinnedSnippets = pins,
                            ephemeralItems = snapshotValidEphemeral()
                        )
                    }
                }
        }
    }

    suspend fun setOptInEnabled(enabled: Boolean) {
        if (!enabled) {
            purgeVolatileEphemeral(null)
        }
        dataStore.edit { prefs ->
            prefs[Keys.OPT_IN_ENABLED] = enabled
            if (enabled && prefs[Keys.ENCRYPTED_PINS_BLOB].isNullOrBlank()) {
                val now = System.currentTimeMillis()
                val starterPins = listOf(
                    ClipboardItem(
                        id = UUID.randomUUID().toString(),
                        label = "OSIRIS Claims",
                        text = "/legit list",
                        createdAtEpochMs = now,
                        pinned = true
                    ),
                    ClipboardItem(
                        id = UUID.randomUUID().toString(),
                        label = "OSIRIS Status",
                        text = "/status",
                        createdAtEpochMs = now,
                        pinned = true
                    ),
                    ClipboardItem(
                        id = UUID.randomUUID().toString(),
                        label = "Framework Tag",
                        text = "dna::}{::lang",
                        createdAtEpochMs = now,
                        pinned = true
                    )
                )
                val key = getOrCreateAesKey()
                prefs[Keys.ENCRYPTED_PINS_BLOB] = encryptPinnedList(key, starterPins)
            }
        }
    }

    suspend fun setStrictZeroOnEveryFieldExit(strict: Boolean) {
        dataStore.edit { it[Keys.STRICT_FIELD_EXIT_PURGE] = strict }
    }

    fun captureCurrentSystemClipExplicit(privacyDecision: PrivacyDecision) {
        if (privacyDecision.bypass) {
            purgeVolatileEphemeral("Blocked: sensitive field bypass active.")
            return
        }
        if (!_state.value.optInEnabled) return

        val cm = appContext.getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager
            ?: return
        if (!cm.hasPrimaryClip()) {
            _state.update { it.copy(statusBanner = "System clipboard is empty.") }
            return
        }

        val primaryClip = cm.primaryClip ?: return

        if (isClipDescriptionSensitive(primaryClip.description)) {
            _state.update {
                it.copy(statusBanner = "Skipped sensitive clipboard item (EXTRA_IS_SENSITIVE).")
            }
            return
        }

        val rawText = primaryClip.getItemAt(0)
            ?.coerceToText(appContext)
            ?.toString()
            .orEmpty()
        val sanitized = Sys021TextSanitizer.sanitize(rawText).cleanText
            .trim()
            .take(MAX_ITEM_CHARS)

        if (sanitized.isEmpty()) {
            _state.update { it.copy(statusBanner = "No plain-text content in current clip.") }
            return
        }

        if (_state.value.pinnedSnippets.any { it.text == sanitized }) {
            _state.update { it.copy(statusBanner = null, ephemeralItems = snapshotValidEphemeral()) }
            return
        }

        synchronized(ephemeralLock) {
            ephemeralBuffer.removeAll { it.text == sanitized }
            ephemeralBuffer.addFirst(
                ClipboardItem(
                    id = UUID.randomUUID().toString(),
                    text = sanitized,
                    createdAtEpochMs = System.currentTimeMillis(),
                    pinned = false
                )
            )
            while (ephemeralBuffer.size > MAX_EPHEMERAL_ITEMS) {
                ephemeralBuffer.removeLast()
            }
        }

        _state.update {
            it.copy(
                ephemeralItems = snapshotValidEphemeral(),
                statusBanner = null
            )
        }
    }

    suspend fun addOrPinSnippet(rawText: String, rawLabel: String? = null) {
        if (!_state.value.optInEnabled) return
        val cleanText = Sys021TextSanitizer.sanitize(rawText).cleanText.trim().take(MAX_ITEM_CHARS)
        if (cleanText.isEmpty()) return
        val cleanLabel = rawLabel?.let { Sys021TextSanitizer.sanitize(it).cleanText.trim().take(32) }
            ?.takeIf { it.isNotEmpty() }

        synchronized(ephemeralLock) {
            ephemeralBuffer.removeAll { it.text == cleanText }
        }

        val currentPins = loadCurrentPins()
            .filterNot { it.text == cleanText }
            .toMutableList()

        currentPins.add(
            0,
            ClipboardItem(
                id = UUID.randomUUID().toString(),
                text = cleanText,
                label = cleanLabel,
                createdAtEpochMs = System.currentTimeMillis(),
                pinned = true
            )
        )
        persistPins(currentPins.take(MAX_PINNED_ITEMS))
        _state.update { it.copy(ephemeralItems = snapshotValidEphemeral(), statusBanner = null) }
    }

    suspend fun unpinOrDeleteItem(item: ClipboardItem) {
        if (item.pinned) {
            val updated = loadCurrentPins().filterNot { it.id == item.id }
            persistPins(updated)
        } else {
            synchronized(ephemeralLock) {
                ephemeralBuffer.removeAll { it.id == item.id }
            }
            _state.update { it.copy(ephemeralItems = snapshotValidEphemeral()) }
        }
    }

    fun onFieldTransitionOrLockout(
        enteringSensitiveBypass: Boolean,
        isFinishingInput: Boolean = false
    ) {
        if (enteringSensitiveBypass ||
            (isFinishingInput && _state.value.strictZeroOnEveryFieldExit)
        ) {
            purgeVolatileEphemeral(null)
        } else {
            _state.update { it.copy(ephemeralItems = snapshotValidEphemeral(), statusBanner = null) }
        }
    }

    fun purgeVolatileEphemeral(banner: String? = null) {
        synchronized(ephemeralLock) {
            ephemeralBuffer.clear()
        }
        _state.update {
            it.copy(
                ephemeralItems = emptyList(),
                statusBanner = banner
            )
        }
    }

    private fun snapshotValidEphemeral(): List<ClipboardItem> {
        val cutoff = System.currentTimeMillis() - EPHEMERAL_TTL_MS
        synchronized(ephemeralLock) {
            ephemeralBuffer.removeAll { it.createdAtEpochMs < cutoff }
            return ephemeralBuffer.toList()
        }
    }

    private suspend fun loadCurrentPins(): List<ClipboardItem> {
        val prefs = dataStore.data.first()
        val blob = prefs[Keys.ENCRYPTED_PINS_BLOB] ?: return emptyList()
        return decryptPinnedList(getOrCreateAesKey(), blob)
    }

    private suspend fun persistPins(items: List<ClipboardItem>) {
        val key = getOrCreateAesKey()
        val encryptedBlob = encryptPinnedList(key, items)
        dataStore.edit { it[Keys.ENCRYPTED_PINS_BLOB] = encryptedBlob }
    }

    private fun getOrCreateAesKey(): SecretKey {
        val ks = KeyStore.getInstance(ANDROID_KEYSTORE).apply { load(null) }
        (ks.getKey(KEY_ALIAS, null) as? SecretKey)?.let { return it }

        return try {
            mintAesKey(requestStrongBox = true)
        } catch (_: Exception) {
            mintAesKey(requestStrongBox = false)
        }
    }

    private fun mintAesKey(requestStrongBox: Boolean): SecretKey {
        val kg = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, ANDROID_KEYSTORE)
        val specBuilder = KeyGenParameterSpec.Builder(
            KEY_ALIAS,
            KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT
        )
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
            .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
            .setKeySize(256)

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P && requestStrongBox) {
            specBuilder.setIsStrongBoxBacked(true)
        }
        kg.init(specBuilder.build())
        return kg.generateKey()
    }

    private fun inspectKeySecurityLevel(secretKey: SecretKey): String {
        return try {
            val factory = SecretKeyFactory.getInstance(secretKey.algorithm, ANDROID_KEYSTORE)
            val info = factory.getKeySpec(secretKey, KeyInfo::class.java) as KeyInfo
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                when (info.securityLevel) {
                    KeyProperties.SECURITY_LEVEL_STRONGBOX -> "STRONGBOX AES-256-GCM"
                    KeyProperties.SECURITY_LEVEL_TRUSTED_ENVIRONMENT -> "TEE AES-256-GCM"
                    else -> "SOFTWARE AES-256-GCM"
                }
            } else {
                @Suppress("DEPRECATION")
                if (info.isInsideSecureHardware) "TEE AES-256-GCM" else "SOFTWARE AES-256-GCM"
            }
        } catch (_: Exception) {
            "SOFTWARE AES-256-GCM"
        }
    }

    private fun encryptPinnedList(key: SecretKey, items: List<ClipboardItem>): String {
        val arr = JSONArray()
        items.forEach { item ->
            arr.put(
                JSONObject().apply {
                    put("id", item.id)
                    put("text", item.text)
                    if (item.label != null) put("label", item.label)
                    put("ts", item.createdAtEpochMs)
                }
            )
        }
        val plainBytes = arr.toString().toByteArray(StandardCharsets.UTF_8)
        return try {
            val cipher = Cipher.getInstance("AES/GCM/NoPadding")
            cipher.init(Cipher.ENCRYPT_MODE, key)
            cipher.updateAAD(AAD_BYTES)
            val iv = cipher.iv
            val cipherBytes = cipher.doFinal(plainBytes)

            val packed = ByteBuffer.allocate(4 + iv.size + cipherBytes.size)
                .putInt(iv.size)
                .put(iv)
                .put(cipherBytes)
                .array()
            Base64.encodeToString(packed, Base64.NO_WRAP)
        } finally {
            plainBytes.fill(0)
        }
    }

    private fun decryptPinnedList(key: SecretKey, base64Blob: String): List<ClipboardItem> {
        return try {
            val packed = Base64.decode(base64Blob, Base64.NO_WRAP)
            val bb = ByteBuffer.wrap(packed)
            val ivLen = bb.int
            if (ivLen !in 12..16 || bb.remaining() <= ivLen) return emptyList()
            val iv = ByteArray(ivLen).also { bb.get(it) }
            val cipherBytes = ByteArray(bb.remaining()).also { bb.get(it) }

            val cipher = Cipher.getInstance("AES/GCM/NoPadding")
            cipher.init(Cipher.DECRYPT_MODE, key, GCMParameterSpec(128, iv))
            cipher.updateAAD(AAD_BYTES)
            val plainBytes = cipher.doFinal(cipherBytes)

            try {
                val arr = JSONArray(String(plainBytes, StandardCharsets.UTF_8))
                buildList {
                    for (i in 0 until arr.length()) {
                        val obj = arr.getJSONObject(i)
                        val clean = Sys021TextSanitizer.sanitize(obj.optString("text")).cleanText
                        if (clean.isNotEmpty()) {
                            add(
                                ClipboardItem(
                                    id = obj.optString("id", UUID.randomUUID().toString()),
                                    text = clean,
                                    label = obj.optString("label").takeIf { it.isNotBlank() },
                                    createdAtEpochMs = obj.optLong("ts", 0L),
                                    pinned = true
                                )
                            )
                        }
                    }
                }
            } finally {
                plainBytes.fill(0)
            }
        } catch (_: Exception) {
            emptyList()
        }
    }
}
