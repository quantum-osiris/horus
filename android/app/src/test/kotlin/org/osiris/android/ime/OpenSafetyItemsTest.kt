package org.osiris.android.ime

import android.text.InputType
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.osiris.android.ime.bridge.BetaWorkerResponse
import org.osiris.android.ime.bridge.SubstrateTarget
import org.osiris.android.ime.hud.HorusTaskBackend
import org.osiris.android.ime.hud.HorusTaskController
import org.osiris.android.ime.hud.HorusTaskState
import org.osiris.android.ime.hud.HudChipLabels
import org.osiris.android.ime.hud.OffHandsetConfirmGate
import org.osiris.android.ime.hud.OffHandsetConfirmGate.Outcome
import org.osiris.android.ime.prefs.ImeConfig
import org.osiris.android.ime.prefs.ImeConfigCodec
import org.osiris.android.ime.privacy.PrivacyInputFilter
import org.osiris.android.ime.privacy.SovereignHostVerifier
import org.osiris.android.ime.privacy.SurfaceTrust

/**
 * The four open safety items: keyboard-window screen privacy, Termux
 * certificate pinning, tasks only in a verified terminal, and a second tap
 * before text leaves the handset.
 */
@OptIn(ExperimentalCoroutinesApi::class)
class OpenSafetyItemsTest {

    // ---- 1. Screen privacy: keyboard window is FLAG_SECURE in sensitive fields

    private fun decisionFor(inputType: Int) = PrivacyInputFilter.evaluateRaw(
        hasEditorInfo = true,
        packageName = "com.example.bank",
        inputType = inputType,
        imeOptions = 0
    )

    @Test
    fun keyboardWindowIsSecureInPasswordField() {
        val d = decisionFor(InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD)
        assertTrue(PrivacyInputFilter.keyboardWindowShouldBeSecure(d))
    }

    @Test
    fun keyboardWindowIsSecureWhenEditorIsUnknown() {
        val d = PrivacyInputFilter.evaluateRaw(false, "com.example", 0, 0)
        assertTrue(PrivacyInputFilter.keyboardWindowShouldBeSecure(d))
    }

    @Test
    fun keyboardWindowIsNotSecureInOrdinaryTextField() {
        val d = decisionFor(InputType.TYPE_CLASS_TEXT)
        assertFalse(PrivacyInputFilter.keyboardWindowShouldBeSecure(d))
    }

    // ---- 2. Termux certificate pinning

    private val fdroid = SovereignHostVerifier.TERMUX_FDROID_CERT_SHA256
    private val selfBuilt = "ab".repeat(32)

    @Test
    fun unknownTermuxCertificateIsNoLongerTrusted() {
        // Previously any 64-hex certificate on "com.termux" was trusted.
        assertFalse(SovereignHostVerifier.isTrustedHost("com.termux", selfBuilt, setOf(fdroid)))
    }

    @Test
    fun pinnedTermuxCertificateIsTrusted() {
        assertTrue(SovereignHostVerifier.isTrustedHost("com.termux", selfBuilt, setOf(fdroid, selfBuilt)))
        assertTrue(SovereignHostVerifier.isTrustedHost("com.termux", fdroid, setOf(fdroid)))
    }

    @Test
    fun trustedCertificateOnOtherPackageIsNotTrusted() {
        assertFalse(SovereignHostVerifier.isTrustedHost("com.example.fake", fdroid, setOf(fdroid)))
    }

    @Test
    fun missingCertificateIsNotTrusted() {
        assertFalse(SovereignHostVerifier.isTrustedHost("com.termux", null, setOf(fdroid)))
        assertFalse(SovereignHostVerifier.isTrustedHost("com.termux", "1234", setOf("1234")))
    }

    @Test
    fun certDigestNormalizationAcceptsApksignerFormat() {
        val colon = selfBuilt.uppercase().chunked(2).joinToString(":")
        assertEquals(selfBuilt, SovereignHostVerifier.normalizeCertDigest(colon))
        assertEquals(selfBuilt, SovereignHostVerifier.normalizeCertDigest(" $selfBuilt "))
        assertNull(SovereignHostVerifier.normalizeCertDigest(""))
        assertNull(SovereignHostVerifier.normalizeCertDigest("zz".repeat(32)))
        assertNull(SovereignHostVerifier.normalizeCertDigest("ab".repeat(31)))
    }

