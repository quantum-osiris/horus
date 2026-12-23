package org.osiris.android.ime

import android.text.InputType
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.osiris.android.ime.ai.AiAction
import org.osiris.android.ime.clipboard.ClipKind
import org.osiris.android.ime.clipboard.ClipKinds
import org.osiris.android.ime.typing.TypingRules
import org.osiris.android.ime.ui.KeyRole
import org.osiris.android.ime.ui.KeyboardLayoutModel

class TypingAndSmartFeaturesTest {

    @Test
    fun tableFixesKeepCapitalizationAndLeaveNamesAlone() {
        assertEquals("don't", TypingRules.tableFix("dont", " "))
        assertEquals("Don't", TypingRules.tableFix("Dont", " "))
        assertEquals("I", TypingRules.tableFix("i", " "))
        assertEquals("I'm", TypingRules.tableFix("im", ","))
        assertNull(TypingRules.tableFix("i", ".")) // "i.e." stays
        assertNull(TypingRules.tableFix("IM", " ")) // acronym
        assertNull(TypingRules.tableFix("iPhone", " "))
        assertNull(TypingRules.tableFix("its", " "))
        assertNull(TypingRules.tableFix("horus", " "))
    }

    @Test
    fun onlyAWholeWordIsCorrected() {
        assertEquals("dont", TypingRules.finishedWord("I dont"))
        assertEquals("dont", TypingRules.finishedWord("(dont"))
        assertEquals("", TypingRules.finishedWord("src/dont"))
        assertEquals("", TypingRules.finishedWord("foo.teh"))
        assertEquals("", TypingRules.finishedWord("user_teh"))
        assertEquals("", TypingRules.finishedWord("ends with space "))
    }

    @Test
    fun spellSuggestionsApplyOnlyWhenClose() {
        assertTrue(TypingRules.closeEnough("recieve", "receive"))
        assertTrue(TypingRules.closeEnough("keybaord", "keyboard"))
        assertTrue(TypingRules.closeEnough("wrod", "word"))
        assertFalse(TypingRules.closeEnough("flaky", "flask and more"))
        assertFalse(TypingRules.closeEnough("dnalang", "dialing"))
        assertFalse(TypingRules.closeEnough("ab", "an"))
        assertFalse(TypingRules.closeEnough("cat", "cat"))
    }

    @Test
    fun secondSpaceAfterAWordBecomesAPeriod() {
        assertTrue(TypingRules.spaceBecomesPeriod("done "))
        assertTrue(TypingRules.spaceBecomesPeriod("(ok) "))
        assertFalse(TypingRules.spaceBecomesPeriod("done. "))
        assertFalse(TypingRules.spaceBecomesPeriod("done  "))
        assertFalse(TypingRules.spaceBecomesPeriod(" "))
    }

    @Test
    fun correctionIsOffForSecretAndAddressFields() {
        val text = InputType.TYPE_CLASS_TEXT
        assertTrue(TypingRules.fieldAllowsCorrection(text or InputType.TYPE_TEXT_FLAG_CAP_SENTENCES))
        assertTrue(TypingRules.fieldAllowsCorrection(text or InputType.TYPE_TEXT_VARIATION_SHORT_MESSAGE))
        assertFalse(TypingRules.fieldAllowsCorrection(text or InputType.TYPE_TEXT_VARIATION_PASSWORD))
        assertFalse(TypingRules.fieldAllowsCorrection(text or InputType.TYPE_TEXT_VARIATION_URI))
        assertFalse(TypingRules.fieldAllowsCorrection(text or InputType.TYPE_TEXT_VARIATION_EMAIL_ADDRESS))
        assertFalse(TypingRules.fieldAllowsCorrection(text or InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS))
        assertFalse(TypingRules.fieldAllowsCorrection(InputType.TYPE_CLASS_NUMBER))
        assertFalse(TypingRules.fieldAllowsCorrection(InputType.TYPE_NULL))
    }

    @Test
    fun clipsAreLabelledAndUsefulPartsPulledOut() {
        assertEquals(ClipKind.LINK, ClipKinds.kindOf("https://example.com/a?b=1"))
        assertEquals(ClipKind.EMAIL, ClipKinds.kindOf("someone@example.com"))
        assertEquals(ClipKind.PHONE, ClipKinds.kindOf("+1 (555) 010-2030"))
        assertEquals(ClipKind.CODE, ClipKinds.kindOf("git status"))
        assertEquals(ClipKind.CODE, ClipKinds.kindOf("def f():\n    return 1"))
        assertEquals(ClipKind.TEXT, ClipKinds.kindOf("see you at 5"))
        assertEquals(
            listOf("https://example.com/x", "a@b.org"),
            ClipKinds.extracts("Docs are at https://example.com/x. Mail a@b.org")
        )
        assertEquals(emptyList<String>(), ClipKinds.extracts("https://example.com/x"))
    }

    @Test
    fun everyPartOfARowBelongsToAKey() {
        val rows = KeyboardLayoutModel.unifiedRows(showNumberRow = true, terminalContext = false)
        val (left, right) = KeyboardLayoutModel.splitPanes(showNumberRow = true, terminalContext = false)
        (rows + left + right).forEach { row ->
            val slots = KeyboardLayoutModel.keySlots(row)
            assertTrue(slots.none { it.spec.role == KeyRole.SPACER })
            assertEquals(
                row.sumOf { it.weight.toDouble() },
                slots.sumOf { it.touchWeight.toDouble() },
                1e-4
            )
        }
        val home = KeyboardLayoutModel.keySlots(rows[2])
        assertEquals("a" to 0.5f, home.first().spec.primary to home.first().leading)
        assertEquals("l" to 0.5f, home.last().spec.primary to home.last().trailing)
        val splitHome = KeyboardLayoutModel.keySlots(right[2])
        assertEquals("h" to 0.15f, splitHome.first().spec.primary to splitHome.first().leading)
        assertEquals("l" to 0.85f, splitHome.last().spec.primary to splitHome.last().trailing)
    }

    @Test
    fun grammarFixesKeepShortLineBreaks() {
        assertEquals(listOf("hi", "", "bye"), AiAction.splitForLineKeeping("hi\n\nbye", AiAction.FIX))
        assertEquals(listOf("hi\nbye"), AiAction.splitForLineKeeping("hi\nbye", AiAction.SHORTER))
        AiAction.entries.forEach { assertTrue(it.systemPrompt.contains("Output only")) }
    }
}
