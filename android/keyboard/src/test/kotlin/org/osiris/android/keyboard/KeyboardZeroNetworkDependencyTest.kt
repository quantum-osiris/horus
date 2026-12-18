package org.osiris.android.keyboard

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.osiris.android.keyboard.consumer.KeyboardLocaleSubtype
import org.osiris.android.keyboard.consumer.OfflineLexiconPredictor
import org.osiris.android.keyboard.consumer.SafeClipboardBuffer
import org.osiris.android.keyboard.consumer.SplitRowPartitioner
import org.osiris.android.keyboard.layers.ClaimsLensSys024
import org.osiris.android.keyboard.layers.DnaLangContextEscaper
import org.osiris.android.keyboard.layers.FailClosedQasm3Linter
import org.osiris.android.keyboard.layers.HostEscapeContext
import org.osiris.android.keyboard.layers.TermReplCommandPalette
import org.osiris.android.sdk.AutoAdvancePolicyGuard
import java.io.File
import java.nio.charset.StandardCharsets

class KeyboardZeroNetworkDependencyTest {

    @Test
    fun `NEXUS Invariant 1 - keyboard module has zero socket HTTP execution or cloud adapter classes on classpath or bytecode`() {
        // 1. Classloader isolation: `:execution` and `:runtime-bridge` and cloud adapters MUST NOT be on `:keyboard`'s classpath
        val forbiddenClasspathClasses = listOf(
            "org.osiris.android.execution.AdvanceStepOrchestrator",
            "org.osiris.android.execution.NexusDispatchCoordinator",
            "org.osiris.android.execution.adapters.GitHubLeastPrivilegeAdapter",
            "org.osiris.android.execution.adapters.DefaultTlsHttpTransport",
            "org.osiris.android.bridge.nexus.AlphaBetaBridgeAndModelRouter",
            "org.osiris.android.bridge.bluetooth.BluetoothCompanionBridge"
        )
        for (fqcn in forbiddenClasspathClasses) {
            val loaded = runCatching { Class.forName(fqcn, false, this::class.java.classLoader) }.isSuccess
            assertFalse("Forbidden network/execution class $fqcn must NOT be linked into :keyboard!", loaded)
        }

        // 2. Gradle build script check: keyboard/build.gradle.kts must not depend on :execution or :runtime-bridge
        val kbRoot = listOf(File("."), File("keyboard")).firstOrNull {
            File(it, "ime/OsirisSmartKeyboardService.kt").isFile
        } ?: error("Cannot locate :keyboard root")
        val gradleKts = File(kbRoot, "build.gradle.kts").readText(StandardCharsets.UTF_8)
        assertFalse("keyboard/build.gradle.kts must not link :execution", gradleKts.contains("\":execution\""))
        assertFalse("keyboard/build.gradle.kts must not link :runtime-bridge", gradleKts.contains("\":runtime-bridge\""))

        // 3. Compiled .class bytecode constant-pool inspection across :keyboard main classes
        val debugKotlinClasses = File(kbRoot, "build/tmp/kotlin-classes/debug")
        val scanRoot = if (debugKotlinClasses.isDirectory) debugKotlinClasses else File(kbRoot, "build")
        val classFiles = if (scanRoot.isDirectory) {
            scanRoot.walkTopDown()
                .filter {
                    it.isFile && it.extension == "class" &&
                        !it.path.contains("UnitTest") &&
                        !it.path.contains("${File.separator}test")
                }
                .toList()
        } else {
            emptyList()
        }
        assertTrue("Expected compiled :keyboard .class files under build/", classFiles.isNotEmpty())

        val forbiddenBytecodeDescriptors = listOf(
            "java/net/Socket",
            "java/net/ServerSocket",
            "java/net/HttpURLConnection",
            "javax/net/ssl/HttpsURLConnection",
            "okhttp3/OkHttpClient",
            "org/osiris/android/execution/",
            "org/osiris/android/bridge/"
        )
        for (cf in classFiles) {
            val latin1 = String(cf.readBytes(), Charsets.ISO_8859_1)
            for (desc in forbiddenBytecodeDescriptors) {
                assertFalse(
                    "Compiled :keyboard class ${cf.name} links forbidden network/socket descriptor '$desc'",
                    latin1.contains(desc)
                )
            }
        }
    }