    @Test
    fun pinnedDigestSurvivesPreferencesRoundTrip() {
        val store = mutableMapOf<String, Any>()
        ImeConfigCodec.encode(ImeConfig(pinnedTermuxCertSha256 = selfBuilt)) { k, v -> store[k] = v }
        assertEquals(selfBuilt, ImeConfigCodec.decode { store[it] }.pinnedTermuxCertSha256)
        assertEquals("", ImeConfigCodec.decode { null }.pinnedTermuxCertSha256)
    }

    // ---- 3. Tasks only in a verified terminal app

    private class FakeBackend : HorusTaskBackend {
        val submitted = mutableListOf<String>()
        override suspend fun submit(draft: String, surfaceTrust: SurfaceTrust, targetPackage: String) =
            BetaWorkerResponse(ok = true).also { submitted += draft }
    }

    @Test
    fun taskSurfaceNeedsVerifiedTerminal() {
        assertTrue(HorusTaskController.taskSurfaceAllowed(true, SurfaceTrust.SOVEREIGN_LOCAL_TERMINAL))
        assertTrue(HorusTaskController.taskSurfaceAllowed(true, SurfaceTrust.SOVEREIGN_LOCAL))
        // look-alike com.termux with an unpinned certificate
        assertFalse(HorusTaskController.taskSurfaceAllowed(true, SurfaceTrust.STANDARD_APP))
        // Gmail and other prose apps
        assertFalse(HorusTaskController.taskSurfaceAllowed(false, SurfaceTrust.STANDARD_APP))
        assertFalse(HorusTaskController.taskSurfaceAllowed(false, SurfaceTrust.SOVEREIGN_LOCAL))
        assertFalse(HorusTaskController.taskSurfaceAllowed(true, SurfaceTrust.SENSITIVE_BYPASS))
    }

    @Test
    fun taskCannotStartOutsideTerminal() = runTest {
        val backend = FakeBackend()
        val c = HorusTaskController(this, backend)
        c.beginTask("reply to the AWS alert", "com.google.android.gm", 1, fromTerminal = false)
        assertEquals(HorusTaskState.DRAFT, c.task.value.state)
        assertEquals(HorusTaskController.DETAIL_TERMINAL_ONLY, c.task.value.detail)
        assertTrue(backend.submitted.isEmpty())
    }

    @Test
    fun authorizationOutsideTerminalSubmitsNothing() = runTest {
        val backend = FakeBackend()
        val c = HorusTaskController(this, backend)
        c.beginTask("git status", "com.termux", 2)
        c.authorizeAndSubmit(SurfaceTrust.STANDARD_APP, "com.termux", 2, fromTerminal = false)
        runCurrent()
        assertEquals(HorusTaskState.CANCELLED, c.task.value.state)
        assertEquals(HorusTaskController.DETAIL_TERMINAL_ONLY, c.task.value.detail)
        assertTrue(backend.submitted.isEmpty())
    }

    // ---- 4. Second tap before text leaves the handset

    private var now = 1_000L
    private fun gate() = OffHandsetConfirmGate(windowMs = 5_000L, clock = { now })

    @Test
    fun onHandsetEnhanceNeedsNoConfirmation() {
        val g = gate()
        assertEquals(Outcome.PROCEED, g.check("enhance", SubstrateTarget.ALPHA_ON_DEVICE, "com.google.android.gm", 1))
        assertEquals(Outcome.PROCEED, g.check("enhance", SubstrateTarget.ALPHA_TERMUX_8765, "com.google.android.gm", 1))
    }

    @Test
    fun offHandsetEnhanceNeedsSecondTap() {
        val g = gate()
        assertEquals(Outcome.NEEDS_CONFIRMATION, g.check("enhance", SubstrateTarget.BETA_WORKSTATION_8790, "gm", 1))
        assertEquals("enhance", g.armedMode())
        now += 2_000
        assertEquals(Outcome.PROCEED, g.check("enhance", SubstrateTarget.BETA_WORKSTATION_8790, "gm", 1))
        assertNull(g.armedMode())
        // the next send asks again
        assertEquals(Outcome.NEEDS_CONFIRMATION, g.check("enhance", SubstrateTarget.BETA_WORKSTATION_8790, "gm", 1))
    }

