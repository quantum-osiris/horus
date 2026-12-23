package org.osiris.android.ime

import android.text.InputType
import android.view.WindowManager
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import org.osiris.android.ime.bridge.CapabilityGapAnalyzer
import org.osiris.android.ime.bridge.GapDisposition
import org.osiris.android.ime.bridge.LoopbackSubstrateDispatcher
import org.osiris.android.ime.bridge.SubstrateTarget
import org.osiris.android.ime.bridge.Sys025StaticFirewall
import org.osiris.android.ime.cloud.CloudFrontierClient
import org.osiris.android.ime.governance.GovernancePolicyException
import org.osiris.android.ime.governance.Rfc8785Jcs
import org.osiris.android.ime.governance.Sys021TextSanitizer
import org.osiris.android.ime.privacy.BypassReason
import org.osiris.android.ime.privacy.PrivacyInputFilter
import org.osiris.android.ime.privacy.SurfaceTrust

/**
 * JVM unit tests for the pure governance core of NEXUS IME v2.
 * Only android.jar compile-time constants are touched, so these run under
 * `unitTests.isReturnDefaultValues = true` without a device.
 */
class ImeV2GovernanceTest {

    // ---------------------------------------------------------------
    // RFC 8785 JCS canonicalization
    // ---------------------------------------------------------------

    @Test
    fun jcsSortsKeysAndEscapesStrings() {
        val out = Rfc8785Jcs.canonicalize(
            mapOf(
                "b" to 1,
                "a" to "x\"y\n\\z\t"
            )
        )
        assertEquals("""{"a":"x\"y\n\\z\t","b":1}""", out)
    }

    @Test
    fun jcsNestedStructuresAndLiterals() {
        val out = Rfc8785Jcs.canonicalize(
            mapOf(
                "literals" to listOf<Any?>(null, true, false),
                "arr" to listOf(1, 2L, "s")
            )
        )
        assertEquals("""{"arr":[1,2,"s"],"literals":[null,true,false]}""", out)
    }

    @Test
    fun jcsRejectsNonFiniteNumbersAndNonStringKeys() {
        try {
            Rfc8785Jcs.canonicalize(mapOf("x" to Double.NaN))
            fail("NaN must be rejected")
        } catch (_: IllegalArgumentException) {
        }
        try {
            Rfc8785Jcs.canonicalize(mapOf(1 to "x"))
            fail("non-String keys must be rejected")
        } catch (_: IllegalArgumentException) {
        }
    }

    @Test
    fun jcsSha256MatchesKnownVector() {
        // SHA-256("abc") = ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad
        assertEquals(
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
            Rfc8785Jcs.sha256Hex("abc")
        )
    }

    // ---------------------------------------------------------------
    // SYS-021 text sanitizer
    // ---------------------------------------------------------------

    @Test
    fun sanitizerStripsTrojanBidiAndZeroWidth() {
        val evil = "abc\u202Edef\u200B\uFEFF"
        val out = Sys021TextSanitizer.sanitize(evil)
        assertEquals("abcdef", out.cleanText)
        assertEquals(3, out.strippedControlCount)
    }

    @Test
    fun sanitizerNormalizesCrlf() {
        val out = Sys021TextSanitizer.sanitize("a\r\nb\rc")
        assertEquals("a\nb\nc", out.cleanText)
        assertEquals(0, out.strippedControlCount)
    }

    @Test
    fun sanitizerFlagsMixedScriptHomoglyph() {
        // Cyrillic 'а' (U+0430) mixed with Latin letters in one token.
        val flagged = Sys021TextSanitizer.sanitize("аbc")
        assertTrue(flagged.mixedScriptHomoglyphFlag)
        val clean = Sys021TextSanitizer.sanitize("abc")
        assertFalse(clean.mixedScriptHomoglyphFlag)
    }

    // ---------------------------------------------------------------
    // PrivacyInputFilter fail-closed decisions
    // ---------------------------------------------------------------

