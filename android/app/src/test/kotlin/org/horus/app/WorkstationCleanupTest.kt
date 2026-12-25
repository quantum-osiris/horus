package org.horus.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * The Dec 25 clean-up of the Fold workstation: five navigation places instead of ten tabs, the AI
 * tools in the editor, and the dock's cursor keys. Pure Kotlin, no Android or Compose classes.
 */
class WorkstationCleanupTest {

    // ---- navigation ----

    @Test
    fun `five places in the rail and bar hold every screen exactly once and Setup moves to the header`() {
        assertEquals(5, HorusDestination.NAVIGATION.size)
        assertFalse(HorusDestination.SETUP in HorusDestination.NAVIGATION)
        val placed = HorusDestination.entries.flatMap { it.tabs }
        assertEquals(HorusModeTab.entries.size, placed.size)
        assertEquals(HorusModeTab.entries.toSet(), placed.toSet())
        for (tab in HorusModeTab.entries) {
            assertTrue(tab in HorusDestination.of(tab).tabs)
        }
        assertEquals(HorusDestination.WORK, HorusDestination.of(HorusModeTab.TERMINAL))
        assertEquals(HorusDestination.QUANTUM, HorusDestination.of(HorusModeTab.RESEARCH))
        assertEquals(HorusDestination.AI, HorusDestination.of(HorusModeTab.ISIS))
    }

    @Test
    fun `tapping a place reopens the screen last used there and ignores screens from other places`() {
        assertEquals(HorusModeTab.DEVELOPER, HorusDestination.AI.tabToOpen(null))
        assertEquals(HorusModeTab.ISIS, HorusDestination.AI.tabToOpen(HorusModeTab.ISIS))
        assertEquals(HorusModeTab.IDE, HorusDestination.QUANTUM.tabToOpen(HorusModeTab.ISIS))
        assertTrue(HorusDestination.WORK.hasSwitch)
        assertFalse(HorusDestination.BRIEF.hasSwitch)
    }

    @Test
    fun `screen ids that intents and the command palette use are unchanged`() {
        val ids = listOf("workstation", "terminal", "ide", "workforce", "brief", "intelligence", "developer", "research", "isis", "settings")
        assertEquals(ids, HorusModeTab.entries.map { it.id })
        for (id in ids) assertEquals(id, HorusModeTab.fromId(id.uppercase()).id)
        assertEquals(HorusModeTab.WORKSTATION, HorusModeTab.fromId("no-such-tab"))
    }

    // ---- AI tools: what is sent ----

    private val source = "def add(a, b):\n    return a + b\n\ndef sub(a, b):\n    return a - b\n"

    private fun ready(plan: WorkstationAiPlan): WorkstationAiRequest =
        (plan as? WorkstationAiPlan.Ready)?.request ?: throw AssertionError("expected a ready plan, got $plan")

    @Test
    fun `Fix and Ask refuse to run without text in the box and an empty file needs a prompt`() {
        val fix = WorkstationAiPlanner.plan(WorkstationAiAction.FIX, WorkstationAiRole.HORUS, "a.py", "Python", source, 0, 0, "  ")
        assertTrue(fix is WorkstationAiPlan.Blocked)
        val ask = WorkstationAiPlanner.plan(WorkstationAiAction.ASK, WorkstationAiRole.HORUS, "a.py", "Python", source, 0, 0, "")
        assertTrue(ask is WorkstationAiPlan.Blocked)
        val empty = WorkstationAiPlanner.plan(WorkstationAiAction.EXPLAIN, WorkstationAiRole.THOTH, "a.py", "Python", "   ", 0, 0, "")
        assertTrue(empty is WorkstationAiPlan.Blocked)
    }

    @Test
    fun `a selection sends only the selected lines and says which lines they are`() {
        val start = source.indexOf("def sub")
        val end = source.length - 1
        val req = ready(WorkstationAiPlanner.plan(WorkstationAiAction.REVIEW, WorkstationAiRole.EQD, "src/m.py", "Python", source, end, start, ""))
        assertTrue(req.usesSelection)
        assertEquals(start, req.selectionStart)
        assertEquals("def sub(a, b):\n    return a - b", req.context)
        assertTrue(req.userPrompt, req.userPrompt.contains("Selected lines 4-5"))
        assertFalse(req.userPrompt.contains("def add"))
        assertTrue(req.systemPrompt.contains("Engineering Quality Directorate"))
        assertTrue(req.systemPrompt.contains("Do not invent results"))
    }

