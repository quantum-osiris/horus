package org.osiris.android.ime.clipboard

import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.io.DataInputStream
import java.io.DataOutputStream
import java.security.GeneralSecurityException
import java.security.SecureRandom
import javax.crypto.Cipher
import javax.crypto.spec.GCMParameterSpec
import javax.crypto.spec.SecretKeySpec

/** One copied or pasted text, kept once however often it is used. */
data class SavedClip(
    val id: Long,
    val text: String,
    /** When it was first saved, and last copied. The list is ordered by the last copy. */
    val firstAtMs: Long,
    val lastAtMs: Long,
    val copies: Int,
    val pastes: Int,
    val lastPasteAtMs: Long,
    /** App whose field was focused at the time. Android does not say which app made the copy. */
    val app: String
)

/** A stored row. Only the time is readable; everything else is inside [sealed]. */
class ClipRow(val id: Long, val lastAtMs: Long, val sealed: ByteArray)

/** Where rows live: SQLite on the phone, a list in tests. */
interface ClipRowStore {
    fun newestFirst(): List<ClipRow>
    fun insert(lastAtMs: Long, sealed: ByteArray): Long
    fun update(id: Long, lastAtMs: Long, sealed: ByteArray)
    fun delete(id: Long)
    fun clear()
}

/** AES-256-GCM for the rows. The key comes from [ClipDataKey]; each write has its own nonce. */
class ClipCipher(key: ByteArray) {
    private val raw = key.copyOf().also { require(it.size == 32) }
    private val random = SecureRandom()

    fun seal(plain: ByteArray): ByteArray {
        val iv = ByteArray(IV_BYTES).also { random.nextBytes(it) }
        val c = Cipher.getInstance("AES/GCM/NoPadding")
        c.init(Cipher.ENCRYPT_MODE, SecretKeySpec(raw, "AES"), GCMParameterSpec(128, iv))
        c.updateAAD(AAD)
        return iv + c.doFinal(plain)
    }

    /** Null when the row was written with another key or was changed. */
    fun open(sealed: ByteArray): ByteArray? = try {
        val c = Cipher.getInstance("AES/GCM/NoPadding")
        c.init(Cipher.DECRYPT_MODE, SecretKeySpec(raw, "AES"), GCMParameterSpec(128, sealed, 0, IV_BYTES))
        c.updateAAD(AAD)
        c.doFinal(sealed, IV_BYTES, sealed.size - IV_BYTES)
    } catch (_: GeneralSecurityException) {
        null
    } catch (_: IllegalArgumentException) {
        null
    }

    fun wipe() = raw.fill(0)

    private companion object {
        const val IV_BYTES = 12
        val AAD = "horus.clip-history.v1".toByteArray()
    }
}

/**
 * The history itself: what is saved, counted, found and removed. No Android types, so its rules
 * are unit tested. Not thread-safe; [ClipHistoryRepository] calls it from one thread.
 */
class ClipHistory(private val store: ClipRowStore, private val cipher: ClipCipher) {

    private val clips = mutableListOf<SavedClip>()

    /** Rows this phone's key can't open. They stay until Clear all. */
    var unreadable = 0
        private set

    init {
        store.newestFirst().forEach { row ->
            val clip = cipher.open(row.sealed)?.let { decode(row.id, row.lastAtMs, it) }
            if (clip != null) clips += clip else unreadable++
        }
    }

    fun all(): List<SavedClip> = clips.toList()

    /** Copying the same text again moves it to the top and counts it. */
    fun recordCopy(text: String, app: String, nowMs: Long): SavedClip? {
        val clean = bounded(text) ?: return null
        val old = clips.firstOrNull { it.text == clean }
        val clip = if (old == null) {
            SavedClip(0, clean, nowMs, nowMs, copies = 1, pastes = 0, lastPasteAtMs = 0, app = app)
        } else {
            old.copy(lastAtMs = nowMs, copies = old.copies + 1, app = app.ifEmpty { old.app })
        }
        return save(clip, toTop = true)
    }

