package org.osiris.android.keyboard.ui

import android.content.Context
import android.net.Uri
import android.os.Handler
import android.os.Looper
import android.view.inputmethod.ExtractedTextRequest
import android.view.inputmethod.InputConnection
import kotlin.concurrent.thread

/**
 * "Ask HORUS" and "Fix text". Reads the selection, or the text before the cursor,
 * only when tapped; changes the field only when Insert is tapped.
 */
class HorusAssist(
    private val context: Context,
    private val connection: () -> InputConnection?,
    private val isSensitive: () -> Boolean,
    private val onChange: () -> Unit,
) {
    data class State(val method: String, val source: String, val selected: Boolean, val text: String? = null, val error: String? = null) {
        val busy get() = text == null && error == null
    }

    var state: State? = null
        private set
    private var generation = 0
    private val main = Handler(Looper.getMainLooper())

    fun request(method: String) {
        if (isSensitive()) return
        val ic = connection() ?: return
        ic.finishComposingText()
        val selection = ic.getSelectedText(0)?.toString().orEmpty()
        val source = selection.ifEmpty { ic.getTextBeforeCursor(MAX, 0)?.toString().orEmpty() }
        if (source.isBlank()) {
            state = State(method, "", false, error = "Type or select something first")
            onChange()
            return
        }
        val mine = ++generation
        state = State(method, source, selection.isNotEmpty())
        onChange()
        thread {
            val result = runCatching {
                context.contentResolver.call(Uri.parse("content://org.horus.app.ask"), method, source, null)
            }
            main.post {
                if (mine != generation) return@post
                val bundle = result.getOrNull()
                state = state?.copy(
                    text = bundle?.getString("text"),
                    error = bundle?.getString("error") ?: if (bundle == null) "Install and connect the HORUS app" else null,
                )
                onChange()
            }
        }
    }

    fun insert() {
        val ready = state ?: return
        val answer = ready.text ?: return
        val ic = connection() ?: return
        ic.finishComposingText()
        if (ready.method == "fix") {
            // Replace only what was read, and only if it is still there.
            val now = if (ready.selected) ic.getSelectedText(0)?.toString() else ic.getTextBeforeCursor(MAX, 0)?.toString()
            if (now != ready.source) {
                state = ready.copy(text = null, error = "The text changed; tap Fix again")
                onChange()
                return
            }
            ic.beginBatchEdit()
            if (!ready.selected) ic.deleteSurroundingText(ready.source.length, 0)
            ic.commitText(answer, 1)
            ic.endBatchEdit()
        } else {
            ic.beginBatchEdit()
            if (ready.selected) {
                ic.getExtractedText(ExtractedTextRequest(), 0)?.let {
                    val end = it.startOffset + maxOf(it.selectionStart, it.selectionEnd)
                    ic.setSelection(end, end)
                }
            }
            ic.commitText("\n$answer", 1)
            ic.endBatchEdit()
        }
        dismiss()
    }

    fun dismiss() {
        generation++
        if (state == null) return
        state = null
        onChange()
    }

    private companion object { const val MAX = 4000 }
}
