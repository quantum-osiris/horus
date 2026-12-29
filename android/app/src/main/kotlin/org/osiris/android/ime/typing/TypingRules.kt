package org.osiris.android.ime.typing

import android.text.InputType

/**
 * Typing corrections that need no dictionary, and the rules for when any correction may happen.
 * Pure Kotlin apart from the InputType constants, so it is unit-tested on the JVM.
 */
object TypingRules {

    /** Slips that are almost never meant as typed: missing apostrophes and swapped letters. */
    private val FIXES: Map<String, String> = mapOf(
        "i" to "I", "im" to "I'm", "ive" to "I've", "dont" to "don't", "doesnt" to "doesn't",
        "didnt" to "didn't", "cant" to "can't", "wont" to "won't", "isnt" to "isn't",
        "arent" to "aren't", "wasnt" to "wasn't", "werent" to "weren't", "havent" to "haven't",
        "hasnt" to "hasn't", "hadnt" to "hadn't", "couldnt" to "couldn't", "wouldnt" to "wouldn't",
        "shouldnt" to "shouldn't", "thats" to "that's", "whats" to "what's", "theres" to "there's",
        "heres" to "here's", "wheres" to "where's", "youre" to "you're", "theyre" to "they're",
        "youve" to "you've", "weve" to "we've", "theyve" to "they've", "youll" to "you'll",
        "theyll" to "they'll", "itll" to "it'll", "hes" to "he's", "shes" to "she's",
        "teh" to "the", "hte" to "the", "adn" to "and", "taht" to "that", "thsi" to "this",
        "waht" to "what", "wiht" to "with", "woudl" to "would", "coudl" to "could",
        "shoudl" to "should", "jsut" to "just", "liek" to "like", "yoru" to "your", "konw" to "know",
        "knwo" to "know", "becuase" to "because", "becasue" to "because", "thier" to "their",
        "freind" to "friend", "beleive" to "believe", "wierd" to "weird", "recieve" to "receive",
        "seperate" to "separate", "definately" to "definitely", "occured" to "occurred",
        "untill" to "until", "tommorow" to "tomorrow", "tomorow" to "tomorrow", "alot" to "a lot",
        "accross" to "across", "agian" to "again", "alredy" to "already", "basicly" to "basically",
        "calender" to "calendar", "comming" to "coming", "diffrent" to "different",
        "enviroment" to "environment", "goverment" to "government", "happend" to "happened",
        "immediatly" to "immediately", "neccessary" to "necessary", "recomend" to "recommend",
        "truely" to "truly", "wich" to "which", "whcih" to "which", "porject" to "project"
    )

    /** Words the spell checker must leave alone: the operator's own names and tools. */
    private val PROTECTED: Set<String> = setOf(
        "horus", "osiris", "dnalang", "thoth", "isis", "nexus", "pytest", "kotlin", "termux",
        "ollama", "qasm", "qubit", "qubits", "repo", "repos", "adb", "vercel", "github"
    )

    /** Not in the bundled word list, but words all the same: contractions without their mark, and names. */
    val KNOWN_WORDS: Collection<String> = FIXES.filterValues { '\'' in it }.keys + PROTECTED

    private const val WORD_CHARS = "'"

    /** Separators after which a finished word may be corrected. */
    val SEPARATORS: Set<String> = setOf(" ", ".", ",", "!", "?", ";", ":", "\n")

    private val PERIOD_ONLY_SKIPS = setOf("i") // "i.e." is not "I.e."

    /** The word just before the cursor, or "" when it is part of something larger (a path, a URL). */
    fun finishedWord(beforeCursor: String): String {
        val word = beforeCursor.takeLastWhile { it.isLetter() || it in WORD_CHARS }
        if (word.isEmpty()) return ""
        val preceding = beforeCursor.dropLast(word.length).lastOrNull()
        return if (preceding == null || preceding.isWhitespace() || preceding in "(\"“‘-—") word else ""
    }

