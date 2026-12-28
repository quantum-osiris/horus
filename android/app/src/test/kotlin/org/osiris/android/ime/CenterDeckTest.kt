package org.osiris.android.ime

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.osiris.android.ime.ai.AiAction
import org.osiris.android.ime.ai.AiActionGroup
import org.osiris.android.ime.ai.AiOutputKind
import org.osiris.android.ime.ai.GeneratedResultTools
import org.osiris.android.ime.ai.QasmStructureCheck
import org.osiris.android.ime.context.KeyboardContextKind
import org.osiris.android.ime.hud.ProposalInsertion
import org.osiris.android.ime.ui.CenterDeckMode
import org.osiris.android.ime.ui.CenterDeckModel
import org.osiris.android.ime.ui.DeckTool
import org.osiris.android.ime.ui.RailItem

/** The split-gap deck: which deck fits, what it offers, and how its results are cleaned and placed. */
class CenterDeckTest {

    private fun mode(
        gutter: Int,
        enabled: Boolean = true,
        split: Boolean = true,
        oneHanded: Boolean = false,
        clipboard: Boolean = false
    ) = CenterDeckModel.modeFor(enabled, split, gutter, oneHanded, clipboard)

    // ---- Which deck fits the gap

    @Test
    fun deckGrowsWithTheGap() {
        assertEquals(CenterDeckMode.HIDDEN, mode(0))
        assertEquals(CenterDeckMode.HIDDEN, mode(55))
        assertEquals(CenterDeckMode.RAIL, mode(56))
        assertEquals(CenterDeckMode.RAIL, mode(119))
        assertEquals(CenterDeckMode.COMPACT, mode(120))
        assertEquals(CenterDeckMode.COMPACT, mode(156)) // the Samsung default gap
        assertEquals(CenterDeckMode.FULL, mode(200))
        assertEquals(CenterDeckMode.FULL, mode(360))
    }

    @Test
    fun deckStaysHiddenWhenThereIsNoGapToFill() {
        assertEquals(CenterDeckMode.HIDDEN, mode(300, split = false))
        assertEquals(CenterDeckMode.HIDDEN, mode(300, oneHanded = true))
        assertEquals(CenterDeckMode.HIDDEN, mode(300, clipboard = true))
        assertEquals(CenterDeckMode.HIDDEN, mode(300, enabled = false))
    }

    @Test
    fun onlyTheFullDeckReviewsInsideTheGap() {
        assertTrue(CenterDeckModel.reviewInsideDeck(CenterDeckMode.FULL))
        assertFalse(CenterDeckModel.reviewInsideDeck(CenterDeckMode.COMPACT))
        assertFalse(CenterDeckModel.reviewInsideDeck(CenterDeckMode.RAIL))
        assertFalse(CenterDeckModel.reviewInsideDeck(CenterDeckMode.HIDDEN))
    }

    @Test
    fun wideGapUsesTwoColumns() {
        assertEquals(1, CenterDeckModel.columnsFor(CenterDeckMode.FULL, 220))
        assertEquals(2, CenterDeckModel.columnsFor(CenterDeckMode.FULL, 300))
        assertEquals(1, CenterDeckModel.columnsFor(CenterDeckMode.COMPACT, 300))
    }

    // ---- What it offers

    @Test
    fun proseFieldsLeadWithTheRequestedActions() {
        val actions = CenterDeckModel.actionsFor(KeyboardContextKind.PROSE)
        assertEquals(
            listOf(AiAction.ENHANCE_PROMPT, AiAction.LINKEDIN),
            actions.take(2)
        )
        assertTrue(AiAction.GENERATE_CODE in actions)
        assertTrue(AiAction.QUANTUM_CIRCUIT in actions)
        // Every existing ✨ action is still reachable from the deck.
        assertEquals(AiAction.entries.toSet(), actions.toSet())
        assertEquals(actions.size, actions.toSet().size)
    }