    @Test
    fun `Wave 3A - Apache 2_0 AOSP + OSIRIS English lexicon scales beyond 5000 words with prose bigrams and consent gate`() {
        val predictor = OfflineLexiconPredictor()
        assertTrue(
            "Expected >= 5,000 prose words in Apache-2.0 lexicon, got ${predictor.vocabularySize()}",
            predictor.vocabularySize() >= 5_000
        )

        // Everyday outreach prose predictions work out of the box
        assertTrue(predictor.suggest("outre").contains("outreach"))
        assertTrue(predictor.suggest("sched").any { it.startsWith("schedul") })
        assertTrue(predictor.suggest("", previousWord = "looking").contains("forward"))
        assertTrue(predictor.suggest("", previousWord = "thank").contains("you"))

        // Personal word learning is blocked when consentGranted = false
        predictor.learnDynamicTerms(listOf("zyxwvutcustom"), consentGranted = false)
        assertFalse(predictor.vocabularySnapshot().contains("zyxwvutcustom"))

        // Allowed only when explicit consentGranted = true
        predictor.learnDynamicTerms(listOf("zyxwvutcustom"), consentGranted = true)
        assertTrue(predictor.suggest("zyxwv").contains("zyxwvutcustom"))
    }

    @Test
    fun `Wave 3A - SplitRowPartitioner repeats centre keys G and V on both halves in Fold 8 split mode`() {
        val rows = KeyboardLocaleSubtype.EN_US.alphaRows
        val (r0Left, r0Right) = SplitRowPartitioner.partition(rows[0], isAlphaRow = true, repeatCenterKeys = true)
        assertEquals(listOf("q", "w", "e", "r", "t"), r0Left)
        assertEquals(listOf("y", "u", "i", "o", "p"), r0Right)

        // Row 1 (a..l): G appears at the inner edge of BOTH left and right halves (S5/S6 ergonomics)
        val (r1Left, r1Right) = SplitRowPartitioner.partition(rows[1], isAlphaRow = true, repeatCenterKeys = true)
        assertEquals("g", r1Left.last())
        assertEquals("g", r1Right.first())

        // Row 2 (z..m): V appears at the inner edge of BOTH left and right halves
        val (r2Left, r2Right) = SplitRowPartitioner.partition(rows[2], isAlphaRow = true, repeatCenterKeys = true)
        assertEquals("v", r2Left.last())
        assertEquals("v", r2Right.first())
    }

