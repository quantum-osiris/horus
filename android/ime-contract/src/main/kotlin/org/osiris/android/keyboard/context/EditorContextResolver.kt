package org.osiris.android.keyboard.context

import android.text.InputType
import android.view.WindowManager
import android.view.inputmethod.EditorInfo
import android.view.inputmethod.ExtractedTextRequest
import android.view.inputmethod.InputConnection

enum class ContextScope {
    PROMPT_TO_DRAFT,    // Empty editor -> inline prompt input ("What do you want to write?")
    SELECTED_SPAN,      // Multi-word selection -> rewrite highlighted range
    FULL_FIELD          // Full editor buffer -> rewrite complete draft
}

enum class EnhancePreset(val label: String, val wireId: String) {
    GROUNDED_SYS024("SYS-024 Grounded", "grounded_sys024"),
    OUTREACH_EXEC("Outreach", "outreach_exec"),
    CONCISE("Tighten", "concise"),
    CODE_QASM_DNA("Code / QASM / DNA", "code_qasm_dna")
}

data class PrivacyEvaluation(
    val bypass: Boolean,
    val reason: String
)

data class ResolvedEditorContext(
    val privacy: PrivacyEvaluation,
    val activeScope: ContextScope,
    val selectedText: String,
    val fullText: String,
    val selectionStart: Int,
    val selectionEnd: Int,
    val canToggleSelectionVsFull: Boolean
) {
    fun targetPayload(overrideScope: ContextScope? = null): String {
        if (privacy.bypass) return ""
        return when (overrideScope ?: activeScope) {
            ContextScope.PROMPT_TO_DRAFT -> ""
            ContextScope.SELECTED_SPAN -> selectedText
            ContextScope.FULL_FIELD -> fullText
        }
    }
}

data class FirewallAuditResult(
    val passed: Boolean,
    val sanitizedText: String,
    val violations: List<String>
)

/**
 * Pure Kotlin editor buffer abstraction enabling identical behavior on Android InputConnection
 * and deterministic off-device JVM unit tests.
 */
interface EditorBufferPort {
    fun fullText(): String
    fun selectionRange(): IntRange
    fun textBeforeCursor(maxChars: Int): String
    fun textAfterCursor(maxChars: Int): String
    fun beginBatch()
    fun endBatch()
    fun setSelection(start: Int, end: Int)
    fun commitText(text: String, newCursorPosition: Int = 1)
}

class AndroidEditorBufferPort(
    private val ic: InputConnection
) : EditorBufferPort {
    override fun fullText(): String =
        ic.getExtractedText(ExtractedTextRequest(), 0)?.text?.toString().orEmpty()

    override fun selectionRange(): IntRange {
        val ext = ic.getExtractedText(ExtractedTextRequest(), 0) ?: return 0..0
        val len = ext.text?.length ?: 0
        val rawStart = ext.selectionStart
        val rawEnd = ext.selectionEnd
        if (rawStart < 0 || rawEnd < 0) return len..len
        val lo = minOf(rawStart, rawEnd).coerceIn(0, len)
        val hi = maxOf(rawStart, rawEnd).coerceIn(lo, len)
        return lo..hi
    }

    override fun textBeforeCursor(maxChars: Int): String =
        ic.getTextBeforeCursor(maxChars, 0)?.toString().orEmpty()

    override fun textAfterCursor(maxChars: Int): String =
        ic.getTextAfterCursor(maxChars, 0)?.toString().orEmpty()

    override fun beginBatch() {
        ic.beginBatchEdit()
    }

    override fun endBatch() {
        ic.endBatchEdit()
    }

    override fun setSelection(start: Int, end: Int) {
        ic.setSelection(start, end)
    }

    override fun commitText(text: String, newCursorPosition: Int) {
        ic.commitText(text, newCursorPosition)
    }
}

