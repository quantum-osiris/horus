package org.osiris.android.ime

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.osiris.android.ime.ai.AospLexicon
import org.osiris.android.ime.typing.KeyTouch
import org.osiris.android.ime.typing.TouchBoard
import org.osiris.android.ime.typing.TouchFit
import org.osiris.android.ime.typing.TouchKey
import org.osiris.android.ime.typing.TouchTyping
import org.osiris.android.ime.typing.TouchZone
import org.osiris.android.ime.typing.TypingRules
import org.osiris.android.ime.typing.WordModel
import org.osiris.android.ime.ui.KeyRole
import org.osiris.android.ime.ui.KeyboardLayoutModel
import java.io.File
import java.util.Random

/** Slightly-off taps: which key they count for, what the keyboard learns, and what it leaves alone. */
class TouchTypingTest {

    private val panes = KeyboardLayoutModel.splitPanes(showNumberRow = true, terminalContext = false)
    private val left = TouchBoard(panes.first, TouchZone.SPLIT_LEFT)
    private val right = TouchBoard(panes.second, TouchZone.SPLIT_RIGHT)
    private val full = TouchBoard(KeyboardLayoutModel.unifiedRows(showNumberRow = true, terminalContext = false))

    private fun typing(fit: TouchFit = TouchFit()) = TouchTyping(fit).also { it.words = model }

    private fun boardOf(c: Char) = if (left.key(c) != null) left else right
    private fun keyOf(c: Char): TouchKey = if (c == ' ') right.space!! else boardOf(c).key(c)!!

    /** A tap [dx], [dy] away from the middle of [c]. */
    private fun near(c: Char, dx: Float = 0f, dy: Float = 0f): KeyTouch {
        val key = keyOf(c)
        return (if (c == ' ') right else boardOf(c)).hit(key.centerX + dx, key.centerY + dy)
    }

    /** What the service does with each tap, without Android. */
    private class Field(val typing: TouchTyping?, val checker: (String) -> Boolean? = { null }) {
        var text = ""

        fun tap(touch: KeyTouch) {
            val spec = typing?.resolve(touch, TypingRules.openWord(text)) ?: touch.key.spec
            when (spec.role) {
                KeyRole.SPACE -> space()
                KeyRole.ALPHA -> {
                    text += spec.primary
                    typing?.onLetter(TypingRules.finishedWord(text))
                }
                else -> Unit
            }
        }

        fun space() {
            val run = typing?.takeIf { !it.guessing }?.openRun()
            if (typing != null && run != null && text.endsWith(run)) {
                val better = typing.correctRun(TypingRules.wordBefore(text, run))
                if (better != null) {
                    typing.onWordFinished(run, better)
                    text = text.dropLast(run.length) + better + " "
                    return
                }
            }
            val word = TypingRules.finishedWord(text)
            val fixed = TypingRules.tableFix(word, " ")
                ?: typing?.correct(word, TypingRules.wordBefore(text, word), null, checker(word))
            typing?.onWordFinished(word, fixed)
            text = text.dropLast(word.length) + (fixed ?: word) + " "
        }
    }

    // ---- One tap

    @Test
    fun theMiddleOfAKeyAlwaysTypesThatKey() {
        listOf(left, right, full).forEach { board ->
            board.candidates.forEach { key ->
                listOf("", "th", "this", "zq", null).forEach { prefix ->
                    val touch = board.hit(key.centerX, key.centerY)
                    assertEquals(key.spec, typing().resolve(touch, prefix))
                }
            }
        }
    }

    @Test
    fun aHighTapOnTheSpaceBarAfterAWordIsASpace() {
        val touch = near('n', dy = 0.3f)
        assertEquals("n", touch.key.spec.primary)
        assertEquals(KeyRole.SPACE, typing().resolve(touch, "this").role)
        assertEquals("n", typing().resolve(touch, "the").primary) // then, them, and "the " all fit; it hit n
        assertEquals(KeyRole.SPACE, typing().resolve(near('n', dy = 0.45f), "the").role) // clearly low
        assertEquals("n", typing().resolve(touch, "").primary) // a word can't start with a space
        assertEquals("n", typing().resolve(touch, null).primary) // not an ordinary word
    }

