package org.osiris.android.keyboard.ime

import android.os.SystemClock
import android.view.KeyCharacterMap
import android.view.KeyEvent
import android.view.inputmethod.ExtractedTextRequest
import android.view.inputmethod.InputConnection

/**
 * Deterministic contract over an editor connection so pure JVM tests and real Android
 * [InputConnection] instances execute identical composition, literal-commit, and key-event paths.
 */
interface ImeHostConnection {
    fun commitLiteral(text: String, newCursorPosition: Int = 1): Boolean
    fun setComposing(text: String, newCursorPosition: Int = 1): Boolean
    fun finishComposing(): Boolean
    fun deleteSurrounding(beforeLength: Int, afterLength: Int): Boolean
    fun sendHardwareKey(keyCode: Int, metaState: Int = 0): Boolean
    fun getExplicitSelection(): String?
    fun moveCursorBy(deltaChars: Int): Boolean
    fun insertSymmetricPair(open: String, close: String): Boolean
    fun performEditorAction(actionId: Int): Boolean
    fun performContextMenu(menuActionId: Int): Boolean
}

/**
 * Production adapter delegating directly to Android's active [InputConnection] (Requirement 1).
 * Never logs, persists, or mutates committed text.
 */
class AndroidInputConnectionAdapter(
    private val connectionProvider: () -> InputConnection?
) : ImeHostConnection {

    override fun commitLiteral(text: String, newCursorPosition: Int): Boolean {
        val ic = connectionProvider() ?: return false
        return ic.commitText(text, newCursorPosition)
    }

    override fun setComposing(text: String, newCursorPosition: Int): Boolean {
        val ic = connectionProvider() ?: return false
        return ic.setComposingText(text, newCursorPosition)
    }

    override fun finishComposing(): Boolean {
        val ic = connectionProvider() ?: return false
        return ic.finishComposingText()
    }

    override fun deleteSurrounding(beforeLength: Int, afterLength: Int): Boolean {
        val ic = connectionProvider() ?: return false
        return ic.deleteSurroundingText(beforeLength, afterLength)
    }

    override fun sendHardwareKey(keyCode: Int, metaState: Int): Boolean {
        val ic = connectionProvider() ?: return false
        val now = SystemClock.uptimeMillis()
        val down = KeyEvent(
            now,
            now,
            KeyEvent.ACTION_DOWN,
            keyCode,
            0,
            metaState,
            KeyCharacterMap.VIRTUAL_KEYBOARD,
            0,
            KeyEvent.FLAG_SOFT_KEYBOARD or KeyEvent.FLAG_KEEP_TOUCH_MODE
        )
        val up = KeyEvent(
            now,
            now + 5L,
            KeyEvent.ACTION_UP,
            keyCode,
            0,
            metaState,
            KeyCharacterMap.VIRTUAL_KEYBOARD,
            0,
            KeyEvent.FLAG_SOFT_KEYBOARD or KeyEvent.FLAG_KEEP_TOUCH_MODE
        )
        val okDown = ic.sendKeyEvent(down)
        val okUp = ic.sendKeyEvent(up)
        return okDown && okUp
    }

    override fun getExplicitSelection(): String? {
        val ic = connectionProvider() ?: return null
        return ic.getSelectedText(0)?.toString()
    }

    override fun moveCursorBy(deltaChars: Int): Boolean {
        if (deltaChars == 0) return true
        val ic = connectionProvider() ?: return false
        val extracted = ic.getExtractedText(ExtractedTextRequest(), 0)
        if (extracted != null && extracted.text != null) {
            val target = (extracted.selectionEnd + deltaChars).coerceIn(0, extracted.text.length)
            return ic.setSelection(target, target)
        }
        val keyCode = if (deltaChars < 0) KeyEvent.KEYCODE_DPAD_LEFT else KeyEvent.KEYCODE_DPAD_RIGHT
        var allOk = true
        repeat(kotlin.math.abs(deltaChars)) {
            if (!sendHardwareKey(keyCode, 0)) allOk = false
        }
        return allOk
    }

    override fun insertSymmetricPair(open: String, close: String): Boolean {
        val ic = connectionProvider() ?: return false
        ic.beginBatchEdit()
        return try {
            val selected = ic.getSelectedText(0)?.toString()
            if (!selected.isNullOrEmpty()) {
                ic.commitText("$open$selected$close", 1)
            } else {
                val committed = ic.commitText("$open$close", 1)
                val extracted = ic.getExtractedText(ExtractedTextRequest(), 0)
                if (extracted != null && extracted.text != null) {
                    val inside = (extracted.selectionEnd - close.length).coerceAtLeast(0)
                    ic.setSelection(inside, inside)
                }
                committed
            }
        } finally {
            ic.endBatchEdit()
        }
    }

    override fun performEditorAction(actionId: Int): Boolean {
        val ic = connectionProvider() ?: return false
        return ic.performEditorAction(actionId)
    }

    override fun performContextMenu(menuActionId: Int): Boolean {
        val ic = connectionProvider() ?: return false
        return ic.performContextMenuAction(menuActionId)
    }
}

