package org.osiris.android.keyboard.ui

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.view.inputmethod.ExtractedTextRequest
import android.view.inputmethod.InputConnection
import kotlin.concurrent.thread

/**
 * System-wide HORUS keyboard intelligence bridge ("Enhance", "Advance", "Task",
 * "Research", "Context", "Ask HORUS", and "ISIS" handoff).
 *
 * Zero network permissions or socket classes in :keyboard: all runtime requests
 * traverse signature-protected ContentProvider `content://org.horus.app.ask`.
 * Reads selection (or text before cursor) only on explicit user tap and modifies
 * the host field only when Replace / Insert is tapped.
 */
class HorusAssist(
    private val context: Context,
    private val connection: () -> InputConnection?,
    private val isSensitive: () -> Boolean,
    private val onChange: () -> Unit,
) {
    data class State(
        val method: String,
        val source: String,
        val selected: Boolean,
        val iteration: Int = 1,
        val text: String? = null,
        val error: String? = null,
        val missionId: String? = null,
    ) {
        val busy get() = text == null && error == null
        val replacesSource get() = method == "fix" || method == "advance"
    }

    var state: State? = null
        private set
    private var generation = 0
    private val main = Handler(Looper.getMainLooper())

    fun request(method: String, overrideInput: String? = null) {
        if (isSensitive()) return
        val ic = connection()
        ic?.finishComposingText()
        val prev = state
        val selection = ic?.getSelectedText(0)?.toString().orEmpty()
        val rawSource = selection.ifEmpty { ic?.getTextBeforeCursor(MAX, 0)?.toString().orEmpty() }
        val anchorSource = if (overrideInput != null && prev != null) prev.source else rawSource
        val anchorSelected = if (overrideInput != null && prev != null) prev.selected else selection.isNotEmpty()
        val queryText = (overrideInput ?: rawSource).take(MAX)

        if (queryText.isBlank() && method != "context") {
            state = State(method, "", false, error = "Type or select something first")
            onChange()
            return
        }
        val nextIteration = if (overrideInput != null && prev != null && prev.method == method) {
            prev.iteration + 1
        } else {
            1
        }
        val mine = ++generation
        state = State(
            method = method,
            source = anchorSource,
            selected = anchorSelected,
            iteration = nextIteration,
        )
        onChange()
        val extras = Bundle().apply {
            putInt("iteration", nextIteration)
        }
        thread {
            val result = runCatching {
                context.contentResolver.call(
                    Uri.parse("content://org.horus.app.ask"),
                    method,
                    queryText,
                    extras,
                )
            }
            main.post {
                if (mine != generation) return@post
                val bundle = result.getOrNull()
                state = state?.copy(
                    text = bundle?.getString("text"),
                    error = bundle?.getString("error")
                        ?: if (bundle == null) "Install and connect the HORUS app" else null,
                    missionId = bundle?.getString("mission_id"),
                )
                onChange()
            }
        }
    }

    /** Recursively refines the current preview without losing the original editor anchor. */
    fun advanceAgain() {
        val ready = state ?: return
        val current = ready.text?.takeIf { it.isNotBlank() } ?: return
        request("advance", overrideInput = current)
    }

    /** Promotes either the refined preview or current selection directly into a HORUS mission. */
    fun promotePreviewToTask() {
        val ready = state
        val payload = ready?.text?.takeIf { it.isNotBlank() }
        request("task", overrideInput = payload)
    }

    /** Opens HORUS app directly into ISIS voice, Brief, Developer, or Research with optional draft. */
    fun launchHorusSurface(targetTab: String) {
        if (isSensitive()) return
        val ic = connection()
        val selection = ic?.getSelectedText(0)?.toString().orEmpty()
        val draft = state?.text ?: selection.ifEmpty { ic?.getTextBeforeCursor(1200, 0)?.toString().orEmpty() }
        runCatching {
            val intent = Intent("org.horus.app.ACTION_INGEST").apply {
                setPackage("org.horus.app")
                putExtra("horus_target_tab", targetTab)
                if (draft.isNotBlank() && targetTab != "brief") {
                    putExtra(Intent.EXTRA_TEXT, draft.trim())
                }
                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)
            }
            context.startActivity(intent)
        }
    }

    fun insert() {
        val ready = state ?: return
        val answer = ready.text ?: return
        val ic = connection() ?: return
        ic.finishComposingText()
        if (ready.replacesSource && ready.source.isNotEmpty()) {
            val now = if (ready.selected) {
                ic.getSelectedText(0)?.toString()
            } else {
                ic.getTextBeforeCursor(MAX, 0)?.toString()
            }
            if (now != ready.source) {
                state = ready.copy(text = null, error = "The text changed; run ${ready.method} again")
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
            val prefix = if (ready.source.isEmpty()) "" else "\n"
            ic.commitText("$prefix$answer", 1)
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
