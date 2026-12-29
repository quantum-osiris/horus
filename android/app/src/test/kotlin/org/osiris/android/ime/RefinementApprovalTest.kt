package org.osiris.android.ime

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.osiris.android.ime.bridge.SubstrateTarget
import org.osiris.android.ime.context.ContextItem
import org.osiris.android.ime.context.EnhanceContext
import org.osiris.android.ime.context.PendingSend
import org.osiris.android.ime.hud.OffHandsetConfirmGate
import org.osiris.android.ime.hud.OffHandsetConfirmGate.Outcome.NEEDS_CONFIRMATION
import org.osiris.android.ime.hud.OffHandsetConfirmGate.Outcome.PROCEED
import org.osiris.android.ime.hud.SendPreviewText

class RefinementApprovalTest {
    private val gate = OffHandsetConfirmGate(clock = { 10L })
    private val pending = PendingSend(
        mode = "ai:ADVANCE",
        destination = "your PC",
        textChars = 7,
        textFromClip = null,
        offered = EnhanceContext.NONE,
        binding = PendingSend.binding("draft A", "0", "7", "draft A"),
        autoLabel = "Auto Advance",
        passLimit = 3
    )

    private fun tap(send: PendingSend) = gate.check(
        send.mode, SubstrateTarget.BETA_WORKSTATION_8790, "example.editor", 7L, send.digest
    )

    @Test
    fun sameLengthEditsMovedSelectionAndDifferentReviewedDraftRearmTheGate() {
        assertEquals(NEEDS_CONFIRMATION, tap(pending))
        val edited = pending.copy(binding = PendingSend.binding("draft B", "0", "7", "draft B"))
        assertEquals(NEEDS_CONFIRMATION, tap(edited))
        val moved = edited.copy(binding = PendingSend.binding("draft B", "8", "15", "draft B"))
        assertEquals(NEEDS_CONFIRMATION, tap(moved))
        val reviewed = moved.copy(binding = PendingSend.binding("draft B", "8", "15", "draft C"))
        assertEquals(NEEDS_CONFIRMATION, tap(reviewed))
        assertEquals(PROCEED, tap(reviewed))
        assertEquals(NEEDS_CONFIRMATION, tap(reviewed))
    }

    @Test
    fun passBudgetAndNamedDestinationArePartOfConsent() {
        assertEquals(NEEDS_CONFIRMATION, tap(pending.copy(passLimit = 1)))
        assertEquals(NEEDS_CONFIRMATION, tap(pending))
        assertEquals(NEEDS_CONFIRMATION, tap(pending.copy(destination = "another PC")))
    }

    @Test
    fun excludingAllClipsKeepsTheApprovalBoundToTheDraft() {
        val all = pending.copy(offered = EnhanceContext(listOf(ContextItem("c", "Reference", "Draft context"))))
        val none = all.copy(leftOut = setOf("c"))
        assertNotEquals(all.digest, none.digest)
        assertEquals(pending.digest, none.digest)
        assertTrue(none.digest.isNotEmpty())
        assertEquals(NEEDS_CONFIRMATION, tap(all))
        gate.rearm(none.digest)
        assertEquals(NEEDS_CONFIRMATION, tap(none.copy(binding = PendingSend.binding("draft B"))))
        gate.rearm(none.digest)
        assertEquals(PROCEED, tap(none))
    }

    @Test
    fun framingDistinguishesSeparatorsAndEmptyParts() {
        assertNotEquals(PendingSend.binding("a|b", "c"), PendingSend.binding("a", "b|c"))
        assertNotEquals(PendingSend.binding("", "a"), PendingSend.binding("a", ""))
        assertNotEquals(PendingSend.binding("ab"), PendingSend.binding("a", "b"))
    }

    @Test
    fun previewDisclosesTheOperationDestinationAndRepeatedSends() {
        val title = SendPreviewText.title(pending)
        assertTrue(title.contains("Auto Advance"))
        assertTrue(title.contains("your PC"))
        assertTrue(title.contains("Up to 3 passes"))
        assertTrue(title.contains("previous draft"))
        val once = SendPreviewText.title(pending.copy(autoLabel = "Auto Enhance", passLimit = 1))
        assertTrue(once.contains("Auto Enhance"))
        assertFalse(once.contains("previous draft"))
        val legacy = PendingSend("enhance", "your PC", 7, null, EnhanceContext.NONE)
        assertEquals("", legacy.digest)
        assertEquals("Send your text (7 characters) to your PC?", SendPreviewText.title(legacy))
    }
}
