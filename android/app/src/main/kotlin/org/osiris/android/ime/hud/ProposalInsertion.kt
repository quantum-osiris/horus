package org.osiris.android.ime.hud

/**
 * Where a reviewed AI result goes. Pure Kotlin, JVM unit-testable.
 *
 * Replace swaps the selection (or the whole field) for the result. Insert below keeps the
 * source and puts the result on a new line after it, which suits code and circuits generated
 * from a description.
 */
object ProposalInsertion {

    /**
     * Absolute cursor position for Insert below: just after the selection when there was one,
     * otherwise the end of the field. [startOffset] and [fieldLength] describe the extracted text.
     */
    fun insertBelowCursor(
        hadSelection: Boolean,
        selectionStart: Int,
        selectionEnd: Int,
        startOffset: Int,
        fieldLength: Int
    ): Int {
        val base = startOffset.coerceAtLeast(0)
        val end = base + fieldLength.coerceAtLeast(0)
        return if (hadSelection && selectionEnd > selectionStart) {
            (base + selectionEnd).coerceIn(base, end)
        } else {
            end
        }
    }

    /** Starts the result on its own line unless the cursor already is at a line start. */
    fun insertBelowText(result: String, charBeforeCursor: Char?): String =
        if (charBeforeCursor == null || charBeforeCursor == '\n') result else "\n$result"

    /**
     * In a terminal every newline is stripped before commit so nothing runs, which would
     * flatten a multi-line result into nonsense. There, only a single-line result may go into
     * the field; a longer one can still be copied.
     */
    fun mayCommit(terminalContext: Boolean, result: String): Boolean =
        result.isNotBlank() && (!terminalContext || result.trim().none { it == '\n' || it == '\r' })
}
