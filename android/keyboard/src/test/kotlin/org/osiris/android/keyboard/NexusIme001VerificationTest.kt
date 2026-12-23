package org.osiris.android.keyboard

import android.view.KeyEvent
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.osiris.android.keyboard.decks.DeckId
import org.osiris.android.keyboard.decks.DeckKeySpec
import org.osiris.android.keyboard.decks.EngineeringDeckCatalog
import org.osiris.android.keyboard.decks.LiteralIdentifierGuard
import org.osiris.android.keyboard.devdeck.KeyboardFoldLayoutMode
import org.osiris.android.keyboard.devdeck.NexusActionCategory
import org.osiris.android.keyboard.devdeck.NexusDeveloperProfile
import org.osiris.android.keyboard.devdeck.NexusMacroSpec
import org.osiris.android.keyboard.ime.ImeCompositionSession
import org.osiris.android.keyboard.privacy.EditorFieldMetadata
import org.osiris.android.keyboard.privacy.PrivacyInputFilter
import org.osiris.android.sdk.DispatchLifecyclePhase

class NexusIme001VerificationTest {

    private val trustedHorusField = EditorFieldMetadata(
        hostPackageName = "org.horus.app",
        inputTypeFlags = PrivacyInputFilter.TYPE_CLASS_TEXT,
        isPasswordOrPinVariation = false
    )

    private val passwordSensitiveField = EditorFieldMetadata(
        hostPackageName = "org.horus.app",
        inputTypeFlags = PrivacyInputFilter.TYPE_CLASS_TEXT,
        isPasswordOrPinVariation = true
    )

    @Test
    fun `all 7 NEXUS developer profiles and F1-F12 function keys expose zero trailing auto-submit newlines`() {
        assertEquals(7, NexusDeveloperProfile.entries.size)
        for (profile in NexusDeveloperProfile.entries) {
            val rows = EngineeringDeckCatalog.rowsForProfile(profile)
            assertTrue("Expected non-empty rows for ${profile.id}", rows.isNotEmpty())
            val literals = rows.flatten().filterIsInstance<DeckKeySpec.LiteralToken>()
            assertTrue("Expected literal tokens for ${profile.id}", literals.isNotEmpty())
            for (lit in literals) {
                assertFalse(
                    "Trailing newline forbidden in ${profile.id} token '${lit.label}'",
                    LiteralIdentifierGuard.containsTrailingSubmissionNewline(lit.rawText)
                )
            }
        }

        val fnChords = EngineeringDeckCatalog.FUNCTION_AND_NAV_ROWS.flatten()
            .filterIsInstance<DeckKeySpec.HardwareKeyChord>()
        val keyCodes = fnChords.map { it.keyCode }.toSet()
        assertTrue(KeyEvent.KEYCODE_ESCAPE in keyCodes)
        assertTrue(KeyEvent.KEYCODE_F1 in keyCodes)
        assertTrue(KeyEvent.KEYCODE_F12 in keyCodes)
        assertTrue(KeyEvent.KEYCODE_MOVE_HOME in keyCodes)
        assertTrue(KeyEvent.KEYCODE_MOVE_END in keyCodes)
        assertTrue(KeyEvent.KEYCODE_PAGE_UP in keyCodes)
        assertTrue(KeyEvent.KEYCODE_PAGE_DOWN in keyCodes)
    }

    @Test
    fun `opt-in file extension hint selects matching developer profile but ignores redacted sensitive fields`() {
        val session = ImeCompositionSession()
        session.onStartInputField(trustedHorusField)

        assertEquals(
            NexusDeveloperProfile.PYTHON,
            session.developerDeck.applySafeContextFileHint("src/syntax_validator.py", trustedHorusField)
        )
        assertEquals(
            NexusDeveloperProfile.RUST,
            session.developerDeck.applySafeContextFileHint("agents/nexus_guard.rs", trustedHorusField)
        )
        assertEquals(
            NexusDeveloperProfile.TYPESCRIPT,
            session.developerDeck.applySafeContextFileHint("ui/live_sessions.tsx", trustedHorusField)
        )
        assertEquals(
            NexusDeveloperProfile.BASH,
            session.developerDeck.applySafeContextFileHint("scripts/horus_up.sh", trustedHorusField)
        )
        assertEquals(
            NexusDeveloperProfile.POWERSHELL,
            session.developerDeck.applySafeContextFileHint("scripts/wsl_bridge.ps1", trustedHorusField)
        )
        assertEquals(
            NexusDeveloperProfile.QUANTUM,
            session.developerDeck.applySafeContextFileHint("circuits/bell.qasm", trustedHorusField)
        )
        assertEquals(
            NexusDeveloperProfile.DNALANG,
            session.developerDeck.applySafeContextFileHint("quantum/adaptive_qec.dna", trustedHorusField)
        )

        // Sensitive field must refuse context inference changes
        assertEquals(
            NexusDeveloperProfile.DNALANG,
            session.developerDeck.applySafeContextFileHint("secret.py", passwordSensitiveField)
        )
    }