    @Test
    fun cloudEnhanceNeedsSecondTap() {
        val g = gate()
        assertEquals(Outcome.NEEDS_CONFIRMATION, g.check("enhance", SubstrateTarget.CLOUD_FRONTIER_HTTPS, "gm", 1))
        assertEquals(Outcome.PROCEED, g.check("enhance", SubstrateTarget.CLOUD_FRONTIER_HTTPS, "gm", 1))
    }

    @Test
    fun confirmationExpires() {
        val g = gate()
        g.check("enhance", SubstrateTarget.CLOUD_FRONTIER_HTTPS, "gm", 1)
        now += 5_001
        assertEquals(Outcome.NEEDS_CONFIRMATION, g.check("enhance", SubstrateTarget.CLOUD_FRONTIER_HTTPS, "gm", 1))
    }

    @Test
    fun confirmationDoesNotCarryAcrossAppFieldDestinationOrChip() {
        val g = gate()
        g.check("enhance", SubstrateTarget.BETA_WORKSTATION_8790, "gm", 1)
        assertEquals(Outcome.NEEDS_CONFIRMATION, g.check("enhance", SubstrateTarget.BETA_WORKSTATION_8790, "slack", 1))
        assertEquals(Outcome.NEEDS_CONFIRMATION, g.check("enhance", SubstrateTarget.BETA_WORKSTATION_8790, "slack", 2))
        assertEquals(Outcome.NEEDS_CONFIRMATION, g.check("enhance", SubstrateTarget.CLOUD_FRONTIER_HTTPS, "slack", 2))
        assertEquals(Outcome.NEEDS_CONFIRMATION, g.check("advance", SubstrateTarget.CLOUD_FRONTIER_HTTPS, "slack", 2))
    }

    @Test
    fun advanceAlwaysGoesToBetaAndNeedsSecondTap() {
        val g = gate()
        assertEquals(SubstrateTarget.BETA_WORKSTATION_8790, g.destinationFor("advance", SubstrateTarget.ALPHA_ON_DEVICE))
        assertEquals(Outcome.NEEDS_CONFIRMATION, g.check("advance", SubstrateTarget.ALPHA_ON_DEVICE, "com.termux", 1))
        assertEquals(Outcome.PROCEED, g.check("advance", SubstrateTarget.ALPHA_ON_DEVICE, "com.termux", 1))
    }

    @Test
    fun resetDisarms() {
        val g = gate()
        g.check("enhance", SubstrateTarget.BETA_WORKSTATION_8790, "gm", 1)
        g.reset()
        assertEquals(Outcome.NEEDS_CONFIRMATION, g.check("enhance", SubstrateTarget.BETA_WORKSTATION_8790, "gm", 1))
    }

    @Test
    fun confirmPromptAndChipsNameTheDestination() {
        assertTrue(OffHandsetConfirmGate.confirmPrompt("enhance", SubstrateTarget.BETA_WORKSTATION_8790).contains("β:8790"))
        assertTrue(OffHandsetConfirmGate.confirmPrompt("enhance", SubstrateTarget.CLOUD_FRONTIER_HTTPS).contains("cloud"))
        assertTrue(OffHandsetConfirmGate.confirmPrompt("advance", SubstrateTarget.BETA_WORKSTATION_8790).contains("Advance"))
        assertEquals("✨ Confirm → β:8790", HudChipLabels.enhanceChip(SubstrateTarget.BETA_WORKSTATION_8790, awaitingConfirm = true))
        assertEquals("✨ Enhance → ☁", HudChipLabels.enhanceChip(SubstrateTarget.CLOUD_FRONTIER_HTTPS))
        assertEquals("⚡ Confirm → β:8790 (k<=3)", HudChipLabels.advanceChip(awaitingConfirm = true))
        assertEquals(HudChipLabels.ADVANCE_CHIP, HudChipLabels.advanceChip())
    }
}