    @Test
    fun aTapBetweenTwoLettersFollowsTheWord() {
        val edge = near('r', dx = 0.45f) // just on r's side of the line between r and t
        assertEquals("r", edge.key.spec.primary)
        assertEquals("t", typing().resolve(edge, "wan").primary)
        assertEquals("r", typing().resolve(edge, "wo").primary)
    }

    @Test
    fun deletingAMovedTapMakesTheNextOneExact() {
        val typing = typing()
        val touch = near('n', dy = 0.3f)
        assertEquals(KeyRole.SPACE, typing.resolve(touch, "this").role)
        typing.onWordFinished("this", null)
        typing.onBackspace()
        assertEquals("n", typing.resolve(touch, "this").primary)
        assertEquals(KeyRole.SPACE, typing.resolve(touch, "this").role) // for one tap only
    }

    @Test
    fun tapsAreExactUntilTheWordListLoads() {
        assertEquals("n", TouchTyping().resolve(near('n', dy = 0.3f), "this").primary)
    }

    @Test
    fun openWordIsNullInsidePathsNumbersAndNames() {
        assertEquals("", TypingRules.openWord(""))
        assertEquals("", TypingRules.openWord("done "))
        assertEquals("wan", TypingRules.openWord("I wan"))
        assertNull(TypingRules.openWord("src/wan"))
        assertNull(TypingRules.openWord("v2"))
        assertNull(TypingRules.openWord("iPho"))
        assertEquals("want", TypingRules.wordBefore("I want teh", "teh"))
        assertNull(TypingRules.wordBefore("teh", "teh"))
    }

    @Test
    fun theMiddleOfAKeyStaysExactAfterLearning() {
        val fit = TouchFit()
        "qwertasdfgzxcv".forEach { c -> repeat(200) { fit.learn(keyOf(c), keyOf(c).centerX - 0.5f, keyOf(c).centerY) } }
        val typing = typing(fit)
        "wertsdfgxcv".forEach { c -> assertEquals("$c", typing.resolve(near(c), "zq").primary) }
        // The same tap that used to need the word's help now counts for t by itself.
        assertEquals("t", typing.resolve(near('t', dx = -0.45f), "zq").primary)
    }

    // ---- Finished words

    private fun typed(letters: String, typing: TouchTyping, at: (Int, Char) -> KeyTouch) {
        letters.indices.forEach { i ->
            typing.resolve(at(i, letters[i]), null) // null: keep exactly the keys that were hit
            typing.onLetter(letters.substring(0, i + 1))
        }
    }

    @Test
    fun aMissedSpaceIsPutBack() {
        val typing = typing()
        typed("wantnthe", typing) { i, c -> if (i == 4) near('n', dy = 0.4f) else near(c) }
        assertEquals("want the", typing.correct("wantnthe", null, null, null))
    }

    /** Fast typing on a Fold 8, measured from a screen recording that shows every tap. */
    @Test
    fun recordedFastTypingComesOutMostlyRight() {
        val taps = RECORDED.split(' ').map { tap ->
            val (x, y) = tap.drop(1).split(',').map { it.toFloat() }
            (if (tap[0] == 'L') left else right).hit(x, y)
        }
        fun type(typing: TouchTyping?): String = Field(typing).run {
            taps.forEach { tap(it) }
            space()
            text.trim()
        }
        // Each key's own box gives exactly what the recording shows on screen.
        assertEquals("thiznisnwjsjerenninwanrnrhenkeyzi r this ia whrwminwanrbthen kwysk", type(null).lowercase())
        val wanted = "this is where i want the keys or this is where i want the keys".split(' ')
        val typing = typing()
        repeat(3) { // it must not get worse as it learns
            val text = type(typing)
            assertTrue(text, text.startsWith("this is where I want the key"))
            assertTrue(text, wordErrors(wanted, text.split(' ')) <= 5)
        }
    }