    private val defaultPolicy = PrivacyInputFilter.PolicyOptions()

    @Test
    fun passwordVariationFailsClosed() {
        val d = PrivacyInputFilter.evaluateRaw(
            hasEditorInfo = true,
            packageName = "com.example.app",
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD,
            imeOptions = 0
        )
        assertTrue(d.bypass)
        assertEquals(BypassReason.TEXT_PASSWORD_VARIATION, d.reason)
        assertFalse(d.aiAndLoopbackAllowed)
    }

    @Test
    fun flagSecureWindowFailsClosed() {
        val d = PrivacyInputFilter.evaluateRaw(
            hasEditorInfo = true,
            packageName = "com.example.app",
            inputType = InputType.TYPE_CLASS_TEXT,
            imeOptions = 0,
            hostWindowFlags = WindowManager.LayoutParams.FLAG_SECURE
        )
        assertTrue(d.bypass)
        assertEquals(BypassReason.HOST_WINDOW_FLAG_SECURE, d.reason)
    }

    @Test
    fun untrustedZeroInputTypeFailsClosed() {
        val d = PrivacyInputFilter.evaluateRaw(
            hasEditorInfo = true,
            packageName = "com.example.app",
            inputType = InputType.TYPE_NULL,
            imeOptions = 0,
            isVerifiedSovereignTerminalHost = false
        )
        assertTrue(d.bypass)
        assertEquals(BypassReason.UNTRUSTED_ZERO_INPUT_TYPE, d.reason)
    }

    @Test
    fun verifiedTermuxRawConsoleIsSovereignTerminal() {
        val d = PrivacyInputFilter.evaluateRaw(
            hasEditorInfo = true,
            packageName = "com.termux",
            inputType = InputType.TYPE_NULL,
            imeOptions = 0,
            isVerifiedSovereignTerminalHost = true,
            policy = defaultPolicy
        )
        assertFalse(d.bypass)
        assertEquals(SurfaceTrust.SOVEREIGN_LOCAL_TERMINAL, d.surfaceTrust)
        assertTrue(d.aiAndLoopbackAllowed)
        assertTrue(d.disableComposingBuffer)
    }

    @Test
    fun noPersonalizedFlagWithoutTermuxFailsClosed() {
        val d = PrivacyInputFilter.evaluateRaw(
            hasEditorInfo = true,
            packageName = "com.example.app",
            inputType = InputType.TYPE_CLASS_TEXT,
            imeOptions = 0x01000000, // IME_FLAG_NO_PERSONALIZED_LEARNING
            isVerifiedSovereignTerminalHost = false
        )
        assertTrue(d.bypass)
        assertEquals(BypassReason.NO_PERSONALIZED_LEARNING_FLAG, d.reason)
    }

    @Test
    fun sensitiveAutofillHintFailsClosed() {
        val d = PrivacyInputFilter.evaluateRaw(
            hasEditorInfo = true,
            packageName = "com.example.app",
            inputType = InputType.TYPE_CLASS_TEXT,
            imeOptions = 0,
            autofillHints = arrayOf("username", "password")
        )
        assertTrue(d.bypass)
        assertEquals(BypassReason.SENSITIVE_AUTOFILL_HINT, d.reason)
    }

    @Test
    fun manualMaskForcesBypass() {
        val d = PrivacyInputFilter.evaluateRaw(
            hasEditorInfo = true,
            packageName = "com.termux",
            inputType = InputType.TYPE_CLASS_TEXT,
            imeOptions = 0,
            isVerifiedSovereignTerminalHost = true,
            policy = PrivacyInputFilter.PolicyOptions(forceManualBypassMask = true)
        )
        assertTrue(d.bypass)
        assertEquals(BypassReason.MANUAL_OPERATOR_MASK, d.reason)
    }