class InMemoryEditorBufferPort(
    initialText: String = "",
    initialSelectionStart: Int = initialText.length,
    initialSelectionEnd: Int = initialSelectionStart
) : EditorBufferPort {
    private val buffer = StringBuilder(initialText)
    var selStart: Int = minOf(initialSelectionStart, initialSelectionEnd).coerceIn(0, initialText.length)
    var selEnd: Int = maxOf(initialSelectionStart, initialSelectionEnd).coerceIn(selStart, initialText.length)
    var batchDepth: Int = 0
        private set

    override fun fullText(): String = buffer.toString()

    override fun selectionRange(): IntRange = selStart..selEnd

    override fun textBeforeCursor(maxChars: Int): String {
        val lo = (selStart - maxChars).coerceAtLeast(0)
        return buffer.substring(lo, selStart)
    }

    override fun textAfterCursor(maxChars: Int): String {
        val hi = (selEnd + maxChars).coerceAtMost(buffer.length)
        return buffer.substring(selEnd, hi)
    }

    override fun beginBatch() {
        batchDepth++
    }

    override fun endBatch() {
        batchDepth = (batchDepth - 1).coerceAtLeast(0)
    }

    override fun setSelection(start: Int, end: Int) {
        val lo = minOf(start, end).coerceIn(0, buffer.length)
        val hi = maxOf(start, end).coerceIn(lo, buffer.length)
        selStart = lo
        selEnd = hi
    }

    override fun commitText(text: String, newCursorPosition: Int) {
        buffer.replace(selStart, selEnd, text)
        val cursor = if (newCursorPosition > 0) selStart + text.length else selStart
        selStart = cursor.coerceIn(0, buffer.length)
        selEnd = selStart
    }
}

private class UndoEntry(
    var fullSnapshot: CharArray,
    val cursorOffset: Int
) {
    fun zeroize() {
        fullSnapshot.fill('\u0000')
        fullSnapshot = CharArray(0)
    }
}

object SovereignTextGuard {
    private val SENSITIVE_AUTOFILL_HINTS = setOf(
        "password", "newpassword", "smsotpcode", "emailotpcode",
        "2faappotpcode", "creditcardnumber", "creditcardsecuritycode"
    )

    private val SYS024_RETRACTED_TOKENS = listOf(
        "51.843", "0.97871", "2.176435e-8", "46.98", "0.7734"
    )

    private val SYS025_BLOCKED_PATTERNS = listOf(
        Regex("""\beval\s*\("""),
        Regex("""\bexec\s*\("""),
        Regex("""\bcompile\s*\("""),
        Regex("""\b__import__\s*\(""")
    )

    fun evaluatePrivacy(
        inputType: Int,
        imeOptions: Int = 0,
        autofillHints: Array<String>? = null,
        hostWindowFlags: Int = 0
    ): PrivacyEvaluation {
        if (inputType == InputType.TYPE_NULL) {
            return PrivacyEvaluation(bypass = true, reason = "MISSING_OR_NULL_INPUT_TYPE")
        }
        val cls = inputType and InputType.TYPE_MASK_CLASS
        val variation = inputType and InputType.TYPE_MASK_VARIATION

        if (cls == InputType.TYPE_CLASS_TEXT && (
                variation == InputType.TYPE_TEXT_VARIATION_PASSWORD ||
                    variation == InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD ||
                    variation == InputType.TYPE_TEXT_VARIATION_WEB_PASSWORD
                )
        ) {
            return PrivacyEvaluation(bypass = true, reason = "TEXT_PASSWORD_VARIATION")
        }

        if (cls == InputType.TYPE_CLASS_NUMBER &&
            variation == InputType.TYPE_NUMBER_VARIATION_PASSWORD
        ) {
            return PrivacyEvaluation(bypass = true, reason = "NUMBER_PASSWORD_VARIATION")
        }

        if ((imeOptions and EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING) != 0) {
            return PrivacyEvaluation(bypass = true, reason = "NO_PERSONALIZED_LEARNING")
        }

        val hasSensitiveHint = autofillHints?.any { hint ->
            hint.lowercase() in SENSITIVE_AUTOFILL_HINTS
        } == true
        if (hasSensitiveHint) {
            return PrivacyEvaluation(bypass = true, reason = "SENSITIVE_AUTOFILL_HINT")
        }

        if ((hostWindowFlags and WindowManager.LayoutParams.FLAG_SECURE) != 0) {
            return PrivacyEvaluation(bypass = true, reason = "HOST_WINDOW_FLAG_SECURE")
        }

        return PrivacyEvaluation(bypass = false, reason = "SAFE_STANDARD_EDITOR")
    }

    fun evaluatePrivacy(editorInfo: EditorInfo?, hostWindowFlags: Int = 0): PrivacyEvaluation {
        if (editorInfo == null) {
            return PrivacyEvaluation(bypass = true, reason = "MISSING_EDITOR_INFO")
        }
        return evaluatePrivacy(
            inputType = editorInfo.inputType,
            imeOptions = editorInfo.imeOptions,
            autofillHints = null,
            hostWindowFlags = hostWindowFlags
        )
    }

