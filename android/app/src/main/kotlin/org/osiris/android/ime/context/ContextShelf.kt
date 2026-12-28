package org.osiris.android.ime.context

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import org.osiris.android.ime.bridge.Sys025StaticFirewall
import org.osiris.android.ime.clipboard.ClipSecretFilter

/** The "Add" buttons in the ✨ panel. */
enum class ShelfSlot(val label: String) {
    SCREENSHOT("Screenshot"),
    WORK("Repo & HORUS"),
    FILE("File or Drive")
}

data class ShelfEntry(val items: List<ContextItem>, val addedAtMs: Long)

data class ShelfState(
    val entries: Map<ShelfSlot, ShelfEntry> = emptyMap(),
    val loading: Set<ShelfSlot> = emptySet(),
    /** What the last read could not do, in words the operator can act on. */
    val message: String? = null,
    /** Taken off by the operator; not read again by itself until they add it. */
    val off: Set<ShelfSlot> = emptySet()
)

/**
 * What was read for Enhance besides clips: a screenshot's text, a picked file, the open repository
 * and recent HORUS work. In memory only: it is never written down, it expires, and it is dropped
 * when the screen goes off. Being here sends nothing; the send preview lists it first.
 */
class ContextShelf(private val clock: () -> Long = System::currentTimeMillis) {
    private val _state = MutableStateFlow(ShelfState())
    val state: StateFlow<ShelfState> = _state.asStateFlow()

    fun has(slot: ShelfSlot): Boolean = _state.value.entries[slot]?.let(::fresh) == true

    /** What Enhance may offer now. */
    fun items(): List<ContextItem> =
        ShelfSlot.entries.mapNotNull { _state.value.entries[it]?.takeIf(::fresh) }.flatMap { it.items }

    fun loading(slot: ShelfSlot) = _state.update { it.copy(loading = it.loading + slot, off = it.off - slot, message = null) }

    /** Replaces what [slot] holds. With [merge], sources missing from [items] keep what they had. */
    fun put(slot: ShelfSlot, items: List<ContextItem>, merge: Boolean = false, message: String? = null) =
        _state.update { s ->
            if (slot in s.off) return@update s // Taken off while it was still being read.
            val kept = if (!merge) emptyList() else {
                s.entries[slot]?.takeIf(::fresh)?.items.orEmpty().filter { old -> items.none { it.source == old.source } }
            }
            val all = items + kept
            s.copy(
                entries = if (all.isEmpty()) s.entries - slot else s.entries + (slot to ShelfEntry(all, clock())),
                loading = s.loading - slot,
                message = message
            )
        }

    /** The read ended without anything new; what was there stays. */
    fun failed(slot: ShelfSlot, message: String?) =
        _state.update { it.copy(loading = it.loading - slot, message = message) }

    fun takeOff(slot: ShelfSlot) = _state.update {
        it.copy(entries = it.entries - slot, loading = it.loading - slot, message = null, off = it.off + slot)
    }

    fun clear() { _state.value = ShelfState() }

    private fun fresh(entry: ShelfEntry) = clock() - entry.addedAtMs in 0..KEEP_MS

    companion object {
        const val KEEP_MS = 30 * 60_000L

        /** One per process: the file picker fills it, the keyboard reads it. */
        val shared = ContextShelf()
    }
}

/** Text from outside the keyboard, made safe to offer. Pure Kotlin. */
object ContextText {
    const val MAX_CHARS = 4_000

    /**
     * Drops each line that looks like a secret or that the safety filter would refuse, which would
     * otherwise block the whole request. Null when nothing useful is left.
     */
    fun clean(raw: String, maxChars: Int = MAX_CHARS): String? {
        val kept = raw.lineSequence()
            .map { it.trimEnd() }
            .filter { it.isNotBlank() && ClipSecretFilter.reason(it) == null && safe(it) }
            .joinToString("\n")
            .take(maxChars)
        return kept.takeIf { it.length >= 12 && safe(it) && ClipSecretFilter.reason(it) == null }
    }

    /** Recognised text: also drops specks such as a lone status-bar digit or icon. */
    fun cleanScreenshot(raw: String): String? =
        clean(raw.lineSequence().filter { line -> line.count { it.isLetter() } >= 3 }.joinToString("\n"))

    private fun safe(text: String) = runCatching { Sys025StaticFirewall.assertSafePayload(text) }.isSuccess
}

/** What keyboard_context.py printed in Termux. Pure Kotlin. */
data class TermuxReport(val items: List<ContextItem>, val notes: List<String>) {
    companion object {
        private val SOURCES = mapOf(
            "repo" to ContextSource.REPO,
            "github" to ContextSource.GITHUB,
            "recent" to ContextSource.RECENT,
            "memory" to ContextSource.MEMORY
        )

        /** Null when [stdout] is not the script's answer. Login messages before it are skipped. */
        fun parse(stdout: String): TermuxReport? {
            val line = stdout.lineSequence().lastOrNull { it.startsWith("{\"v\"") } ?: return null
            val root = runCatching { Json.parseToJsonElement(line) as? JsonObject }.getOrNull() ?: return null
            val items = (root["items"] as? JsonArray).orEmpty().mapNotNull { el ->
                val o = el as? JsonObject ?: return@mapNotNull null
                val source = SOURCES[o.text("kind")] ?: return@mapNotNull null
                val text = ContextText.clean(o.text("text")) ?: return@mapNotNull null
                val label = o.text("label").replace(Regex("\\s+"), " ").trim().take(80).ifEmpty { source.one }
                ContextItem("termux-${source.name.lowercase()}", label, text, source)
            }
            val notes = (root["notes"] as? JsonArray).orEmpty()
                .mapNotNull { (it as? JsonPrimitive)?.contentOrNull?.take(200) }
            return TermuxReport(items.distinctBy { it.source }, notes)
        }

        private fun JsonObject.text(key: String) = (this[key] as? JsonPrimitive)?.contentOrNull.orEmpty()
    }
}