    /** A paste counts on the saved copy. Text pasted without a saved copy is saved now. */
    fun recordPaste(text: String, app: String, nowMs: Long): SavedClip? {
        val clean = bounded(text) ?: return null
        val old = clips.firstOrNull { it.text == clean }
            ?: return save(
                SavedClip(0, clean, nowMs, nowMs, copies = 0, pastes = 1, lastPasteAtMs = nowMs, app = app),
                toTop = true
            )
        return save(old.copy(pastes = old.pastes + 1, lastPasteAtMs = nowMs), toTop = false)
    }

    fun delete(id: Long) {
        store.delete(id)
        clips.removeAll { it.id == id }
    }

    fun clear() {
        store.clear()
        clips.clear()
        unreadable = 0
    }

    private fun save(clip: SavedClip, toTop: Boolean): SavedClip {
        val sealed = cipher.seal(encode(clip))
        val saved = if (clip.id == 0L) {
            clip.copy(id = store.insert(clip.lastAtMs, sealed))
        } else {
            clip.also { store.update(it.id, it.lastAtMs, sealed) }
        }
        val at = clips.indexOfFirst { it.id == saved.id }
        if (at >= 0) clips.removeAt(at)
        clips.add(if (toTop || at < 0) 0 else at, saved)
        while (clips.size > MAX_CLIPS) store.delete(clips.removeAt(clips.lastIndex).id)
        return saved
    }

    companion object {
        /** The oldest clips go when a new one would pass this. */
        const val MAX_CLIPS = 2_000

        /** Longer copies are not saved: a cut-off clip would look complete and paste wrong. */
        const val MAX_CLIP_CHARS = 100_000

        private fun bounded(text: String): String? =
            text.takeIf { it.isNotBlank() && it.length <= MAX_CLIP_CHARS }

        /** Clips holding every word of [query], in any order and any case. All of them when it is blank. */
        fun search(clips: List<SavedClip>, query: String): List<SavedClip> {
            val words = query.trim().split(Regex("\\s+")).filter { it.isNotEmpty() }
            if (words.isEmpty()) return clips
            return clips.filter { c -> words.all { c.text.contains(it, ignoreCase = true) } }
        }

        internal fun encode(c: SavedClip): ByteArray {
            val out = ByteArrayOutputStream()
            DataOutputStream(out).use { d ->
                d.writeByte(1)
                d.writeLong(c.firstAtMs)
                d.writeInt(c.copies)
                d.writeInt(c.pastes)
                d.writeLong(c.lastPasteAtMs)
                listOf(c.app, c.text).forEach { s ->
                    val b = s.toByteArray(Charsets.UTF_8)
                    d.writeInt(b.size)
                    d.write(b)
                }
            }
            return out.toByteArray()
        }

        internal fun decode(id: Long, lastAtMs: Long, plain: ByteArray): SavedClip? = try {
            DataInputStream(ByteArrayInputStream(plain)).use { d ->
                if (d.readByte().toInt() != 1) return null
                val first = d.readLong()
                val copies = d.readInt()
                val pastes = d.readInt()
                val lastPaste = d.readLong()
                fun string(): String {
                    val size = d.readInt()
                    require(size in 0..d.available())
                    return String(ByteArray(size).also { d.readFully(it) }, Charsets.UTF_8)
                }
                val app = string()
                SavedClip(id, string(), first, lastAtMs, copies, pastes, lastPaste, app)
            }
        } catch (_: java.io.IOException) {
            null
        } catch (_: IllegalArgumentException) {
            null
        }
    }
}

/**
 * Android does not tell a keyboard that an app pasted from its own menu. It does report where the
 * cursor went, so a jump by exactly the clip's length is worth one look at the text just before
 * the cursor; a match is counted as a paste.
 */
object PasteDetector {
    const val MIN_CHARS = 4
    const val MAX_LOOK_CHARS = 1_000

    fun lengthMatches(oldStart: Int, oldEnd: Int, newStart: Int, newEnd: Int, clipChars: Int): Boolean =
        clipChars >= MIN_CHARS && oldStart >= 0 && oldEnd >= 0 && newStart == newEnd &&
            newStart - minOf(oldStart, oldEnd) == clipChars

    fun textMatches(beforeCursor: CharSequence?, clip: String): Boolean =
        !beforeCursor.isNullOrEmpty() && beforeCursor.toString().endsWith(clip.takeLast(MAX_LOOK_CHARS))
}