    @Test
    fun terminalsLeadWithCodeAndSkipLinkedIn() {
        val actions = CenterDeckModel.actionsFor(KeyboardContextKind.TERMINAL)
        assertEquals(AiAction.GENERATE_CODE, actions.first())
        assertFalse(AiAction.LINKEDIN in actions)
    }

    @Test
    fun terminalsGetCursorKeysOnly() {
        assertEquals(
            listOf(DeckTool.CURSOR_LEFT, DeckTool.CURSOR_RIGHT),
            CenterDeckModel.toolsFor(KeyboardContextKind.TERMINAL)
        )
        assertTrue(DeckTool.PASTE in CenterDeckModel.toolsFor(KeyboardContextKind.PROSE))
        val railTerminal = CenterDeckModel.railItems(KeyboardContextKind.TERMINAL)
        assertFalse(railTerminal.any { it is RailItem.Tool && it.tool == DeckTool.PASTE })
    }

    @Test
    fun railStartsWithTheAiOpenerAndFitsItsWidth() {
        val rail = CenterDeckModel.railItems(KeyboardContextKind.PROSE)
        assertEquals(RailItem.OpenAiPanel, rail.first())
        rail.forEach { assertTrue("${it.glyph} is too wide for the rail", it.glyph.length <= 4) }
    }

    @Test
    fun labelsShortenAsTheGapNarrows() {
        assertEquals("Enhance prompt", CenterDeckModel.label(AiAction.ENHANCE_PROMPT, CenterDeckMode.FULL))
        assertEquals("Prompt+", CenterDeckModel.label(AiAction.ENHANCE_PROMPT, CenterDeckMode.COMPACT))
        AiAction.entries.forEach {
            assertTrue("${it.name} short label", CenterDeckModel.label(it, CenterDeckMode.COMPACT).length <= 12)
            assertTrue("${it.name} glyph", CenterDeckModel.label(it, CenterDeckMode.RAIL).length <= 4)
        }
    }

    @Test
    fun selectionSummaryUsesIndicesOnly() {
        assertEquals("Nothing selected, so actions use the whole field", CenterDeckModel.selectionSummary(4, 4))
        assertEquals("1 character selected", CenterDeckModel.selectionSummary(4, 5))
        assertEquals("12 characters selected", CenterDeckModel.selectionSummary(20, 8))
        assertEquals("No text field", CenterDeckModel.selectionSummary(-1, -1))
    }

    @Test
    fun destinationNoteSaysWhereTheTextGoes() {
        assertTrue(CenterDeckModel.destinationNote(onDeviceModelReady = true).contains("stays here"))
        val offPhone = CenterDeckModel.destinationNote(onDeviceModelReady = false)
        assertTrue(offPhone.contains("PC"))
        assertTrue(offPhone.contains("second tap"))
    }

    // ---- The actions themselves

    @Test
    fun existingOrderAndPromptsAreKept() {
        assertEquals(AiAction.FIX, AiAction.entries.first())
        AiAction.entries.forEach { assertTrue(it.name, it.systemPrompt.contains("Output only")) }
    }

    @Test
    fun newActionsSendAnInstructionToThePc() {
        listOf(AiAction.ENHANCE_PROMPT, AiAction.LINKEDIN, AiAction.GENERATE_CODE, AiAction.QUANTUM_CIRCUIT)
            .forEach {
                assertTrue("${it.name} instruction", it.instruction.isNotBlank())
                assertTrue("${it.name} preset", it.preset.isNotBlank())
            }
        assertTrue(AiAction.LINKEDIN.instruction.contains("Do not invent"))
        assertTrue(AiAction.ENHANCE_PROMPT.instruction.contains("Do not answer the prompt"))
        assertTrue(AiAction.QUANTUM_CIRCUIT.instruction.contains("OPENQASM 3.0"))
    }

