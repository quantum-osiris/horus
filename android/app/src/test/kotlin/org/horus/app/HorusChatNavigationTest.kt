package org.horus.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Chat reachability over the navigation model in HorusNavigationModel.kt. The earlier
 * PRIMARY_COMPACT_TABS / SECONDARY_DRAWER_TABS pair was replaced by places (HorusDestination),
 * so these assert the same intent against the model the app actually draws.
 */
class HorusChatNavigationTest {
    @Test fun chatIsTheFirstScreenOfTheFirstPlace() {
        val first = HorusDestination.NAVIGATION.first()
        assertEquals(HorusDestination.MISSIONS, first)
        // DEVELOPER is labelled "HORUS Chat"; opening the app lands on it.
        assertEquals(HorusModeTab.DEVELOPER, first.tabs.first())
        assertEquals("Chat", HorusModeTab.DEVELOPER.switchLabel)
    }

    @Test fun everyScreenBelongsToExactlyOnePlace() {
        for (tab in HorusModeTab.entries) {
            val places = HorusDestination.entries.filter { tab in it.tabs }
            assertEquals("$tab must belong to exactly one place, got $places", 1, places.size)
        }
        assertEquals(HorusModeTab.entries.toSet(), HorusDestination.entries.flatMap { it.tabs }.toSet())
    }

    @Test fun setupIsReachableOnlyFromTheHeaderGear() {
        assertTrue(HorusDestination.SETUP !in HorusDestination.NAVIGATION)
        assertEquals(listOf(HorusModeTab.SETTINGS), HorusDestination.SETUP.tabs)
    }

    @Test fun existingRouteIdsStayStable() {
        for (id in listOf("workstation", "terminal", "ide", "workforce", "brief",
                          "intelligence", "developer", "research", "isis", "settings")) {
            assertEquals(id, HorusModeTab.fromId(id).id)
        }
        // A place id opens that place's first screen; "missions" is what the keyboard's "→ Task" sends.
        assertEquals(HorusModeTab.DEVELOPER, HorusModeTab.fromId("missions"))
        assertEquals(HorusModeTab.WORKSTATION, HorusModeTab.fromId("no-such-id"))
    }

    @Test fun paletteOffersOpenChatOnce() {
        assertEquals(1, HorusCommandPaletteCatalog.buildDefaultEntries().count { it.id == "tab_chat" })
    }
}
