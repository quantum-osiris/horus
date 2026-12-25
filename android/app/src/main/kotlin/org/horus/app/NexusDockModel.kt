package org.horus.app

/**
 * Pure-Kotlin pieces of the in-app NEXUS keyboard dock, kept apart from Compose so they can be
 * unit-tested on the JVM.
 */
object EditorLineMotion {
    /**
     * The offset one line up or down from [offset], keeping the column when the target line is long
     * enough and stopping at its end when it is not. Up from the first line goes to the start of the
     * text; down from the last line goes to its end.
     */
    fun moveVertical(text: String, offset: Int, up: Boolean): Int {
        val pos = offset.coerceIn(0, text.length)
        val lineStart = text.lastIndexOf('\n', pos - 1) + 1
        val column = pos - lineStart
        return if (up) {
            if (lineStart == 0) return 0
            val prevLineEnd = lineStart - 1
            val prevLineStart = text.lastIndexOf('\n', prevLineEnd - 1) + 1
            prevLineStart + minOf(column, prevLineEnd - prevLineStart)
        } else {
            val lineEnd = text.indexOf('\n', pos)
            if (lineEnd < 0) return text.length
            val nextLineStart = lineEnd + 1
            val nextLineEnd = text.indexOf('\n', nextLineStart).let { if (it < 0) text.length else it }
            nextLineStart + minOf(column, nextLineEnd - nextLineStart)
        }
    }
}

object NexusDockKeys {
    /** Shell symbols for the terminal row: label to inserted text. Cursor keys live in the main deck only. */
    val TERMINAL_SYMBOLS: List<Pair<String, String>> = listOf(
        "|" to " | ",
        "&&" to " && ",
        "||" to " || ",
        "--" to "--",
        "-v" to "-v ",
        "2>&1" to " 2>&1",
        "./" to "./",
        "~/" to "~/",
        "$()" to "\$()",
    )

    /** Every key label in the terminal row, in order. */
    val TERMINAL_ROW: List<String> = listOf("Ctrl", "Esc", "Tab") + TERMINAL_SYMBOLS.map { it.first }

    /** The cursor island in the split (book) deck. ▲ and ▼ move by a line; Home and End go to the line's ends. */
    val SPLIT_NAV_ISLAND: List<String> = listOf("▲", "◀", "▶", "▼", "Home", "End")

    /** The bottom letter row the split and wide decks were missing. */
    val SPLIT_LEFT_BOTTOM: List<String> = listOf("z", "x", "c", "v", "b")
    val SPLIT_RIGHT_BOTTOM: List<String> = listOf("n", "m", ",", ".", "/")
}