    @Test
    fun outputKindsAndGroups() {
        assertEquals(AiOutputKind.CODE, AiAction.GENERATE_CODE.output)
        assertEquals(AiOutputKind.QASM, AiAction.QUANTUM_CIRCUIT.output)
        assertEquals(AiOutputKind.PROSE, AiAction.LINKEDIN.output)
        assertEquals(AiActionGroup.BUILD, AiAction.GENERATE_CODE.group)
        assertEquals(AiActionGroup.WRITE, AiAction.LINKEDIN.group)
        assertTrue(AiAction.GENERATE_CODE.systemPrompt.contains("no markdown fences"))
    }

    @Test
    fun onlyGrammarFixesAreSentLineByLine() {
        assertEquals(listOf("a", "b"), AiAction.splitForLineKeeping("a\nb", AiAction.FIX))
        assertEquals(listOf("a\nb"), AiAction.splitForLineKeeping("a\nb", AiAction.GENERATE_CODE))
        assertEquals(listOf("a\nb"), AiAction.splitForLineKeeping("a\nb", AiAction.QUANTUM_CIRCUIT))
    }

    // ---- Cleaning and checking results

    @Test
    fun codeFencesAreRemovedOnlyFromCodeAndCircuits() {
        val fenced = "Here you go:\n```python\nprint(1)\nprint(2)\n```\nThanks"
        assertEquals("print(1)\nprint(2)", GeneratedResultTools.cleanForReview(AiAction.GENERATE_CODE, fenced))
        assertEquals(fenced.trim(), GeneratedResultTools.cleanForReview(AiAction.LINKEDIN, fenced))
        assertEquals("x = 1", GeneratedResultTools.stripCodeFences("  x = 1  "))
        assertEquals("a", GeneratedResultTools.stripCodeFences("```\na\n```\n```\nb\n```"))
    }

    private val bell = """
        OPENQASM 3.0;
        include "stdgates.inc";
        // Bell pair
        qubit[2] q;
        bit[2] c;
        h q[0];
        cx q[0], q[1];
        c[0] = measure q[0];
        c[1] = measure q[1];
    """.trimIndent()

    @Test
    fun bellCircuitReadsCleanly() {
        val r = QasmStructureCheck.check(bell)
        assertEquals("3.0", r.version)
        assertEquals(2, r.qubits)
        assertEquals(2, r.bits)
        assertEquals(2, r.measurements)
        assertEquals(setOf("h", "cx"), r.gatesUsed)
        assertTrue(r.problems.isEmpty())
        val summary = r.summary()
        assertTrue(summary.startsWith("Structure check only, not compiled or simulated"))
        assertTrue(summary.contains("2 qubits"))
    }

    @Test
    fun qasmTwoRegistersAndArrowMeasureAreRead() {
        val v2 = "OPENQASM 2.0;\ninclude \"qelib1.inc\";\nqreg q[3];\ncreg c[3];\nh q[0];\nccx q[0],q[1],q[2];\nmeasure q -> c;"
        val r = QasmStructureCheck.check(v2)
        assertEquals("2.0", r.version)
        assertEquals(3, r.qubits)
        assertEquals(3, r.bits)
        assertEquals(1, r.measurements)
        assertTrue(r.problems.isEmpty())
    }

    @Test
    fun qasmProblemsAreNamed() {
        val r = QasmStructureCheck.check("qubit q;\nfoo q;\nbar q;")
        assertNull(r.version)
        assertEquals(1, r.qubits)
        assertEquals(setOf("foo", "bar"), r.unknownGates)
        val summary = r.summary()
        assertTrue(summary.contains("no OPENQASM header"))
        assertTrue(summary.contains("no measurement"))
        assertTrue(summary.contains("unknown gates: bar, foo"))
    }

    @Test
    fun gatesDefinedInTheProgramAreNotUnknown() {
        val src = "OPENQASM 3.0;\ngate bell a, b { h a; cx a, b; }\nqubit[2] q;\nbell q[0], q[1];\nmeasure q;"
        val r = QasmStructureCheck.check(src)
        assertTrue(r.unknownGates.isEmpty())
        assertTrue("bell" in r.gatesUsed)
    }

