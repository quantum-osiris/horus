package org.horus.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * The Dec 26 clean-up from the Fold screenshots: Missions opens on Chat with its extra actions in a
 * menu, the Quantum screen's chip rows become one bar, and repeated identical terminal runs share
 * one card. Pure Kotlin, no Android or Compose classes.
 */
class ChatQuantumTerminalCleanupTest {

    // ---- Missions: Chat first ----

    @Test
    fun `the first Missions screen is Chat and its switch says so`() {
        assertEquals(HorusModeTab.DEVELOPER, HorusDestination.MISSIONS.tabs.first())
        assertEquals("Chat", HorusModeTab.DEVELOPER.switchLabel)
        assertEquals(MissionsPane.CHAT, MissionsPane.entries.first())
        assertEquals(listOf("Chat", "Missions (3)", "Files"), MissionsPane.entries.map { MissionsChatModel.paneLabel(it, 3) })
    }

    @Test
    fun `switch labels stay unique inside each place`() {
        for (dest in HorusDestination.entries) {
            val labels = dest.tabs.map { it.switchLabel }
            assertEquals(dest.id, labels.size, labels.toSet().size)
        }
    }

    @Test
    fun `checkpoint, diff and save as mission live in the chat menu`() {
        assertEquals(listOf("Checkpoint", "Show diff", "Save as mission"), ChatMenuAction.entries.map { it.label })
        assertEquals("Chat · read-only", MissionsChatModel.modeLabel(editTask = false))
        assertEquals("Edit task", MissionsChatModel.modeLabel(editTask = true))
    }

    @Test
    fun `the keyboard's missions hand-off opens Chat, not the editor`() {
        assertEquals(HorusModeTab.DEVELOPER, HorusModeTab.fromId("missions"))
        assertEquals(HorusModeTab.IDE, HorusModeTab.fromId("quantum"))
        assertEquals(HorusModeTab.RESEARCH, HorusModeTab.fromId("research"))
        assertEquals(HorusModeTab.WORKSTATION, HorusModeTab.fromId("no-such-place"))
        assertEquals(HorusModeTab.WORKSTATION, HorusModeTab.fromId(null))
    }

    @Test
    fun `only the intended screen receives a keyboard draft during a tab transition`() {
        for ((id, target) in listOf(
            "missions" to HorusModeTab.DEVELOPER,
            "research" to HorusModeTab.RESEARCH,
            "isis" to HorusModeTab.ISIS,
            "quantum" to HorusModeTab.IDE,
        )) {
            val draft = TabDraft(HorusModeTab.fromId(id), "selected text")
            for (screen in HorusModeTab.entries) {
                assertEquals(if (screen == target) "selected text" else "", draft.textFor(screen))
            }
        }
    }

    // ---- Quantum: one top bar ----

    @Test
    fun `the IDE pane gets every picker in one bar and other panes only the pane picker`() {
        assertEquals(
            listOf(QuantumBarPicker.PANE, QuantumBarPicker.CIRCUIT, QuantumBarPicker.TIER, QuantumBarPicker.TARGET),
            QuantumBarModel.pickersFor(IdeWorkspacePane.WORKBENCH, analysisOpen = true),
        )
        assertEquals(
            "tier and target change only the analysis",
            listOf(QuantumBarPicker.PANE, QuantumBarPicker.CIRCUIT),
            QuantumBarModel.pickersFor(IdeWorkspacePane.WORKBENCH, analysisOpen = false),
        )
        for (pane in IdeWorkspacePane.entries - IdeWorkspacePane.WORKBENCH) {
            assertEquals(listOf(QuantumBarPicker.PANE), QuantumBarModel.pickersFor(pane, analysisOpen = true))
        }
    }

    @Test
    fun `backend chips use short names and a stale saved index is clamped`() {
        assertEquals(listOf("ibm_fez", "ionq_aria", "BlueQubit CPU"), QuantumBackendTarget.entries.map { it.shortTitle })
        for (t in QuantumBackendTarget.entries) assertTrue(t.title.startsWith(t.shortTitle))
        assertEquals(QuantumExecutionTier.TIER_3_CAPSULE, QuantumBarModel.pick(QuantumExecutionTier.entries, 99))
        assertEquals(QuantumExecutionTier.TIER_1_SIM, QuantumBarModel.pick(QuantumExecutionTier.entries, -4))
    }

    // ---- Terminal: one card for identical runs ----

    private data class Run(val command: String, val output: String, val runs: Int = 1)

    private fun add(list: List<Run>, next: Run, max: Int = TerminalScrollback.MAX_BLOCKS) =
        TerminalScrollback.append(
            blocks = list,
            next = next,
            sameRun = { a, b -> a.command == b.command && a.output == b.output },
            runsOf = { it.runs },
            withRuns = { r, n -> r.copy(runs = n) },
            maxBlocks = max,
        )

    @Test
    fun `five identical horus status runs show as one card that ran five times`() {
        var list = emptyList<Run>()
        repeat(5) { list = add(list, Run("horus status", "READY")) }
        assertEquals(listOf(Run("horus status", "READY", runs = 5)), list)
    }

    @Test
    fun `a repeat moves to the bottom and different output keeps its own card`() {
        var list = listOf(Run("horus status", "READY"), Run("ls -la", "a b"))
        list = add(list, Run("horus status", "READY"))
        assertEquals(listOf("ls -la", "horus status"), list.map { it.command })
        assertEquals(2, list.last().runs)

        list = add(list, Run("horus status", "OFFLINE"))
        assertEquals(3, list.size)
        assertFalse(list.any { it.output == "OFFLINE" && it.runs != 1 })
    }

    @Test
    fun `the list still keeps only the newest cards`() {
        var list = emptyList<Run>()
        for (i in 1..5) list = add(list, Run("echo $i", "$i"), max = 3)
        assertEquals(listOf("echo 3", "echo 4", "echo 5"), list.map { it.command })
    }
}