    @Test
    fun `no selection sends the whole file and a long file is cut and labelled as cut`() {
        val whole = ready(WorkstationAiPlanner.plan(WorkstationAiAction.TESTS, WorkstationAiRole.HORUS, "src/m.py", "Python", source, 3, 3, ""))
        assertFalse(whole.usesSelection)
        assertEquals(source, whole.context)
        assertTrue(whole.userPrompt.contains("Whole file"))
        assertTrue(whole.systemPrompt.contains("Output only the code"))

        val long = "x".repeat(WorkstationAiPlanner.MAX_CONTEXT_CHARS + 50)
        val cut = ready(WorkstationAiPlanner.plan(WorkstationAiAction.EXPLAIN, WorkstationAiRole.THOTH, "big.py", "Python", long, 0, 0, ""))
        assertTrue(cut.truncated)
        assertEquals(WorkstationAiPlanner.MAX_CONTEXT_CHARS, cut.context.length)
        assertTrue(cut.userPrompt.contains("first ${WorkstationAiPlanner.MAX_CONTEXT_CHARS} characters only"))
        assertNotNull(WorkstationAiResults.note(WorkstationAiAction.EXPLAIN, "answer", cut.truncated))
    }

    @Test
    fun `the error for Fix goes in as the problem and every role keeps its duty`() {
        val req = ready(WorkstationAiPlanner.plan(WorkstationAiAction.FIX, WorkstationAiRole.HORUS, "a.py", "Python", source, 0, 0, "TypeError: unsupported operand"))
        assertTrue(req.userPrompt.endsWith("Problem:\nTypeError: unsupported operand"))
        assertEquals(WorkstationAiRole.THOTH, WorkstationAiAction.EXPLAIN.defaultRole)
        assertEquals(WorkstationAiRole.EQD, WorkstationAiAction.REVIEW.defaultRole)
        assertTrue(WorkstationAiRole.EQD.duty.contains("Never claim"))
    }

    // ---- AI tools: what comes back ----

    @Test
    fun `answers lose reasoning blocks and code loses its markdown fences`() {
        val raw = "<think>let me plan</think>\n```python\ndef add(a, b):\n    return a + b\n```"
        assertEquals("def add(a, b):\n    return a + b", WorkstationAiResults.clean(WorkstationAiAction.REFACTOR, raw))
        assertEquals("Plain answer.", WorkstationAiResults.clean(WorkstationAiAction.EXPLAIN, "<THINK>x</THINK> Plain answer. "))
        assertEquals("Generated code, not run or tested.", WorkstationAiResults.note(WorkstationAiAction.TESTS, "x", false))
        val qasmNote = WorkstationAiResults.note(
            WorkstationAiAction.QASM,
            "OPENQASM 3.0;\ninclude \"stdgates.inc\";\nqubit[2] q;\nbit[2] c;\nh q[0];\ncx q[0], q[1];\nc = measure q;",
            false,
        )
        assertTrue(qasmNote!!.startsWith("Structure check only, not compiled or simulated"))
        assertNull(WorkstationAiResults.note(WorkstationAiAction.REVIEW, "x", false))
    }

    @Test
    fun `replace swaps only the selection, or the whole file when nothing was selected`() {
        val start = source.indexOf("a + b")
        val sel = ready(WorkstationAiPlanner.plan(WorkstationAiAction.REFACTOR, WorkstationAiRole.HORUS, "m.py", "Python", source, start, start + 5, ""))
        assertEquals("Replace selection", WorkstationAiResults.replaceLabel(sel))
        val edit = WorkstationAiResults.replace(sel, source, "b + a")!!
        assertEquals(source.replace("a + b", "b + a"), edit.text)
        assertEquals(start + 5, edit.cursor)

        val whole = ready(WorkstationAiPlanner.plan(WorkstationAiAction.DOCUMENT, WorkstationAiRole.HORUS, "m.py", "Python", source, 0, 0, ""))
        assertEquals("Replace file", WorkstationAiResults.replaceLabel(whole))
        assertEquals("new file", WorkstationAiResults.replace(whole, source, "new file")!!.text)
    }

    @Test
    fun `insert below goes after the selection's last line and leaves the rest alone`() {
        val start = source.indexOf("def add")
        val end = source.indexOf("a + b") + 2
        val req = ready(WorkstationAiPlanner.plan(WorkstationAiAction.TESTS, WorkstationAiRole.HORUS, "m.py", "Python", source, start, end, ""))
        val edit = WorkstationAiResults.insertBelow(req, source, "# added\n")!!
        assertEquals("def add(a, b):\n    return a + b\n# added\n\ndef sub(a, b):\n    return a - b\n", edit.text)
        assertEquals(edit.text.indexOf("# added") + "# added".length, edit.cursor)
    }

    @Test
    fun `an answer to an older version of the file cannot be pasted over newer text`() {
        val req = ready(WorkstationAiPlanner.plan(WorkstationAiAction.REFACTOR, WorkstationAiRole.HORUS, "m.py", "Python", source, 0, 3, ""))
        val edited = source + "\n# typed after asking\n"
        assertTrue(WorkstationAiResults.isStale(req, edited))
        assertNull(WorkstationAiResults.replace(req, edited, "x"))
        assertNull(WorkstationAiResults.insertBelow(req, edited, "x"))
        assertFalse(WorkstationAiResults.isStale(req, source))
    }

