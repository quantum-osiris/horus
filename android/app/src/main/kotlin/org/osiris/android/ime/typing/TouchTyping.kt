package org.osiris.android.ime.typing

import org.osiris.android.ime.ui.KeySpec
import kotlin.math.abs

/**
 * Works out which key a tap was meant for, and which words a run of slightly-off taps spells.
 *
 * Each tap is scored against the nearby keys by its distance from where this person usually hits
 * them ([TouchFit]) and by which letters can come next ([WordModel]). A tap near the middle of a key
 * always types that key, so names, code and slang can still be typed.
 *
 * Holds the taps of the current word only, in memory. The caller must not use it in password,
 * address or terminal fields.
 */
class TouchTyping(val fit: TouchFit = TouchFit()) {

    /** Null until the word list has loaded; taps then type the key they hit. */
    @Volatile
    var words: WordModel? = null

    private var pending: KeyTouch? = null
    private var word: String = ""
    private val taps = mutableListOf<KeyTouch>()
    private var tracked = true

    /** Set when a moved tap is deleted straight away: the next tap types exactly what it hits. */
    private var literalNext = false
    private var lastWasMoved = false

    /** What the last finished word's taps meant; learned once the next word shows it was right. */
    private var unconfirmed: List<Pair<TouchKey, KeyTouch>> = emptyList()

    /**
     * The key [touch] was meant for. [prefix] is the part of the word already typed, "" at the start
     * of a word, or null when the text here is not an ordinary word (a path, a number).
     */
    fun resolve(touch: KeyTouch, prefix: String?): KeySpec {
        pending = touch
        lastWasMoved = false
        val hit = touch.key
        val model = words
        val literal = literalNext
        literalNext = false
        if (literal || model == null || prefix == null || !hit.isLetter || nearMiddle(touch)) return hit.spec

        val soFar = prefix.lowercase()
        fun score(key: TouchKey): Float =
            closeness(touch, key) + if (key.isSpace) model.logEnd(soFar) else model.logNext(soFar, key.spec.primary[0])

        // "then" and "the " both fit; only a clearly low tap on n becomes the space.
        val toSpace = if (model.startsAWord(soFar + hit.spec.primary)) MOVE_TO_SPACE_MIDWORD else MOVE_TO_SPACE

        val best = touch.board.candidates
            .filter { it === hit || (reachable(touch, it) && !(it.isSpace && soFar.isEmpty())) }
            .maxByOrNull { score(it) - if (it === hit) 0f else if (it.isSpace) toSpace else MOVE_TO_LETTER } ?: hit
        lastWasMoved = best !== hit
        return best.spec
    }

    /** The middle of the drawn key, or of where this person usually hits it. */
    private fun nearMiddle(t: KeyTouch): Boolean {
        val dx = t.x - t.key.centerX
        val dy = t.y - t.key.centerY
        return (abs(dx) < 0.12f && abs(dy) < 0.12f) ||
            (abs(dx - fit.offsetX(t.key)) < 0.25f && abs(dy - fit.offsetY(t.key)) < 0.12f)
    }

    private fun reachable(t: KeyTouch, key: TouchKey): Boolean =
        distanceX(t, key) < 0.95f && abs(t.y - key.centerY - fit.offsetY(key)) < 0.95f

    private fun distanceX(t: KeyTouch, key: TouchKey): Float {
        if (key.isSpace) { // anywhere along the bar is equally good
            return maxOf(0f, key.left + 0.3f - t.x, t.x - (key.right - 0.3f))
        }
        return abs(t.x - key.centerX - fit.offsetX(key))
    }

    /** Log likelihood of a tap here when aiming for [key]; 0 is a perfect hit. */
    private fun closeness(t: KeyTouch, key: TouchKey): Float {
        val dx = distanceX(t, key) / SPREAD_X
        val dy = (t.y - key.centerY - fit.offsetY(key)) / SPREAD_Y
        return -(dx * dx + dy * dy) / 2f
    }

    // ---- The current word

    /** A letter was typed and the word before the cursor is now [now]. */
    fun onLetter(now: String) {
        val tap = pending
        pending = null
        val letter = now.lastOrNull()?.lowercaseChar()
        if (now.length == 1) {
            taps.clear()
            tracked = true
        } else if (now.dropLast(1) != word) {
            tracked = false
        }
        if (tap == null || letter == null || tap.board.key(letter) == null) tracked = false
        if (tracked && tap != null) taps += tap
        word = now
    }

    fun onBackspace() {
        if (lastWasMoved) literalNext = true
        lastWasMoved = false
        unconfirmed = emptyList()
        pending = null
        if (word.isNotEmpty() && taps.size == word.length) taps.removeAt(taps.lastIndex)
        word = word.dropLast(1)
    }

    /** The word was finished as [became] (null: left as typed). Call after [correct]. */
    fun onWordFinished(typed: String, became: String?) {
        unconfirmed.forEach { (key, tap) -> fit.learn(key, tap.x, tap.y) }
        val meant = (became ?: typed).lowercase()
        val known = words?.let { became != null || it.isWord(meant) } == true
        val space = pending?.takeIf { it.board.space != null }
        val found = mutableListOf<Pair<TouchKey, KeyTouch>>()
        if (known && ownsTaps(typed) && meant.length == taps.size) {
            taps.forEachIndexed { i, tap ->
                val key = if (meant[i] == ' ') tap.board.space else tap.board.key(meant[i])
                if (key != null) found += key to tap
            }
        }
        // Only a space that was tapped as one, or moved there from a letter key.
        if (known && space != null && (space.key.isSpace || lastWasMoved)) {
            space.board.space?.let { found += it to space }
        }
        unconfirmed = found
        startWord()
    }

