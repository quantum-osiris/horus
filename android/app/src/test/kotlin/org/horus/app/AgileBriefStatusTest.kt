package org.horus.app

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class AgileBriefStatusTest {
    private fun card(
        observed: Int = 3,
        unknown: Int = 0,
        done: Int = 1,
        signal: String? = null,
        busy: Boolean = false,
        proposed: Boolean = false,
    ): JsonObject {
        val focus = signal?.let { """{"id":"HA-02","signal":"$it"}""" } ?: "null"
        val ready = if (proposed) """{"id":"HA-03","signal":"PROPOSE","title":"Third"}""" else ""
        return Json.parseToJsonElement(
            """{"available":true,"authority":"NONE","observed_busy":$busy,
                "observed_count":$observed,"unknown_count":$unknown,"done_count":$done,"total_count":3,
                "focus":$focus,"ready_stories":[$ready],"review_stories":[],"inspect_stories":[]}"""
        ).jsonObject
    }

    @Test
    fun unavailableAndLegacyBriefsDoNotPresentTaskCountsAsProgress() {
        val legacy = Json.parseToJsonElement(
            """{"done_count":52,"total_count":56,"ready_stories":[{"id":"HA-01"}]}"""
        ).jsonObject
        for (item in listOf(legacy, JsonObject(emptyMap()), card(observed = 4), card(observed = 1, unknown = 2, done = 2))) {
            val view = agileBriefStatus(item)
            assertEquals("—", view.metric)
            assertTrue(view.proposals.isEmpty())
            assertTrue(view.summary.contains("unavailable"))
        }
    }

    @Test
    fun unknownAndPartialCoverageAreExplicit() {
        val unknown = agileBriefStatus(card(0, 3, 0, "INSPECT"))
        assertEquals("Unknown", unknown.metric)
        assertEquals("Inspect HA-02", unknown.focus)
        assertTrue(unknown.summary.contains("unknown"))
        val partial = agileBriefStatus(card(2, 1, 1, "REVIEW", proposed = true))
        assertEquals("Partial", partial.metric)
        assertEquals("Review HA-02", partial.focus)
        assertTrue(partial.summary.contains("1 unknown"))
        assertEquals(1, partial.proposals.size)
    }

    @Test
    fun conflictingOrActiveWorkHidesStaleProposals() {
        for ((signal, expected) in listOf("RECONCILE" to "Reconcile HA-02", "RESUME" to "Check active work on HA-02")) {
            val view = agileBriefStatus(card(signal = signal, proposed = true))
            assertEquals(expected, view.focus)
            assertTrue(view.proposals.isEmpty())
        }
        val busy = agileBriefStatus(card(busy = true, proposed = true))
        assertEquals("Work in progress", busy.focus)
        assertTrue(busy.proposals.isEmpty())
    }

    @Test
    fun emptyListDoesNotAssertCompletion() {
        val view = agileBriefStatus(card())
        assertEquals("1/3", view.metric)
        assertEquals("No proposal selected", view.focus)
        assertEquals("3 of 3 stories recorded", agileBriefStatus(card(done = 3)).summary)
    }

    @Test
    fun readyProposalsRemainDraftSuggestions() {
        val view = agileBriefStatus(card(signal = "PROPOSE", proposed = true))
        assertEquals("Proposal HA-02", view.focus)
        assertEquals(1, view.proposals.size)
    }
}