    @Test
    fun `tests and circuits open as new files with paths that never overwrite an existing buffer`() {
        val tests = ready(WorkstationAiPlanner.plan(WorkstationAiAction.TESTS, WorkstationAiRole.HORUS, "src/syntax_validator.py", "Python", source, 0, 0, ""))
        assertEquals("tests/test_syntax_validator.py", WorkstationAiResults.newFilePath(tests, emptyList()))
        assertEquals(
            "tests/test_syntax_validator-2.py",
            WorkstationAiResults.newFilePath(tests, listOf("tests/test_syntax_validator.py")),
        )
        val circuit = ready(WorkstationAiPlanner.plan(WorkstationAiAction.QASM, WorkstationAiRole.HORUS, "quantum/adaptive_qec.dna", "dna", "gene z() {}", 0, 0, ""))
        assertEquals("circuits/adaptive_qec.qasm", WorkstationAiResults.newFilePath(circuit, emptyList()))
        assertTrue(WorkstationAiResults.prefersNewFile(WorkstationAiAction.TESTS))
        assertFalse(WorkstationAiResults.canEditBuffer(WorkstationAiAction.EXPLAIN))
    }

    @Test
    fun `the route label comes from the app's local routing and has no cloud option`() {
        assertEquals(WorkstationAiRoute.PC_HORUS, WorkstationAiRoute.from(hasEndpoint = true, targetIsBeta = true, useDirectLocalOllama = false))
        assertEquals(WorkstationAiRoute.PHONE_HORUS, WorkstationAiRoute.from(hasEndpoint = true, targetIsBeta = false, useDirectLocalOllama = false))
        assertEquals(WorkstationAiRoute.PHONE_OLLAMA, WorkstationAiRoute.from(hasEndpoint = false, targetIsBeta = false, useDirectLocalOllama = true))
        assertEquals(WorkstationAiRoute.NONE, WorkstationAiRoute.from(hasEndpoint = false, targetIsBeta = true, useDirectLocalOllama = false))
        assertTrue(WorkstationAiRoute.PC_HORUS.leavesPhone)
        assertFalse(WorkstationAiRoute.PHONE_OLLAMA.leavesPhone)
        assertFalse(WorkstationAiRoute.entries.any { it.label.contains("cloud", ignoreCase = true) })
    }

    // ---- dock ----

    @Test
    fun `up and down move one line and keep the column where the line allows`() {
        val text = "first line\nab\n\nfourth line"
        val col7OnFirst = 7
        val down1 = EditorLineMotion.moveVertical(text, col7OnFirst, up = false)
        assertEquals(text.indexOf("ab") + 2, down1) // "ab" is shorter, so the cursor stops at its end
        val down2 = EditorLineMotion.moveVertical(text, down1, up = false)
        assertEquals(text.indexOf("\n\n") + 1, down2) // empty third line
        val down3 = EditorLineMotion.moveVertical(text, down2, up = false)
        assertEquals(text.indexOf("fourth"), down3)
        assertEquals(text.length, EditorLineMotion.moveVertical(text, down3, up = false))
        val upFromFourth = EditorLineMotion.moveVertical(text, text.indexOf("fourth") + 4, up = true)
        assertEquals(text.indexOf("\n\n") + 1, upFromFourth)
        assertEquals(1, EditorLineMotion.moveVertical(text, text.indexOf("ab") + 1, up = true))
        assertEquals(0, EditorLineMotion.moveVertical(text, 5, up = true))
        assertEquals(0, EditorLineMotion.moveVertical("", 0, up = false))
    }

    @Test
    fun `the shell row holds no cursor keys or repeats and the split halves cover the alphabet`() {
        val row = NexusDockKeys.TERMINAL_ROW
        assertEquals(row.size, row.toSet().size)
        for (cursorKey in listOf("◀", "▶", "▲", "▼", "Home", "End")) {
            assertFalse("$cursorKey belongs to the deck, not the shell row", cursorKey in row)
            assertTrue(cursorKey in NexusDockKeys.SPLIT_NAV_ISLAND)
        }
        val split = listOf("q", "w", "e", "r", "t", "a", "s", "d", "f", "g", "y", "u", "i", "o", "p", "h", "j", "k", "l") +
            NexusDockKeys.SPLIT_LEFT_BOTTOM + NexusDockKeys.SPLIT_RIGHT_BOTTOM
        assertEquals(('a'..'z').map { it.toString() }.toSet(), split.filter { it.length == 1 && it[0].isLetter() }.toSet())
    }
}
