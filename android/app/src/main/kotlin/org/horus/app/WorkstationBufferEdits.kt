package org.horus.app

import androidx.compose.ui.text.TextRange
import androidx.compose.ui.text.input.TextFieldValue

/** Text edits on the editor buffer that keep the cursor in the right place. Pure, JVM-testable. */
object NexusBufferEditOps {
    /** Replaces the selection with [literal], dropping trailing newlines so nothing auto-submits. */
    fun insertLiteral(current: TextFieldValue, literal: String): TextFieldValue {
        val clean = literal.trimEnd('\r', '\n')
        val text = current.text
        val start = current.selection.min.coerceIn(0, text.length)
        val end = current.selection.max.coerceIn(start, text.length)
        val updated = buildString(text.length + clean.length) {
            append(text, 0, start)
            append(clean)
            append(text, end, text.length)
        }
        val nextCursor = (start + clean.length).coerceIn(0, updated.length)
        return current.copy(text = updated, selection = TextRange(nextCursor))
    }

    /** Wraps the selection in [open] and [close] and leaves the cursor inside the pair. */
    fun insertSymmetricPair(current: TextFieldValue, open: String, close: String): TextFieldValue {
        val text = current.text
        val start = current.selection.min.coerceIn(0, text.length)
        val end = current.selection.max.coerceIn(start, text.length)
        val selected = text.substring(start, end)
        val insertion = open + selected + close
        val updated = buildString(text.length + insertion.length) {
            append(text, 0, start)
            append(insertion)
            append(text, end, text.length)
        }
        val cursorInside = (start + open.length + selected.length).coerceIn(0, updated.length)
        return current.copy(text = updated, selection = TextRange(cursorInside))
    }
}