    fun auditAndSanitize(raw: String, checkAstPrimitives: Boolean = false): FirewallAuditResult {
        val violations = mutableListOf<String>()
        var cleaned = buildString(raw.length) {
            for (ch in raw) {
                val c = ch.code
                val isBidi = c in 0x202A..0x202E || c in 0x2066..0x2069
                val isZeroWidth = c in 0x200B..0x200F || c == 0xFEFF
                val isControl = (c in 0x0000..0x001F && c != 0x09 && c != 0x0A) || (c in 0x007F..0x009F)
                if (isBidi || isZeroWidth || isControl) {
                    violations += "SYS-021 stripped hidden/control codepoint U+%04X".format(c)
                } else {
                    append(ch)
                }
            }
        }

        for (retracted in SYS024_RETRACTED_TOKENS) {
            if (cleaned.contains(retracted)) {
                violations += "SYS-024 retracted constant blocked: $retracted"
                cleaned = cleaned.replace(retracted, "[REDACTED_SYS024]")
            }
        }

        if (checkAstPrimitives) {
            for (pattern in SYS025_BLOCKED_PATTERNS) {
                if (pattern.containsMatchIn(cleaned)) {
                    violations += "SYS-025 unsafe dynamic primitive: ${pattern.pattern}"
                }
            }
        }

        val hardBlocked = checkAstPrimitives && violations.any { it.startsWith("SYS-025") }
        return FirewallAuditResult(
            passed = !hardBlocked,
            sanitizedText = cleaned,
            violations = violations
        )
    }
}

class EditorContextResolver(private val maxUndoDepth: Int = 16) {

    private val undoStack = ArrayDeque<UndoEntry>(maxUndoDepth)
    private val redoStack = ArrayDeque<UndoEntry>(maxUndoDepth)

    fun resolve(
        port: EditorBufferPort?,
        privacy: PrivacyEvaluation
    ): ResolvedEditorContext {
        if (privacy.bypass || port == null) {
            return ResolvedEditorContext(
                privacy = privacy,
                activeScope = ContextScope.PROMPT_TO_DRAFT,
                selectedText = "",
                fullText = "",
                selectionStart = 0,
                selectionEnd = 0,
                canToggleSelectionVsFull = false
            )
        }

        val full = port.fullText()
        val range = port.selectionRange()
        val selStart = range.first.coerceIn(0, full.length)
        val selEnd = range.last.coerceIn(selStart, full.length)
        val selected = if (selEnd > selStart) full.substring(selStart, selEnd) else ""

        // Fix for `/enhance You`: a single highlighted token (< 2 words and <= 12 chars)
        // when the editor contains a longer draft defaults to FULL_FIELD with a 1-tap toggle.
        val wordCount = selected.trim().split(Regex("""\s+""")).count { it.isNotEmpty() }
        val isSubstantiveSelection = selected.isNotBlank() && (wordCount >= 2 || selected.length > 12)

        val scope = when {
            full.isBlank() -> ContextScope.PROMPT_TO_DRAFT
            isSubstantiveSelection -> ContextScope.SELECTED_SPAN
            else -> ContextScope.FULL_FIELD
        }

        return ResolvedEditorContext(
            privacy = privacy,
            activeScope = scope,
            selectedText = selected,
            fullText = full,
            selectionStart = selStart,
            selectionEnd = selEnd,
            canToggleSelectionVsFull = selected.isNotBlank() && full.length > selected.length
        )
    }

    fun resolve(
        ic: InputConnection?,
        editorInfo: EditorInfo?,
        hostWindowFlags: Int = 0
    ): ResolvedEditorContext {
        val privacy = SovereignTextGuard.evaluatePrivacy(editorInfo, hostWindowFlags)
        return resolve(ic?.let { AndroidEditorBufferPort(it) }, privacy)
    }

    fun commitReviewedPrompt(
        port: EditorBufferPort?,
        privacy: PrivacyEvaluation,
        reviewedText: String,
        appliedScope: ContextScope,
        smartBoundaryPadding: Boolean = true
    ): Boolean {
        if (port == null || privacy.bypass) return false
        val audit = SovereignTextGuard.auditAndSanitize(reviewedText, checkAstPrimitives = false)
        val cleanPayload = audit.sanitizedText.trim('\r', '\n').trim()
        if (cleanPayload.isEmpty()) return false

        captureSnapshot(port, undoStack)
        clearStack(redoStack)

        port.beginBatch()
        return try {
            when (appliedScope) {
                ContextScope.FULL_FIELD -> {
                    val current = port.fullText()
                    port.setSelection(0, current.length)
                    port.commitText(cleanPayload, 1)
                }
                ContextScope.SELECTED_SPAN, ContextScope.PROMPT_TO_DRAFT -> {
                    val padded = if (smartBoundaryPadding) {
                        applySmartDelimiters(port, cleanPayload)
                    } else {
                        cleanPayload
                    }
                    port.commitText(padded, 1)
                }
            }
            true
        } finally {
            port.endBatch()
        }
    }