    /** Part of the same sentence with only the letters known and the spots assumed. */
    @Test
    fun aReportedSampleComesOutRight() {
        val field = Field(typing())
        val hit = "ia whrwminwanrbthen kwys "
        // The r of "where" was never typed, and the n after "the" was a first try at the space.
        val aimed = "is whee i want the  keys "
        assertEquals(hit.length, aimed.length)
        hit.indices.forEach { i ->
            val on = keyOf(hit[i])
            val goal = keyOf(aimed[i])
            val towards = 0.35f
            val dx = if (goal.isSpace || on.isSpace) 0f else (goal.centerX - on.centerX).coerceIn(-towards, towards)
            field.tap(near(hit[i], dx, (goal.centerY - on.centerY).coerceIn(-towards, towards)))
        }
        assertEquals("is where i want the keys", field.text.lowercase().trim().replace(Regex(" +"), " "))
    }

    @Test
    fun neighbouringLettersAreCorrected() {
        val typing = typing()
        typed("Kwys", typing) { i, c -> if (i == 1) near('w', dx = 0.4f) else near(c.lowercaseChar()) }
        assertEquals("Keys", typing.correct("Kwys", null, null, null))
    }

    @Test
    fun wordsTheSpellCheckerAcceptsAndCarefulTapsAreLeftAlone() {
        val typing = typing()
        typed("kwys", typing) { i, c -> if (i == 1) near('w', dx = 0.4f) else near(c) }
        assertNull(typing.correct("kwys", null, null, false))
        listOf("jolene", "yeet", "idk", "sriracha", "marisol", "grep").forEach { word ->
            typed(word, typing) { _, c -> near(c) }
            assertNull(word, typing.correct(word, null, null, null))
        }
        typed("want", typing) { _, c -> near(c) }
        assertNull(typing.correct("want", null, null, true)) // already a word
        assertNull(typing.correct("wrong", null, null, true)) // not the word these taps typed
    }

    // ---- Learning

    @Test
    fun repeatedOffsetsAreLearnedClampedAndSaved() {
        val fit = TouchFit()
        val e = keyOf('e')
        repeat(200) { fit.learn(e, e.centerX - 0.3f, e.centerY + 0.1f) }
        assertEquals(-0.27f, fit.offsetX(e), 0.02f)
        assertEquals(fit.offsetX(e), fit.offsetX(keyOf('t')), 0f) // same thumb, same row
        assertEquals(0f, fit.offsetX(keyOf('i')), 0f) // the other thumb is separate
        val u = keyOf('u')
        repeat(200) { fit.learn(u, u.centerX + 0.9f, u.centerY) }
        assertEquals(TouchFit.MAX_OFFSET, fit.offsetX(u), 0f)
        val far = fit.samples
        fit.learn(e, e.centerX + 3f, e.centerY)
        assertEquals(far, fit.samples) // a slip isn't a habit

        val restored = TouchFit().apply { restore(fit.encode()) }
        assertEquals(fit.offsetX(e), restored.offsetX(e), 1e-4f)
        assertFalse(fit.changed)
        fit.clear()
        assertEquals(0f, fit.offsetX(e), 0f)
        TouchFit().apply { restore("junk"); restore("1,NaN,2;"); restore(null) }
    }

    @Test
    fun anUndoneCorrectionTeachesNothing() {
        val typing = typing()
        typed("kwys", typing) { i, c -> if (i == 1) near('w', dx = 0.4f) else near(c) }
        typing.onWordFinished("kwys", "keys")
        typing.onUndo()
        typing.onWordFinished("", null)
        assertEquals(0, typing.fit.samples)
        typed("kwys", typing) { i, c -> if (i == 1) near('w', dx = 0.4f) else near(c) }
        typing.onWordFinished("kwys", "keys")
        typing.onWordFinished("", null)
        assertEquals(4, typing.fit.samples)
    }

    // ---- Whole sentences, with a thumb that misses in a steady direction

