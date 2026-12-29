package org.horus.app

import java.security.MessageDigest
import java.util.Base64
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
            assertTrue(githubBuild)
            val key = Base64.getDecoder().decode(BuildConfig.HORUS_RELEASE_KEY)
            assertEquals(
                "57d7546164d26ecfc9da06ea80a747cde7cb442c7104b30389de5df91025cccb",
                MessageDigest.getInstance("SHA-256").digest(key).joinToString("") { "%02x".format(it) },
            )
            assertTrue(BuildConfig.HORUS_GEMINI_KEY.isEmpty())
            assertTrue(BuildConfig.HORUS_MISTRAL_KEY.isEmpty())
            assertTrue(BuildConfig.HORUS_WORKER_TOKEN.isEmpty())
        } else {
            assertEquals("org.horus.app", BuildConfig.APPLICATION_ID)
            assertFalse(labPreviewBuild)
        }
    }
}
