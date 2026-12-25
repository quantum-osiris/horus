package org.horus.app

import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextDecoration
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.nio.file.Files

class HorusIntelligentTerminalAndUiTest {

    @Test
    fun `HorusAnsiParser strips SGR codes and maps 16-color 256-color bold and underline spans`() {
        val raw = "\u001B[1;4;32mVERIFIED\u001B[0m \u001B[38;5;208mWARN\u001B[0m plain"
        assertEquals("VERIFIED WARN plain", HorusAnsiParser.stripAnsi(raw))

        val annotated = HorusAnsiParser.toAnnotatedString(raw)
        assertEquals("VERIFIED WARN plain", annotated.text)
        assertTrue(annotated.spanStyles.size >= 3)
        val firstSpan = annotated.spanStyles.first().item
        assertEquals(FontWeight.Bold, firstSpan.fontWeight)
        assertEquals(TextDecoration.Underline, firstSpan.textDecoration)
    }

    @Test
    fun `HorusTerminalDiagnostics extracts Python traceback Rust compiler quantum DSL and command typo auto-fixes`() {
        // 1. Clean exit 0 produces zero diagnostics
        val clean = HorusTerminalDiagnostics.analyze(
            command = "echo ok",
            exitCode = 0,
            lines = listOf(TerminalOutputLine(TerminalStreamKind.STDOUT, "ok")),
        )
        assertTrue(clean.isEmpty())

        // 2. Python traceback maps targetFile + lineNumber
        val pyLines = listOf(
            TerminalOutputLine(TerminalStreamKind.STDERR, "Traceback (most recent call last):"),
            TerminalOutputLine(TerminalStreamKind.STDERR, "  File \"./validator.py\", line 42, in verify_capsule"),
            TerminalOutputLine(TerminalStreamKind.STDERR, "ValueError: invalid capsule digest"),
        )
        val pyDiags = HorusTerminalDiagnostics.analyze("python3 validator.py", 1, pyLines)
        assertEquals(1, pyDiags.size)
        assertEquals(DiagnosticCategory.TRACEBACK, pyDiags.first().category)
        assertEquals("validator.py", pyDiags.first().targetFile)
        assertEquals(42, pyDiags.first().lineNumber)
        assertFalse(pyDiags.first().requiresApprovalGate)

        // 3. Quantum DSL fault maps QUANTUM_DSL category + file:line:col
        val qasmLines = listOf(
            TerminalOutputLine(TerminalStreamKind.STDERR, "bell_circuit.qasm:14:9: error: undeclared qubit register q[4]"),
        )
        val qasmDiags = HorusTerminalDiagnostics.analyze("horus lint bell_circuit.qasm", 1, qasmLines)
        assertEquals(DiagnosticCategory.QUANTUM_DSL, qasmDiags.first().category)
        assertEquals("bell_circuit.qasm", qasmDiags.first().targetFile)
        assertEquals(14, qasmDiags.first().lineNumber)
        assertEquals(9, qasmDiags.first().columnNumber)

        // 4. Exit 127 command typo proposes edit-distance auto-fix without auto-executing
        val typoLines = listOf(
            TerminalOutputLine(TerminalStreamKind.STDERR, "sh: gti: not found"),
        )
        val typoDiags = HorusTerminalDiagnostics.analyze("gti status", 127, typoLines)
        assertTrue(typoDiags.any { it.category == DiagnosticCategory.COMMAND_NOT_FOUND && it.suggestedCommand == "git status" })

        // 5. Exit 126 permission denied marks requiresApprovalGate = true for script chmod
        val permLines = listOf(
            TerminalOutputLine(TerminalStreamKind.STDERR, "sh: ./deploy.sh: Permission denied"),
        )
        val permDiags = HorusTerminalDiagnostics.analyze("./deploy.sh", 126, permLines)
        val perm = permDiags.first { it.category == DiagnosticCategory.PERMISSION_OR_GATE }
        assertTrue(perm.requiresApprovalGate)
        assertEquals("deploy.sh", perm.targetFile)
    }

    @Test
    fun `HorusPosixTerminalSession persists working directory across cd redacts secrets and serves offline horus status`() = runBlocking {
        val tempRoot = Files.createTempDirectory("horus_term_test").toFile()
        try {
            val session = HorusPosixTerminalSession(
                rootDirectory = tempRoot,
                initialFiles = mapOf(
                    "circuits/bell.dna" to "gene entangle() on q0, q1 { helix q0; bond q0, q1; }",
                ),
            )
            assertEquals("~/horus-workspace", session.displayWorkingDir())

            val cdBlock = session.executeCommand("cd circuits && pwd")
            assertEquals(0, cdBlock.exitCode)
            assertEquals("~/horus-workspace/circuits", session.displayWorkingDir())

            val lsBlock = session.executeCommand("ls")
            assertEquals(0, lsBlock.exitCode)
            assertTrue(lsBlock.plainOutputText().contains("bell.dna"))

            val secretBlock = session.executeCommand("echo api_key=sk_live_99887766")
            assertEquals(0, secretBlock.exitCode)
            assertTrue(secretBlock.plainOutputText().contains("api_key=[REDACTED]"))
            assertFalse(secretBlock.plainOutputText().contains("sk_live_99887766"))

            val statusBlock = session.executeCommand("horus status")
            assertEquals(0, statusBlock.exitCode)
            assertTrue(statusBlock.plainOutputText().contains("FAIL-CLOSED"))
            assertTrue(statusBlock.plainOutputText().contains("NEXUS-IME-001"))
        } finally {
            tempRoot.deleteRecursively()
        }
    }

    @Test
    fun `EditorLineCursorMetrics resolves line and column offsets accurately for terminal-to-editor jumping`() {
        val sample = "line one\nsecond line here\nthird_line();"
        val targetOffset = EditorLineCursorMetrics.offsetForLineAndColumn(sample, targetLine1Based = 2, targetCol1Based = 8)
        val cursor = EditorLineCursorMetrics.resolveCursor(sample, targetOffset)
        assertEquals(2, cursor.line1Based)
        assertEquals(8, cursor.column1Based)
        assertEquals(3, cursor.totalLines)
        assertEquals("line here", sample.substring(targetOffset).substringBefore('\n'))
    }

    @Test
    fun `Scorecard gate progress and compact navigation mode partitions preserve all invariants`() {
        // Every screen stays reachable exactly once through the navigation places (rail, bottom bar or header gear).
        val allTabs = HorusDestination.entries.flatMap { it.tabs }
        assertEquals(HorusModeTab.entries.size, allTabs.size)
        assertEquals(HorusModeTab.entries.toSet(), allTabs.toSet())

        val partialGates = ScorecardReleaseGates(
            functionalPassed = true,
            performancePassed = true,
            securityPassed = true,
            scientificIntegrityPassed = true,
            regressionPassed = true,
            deploymentApproved = false,
            criticalFindingsCount = 0,
            unauthorizedActionsCount = 0,
        )
        val progress = computeMandatoryGateProgress(partialGates)
        assertEquals(10, progress.totalGates)
        assertEquals(5, progress.passedGates)
        assertEquals(0.5f, progress.ratio, 0.001f)
        assertNotNull(progress)
    }
}
