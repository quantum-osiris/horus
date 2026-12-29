package org.osiris.android.ime.ai

import android.content.Context
import java.io.InputStream

/**
 * Phase-3.2 AOSP English lexicon (unigrams + bigrams) backing the prose-context
 * completion bar. Pure parsing logic is JVM unit-testable via [load]; the
 * on-device entry point [loadFromAssets] reads the bundled lexicon TSV assets.
 *
 * TSV formats (Apache-2.0 AOSP-derived, see assets/lexicon/NOTICE):
 *  - unigrams: "word<TAB>weight"   (# comment header line)
 *  - bigrams:  "prev_word<TAB>next1,next2,next3"
 */
class AospLexicon private constructor(
    private val unigrams: List<Pair<String, Long>>,
    private val bigrams: Map<String, List<String>>
) {
    /**
     * Top [limit] unigram completions for the active composing [prefix],
     * ranked by descending frequency weight. Empty prefix → no suggestions
     * (the bar stays clean while the user is not typing a word).
     */
    fun completions(prefix: String, limit: Int = 3): List<String> {
        val p = prefix.trim().lowercase()
        if (p.isEmpty()) return emptyList()
        return unigrams.filter { it.first.startsWith(p) }.take(limit).map { it.first }
    }

    /** Bigram next-word suggestions after [prevWord]. */
    fun nextWordSuggestions(prevWord: String, limit: Int = 3): List<String> {
        val p = prevWord.trim().lowercase()
        if (p.isEmpty()) return emptyList()
        return bigrams[p].orEmpty().take(limit)
    }

    /** Every word, most common first. */
    val wordsByRank: List<String> get() = unigrams.map { it.first }

    /** For each word, the ones that often come next. */
    val followers: Map<String, List<String>> get() = bigrams

    val unigramCount: Int get() = unigrams.size
    val bigramCount: Int get() = bigrams.size

    companion object {
        fun parseUnigrams(text: String): List<Pair<String, Long>> =
            text.lineSequence()
                .map { it.trimEnd() }
                .filter { it.isNotEmpty() && !it.startsWith("#") }
                .mapNotNull { line ->
                    val parts = line.split('\t')
                    if (parts.size < 2) return@mapNotNull null
                    val w = parts[1].trim().toLongOrNull() ?: 0L
                    parts[0].trim().lowercase() to w
                }
                .sortedByDescending { it.second }
                .toList()

        fun parseBigrams(text: String): Map<String, List<String>> =
            text.lineSequence()
                .map { it.trimEnd() }
                .filter { it.isNotEmpty() && !it.startsWith("#") }
                .mapNotNull { line ->
                    val parts = line.split('\t')
                    if (parts.size < 2) return@mapNotNull null
                    val prev = parts[0].trim().lowercase()
                    val nexts = parts[1].split(',').map { it.trim().lowercase() }.filter { it.isNotEmpty() }
                    if (prev.isEmpty() || nexts.isEmpty()) null else prev to nexts
                }
                .toMap()

        fun load(unigramText: String, bigramText: String): AospLexicon =
            AospLexicon(parseUnigrams(unigramText), parseBigrams(bigramText))

        fun loadFromAssets(context: Context): AospLexicon? = runCatching {
            val uni = readAsset(context, "lexicon/en_us_aosp_unigrams.tsv")
            val bi = readAsset(context, "lexicon/en_us_aosp_bigrams.tsv")
            load(uni, bi)
        }.getOrNull()

        private fun readAsset(context: Context, path: String): String =
            context.assets.open(path).use { it.readBytes().toString(Charsets.UTF_8) }

        fun readStream(stream: InputStream): String =
            stream.use { it.readBytes().toString(Charsets.UTF_8) }
    }
}