/**
 * Pure JVM fake [ImeHostConnection] for fast off-device unit and property-based testing.
 * Records key events and editor actions so tests can prove zero unintended Enter/Action submission.
 */
class InMemoryHostConnection(
    initialText: String = "",
    initialCursor: Int = initialText.length
) : ImeHostConnection {

    private val buf = StringBuilder(initialText)
    var selectionStart: Int = initialCursor.coerceIn(0, initialText.length)
    var selectionEnd: Int = selectionStart
    var composingStart: Int = -1
    var composingEnd: Int = -1

    data class SentKeyRecord(val keyCode: Int, val metaState: Int)

    val sentKeys = mutableListOf<SentKeyRecord>()
    val performedEditorActions = mutableListOf<Int>()
    val performedContextActions = mutableListOf<Int>()

    fun text(): String = buf.toString()

    override fun commitLiteral(text: String, newCursorPosition: Int): Boolean {
        if (composingStart >= 0 && composingEnd >= composingStart) {
            buf.replace(composingStart, composingEnd, text)
            val pos = if (newCursorPosition > 0) composingStart + text.length else composingStart
            selectionStart = pos.coerceIn(0, buf.length)
            selectionEnd = selectionStart
            composingStart = -1
            composingEnd = -1
            return true
        }
        val lo = minOf(selectionStart, selectionEnd).coerceIn(0, buf.length)
        val hi = maxOf(selectionStart, selectionEnd).coerceIn(0, buf.length)
        buf.replace(lo, hi, text)
        val pos = if (newCursorPosition > 0) lo + text.length else lo
        selectionStart = pos.coerceIn(0, buf.length)
        selectionEnd = selectionStart
        return true
    }

    override fun setComposing(text: String, newCursorPosition: Int): Boolean {
        if (composingStart < 0) {
            val lo = minOf(selectionStart, selectionEnd).coerceIn(0, buf.length)
            val hi = maxOf(selectionStart, selectionEnd).coerceIn(0, buf.length)
            buf.delete(lo, hi)
            composingStart = lo
            composingEnd = lo
        }
        buf.replace(composingStart, composingEnd, text)
        composingEnd = composingStart + text.length
        selectionStart = composingEnd
        selectionEnd = composingEnd
        return true
    }

    override fun finishComposing(): Boolean {
        composingStart = -1
        composingEnd = -1
        return true
    }

    override fun deleteSurrounding(beforeLength: Int, afterLength: Int): Boolean {
        finishComposing()
        if (selectionStart != selectionEnd) {
            val lo = minOf(selectionStart, selectionEnd)
            val hi = maxOf(selectionStart, selectionEnd)
            buf.delete(lo, hi)
            selectionStart = lo
            selectionEnd = lo
            return true
        }
        val startDel = (selectionStart - beforeLength).coerceAtLeast(0)
        val endDel = (selectionEnd + afterLength).coerceAtMost(buf.length)
        if (endDel > startDel) {
            buf.delete(startDel, endDel)
            selectionStart = startDel
            selectionEnd = startDel
        }
        return true
    }

    override fun sendHardwareKey(keyCode: Int, metaState: Int): Boolean {
        sentKeys.add(SentKeyRecord(keyCode, metaState))
        return true
    }

    override fun getExplicitSelection(): String? {
        if (selectionStart == selectionEnd) return null
        val lo = minOf(selectionStart, selectionEnd).coerceIn(0, buf.length)
        val hi = maxOf(selectionStart, selectionEnd).coerceIn(0, buf.length)
        return buf.substring(lo, hi)
    }

    override fun moveCursorBy(deltaChars: Int): Boolean {
        finishComposing()
        val next = (selectionEnd + deltaChars).coerceIn(0, buf.length)
        selectionStart = next
        selectionEnd = next
        return true
    }

    override fun insertSymmetricPair(open: String, close: String): Boolean {
        val selected = getExplicitSelection()
        if (!selected.isNullOrEmpty()) {
            return commitLiteral("$open$selected$close", 1)
        }
        commitLiteral("$open$close", 1)
        return moveCursorBy(-close.length)
    }

    override fun performEditorAction(actionId: Int): Boolean {
        performedEditorActions.add(actionId)
        return true
    }

    override fun performContextMenu(menuActionId: Int): Boolean {
        performedContextActions.add(menuActionId)
        return true
    }
}
