package org.osiris.android.ime

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.osiris.android.ime.bridge.LoopbackProbeReason
import org.osiris.android.ime.bridge.SubstrateHealthSnapshot
import org.osiris.android.ime.bridge.SubstrateTarget
import org.osiris.android.ime.context.CompletionReadPolicy
import org.osiris.android.ime.context.KeyboardContextKind
import org.osiris.android.ime.hud.HudChipLabels
import org.osiris.android.ime.privacy.BypassReason
import org.osiris.android.ime.privacy.PrivacyInputFilter

/**
 * Keyboard refinements: completion reads gated by the privacy decision,
 * sensitive field-hint bypass, and chip text that states status and
 * destination in words.
 */
class NexusKeyboardRefinementTest {

    // --- completion reads -------------------------------------------------

    @Test
    fun completionReadsOnlyInVisibleProseFields() {
        assertTrue(CompletionReadPolicy.mayReadTextBeforeCursor(false, KeyboardContextKind.PROSE, true))
        assertFalse(CompletionReadPolicy.mayReadTextBeforeCursor(true, KeyboardContextKind.PROSE, true))
        assertFalse(CompletionReadPolicy.mayReadTextBeforeCursor(false, KeyboardContextKind.TERMINAL, true))
        assertFalse(CompletionReadPolicy.mayReadTextBeforeCursor(false, KeyboardContextKind.PROSE, false))
    }

    @Test
    fun passwordFieldNeverAllowsCompletionReads() {
        val d = PrivacyInputFilter.evaluateRaw(
            hasEditorInfo = true, packageName = "com.example", inputType = 0x81, imeOptions = 0
        )
        assertFalse(CompletionReadPolicy.mayReadTextBeforeCursor(d.bypass, KeyboardContextKind.PROSE, true))
    }

    // --- sensitive field hints ---------------------------------------------

    private fun evalHints(vararg hints: String?) = PrivacyInputFilter.evaluateRaw(
        hasEditorInfo = true,
        packageName = "com.example.bank",
        inputType = 0x2, // TYPE_CLASS_NUMBER, no password variation
        imeOptions = 0,
        fieldHints = hints.toList()
    )

    @Test
    fun otpPinAndCardHintsBypass() {
        for (h in listOf(
            "Enter one-time code", "Verification code", "otpInput", "et_pin", "PIN",
            "Card number", "CVV", "security_code", "Passcode", "2FA code", "oneTimeCode"
        )) {
            val d = evalHints(h)
            assertTrue("'$h' must bypass", d.bypass)
            assertEquals(BypassReason.SENSITIVE_FIELD_HINT, d.reason)
            assertFalse(d.aiAndLoopbackAllowed)
        }
    }

    @Test
    fun ordinaryHintsDoNotBypass() {
        for (h in listOf(
            "Compose email", "Subject", "Search", "Shipping address", "Spinner", "Pinned notes",
            "Promo code", "Message", null, ""
        )) {
            assertFalse("'$h' must not bypass", evalHints(h).bypass)
        }
    }

    @Test
    fun fieldHintNormalizationSplitsIdentifiers() {
        assertEquals("otp input", PrivacyInputFilter.normalizeFieldHint("otpInput"))
        assertEquals("et pin", PrivacyInputFilter.normalizeFieldHint("et_pin"))
        assertEquals("card number", PrivacyInputFilter.normalizeFieldHint("card-number"))
    }

    // --- chip text -----------------------------------------------------------

    @Test
    fun loopbackChipSaysWhyItIsDown() {
        val down = SubstrateHealthSnapshot(alphaHud8765Reason = "not listening")
        assertEquals(
            "α Loopback :8765 · not listening",
            HudChipLabels.substrateChip(SubstrateTarget.ALPHA_TERMUX_8765, down, false, false)
        )
        val up = SubstrateHealthSnapshot(alphaHud8765Listening = true)
        assertEquals(
            "α Loopback :8765",
            HudChipLabels.substrateChip(SubstrateTarget.ALPHA_TERMUX_8765, up, false, false)
        )
        assertEquals(
            "α Loopback :8765 · offline",
            HudChipLabels.substrateChip(SubstrateTarget.ALPHA_TERMUX_8765, SubstrateHealthSnapshot(), false, false)
        )
    }

    @Test
    fun otherSubstratesReportStatusInWords() {
        val h = SubstrateHealthSnapshot()
        assertEquals("no API key",
            HudChipLabels.substrateStatus(SubstrateTarget.CLOUD_FRONTIER_HTTPS, h, false, false))
        assertEquals("",
            HudChipLabels.substrateStatus(SubstrateTarget.CLOUD_FRONTIER_HTTPS, h, false, true))
        assertEquals("model not loaded",
            HudChipLabels.substrateStatus(SubstrateTarget.ALPHA_ON_DEVICE, h, false, false))
        assertEquals("",
            HudChipLabels.substrateStatus(SubstrateTarget.ALPHA_ON_DEVICE, h, true, false))
        assertEquals("timed out", HudChipLabels.substrateStatus(
            SubstrateTarget.BETA_WORKSTATION_8790,
            SubstrateHealthSnapshot(betaWorker8790Reason = "timed out"), false, false))
    }

    @Test
    fun probeReasonsAreShortAndSpecific() {
        assertEquals("", LoopbackProbeReason.of(null))
        assertEquals("not listening", LoopbackProbeReason.of(java.net.ConnectException("refused")))
        assertEquals("timed out", LoopbackProbeReason.of(java.net.SocketTimeoutException()))
        assertEquals("unreachable", LoopbackProbeReason.of(java.io.IOException()))
    }

    @Test
    fun enhanceAndAdvanceChipsNameOffHandsetDestinations() {
        assertEquals("✨ Enhance", HudChipLabels.enhanceChip(SubstrateTarget.ALPHA_ON_DEVICE))
        assertEquals("✨ Enhance", HudChipLabels.enhanceChip(SubstrateTarget.ALPHA_TERMUX_8765))
        assertEquals("✨ Enhance → β:8790", HudChipLabels.enhanceChip(SubstrateTarget.BETA_WORKSTATION_8790))
        assertEquals("✨ Enhance → ☁", HudChipLabels.enhanceChip(SubstrateTarget.CLOUD_FRONTIER_HTTPS))
        assertTrue(HudChipLabels.ADVANCE_CHIP.contains("β:8790"))
        for (t in SubstrateTarget.entries) {
            assertEquals(
                HudChipLabels.leavesHandset(t),
                HudChipLabels.enhanceChip(t) != "✨ Enhance"
            )
        }
    }

    @Test
    fun authorizeChipShowsTheDraft() {
        assertEquals("▶ Authorize: git status", HudChipLabels.authorizeChip("git status\n"))
    }
}