    @Test
    fun ordinaryTextFieldIsStandardApp() {
        val d = PrivacyInputFilter.evaluateRaw(
            hasEditorInfo = true,
            packageName = "com.example.app",
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_NORMAL,
            imeOptions = 0
        )
        assertFalse(d.bypass)
        assertEquals(SurfaceTrust.STANDARD_APP, d.surfaceTrust)
        assertTrue(d.aiAndLoopbackAllowed)
    }

    // ---------------------------------------------------------------
    // SYS-025 static firewall & capability gap analyzer
    // ---------------------------------------------------------------

    @Test
    fun firewallBlocksEvalAndExec() {
        for (evil in listOf("eval(x)", "exec (cmd)", "__import__('os')", "compile(src)")) {
            try {
                Sys025StaticFirewall.assertSafePayload(evil)
                fail("must block: $evil")
            } catch (e: GovernancePolicyException) {
                assertEquals(422, e.httpStatus)
            }
        }
        Sys025StaticFirewall.assertSafePayload("ls -la ~/src") // must not throw
    }

    @Test
    fun gapAnalyzerDispositions() {
        assertEquals(
            GapDisposition.READY,
            CapabilityGapAnalyzer.analyzeCandidate("run pytest -q", 1, 3)
        )
        assertEquals(
            GapDisposition.NEEDS_CONTEXT,
            CapabilityGapAnalyzer.analyzeCandidate("   ", 1, 3)
        )
        assertEquals(
            GapDisposition.WAITING_APPROVAL,
            CapabilityGapAnalyzer.analyzeCandidate("please rm -rf /tmp/x", 2, 3)
        )
        assertEquals(
            GapDisposition.BLOCKED,
            CapabilityGapAnalyzer.analyzeCandidate("run pytest -q", 0, 3)
        )
    }

    // ---------------------------------------------------------------
    // Loopback 8765 header validation (fail closed)
    // ---------------------------------------------------------------

    @Test
    fun hudHeaderValidationRejectsChunkedAndOversize() {
        try {
            LoopbackSubstrateDispatcher.validateHud8765Headers("chunked", 10L, 10)
            fail("chunked must be rejected")
        } catch (e: GovernancePolicyException) {
            assertEquals(411, e.httpStatus)
        }
        try {
            LoopbackSubstrateDispatcher.validateHud8765Headers(
                null,
                LoopbackSubstrateDispatcher.MAX_HUD_PAYLOAD_BYTES + 1L,
                1
            )
            fail("oversize must be rejected")
        } catch (e: GovernancePolicyException) {
            assertEquals(413, e.httpStatus)
        }
        // Valid fixed-length loopback payload passes.
        LoopbackSubstrateDispatcher.validateHud8765Headers(null, 128L, 128)
    }

    @Test
    fun loopbackHostIsStrictlyLoopback() {
        assertEquals("127.0.0.1", LoopbackSubstrateDispatcher.LOOPBACK_HOST)
        assertFalse(LoopbackSubstrateDispatcher.LOOPBACK_HOST == "0.0.0.0")
    }

    // ---------------------------------------------------------------
    // Cloud frontier: HTTPS-only enforcement + 4th substrate target
    // ---------------------------------------------------------------

    @Test
    fun cloudClient_rejectsCleartextHttpUrl_with400() {
        // assertHttpsOnly never touches the vault/context, so an instance allocated
        // without running the Android-keystore constructor is safe on the JVM.
        val unsafeField = sun.misc.Unsafe::class.java.getDeclaredField("theUnsafe")
        unsafeField.isAccessible = true
        val unsafe = unsafeField.get(null) as sun.misc.Unsafe
        val vault = unsafe.allocateInstance(
            org.osiris.android.ime.cloud.SovereignApiKeyVault::class.java
        ) as org.osiris.android.ime.cloud.SovereignApiKeyVault
        val client = CloudFrontierClient(vault)
        try {
            client.assertHttpsOnly("http://generativelanguage.googleapis.com/v1beta/models/x:generateContent")
            fail("cleartext http URL must be rejected")
        } catch (e: GovernancePolicyException) {
            assertEquals(400, e.httpStatus)
        }
        // HTTPS passes and returns a parsed URL
        val ok = client.assertHttpsOnly("https://api.mistral.ai/v1/chat/completions")
        assertEquals("https", ok.protocol)
    }