    @Test
    fun reviewNotesNeverClaimMoreThanAReading() {
        assertNull(GeneratedResultTools.reviewNote(AiAction.LINKEDIN, "post"))
        assertEquals("Generated code, not run or tested.", GeneratedResultTools.reviewNote(AiAction.GENERATE_CODE, "x"))
        val note = GeneratedResultTools.reviewNote(AiAction.QUANTUM_CIRCUIT, bell)
        assertNotNull(note)
        assertTrue(note!!.contains("not compiled or simulated"))
    }

    // ---- Where a result goes

    @Test
    fun insertBelowGoesAfterTheSelectionOrAtTheEnd() {
        assertEquals(15, ProposalInsertion.insertBelowCursor(true, 5, 10, startOffset = 5, fieldLength = 40))
        assertEquals(45, ProposalInsertion.insertBelowCursor(false, 0, 0, startOffset = 5, fieldLength = 40))
        assertEquals(45, ProposalInsertion.insertBelowCursor(true, 30, 90, startOffset = 5, fieldLength = 40))
        assertEquals(40, ProposalInsertion.insertBelowCursor(true, 7, 7, startOffset = 0, fieldLength = 40))
    }

    @Test
    fun insertBelowStartsOnANewLine() {
        assertEquals("\nresult", ProposalInsertion.insertBelowText("result", 'x'))
        assertEquals("result", ProposalInsertion.insertBelowText("result", '\n'))
        assertEquals("result", ProposalInsertion.insertBelowText("result", null))
    }

    @Test
    fun terminalsTakeOnlySingleLineResults() {
        assertTrue(ProposalInsertion.mayCommit(terminalContext = true, result = "git status -sb"))
        assertFalse(ProposalInsertion.mayCommit(terminalContext = true, result = "a\nb"))
        assertTrue(ProposalInsertion.mayCommit(terminalContext = false, result = "a\nb"))
        assertFalse(ProposalInsertion.mayCommit(terminalContext = false, result = "  "))
    }

    // ---- The short strip and the Decks toggle

    @Test
    fun wideGapsStartAsTheShortStripUntilDecksIsTapped() {
        assertTrue(CenterDeckModel.showsStrip(CenterDeckMode.FULL, decksOpen = false))
        assertTrue(CenterDeckModel.showsStrip(CenterDeckMode.COMPACT, decksOpen = false))
        assertFalse(CenterDeckModel.showsStrip(CenterDeckMode.FULL, decksOpen = true))
        assertFalse(CenterDeckModel.showsStrip(CenterDeckMode.COMPACT, decksOpen = true))
        assertFalse(CenterDeckModel.showsStrip(CenterDeckMode.RAIL, decksOpen = false))
        assertFalse(CenterDeckModel.showsStrip(CenterDeckMode.HIDDEN, decksOpen = false))
    }

    @Test
    fun stripLeadsWithTheFieldsTopTwoActions() {
        assertEquals(
            listOf(AiAction.ENHANCE_PROMPT, AiAction.LINKEDIN),
            CenterDeckModel.stripActions(KeyboardContextKind.PROSE)
        )
        assertEquals(
            listOf(AiAction.GENERATE_CODE, AiAction.ANALYZE_REPO), // ✨ itself is Enhance in a terminal.
            CenterDeckModel.stripActions(KeyboardContextKind.TERMINAL)
        )
    }

    @Test
    fun resultsGoAboveTheKeysUnlessTheOpenFullDeckShowsThem() {
        assertTrue(CenterDeckModel.reviewAboveKeys(CenterDeckMode.FULL, decksOpen = false))
        assertFalse(CenterDeckModel.reviewAboveKeys(CenterDeckMode.FULL, decksOpen = true))
        assertTrue(CenterDeckModel.reviewAboveKeys(CenterDeckMode.COMPACT, decksOpen = true))
        assertTrue(CenterDeckModel.reviewAboveKeys(CenterDeckMode.RAIL, decksOpen = false))
        assertFalse(CenterDeckModel.reviewAboveKeys(CenterDeckMode.HIDDEN, decksOpen = false))
    }
}
