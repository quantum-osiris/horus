package org.horus.app

import androidx.compose.ui.text.TextRange
import androidx.compose.ui.text.input.TextFieldValue
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test

class FoldableWorkstationAndContinuityTest {

    @Test
    fun `WindowManager posture resolver maps Folded Book Tabletop and Expanded modes and respects overrides`() {
        // 1. Cover / Folded smartphone (<600dp)
        val folded = HorusFoldPostureResolver.resolve(
            windowWidthDp = 412,
            windowHeightDp = 892,
            hardware = HardwareFoldFeatureSnapshot(hasFoldingFeature = false),
        )
        assertEquals(HorusFoldPostureMode.FOLDED_COMPACT, folded.mode)
        assertFalse(folded.isSimulatedOverride)

        // 2. Unfolded Book Dual-Pane (vertical hinge, ~720dp)
        val book = HorusFoldPostureResolver.resolve(
            windowWidthDp = 740,
            windowHeightDp = 840,
            hardware = HardwareFoldFeatureSnapshot(
                hasFoldingFeature = true,
                isHalfOpened = false,
                isVerticalHinge = true,
                isSeparating = true,
            ),
        )
        assertEquals(HorusFoldPostureMode.BOOK_DUAL_PANE, book.mode)

        // 3. Tabletop Control Deck (HALF_OPENED + HORIZONTAL hinge)
        val tabletop = HorusFoldPostureResolver.resolve(
            windowWidthDp = 840,
            windowHeightDp = 740,
            hardware = HardwareFoldFeatureSnapshot(
                hasFoldingFeature = true,
                isHalfOpened = true,
                isHorizontalHinge = true,
                isSeparating = true,
            ),
        )
        assertEquals(HorusFoldPostureMode.TABLETOP_CONTROL_DECK, tabletop.mode)

        // 4. Expanded 3-Pane Landscape (>=900dp)
        val expanded = HorusFoldPostureResolver.resolve(
            windowWidthDp = 960,
            windowHeightDp = 720,
            hardware = HardwareFoldFeatureSnapshot(hasFoldingFeature = false),
        )
        assertEquals(HorusFoldPostureMode.EXPANDED_WORKSTATION, expanded.mode)

        // 5. Explicit user simulator override on narrow phone screen
        val simulatedTabletop = HorusFoldPostureResolver.resolve(
            windowWidthDp = 390,
            windowHeightDp = 844,
            override = HorusPostureOverride.FORCE_TABLETOP,
        )
        assertEquals(HorusFoldPostureMode.TABLETOP_CONTROL_DECK, simulatedTabletop.mode)
        assertTrue(simulatedTabletop.isSimulatedOverride)
    }

    @Test
    fun `continuity ledger and approval gate enforce human authorization and idempotent Node Alpha to Beta handoff`() {
        val continuity = HorusContinuitySessionLedger(initialSessionId = "sess-fold-09", initialMissionId = "MSN-408")
        val approvals = HorusApprovalGateController(continuity)

        val initialPending = approvals.pendingCount()
        assertTrue(initialPending >= 2)

        // Approve primary mission gate once
        val approved = approvals.approve("act-msn408-validator")
        assertNotNull(approved)
        assertEquals(GovernedApprovalStatus.APPROVED, approved?.status)
        assertTrue("act-msn408-validator" in continuity.completedActionIds())

        // Cross-device handoff from Node Alpha to Node Beta preserves completed action deduplication
        val envelope = continuity.buildHandoffEnvelope(
            activeFilePath = "src/syntax_validator.py",
            cursorOffset = 42,
            targetNode = "Node Beta",
        )
        assertTrue(continuity.applyIncomingHandoff(envelope))
        assertEquals("Node Beta", continuity.activeNodeOwner)

        // Re-staging an already-completed action after reconnect must fail idempotency check (no duplicate execution!)
        val duplicateAttempt = approvals.stageActionForApproval(approved!!.copy(status = GovernedApprovalStatus.PENDING_APPROVAL))
        assertFalse("Completed action must never be re-queued after cross-device handoff", duplicateAttempt)
        assertFalse(continuity.recordActionCompleted("act-msn408-validator"))
    }

    @Test
    fun `command palette has navigation and continuity actions and no manual posture or keyboard-profile switches`() {
        val all = HorusCommandPaletteCatalog.buildDefaultEntries()
        assertTrue(all.none { it.id.startsWith("posture_") || it.id.startsWith("nexus_") })

        val ruleLab = HorusCommandPaletteCatalog.search("dna::}{::lang", all)
        assertTrue(ruleLab.any { it.id == "tab_rule_lab" })

        val handoff = HorusCommandPaletteCatalog.search("sync beta", all)
        assertEquals("action_handoff", handoff.first().id)

        val workspace = HorusCommandPaletteCatalog.search("workspace", all)
        assertTrue(workspace.any { it.id == "tab_workstation" })
    }

    @Test
    fun `workstation NEXUS buffer edit ops preserve cursor wrap symmetric pairs and strip trailing newlines`() {
        var buf = TextFieldValue(text = "organism ", selection = TextRange(9))
        buf = NexusBufferEditOps.insertLiteral(buf, "AdaptiveQEC\n")
        assertEquals("organism AdaptiveQEC", buf.text)
        assertEquals(20, buf.selection.end)

        buf = NexusBufferEditOps.insertSymmetricPair(buf, " {", "}")
        assertEquals("organism AdaptiveQEC {}", buf.text)
        // Cursor placed cleanly inside braces
        assertEquals(22, buf.selection.end)

        assertEquals(WorkstationNexusProfile.DNALANG, WorkstationNexusProfile.inferFromFileName("quantum/adaptive_qec.dna"))
        assertEquals(WorkstationNexusProfile.PYTHON, WorkstationNexusProfile.inferFromFileName("src/syntax_validator.py"))
        assertEquals(WorkstationNexusProfile.POWERSHELL, WorkstationNexusProfile.inferFromFileName("scripts/wsl_bridge.ps1"))
    }
}
