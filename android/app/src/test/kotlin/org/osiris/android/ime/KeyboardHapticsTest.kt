package org.osiris.android.ime

import org.junit.Assert.assertEquals
import org.junit.Test

class KeyboardHapticsTest {
    @Test fun deniedVibrationAllowsKeyHandlerToContinue() {
        val events = mutableListOf<String>()
        deliverHaptic(12) {
            events += "attempt"
            throw SecurityException("vibration denied")
        }
        events += "commit"
        assertEquals(listOf("attempt", "commit"), events)
    }

    @Test fun customFeedbackIsBounded() {
        val durations = mutableListOf<Long>()
        for (ms in listOf(-1, 12, 18, 99)) deliverHaptic(ms) { durations += it }
        assertEquals(listOf(1L, 12L, 18L, 45L), durations)
    }

    @Test(expected = IllegalArgumentException::class)
    fun unrelatedFailuresRemainVisible() {
        deliverHaptic(12) { throw IllegalArgumentException("unexpected") }
    }
}
