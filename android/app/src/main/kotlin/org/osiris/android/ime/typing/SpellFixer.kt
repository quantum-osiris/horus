package org.osiris.android.ime.typing

import android.content.Context
import android.view.textservice.SentenceSuggestionsInfo
import android.view.textservice.SpellCheckerSession
import android.view.textservice.SuggestionsInfo
import android.view.textservice.TextInfo
import android.view.textservice.TextServicesManager
import java.util.Locale

/**
 * Asks the phone's own spell checker (on the device) about the word being typed, so the answer is
 * ready when the word is finished. Keeps only the last few answers, in memory.
 */
class SpellFixer(context: Context) : SpellCheckerSession.SpellCheckerSessionListener {

    private val session: SpellCheckerSession? =
        (context.getSystemService(Context.TEXT_SERVICES_MANAGER_SERVICE) as? TextServicesManager)
            ?.newSpellCheckerSession(null, Locale.getDefault(), this, true)

    private val asked = LinkedHashMap<Int, String>()
    private val answers = object : LinkedHashMap<String, String?>(32, 0.75f, true) {
        override fun removeEldestEntry(eldest: MutableMap.MutableEntry<String, String?>?) = size > 32
    }
    private var nextCookie = 0

    fun consider(word: String) {
        val s = session ?: return
        if (word.length < 3 || word in answers || asked.containsValue(word)) return
        val cookie = ++nextCookie
        asked[cookie] = word
        while (asked.size > 16) asked.remove(asked.keys.first())
        s.getSentenceSuggestions(arrayOf(TextInfo(word, cookie, 0)), 3)
    }

    /** The recommended replacement for [word], if the checker calls it a typo. */
    fun suggestionFor(word: String): String? = answers[word]

    fun clear() {
        asked.clear()
        answers.clear()
    }

    fun close() {
        clear()
        session?.close()
    }

    override fun onGetSuggestions(results: Array<out SuggestionsInfo>?) = Unit

    override fun onGetSentenceSuggestions(results: Array<out SentenceSuggestionsInfo>?) {
        results?.forEach { sentence ->
            for (i in 0 until sentence.suggestionsCount) {
                val info = sentence.getSuggestionsInfoAt(i) ?: continue
                val word = asked.remove(info.cookie) ?: continue
                val attrs = info.suggestionsAttributes
                val typo = attrs and SuggestionsInfo.RESULT_ATTR_LOOKS_LIKE_TYPO != 0 &&
                    attrs and SuggestionsInfo.RESULT_ATTR_HAS_RECOMMENDED_SUGGESTIONS != 0
                answers[word] = if (typo && info.suggestionsCount > 0) info.getSuggestionAt(0) else null
            }
        }
    }
}