    /** Taps with a steady miss plus some scatter. The seed is fixed, so runs repeat. */
    private fun errors(typing: TouchTyping?, leftDx: Double, spaceDy: Double, scatter: Double): Int {
        val random = Random(7)
        val field = Field(typing)
        fun jitter() = (random.nextGaussian() * scatter).toFloat()
        val wanted = SENTENCES.split(' ')
        wanted.forEach { word ->
            word.forEach { c -> field.tap(near(c, (if (boardOf(c) === left) leftDx else 0.0).toFloat() + jitter(), jitter())) }
            field.tap(near(' ', jitter(), spaceDy.toFloat() + jitter()))
        }
        return wordErrors(wanted, field.text.trim().split(' ').filter { it.isNotEmpty() })
    }

    private fun wordErrors(a: List<String>, b: List<String>): Int {
        var row = IntArray(b.size + 1) { it }
        for (i in 1..a.size) {
            val next = IntArray(b.size + 1)
            next[0] = i
            for (j in 1..b.size) {
                val same = if (a[i - 1].equals(b[j - 1], ignoreCase = true)) 0 else 1
                next[j] = minOf(row[j] + 1, next[j - 1] + 1, row[j - 1] + same)
            }
            row = next
        }
        return row[b.size]
    }

    @Test
    fun steadyMissesMostlyComeOutRight() {
        val count = SENTENCES.split(' ').size
        val before = errors(null, leftDx = -0.32, spaceDy = -0.55, scatter = 0.18)
        val after = errors(typing(), leftDx = -0.32, spaceDy = -0.55, scatter = 0.18)
        assertTrue("without help: $before of $count", before > count / 2)
        assertTrue("with help: $after of $count (was $before)", after <= count / 8)
    }

    @Test
    fun carefulTypingStaysRight() {
        assertEquals(0, errors(typing(), leftDx = 0.0, spaceDy = 0.0, scatter = 0.1))
    }

    private companion object {
        /** L or R half, then the spot in key widths and rows. */
        const val RECORDED = "L4.20,1.45 R0.35,2.46 R2.30,1.50 L1.88,3.09 R2.03,3.90 R2.37,1.89 L1.55,2.58 R1.62,3.62 " +
            "L1.55,1.53 R1.22,2.01 L1.21,2.15 R2.00,2.91 L2.13,1.77 L3.52,1.93 L2.38,1.52 R1.68,3.84 " +
            "R1.40,3.92 R2.46,1.60 R1.71,3.99 L1.46,1.43 L0.91,2.66 R1.55,3.26 L3.89,1.53 R1.28,3.89 " +
            "L3.95,1.40 R0.67,2.33 L2.08,1.46 R1.42,3.76 R2.77,2.49 L2.30,1.82 R0.65,1.42 L1.84,3.90 " +
            "R2.22,1.03 R1.50,4.29 L3.37,1.50 R1.95,4.27 L4.51,1.41 R0.85,2.24 R2.41,1.18 L1.52,2.40 " +
            "R1.43,4.15 R2.74,1.50 L1.13,2.34 R1.85,4.37 L1.39,1.61 R0.60,2.49 L3.06,1.91 L1.92,1.30 " +
            "R2.27,3.89 R2.58,1.10 R1.62,3.80 L1.48,1.65 L0.72,2.95 R1.70,3.44 L3.76,1.84 R1.02,3.45 " +
            "L4.11,1.73 R0.86,2.10 L2.38,1.20 R1.94,3.16 R1.58,4.31 R2.97,2.25 L1.68,1.50 R0.86,1.40 " +
            "L1.21,2.62 R2.71,2.59"

        const val SENTENCES = "this is where i want the keys or this is where i want the letters to go when i type " +
            "can you look at the code and tell me what is wrong with it i will be home in about ten minutes " +
            "please send me the new file so we can talk about it next week let me know if that works for you " +
            "thanks for your help today it was good to see you and i hope we can do it again soon"

        val model: WordModel by lazy {
            val dir = File("src/main/assets/lexicon")
            val lexicon = AospLexicon.load(
                File(dir, "en_us_aosp_unigrams.tsv").readText(),
                File(dir, "en_us_aosp_bigrams.tsv").readText()
            )
            WordModel(lexicon.wordsByRank, lexicon.followers)
        }
    }
}