    @Test
    fun substrateTarget_includesCloudFrontierHttps() {
        val names = SubstrateTarget.entries.map { it.name }
        assertTrue(names.contains("ALPHA_ON_DEVICE"))
        assertTrue(names.contains("ALPHA_TERMUX_8765"))
        assertTrue(names.contains("BETA_WORKSTATION_8790"))
        assertTrue(names.contains("CLOUD_FRONTIER_HTTPS"))
        assertEquals(4, names.size)
    }

    // ---------------------------------------------------------------
    // Phase-5: raw inputType mask-class fail-closed coverage
    // (TYPE_MASK_CLASS 0x0F / TYPE_MASK_VARIATION 0xFF0)
    // ---------------------------------------------------------------

    @Test
    fun textPasswordMask_0x81_failsClosed() {
        val d = PrivacyInputFilter.evaluateRaw(
            hasEditorInfo = true,
            packageName = "com.example.app",
            inputType = 0x81, // TYPE_CLASS_TEXT | TYPE_TEXT_VARIATION_PASSWORD
            imeOptions = 0
        )
        assertTrue(d.bypass)
        assertEquals(BypassReason.TEXT_PASSWORD_VARIATION, d.reason)
        assertFalse(d.aiAndLoopbackAllowed)
    }

    @Test
    fun visiblePasswordMask_0x91_failsClosed() {
        val d = PrivacyInputFilter.evaluateRaw(
            hasEditorInfo = true,
            packageName = "com.example.app",
            inputType = 0x91, // TYPE_CLASS_TEXT | TYPE_TEXT_VARIATION_VISIBLE_PASSWORD
            imeOptions = 0
        )
        assertTrue(d.bypass)
        assertEquals(BypassReason.TEXT_PASSWORD_VARIATION, d.reason)
    }

    @Test
    fun webPasswordMask_0xE1_failsClosed() {
        val d = PrivacyInputFilter.evaluateRaw(
            hasEditorInfo = true,
            packageName = "com.example.app",
            inputType = 0xE1, // TYPE_CLASS_TEXT | TYPE_TEXT_VARIATION_WEB_PASSWORD
            imeOptions = 0
        )
        assertTrue(d.bypass)
        assertEquals(BypassReason.TEXT_PASSWORD_VARIATION, d.reason)
    }

    @Test
    fun numberPasswordMask_0x12_failsClosed() {
        val d = PrivacyInputFilter.evaluateRaw(
            hasEditorInfo = true,
            packageName = "com.example.app",
            inputType = 0x12, // TYPE_CLASS_NUMBER | TYPE_NUMBER_VARIATION_PASSWORD
            imeOptions = 0
        )
        assertTrue(d.bypass)
        assertEquals(BypassReason.NUMBER_PASSWORD_VARIATION, d.reason)
    }

    @Test
    fun verifiedTermuxTypeNullAllowsExplicitEnhanceGesture() {
        // com.termux reports inputType == TYPE_NULL (0): fail-open for the operator
        // ✨ Enhance tap only when the host is the verified sovereign terminal.
        val d = PrivacyInputFilter.evaluateRaw(
            hasEditorInfo = true,
            packageName = "com.termux",
            inputType = InputType.TYPE_NULL,
            imeOptions = 0,
            isVerifiedSovereignTerminalHost = true,
            policy = defaultPolicy
        )
        assertFalse(d.bypass)
        assertEquals(SurfaceTrust.SOVEREIGN_LOCAL_TERMINAL, d.surfaceTrust)
        assertTrue(d.aiAndLoopbackAllowed)
    }
}