    @Test
    fun `Wave 3A - ABC Claims Lens, CODE I12 escaper, QASM I15 fail-closed linter, AGENT Invariant 7, and OPS Invariant 8`() {
        // 1. ABC Claims Lens flags refuted constants and ungrounded quantum advantage
        val cleanScan = ClaimsLensSys024.scanLiveDraft(
            "Quantum Agent Lab saved run 03dd520b with 1,024 shots on CLASSICAL_SIMULATOR."
        )
        assertTrue(cleanScan.isClean)

        val dirtyDraft =
            "Quantum Agent Lab saved run 03dd520b. Our phase lock hit 51.843 deg and proves quantum advantage!"
        val dirtyScan = ClaimsLensSys024.scanLiveDraft(dirtyDraft)
        assertFalse(dirtyScan.isClean)
        assertEquals(2, dirtyScan.warnings.size)
        assertNotNull(dirtyScan.ribbonSummaryOrNull())
        val (scrubbed, dropped) = ClaimsLensSys024.filterGroundedSentences(dirtyDraft)
        assertEquals("Quantum Agent Lab saved run 03dd520b.", scrubbed)
        assertEquals(1, dropped.size)
        assertTrue(dropped.single().contains("51.843") && dropped.single().contains("quantum advantage"))

        // 2. TERM REPL palette inserts literal text with zero trailing newline
        for (cmd in TermReplCommandPalette.COMMANDS) {
            assertFalse(cmd.literalInsert.endsWith("\n"))
            assertFalse(cmd.literalInsert.endsWith("\r"))
        }

        // 3. CODE Host-aware dna::}{::lang escaping (Hard Invariant I12)
        assertEquals("dna::}{::lang", DnaLangContextEscaper.formatForHost(HostEscapeContext.RAW_LITERAL))
        assertEquals("{\"dna::}{::lang\"}", DnaLangContextEscaper.formatForHost(HostEscapeContext.JSX_EXPRESSION))
        assertEquals("dna::}}{{::lang", DnaLangContextEscaper.formatForHost(HostEscapeContext.PYTHON_FSTRING))
        assertEquals("'dna::}{::lang'", DnaLangContextEscaper.formatForHost(HostEscapeContext.POSIX_SHELL))
        assertEquals(
            HostEscapeContext.PYTHON_FSTRING,
            DnaLangContextEscaper.inferContext("msg = f\"Welcome to ", "com.editor")
        )
        assertEquals(
            HostEscapeContext.POSIX_SHELL,
            DnaLangContextEscaper.inferContext("echo ", "com.termux")
        )

        // 4. QASM Fail-Closed Gate Linter (Hard Invariant I15)
        val validBellAndToffoli = """
            OPENQASM 3.0;
            include "stdgates.inc";
            qubit[3] q;
            bit[3] c;
            h q[0];
            cx q[0], q[1];
            ccx q[0], q[1], q[2];
            measure q -> c;
        """.trimIndent()
        val okReport = FailClosedQasm3Linter.lint(validBellAndToffoli)
        assertTrue(okReport.ok)
        assertEquals(3, okReport.declaredQubits)

        val unknownGateQasm = """
            OPENQASM 3.0;
            qubit[2] q;
            magic_hyper_gate q[0], q[1];
        """.trimIndent()
        val badReport = FailClosedQasm3Linter.lint(unknownGateQasm)
        assertFalse("Unknown gate must fail closed (I15)", badReport.ok)
        assertTrue(badReport.diagnostics.any { it.message.contains("magic_hyper_gate") })

        // 5. AGENT Invariant 7 read-only Auto Advance restriction
        assertTrue(AutoAdvancePolicyGuard.isReadOnlyVerbAllowed("/status"))
        assertTrue(AutoAdvancePolicyGuard.isReadOnlyVerbAllowed("/ledger"))
        assertFalse(AutoAdvancePolicyGuard.isReadOnlyVerbAllowed("/enhance hello"))
        assertFalse(AutoAdvancePolicyGuard.isReadOnlyVerbAllowed("git push origin main"))

        // 6. OPS Invariant 8 secret-aware clipboard fingerprinting
        val clip = SafeClipboardBuffer()
        val fakeToken = "sk-" + "ProjTestTokenValue1234567890ABCDEF"
        val storedRaw = clip.recordCopiedText(
            text = fakeToken,
            isExtraSensitiveFlagSet = false,
            isCurrentFieldSensitive = false,
            nowEpochMs = 1_000L
        )
        assertFalse("Token-shaped secret must never be stored as raw clipboard text", storedRaw)
        assertTrue(clip.listActive(1_000L).isEmpty())
        val fps = clip.listSecretFingerprints(1_000L)
        assertEquals(1, fps.size)
        assertEquals("OPENAI_KEY", fps.single().kind)
        assertEquals(fakeToken.length, fps.single().byteLength)
        assertEquals(10, fps.single().sha256Prefix10.length)
        assertFalse(fps.single().displayBadge().contains("ProjTestTokenValue"))
    }
}