    /**
     * The part of an ordinary word before the cursor: "" where a new one starts, or null where the
     * text is something else (a path, a number, a name like iPhone).
     */
    fun openWord(beforeCursor: String): String? {
        val last = beforeCursor.lastOrNull()
        if (last == null || last.isWhitespace() || last in "(\"“‘") return ""
        return finishedWord(beforeCursor).takeIf { word -> word.isNotEmpty() && word.drop(1).none { it.isUpperCase() } }
    }

    /** The ordinary word before [word], in lower case, when only a space separates them. */
    fun wordBefore(beforeCursor: String, word: String): String? {
        val rest = beforeCursor.dropLast(word.length)
        if (rest.lastOrNull() != ' ') return null
        return finishedWord(rest.dropLast(1)).lowercase().takeIf { it.isNotEmpty() }
    }

    /** Words worth correcting: ordinary lower-case or Capitalized words, not acronyms or names like iPhone. */
    fun correctable(word: String): Boolean =
        word.isNotEmpty() &&
            word.drop(1).none { it.isUpperCase() } &&
            word.lowercase() !in PROTECTED

    /** The table fix for [word] in its own capitalization, or null. */
    fun tableFix(word: String, separator: String): String? {
        if (!correctable(word)) return null
        if (separator == "." && word.lowercase() in PERIOD_ONLY_SKIPS) return null
        val fixed = FIXES[word.lowercase()] ?: return null
        return matchCase(word, fixed).takeIf { it != word }
    }

    fun matchCase(typed: String, fixed: String): String =
        if (typed.first().isUpperCase()) fixed.replaceFirstChar { it.uppercase() } else fixed

    /**
     * Whether a spell checker's [suggestion] is close enough to apply without asking: a small
     * edit of a word of three letters or more (one edit up to four letters, two beyond).
     */
    fun closeEnough(typed: String, suggestion: String): Boolean {
        if (!correctable(typed) || typed.length < 3 || suggestion.isBlank()) return false
        if (suggestion.equals(typed, ignoreCase = true)) return false // capitalization only
        val limit = if (typed.length <= 4) 1 else 2
        return editDistance(typed.lowercase(), suggestion.lowercase()) <= limit
    }

    /** Damerau-Levenshtein (adjacent swaps count once). */
    fun editDistance(a: String, b: String): Int {
        val d = Array(a.length + 1) { IntArray(b.length + 1) }
        for (i in 0..a.length) d[i][0] = i
        for (j in 0..b.length) d[0][j] = j
        for (i in 1..a.length) {
            for (j in 1..b.length) {
                val cost = if (a[i - 1] == b[j - 1]) 0 else 1
                d[i][j] = minOf(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + cost)
                if (i > 1 && j > 1 && a[i - 1] == b[j - 2] && a[i - 2] == b[j - 1]) {
                    d[i][j] = minOf(d[i][j], d[i - 2][j - 2] + 1)
                }
            }
        }
        return d[a.length][b.length]
    }

    /** A second space after a word becomes ". " */
    fun spaceBecomesPeriod(beforeCursor: String): Boolean =
        beforeCursor.length >= 2 && beforeCursor.last() == ' ' &&
            beforeCursor[beforeCursor.length - 2].let { it.isLetterOrDigit() || it == ')' }

    /** Ordinary text fields only: never passwords, addresses, filters, numbers or no-suggestion fields. */
    fun fieldAllowsCorrection(inputType: Int): Boolean {
        if (inputType and InputType.TYPE_MASK_CLASS != InputType.TYPE_CLASS_TEXT) return false
        if (inputType and InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS != 0) return false
        return when (inputType and InputType.TYPE_MASK_VARIATION) {
            InputType.TYPE_TEXT_VARIATION_URI,
            InputType.TYPE_TEXT_VARIATION_EMAIL_ADDRESS,
            InputType.TYPE_TEXT_VARIATION_PASSWORD,
            InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD,
            InputType.TYPE_TEXT_VARIATION_WEB_EMAIL_ADDRESS,
            InputType.TYPE_TEXT_VARIATION_WEB_PASSWORD,
            InputType.TYPE_TEXT_VARIATION_FILTER -> false
            else -> true
        }
    }
}