    /** Something other than typing changed the text; nothing is learned from the last word. */
    fun reset() {
        unconfirmed = emptyList()
        lastWasMoved = false
        literalNext = false
        startWord()
    }

    /** The last correction was undone, so its word says nothing about where taps land. */
    fun onUndo() = reset()

    private fun startWord() {
        word = ""
        taps.clear()
        tracked = true
        pending = null
    }

    private fun ownsTaps(typed: String): Boolean =
        tracked && typed == word && taps.size == typed.length && typed.isNotEmpty()

    // ---- Correcting a finished word

    private class Path(
        val prefix: String,
        val done: List<String>,
        val score: Float,
        val edits: Int
    )

    /**
     * The words the taps of [typed] most likely spell, or null to leave it alone. It may be several
     * words, when a tap meant for the space bar landed on the letters above it.
     *
     * [suggestion] is the phone's spell checker's idea, scored like any other word.
     * [checkerSaysWrong] is null when it has not answered.
     */
    fun correct(typed: String, previous: String?, suggestion: String?, checkerSaysWrong: Boolean?): String? {
        val model = words ?: return null
        if (checkerSaysWrong == false || typed.length < 2 || typed.length > MAX_TAPS || !ownsTaps(typed)) return null
        val plain = typed.lowercase()
        if (model.isWord(plain)) return null
        val extra = suggestion?.lowercase()?.takeIf { s -> s.length > 1 && s.all { it in 'a'..'z' } }

        fun allowed(prefix: String) = model.startsAWord(prefix) || extra?.startsWith(prefix) == true
        fun finish(word: String, before: String?): Float {
            val own = model.logWord(word, before)
            return if (word == extra) maxOf(own, EXTRA_WORD) else own
        }

        var paths = listOf(Path("", emptyList(), 0f, 0))
        val maxEdits = if (typed.length < 3) 0 else 1 + typed.length / 8
        for (tap in taps) {
            val next = mutableListOf<Path>()
            val nearby = tap.board.candidates.mapNotNull { key ->
                closeness(tap, key).takeIf { key.isLetter && it >= TOO_FAR }?.let { key.spec.primary to it }
            }
            val space = tap.board.space?.let { closeness(tap, it) }?.takeIf { it >= TOO_FAR }
            fun letters(from: Path, start: String, cost: Float, edits: Int) {
                for ((letter, near) in nearby) {
                    val prefix = start + letter
                    if (allowed(prefix)) next += Path(prefix, from.done, from.score + near + cost, edits)
                }
            }
            for (path in paths) {
                letters(path, path.prefix, 0f, path.edits)
                if (space != null && path.prefix.isNotEmpty()) {
                    val ended = finish(path.prefix, path.done.lastOrNull() ?: previous)
                    if (ended.isFinite()) next += Path("", path.done + path.prefix, path.score + space + ended, path.edits)
                }
                if (path.edits < maxEdits) {
                    next += Path(path.prefix, path.done, path.score + EXTRA_TAP, path.edits + 1)
                    if (path.prefix.isNotEmpty()) {
                        for (c in 'a'..'z') { // a letter that was missed
                            val with = path.prefix + c
                            if (allowed(with)) letters(path, with, MISSED_LETTER, path.edits + 1)
                        }
                    }
                }
            }
            paths = next.groupBy { it.done to it.prefix }
                .map { (_, same) -> same.maxBy { it.score } }
                .sortedByDescending { it.score }
                .take(BEAM)
            if (paths.isEmpty()) return null
        }

        val best = paths.mapNotNull { path ->
            if (path.prefix.isEmpty()) {
                // The last tap was a space too; the separator already ends the word.
                return@mapNotNull if (path.done.isEmpty()) null else path.done to path.score
            }
            val ended = finish(path.prefix, path.done.lastOrNull() ?: previous)
            if (ended.isFinite()) (path.done + path.prefix) to path.score + ended else null
        }.maxByOrNull { it.second } ?: return null

        val asTyped = taps.foldIndexed(0f) { i, sum, tap ->
            sum + (tap.board.key(plain[i])?.let { closeness(tap, it) } ?: 0f)
        }
        val unknownWord = when {
            checkerSaysWrong == true -> WRONG_WORD
            typed.length < 3 -> UNSURE_SHORT // PR, NY, HR: only a tap well off its key is a slip
            else -> UNSURE_WORD
        } + UNKNOWN_LETTER * minOf(typed.length, LONG) + RUN_ON_LETTER * maxOf(0, typed.length - LONG)
        if (best.second < asTyped + unknownWord) return null
        val fixed = best.first.joinToString(" ") { TypingRules.tableFix(it, " ") ?: it }
        return TypingRules.matchCase(typed, fixed).takeIf { it != typed }
    }

    private companion object {
        const val SPREAD_X = 0.42f
        const val SPREAD_Y = 0.38f
        /** How much better another key must fit before it replaces the one that was hit. */
        const val MOVE_TO_LETTER = 2f
        const val MOVE_TO_SPACE = 0.7f
        const val MOVE_TO_SPACE_MIDWORD = 1.4f
        const val TOO_FAR = -7f
        const val EXTRA_TAP = -6f
        const val MISSED_LETTER = -6f
        /** Log share given to the spell checker's word when the list lacks it. */
        const val EXTRA_WORD = -10f
        const val WRONG_WORD = -13f
        const val UNSURE_WORD = -7.5f
        const val UNSURE_SHORT = -5.9f
        const val UNKNOWN_LETTER = -1.2f
        /** Past this length, letters are more likely words run together than one unknown word. */
        const val LONG = 8
        const val RUN_ON_LETTER = -3.3f
        const val MAX_TAPS = 40
        const val BEAM = 60
    }
}
