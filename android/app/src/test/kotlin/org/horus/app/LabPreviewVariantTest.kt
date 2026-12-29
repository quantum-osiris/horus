package org.horus.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class LabPreviewVariantTest {
    @Test
    fun installedPackageMatchesVersionAndUpdateChannel() {
        if (BuildConfig.VERSION_NAME.endsWith("-lab")) {
            assertEquals("org.horus.app.lab", BuildConfig.APPLICATION_ID)
            assertEquals("0.3.${BuildConfig.VERSION_CODE}-lab", BuildConfig.VERSION_NAME)
            assertTrue(labPreviewBuild)
            assertFalse(githubBuild)
            assertTrue(BuildConfig.HORUS_GEMINI_KEY.isEmpty())
            assertTrue(BuildConfig.HORUS_MISTRAL_KEY.isEmpty())
            assertTrue(BuildConfig.HORUS_WORKER_TOKEN.isEmpty())
        } else {
            assertEquals("org.horus.app", BuildConfig.APPLICATION_ID)
            assertFalse(labPreviewBuild)
        }
    }
}
