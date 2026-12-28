package org.osiris.android.ime.context

import org.osiris.android.ime.ai.AiAction

/** What the operator is most likely writing here, which decides what Enhance does. */
enum class EnhanceSurface(val label: String, val action: AiAction) {
    CHATBOT("AI chat", AiAction.ENHANCE_PROMPT),
    LINKEDIN("LinkedIn", AiAction.LINKEDIN),
    TERMINAL("Terminal", AiAction.ENHANCE_PROMPT),
    OTHER("Other app", AiAction.REWRITE);

    companion object {
        /** What "This app is…" steps through. A terminal is always recognised, so it is not offered. */
        val CHOICES: List<EnhanceSurface> = listOf(CHATBOT, LINKEDIN, OTHER)
        fun fromName(raw: String?): EnhanceSurface? = CHOICES.firstOrNull { it.name == raw }
    }
}

/**
 * Works out the surface from the app and, in a browser, from the field's own hint when the page
 * gives one. Many pages give none, so the operator can set it per app; that choice wins.
 */
object EnhanceSurfaceClassifier {

    /** App ids checked on their Google Play pages. */
    private val CHATBOT_APPS = setOf(
        "com.openai.chatgpt",
        "com.anthropic.claude",
        "ai.x.grok",
        "com.larus.wolf",
        "com.facebook.stella",
        // Not checked there; a wrong id here only means that app isn't recognised by itself.
        "com.google.android.apps.bard",
        "ai.perplexity.app.android",
        "com.microsoft.copilot",
        "com.deepseek.chat",
        "ai.mistral.chat"
    )
    private val LINKEDIN_APPS = setOf("com.linkedin.android")

    private val CHATBOT_HINT = Regex(
        """(?i)\b(message|ask|reply to|chat with|talk to|prompt)\b.{0,20}\b(chatgpt|claude|gemini|grok|copilot|perplexity|deepseek|mistral|le chat|meta ai|llama)\b|\bask anything\b"""
    )
    private val LINKEDIN_HINT = Regex("""(?i)\bwhat do you want to talk about\b|\bshare your thoughts\b""")

    fun classify(
        targetPackage: String,
        fieldHints: List<String?> = emptyList(),
        choices: Map<String, EnhanceSurface> = emptyMap()
    ): EnhanceSurface {
        val pkg = targetPackage.trim()
        val hints = fieldHints.filterNotNull()
        return when {
            pkg == KeyboardContextClassifier.TERMUX_PACKAGE -> EnhanceSurface.TERMINAL
            choices[pkg] != null -> choices.getValue(pkg)
            pkg in LINKEDIN_APPS -> EnhanceSurface.LINKEDIN
            pkg in CHATBOT_APPS -> EnhanceSurface.CHATBOT
            hints.any { CHATBOT_HINT.containsMatchIn(it) } -> EnhanceSurface.CHATBOT
            hints.any { LINKEDIN_HINT.containsMatchIn(it) } -> EnhanceSurface.LINKEDIN
            else -> EnhanceSurface.OTHER
        }
    }

    /** The next choice for "This app is…": automatic, then each surface, then automatic again. */
    fun nextChoice(current: EnhanceSurface?): EnhanceSurface? {
        val at = EnhanceSurface.CHOICES.indexOf(current)
        return if (current == null) EnhanceSurface.CHOICES.first() else EnhanceSurface.CHOICES.getOrNull(at + 1)
    }

    fun encodeChoices(choices: Map<String, EnhanceSurface>): String =
        choices.entries.sortedBy { it.key }.joinToString("\n") { "${it.key}=${it.value.name}" }

    fun decodeChoices(raw: String?): Map<String, EnhanceSurface> =
        raw.orEmpty().lines().mapNotNull { line ->
            val surface = EnhanceSurface.fromName(line.substringAfter('=', ""))
            surface?.let { line.substringBefore('=') to it }
        }.toMap()
}
