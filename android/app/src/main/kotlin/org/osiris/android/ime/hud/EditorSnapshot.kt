package org.osiris.android.ime.hud

import android.view.inputmethod.ExtractedTextRequest
import android.view.inputmethod.InputConnection
import org.osiris.android.ime.context.PendingSend

/** Only the selected span (or whole field when unselected) becomes model input.
 * The local digest also binds the surrounding editor and exact cursor position.
 */
internal data class EditorSnapshot(
    val source: String,
    val selected: Boolean,
    val start: Int,
    val end: Int,
    val offset: Int,
    val digest: String
) {
    companion object {
        fun read(ic: InputConnection?): EditorSnapshot {
            val extracted = ic?.getExtractedText(ExtractedTextRequest(), 0)
            val field = extracted?.text?.toString().orEmpty()
            val selection = ic?.getSelectedText(0)?.toString().orEmpty()
            val a = extracted?.selectionStart ?: -1
            val b = extracted?.selectionEnd ?: -1
            val offset = extracted?.startOffset ?: 0
            // A selected blank or an unreadable selection never grants access to the whole field.
            val selected = selection.isNotEmpty() || a != b
            return EditorSnapshot(
                if (selected) selection else field, selected,
                minOf(a, b).coerceAtLeast(0), maxOf(a, b).coerceAtLeast(0), offset.coerceAtLeast(0),
                PendingSend.binding(field, selection, a.toString(), b.toString(), offset.toString())
            )
        }
    }
}
