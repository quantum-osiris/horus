package org.horus.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class HorusChatNavigationTest {
    @Test fun chatFirstPrimaryNavigationAndMoreCoverEveryDestination() {
        val primary = HorusModeTab.PRIMARY_COMPACT_TABS
        val others = HorusModeTab.SECONDARY_DRAWER_TABS
        assertEquals(listOf("chat", "workstation", "terminal", "ide"), primary.map { it.id })
        assertFalse(others.any { it in primary })
        assertEquals(HorusModeTab.entries.toSet(), (primary + others).toSet())
        assertTrue(HorusModeTab.DEVELOPER in others && HorusModeTab.SETTINGS in others && HorusModeTab.WORKFORCE in others)
    }

    @Test fun existingRouteIdsStayStable() {
        assertEquals(HorusModeTab.CHAT, HorusModeTab.fromId("chat"))
        assertEquals(HorusModeTab.IDE, HorusModeTab.fromId("research"))
        for (id in listOf("workstation", "terminal", "ide", "workforce", "brief", "intelligence", "developer", "isis", "settings")) {
            assertEquals(id, HorusModeTab.fromId(id).id)
        }
    }

    @Test fun paletteOffersOpenChatOnce() {
        assertEquals(1, HorusCommandPaletteCatalog.buildDefaultEntries().count { it.id == "tab_chat" })
    }
}
