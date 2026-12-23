package org.osiris.android.ime.clipboard

/** What a clip holds, so the drawer can label it and offer just the useful part. Pure Kotlin. */
enum class ClipKind(val label: String) {
    LINK("Link"),
    EMAIL("Email"),
    PHONE("Phone"),
    CODE("Code"),
    TEXT("Text")
}

object ClipKinds {
    private val LINK = Regex("""https?://[^\s<>"')\]]+[^\s<>"')\].,;:!?]""")
    private val EMAIL = Regex("""[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+""")
    private val PHONE = Regex("""\+?\(?\d[\d ().-]{7,}\d""")
    private val CODE_HINTS = Regex(
        """[{};]\s*$|^\s*(def |fun |class |import |from |git |cd |sudo |pip |npm |adb |docker )|=>|::|\|\s*grep""",
        RegexOption.MULTILINE
    )

    fun kindOf(text: String): ClipKind {
        val t = text.trim()
        return when {
            LINK.matches(t) -> ClipKind.LINK
            EMAIL.matches(t) -> ClipKind.EMAIL
            PHONE.matches(t) && t.count { it.isDigit() } in 7..15 -> ClipKind.PHONE
            CODE_HINTS.containsMatchIn(t) -> ClipKind.CODE
            else -> ClipKind.TEXT
        }
    }

    /** Links and addresses inside a longer clip, offered on their own. Nothing when the clip is just one. */
    fun extracts(text: String): List<String> {
        val t = text.trim()
        return (LINK.findAll(t).map { it.value } + EMAIL.findAll(t).map { it.value })
            .filter { it != t }
            .distinct()
            .take(3)
            .toList()
    }
}