    @Test
    fun `folding unfolding tabletop floating and one-handed transitions preserve active buffer cursor and staged preview`() {
        val session = ImeCompositionSession()
        session.onStartInputField(trustedHorusField)
        session.selectDeck(DeckId.PROGRAMMING)
        session.commitLiteralToken("organism AdaptiveQEC { ", 1)
        val expectedText = session.getCurrentText()
        val expectedCursor = session.cursorPosition

        val staged = session.stageCliSlashIntent("/status", requiresSelectionOrDraft = false)
        assertNotNull(staged)

        assertEquals(
            KeyboardFoldLayoutMode.SPLIT_ERGONOMIC_UNFOLDED,
            session.onFoldPostureTransition(isInnerDisplayUnfolded = true, screenWidthDp = 768)
        )
        assertEquals(
            KeyboardFoldLayoutMode.TABLETOP_HALF_OPENED,
            session.onFoldPostureTransition(isInnerDisplayUnfolded = true, screenWidthDp = 768, isHalfOpenedTabletop = true)
        )
        assertEquals(
            KeyboardFoldLayoutMode.FLOATING_WINDOW,
            session.onFoldPostureTransition(isInnerDisplayUnfolded = true, screenWidthDp = 768, isFloating = true)
        )
        assertEquals(
            KeyboardFoldLayoutMode.ONE_HANDED_RIGHT,
            session.onFoldPostureTransition(isInnerDisplayUnfolded = false, screenWidthDp = 390, oneHandedSide = "RIGHT")
        )
        assertEquals(
            KeyboardFoldLayoutMode.COMPACT_SINGLE_HAND,
            session.onFoldPostureTransition(isInnerDisplayUnfolded = false, screenWidthDp = 390)
        )

        // Zero unintended keystrokes, zero lost composing characters, zero dropped staged intent
        assertEquals(expectedText, session.getCurrentText())
        assertEquals(expectedCursor, session.cursorPosition)
        assertEquals(staged?.intentDigestSha256, session.developerDeck.getActivePreview()?.intentDigestSha256)
    }

    @Test
    fun `macros enforce governance gates prohibit trailing newlines and zeroize on sensitive fields while offline typing works`() {
        val session = ImeCompositionSession()
        session.onStartInputField(trustedHorusField)
        session.selectDeck(DeckId.PROGRAMMING)
        session.developerDeck.selectProfile(NexusDeveloperProfile.DNALANG)

        // 1. Macro with trailing newline must be rejected at registration
        var newlineRejected = false
        try {
            session.developerDeck.registerMacro(
                NexusMacroSpec(
                    id = "unsafe_auto_submit",
                    label = "Unsafe",
                    payload = "rm -rf /tmp/test\n",
                    category = NexusActionCategory.INSERT
                )
            )
        } catch (_: IllegalArgumentException) {
            newlineRejected = true
        }
        assertTrue("Macro ending in newline must be rejected", newlineRejected)

        // 2. INSERT macro commits literal text directly without staging runtime execution
        val insertPreview = session.triggerNexusMacro("dna_zcheck")
        assertNull(insertPreview)
        assertTrue(session.getCurrentText().contains("gene zcheck() on d, a"))

        // 3. EXECUTE and APPROVE macros stage into PREVIEW_STAGED and NEVER auto-acknowledge
        val execPreview = session.triggerNexusMacro("horus_verify_stage")
        assertNotNull(execPreview)
        assertEquals(DispatchLifecyclePhase.PREVIEW_STAGED, execPreview?.lifecyclePhase)
        assertEquals(NexusActionCategory.EXECUTE, execPreview?.actionCategory)
        assertTrue(execPreview?.awaitingExplicitConfirmTap == true)
        assertFalse(execPreview?.isRuntimeAcknowledged == true)

        // 4. Ephemeral command history records on trusted field and wipes immediately on sensitive field
        session.developerDeck.recordEphemeralCommandHistory("horus status", trustedHorusField)
        assertEquals(listOf("horus status"), session.developerDeck.recentCommandHistory())

        session.onStartInputField(passwordSensitiveField)
        assertNull("Staged preview must be wiped on password field", session.developerDeck.getActivePreview())
        assertTrue("Ephemeral command history must be wiped on password field", session.developerDeck.recentCommandHistory().isEmpty())
        assertNull("Macro trigger must be blocked on password field", session.triggerNexusMacro("horus_approve_stage"))

        // 5. Standard offline typing continues working 100% when runtimeGateway is null and field is sensitive
        assertTrue(session.isOfflineTypingSupported)
        val elapsedNs = session.handleConsumerCharacterKey("x")
        assertTrue(elapsedNs >= 0L)
        assertEquals("Redacted buffer must not retain password characters in memory", "", session.getCurrentText())
    }
}
