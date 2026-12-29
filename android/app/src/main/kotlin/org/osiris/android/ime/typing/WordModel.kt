package org.osiris.android.ime.typing

import kotlin.math.ln

/**
 * How likely each word, and each next letter of a word, is. Built from the bundled word list,
 * whose weights only give an order, so a word's share follows its rank.
 */
class WordModel(wordsByRank: List<String>, bigrams: Map<String, List<String>> = emptyMap()) {

    private val words = HashMap<String, Float>()
    private val prefixes = HashMap<String, Float>()
    private val pairs: Set<String> = bigrams.flatMapTo(HashSet()) { (a, nexts) -> nexts.map { "$a $it" } }

    init {
        val ranked = (listOf("i", "a") + wordsByRank.map { it.lowercase() } + TypingRules.KNOWN_WORDS)
            .filter { word -> word.isNotEmpty() && word.all { it in 'a'..'z' } }
            .filter { it.length > 1 || it == "i" || it == "a" }
            .distinct()
        val total = ranked.indices.sumOf { share(it).toDouble() }.toFloat()
        ranked.forEachIndexed { rank, word ->
            val p = share(rank) / total
            words[word] = p
            for (end in 0..word.length) prefixes.merge(word.substring(0, end), p, Float::plus)
        }
    }

    private fun share(rank: Int): Float = 1f / (rank + 20f)

    fun isWord(word: String): Boolean = word in words

    fun startsAWord(prefix: String): Boolean = prefix in prefixes

    /** Log share of [word], a little higher when it often follows [previous]. */
    fun logWord(word: String, previous: String?): Float {
        val p = words[word] ?: return Float.NEGATIVE_INFINITY
        return ln(p) + if (previous != null && "$previous $word" in pairs) 1.5f else 0f
    }

    /** Log chance that [letter] comes next after [prefix]; never zero, because names and slang exist. */
    fun logNext(prefix: String, letter: Char): Float {
        val all = prefixes[prefix] ?: return ln(1f / 27f)
        return ln((prefixes[prefix + letter] ?: 0f) / all * (1f - FLOOR * 27f) + FLOOR)
    }

    /** Log chance that the word is finished after [prefix]. */
    fun logEnd(prefix: String): Float {
        if (prefix.isEmpty()) return ln(FLOOR)
        val all = prefixes[prefix] ?: return ln(1f / 27f)
        return ln((words[prefix] ?: 0f) / all * (1f - FLOOR * 27f) + FLOOR)
    }

    private companion object {
        const val FLOOR = 0.01f
    }
}
