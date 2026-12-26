package org.osiris.android.ime.ai

import kotlinx.coroutines.CancellationException
import org.junit.Assert.*
import org.junit.Test

class KeyboardRuntimeTest {
    @Test fun noModelSkipsNativeCode() {
        val missing = checkModelRuntime(false) { error("Native initialization was called") }
        assertEquals(ActiveAccelerator.UNAVAILABLE, missing?.accelerator)
        assertEquals(false, missing?.ready)
    }

    @Test fun missingNativeLibraryIsUnavailable() {
        val missing = checkModelRuntime(true) { throw UnsatisfiedLinkError("test") }
        assertEquals(ActiveAccelerator.UNAVAILABLE, missing?.accelerator)
        assertNull(checkModelRuntime(true) {})
    }

    @Test(expected = CancellationException::class)
    fun preserveCancellation() {
        checkModelRuntime(true) { throw CancellationException("cancel") }
    }
}