    fun commitReviewedPrompt(
        ic: InputConnection?,
        editorInfo: EditorInfo?,
        reviewedText: String,
        appliedScope: ContextScope,
        smartBoundaryPadding: Boolean = true
    ): Boolean {
        val privacy = SovereignTextGuard.evaluatePrivacy(editorInfo)
        return commitReviewedPrompt(
            port = ic?.let { AndroidEditorBufferPort(it) },
            privacy = privacy,
            reviewedText = reviewedText,
            appliedScope = appliedScope,
            smartBoundaryPadding = smartBoundaryPadding
        )
    }

    /**
     * Prevents "osiris-androidRun" / "testsClean" concatenation when inserting chips or pastes.
     */
    fun applySmartDelimiters(port: EditorBufferPort, payload: String): String {
        if (payload.isEmpty()) return payload
        val before = port.textBeforeCursor(1)
        val after = port.textAfterCursor(1)

        val needsLeadingSpace = before.isNotEmpty() &&
            !before[0].isWhitespace() &&
            before[0] !in charArrayOf('(', '[', '{', '/', '"', '\'') &&
            !payload.first().isWhitespace() &&
            payload.first() !in charArrayOf('.', ',', ';', ':', '!', '?', ')', ']', '}')

        val needsTrailingSpace = after.isNotEmpty() &&
            !after[0].isWhitespace() &&
            after[0].isLetterOrDigit() &&
            !payload.last().isWhitespace()

        return buildString(payload.length + 2) {
            if (needsLeadingSpace) append(' ')
            append(payload)
            if (needsTrailingSpace) append(' ')
        }
    }

    fun recordSnapshotBeforeDestructiveEdit(port: EditorBufferPort?, privacyBypass: Boolean) {
        if (port == null || privacyBypass) return
        captureSnapshot(port, undoStack)
        clearStack(redoStack)
    }

    fun undo(port: EditorBufferPort?, privacyBypass: Boolean): Boolean {
        if (port == null || privacyBypass) return false
        val previous = undoStack.removeLastOrNull() ?: return false
        captureSnapshot(port, redoStack)
        restoreSnapshot(port, previous)
        previous.zeroize()
        return true
    }

    fun undo(ic: InputConnection?, editorInfo: EditorInfo?): Boolean =
        undo(ic?.let { AndroidEditorBufferPort(it) }, SovereignTextGuard.evaluatePrivacy(editorInfo).bypass)

    fun redo(port: EditorBufferPort?, privacyBypass: Boolean): Boolean {
        if (port == null || privacyBypass) return false
        val next = redoStack.removeLastOrNull() ?: return false
        captureSnapshot(port, undoStack)
        restoreSnapshot(port, next)
        next.zeroize()
        return true
    }

    fun redo(ic: InputConnection?, editorInfo: EditorInfo?): Boolean =
        redo(ic?.let { AndroidEditorBufferPort(it) }, SovereignTextGuard.evaluatePrivacy(editorInfo).bypass)

    fun canUndo(): Boolean = undoStack.isNotEmpty()
    fun canRedo(): Boolean = redoStack.isNotEmpty()
    fun undoDepth(): Int = undoStack.size

    /**
     * Mandatory call inside OsirisSmartKeyboardService.onFinishInput() and low-memory trim events.
     */
    fun zeroizeSession() {
        clearStack(undoStack)
        clearStack(redoStack)
    }

    private fun captureSnapshot(port: EditorBufferPort, target: ArrayDeque<UndoEntry>) {
        val full = port.fullText()
        val chars = full.toCharArray()
        val cursor = port.selectionRange().last.coerceIn(0, chars.size)
        if (target.size >= maxUndoDepth) {
            target.removeFirst().zeroize()
        }
        target.addLast(UndoEntry(fullSnapshot = chars, cursorOffset = cursor))
    }

    private fun restoreSnapshot(port: EditorBufferPort, entry: UndoEntry) {
        val currentLen = port.fullText().length
        val restored = String(entry.fullSnapshot)
        port.beginBatch()
        try {
            port.setSelection(0, currentLen)
            port.commitText(restored, 1)
            val clamped = entry.cursorOffset.coerceIn(0, restored.length)
            port.setSelection(clamped, clamped)
        } finally {
            port.endBatch()
        }
    }

    private fun clearStack(stack: ArrayDeque<UndoEntry>) {
        while (stack.isNotEmpty()) {
            stack.removeLast().zeroize()
        }
    }
}
