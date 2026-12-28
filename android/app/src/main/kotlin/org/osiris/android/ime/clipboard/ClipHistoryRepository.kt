package org.osiris.android.ime.clipboard

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.SharedPreferences
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.asCoroutineDispatcher
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import org.osiris.android.ime.governance.Sys021TextSanitizer
import org.osiris.android.ime.prefs.osirisImeSharedPrefs
import java.util.concurrent.Executors

data class ClipHistoryState(
    val paused: Boolean = false,
    val clips: List<SavedClip> = emptyList(),
    /** One line on the last thing that was not saved, or on a problem. */
    val note: String? = null
)

/**
 * Saves what is copied, and counts what is pasted, while HORUS is the phone's keyboard. Android
 * lets the default keyboard read the clipboard and be told when it changes; no other app may do
 * this in the background. Everything stays on the phone.
 *
 * Not saved: clips an app marked sensitive, anything copied while a private field is focused or
 * the shield is on, obvious secrets ([ClipSecretFilter]), pictures and files, and anything copied
 * while saving is paused.
 */
class ClipHistoryRepository(
    private val appContext: Context,
    private val scope: CoroutineScope,
    private val prefs: SharedPreferences = appContext.osirisImeSharedPrefs
) {
    private val worker = Executors.newSingleThreadExecutor { Thread(it, "horus-clip-history") }
    private val dispatcher = worker.asCoroutineDispatcher()

    // Only touched on [dispatcher].
    private var history: ClipHistory? = null
    private var cipher: ClipCipher? = null
    private var store: SqliteClipRowStore? = null

    private val _state = MutableStateFlow(ClipHistoryState(paused = prefs.getBoolean(KEY_PAUSED, false)))
    val state: StateFlow<ClipHistoryState> = _state.asStateFlow()

    /** The clip now on the clipboard, exactly as copied, when it was one that may be saved. */
    @Volatile
    var currentClip: String? = null
        private set

    fun setPaused(paused: Boolean) {
        prefs.edit().putBoolean(KEY_PAUSED, paused).apply()
        currentClip = null
        _state.update { it.copy(paused = paused, note = null) }
    }

    /** Reads the saved clips into memory, for the drawer and for Enhance. */
    fun load() = onHistory { }

    /** Drops the decrypted clips and the key from memory. The file stays; [load] brings them back. */
    fun lock() {
        currentClip = null
        _state.update { it.copy(clips = emptyList()) }
        scope.launch(dispatcher) { forget() }
    }

    private fun forget() {
        history = null
        cipher?.wipe()
        cipher = null
        store?.close()
        store = null
    }

    /**
     * Save the current clipboard, once per copy. Called when Android reports a copy and again when
     * the keyboard opens ([justCopied] false), which catches copies made while it was not running.
     */
    fun captureSystemClip(privateField: Boolean, app: String, justCopied: Boolean) {
        // Nothing says where an older copy came from; leave it for the next ordinary field.
        if (privateField && !justCopied) return
        val cm = appContext.getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager ?: return
        val description = cm.primaryClipDescription ?: return
        val stamp = description.timestamp
        if (stamp != 0L && stamp == prefs.getLong(KEY_LAST_SEEN, 0L)) return
        prefs.edit().putLong(KEY_LAST_SEEN, stamp).apply()
        currentClip = null
        if (_state.value.paused) return
        if (privateField) return note("Not saved: copied while a private field was open.")
        if (EncryptedClipboardRepository.isClipDescriptionSensitive(description)) {
            return note("Not saved: the app marked it as private.")
        }
        val raw = cm.primaryClip?.let(::plainText).orEmpty()
        if (raw.isBlank()) return note("Not saved: only text is kept, not pictures or files.")
        if (raw.length > ClipHistory.MAX_CLIP_CHARS) return note("Not saved: that copy is too long.")
        ClipSecretFilter.reason(raw)?.let { return note("Not saved: it looks like $it.") }
        currentClip = raw
        val clean = Sys021TextSanitizer.sanitize(raw).cleanText.trim()
        val now = System.currentTimeMillis()
        onHistory(clearNote = true) { it.recordCopy(clean, app, now) }
    }

    /** A paste the keyboard made, or one [PasteDetector] recognised. */
    fun recordPaste(text: String, app: String) {
        if (_state.value.paused || ClipSecretFilter.reason(text) != null) return
        val clean = Sys021TextSanitizer.sanitize(text).cleanText.trim()
        val now = System.currentTimeMillis()
        onHistory { it.recordPaste(clean, app, now) }
    }

    fun delete(id: Long) = onHistory { it.delete(id) }

    /** Removes every saved clip and replaces the key they were sealed with. */
    fun clearAll() {
        currentClip = null
        scope.launch(dispatcher) {
            runCatching {
                rows().clear()
                forget()
                ClipDataKey(appContext).create().fill(0)
            }.onSuccess {
                _state.update { it.copy(clips = emptyList(), note = "All saved clips were deleted.") }
            }.onFailure { failed() }
        }
    }

    fun close() {
        lock()
        worker.shutdown()
    }

    private fun note(text: String) = _state.update { it.copy(note = text) }

    private fun failed() = note("The clip history can't be opened right now.")

    private fun onHistory(clearNote: Boolean = false, action: (ClipHistory) -> Unit) {
        scope.launch(dispatcher) {
            runCatching {
                val h = open()
                if (h == null) {
                    note("The saved clips can't be unlocked on this phone. Clear all to start again.")
                    return@launch
                }
                action(h)
                _state.update {
                    it.copy(
                        clips = h.all(),
                        note = if (h.unreadable > 0) {
                            "${h.unreadable} saved clips can't be unlocked. Clear all removes them."
                        } else if (clearNote) {
                            null
                        } else {
                            it.note
                        }
                    )
                }
            }.onFailure { failed() }
        }
    }

    private fun rows(): SqliteClipRowStore = store ?: SqliteClipRowStore(appContext).also { store = it }

    private fun open(): ClipHistory? {
        history?.let { return it }
        val key = ClipDataKey(appContext).loadOrCreate() ?: return null
        val c = ClipCipher(key).also { cipher = it }
        key.fill(0)
        return ClipHistory(rows(), c).also { history = it }
    }

    companion object {
        private const val KEY_PAUSED = "clip_history_paused"
        private const val KEY_LAST_SEEN = "clip_history_last_seen_ms"

        /** Text in the clip. Never opens a file or picture behind a link. */
        internal fun plainText(clip: ClipData): String =
            (0 until clip.itemCount).mapNotNull { clip.getItemAt(it).text?.toString() }
                .filter { it.isNotEmpty() }
                .joinToString("\n")
    }
}
