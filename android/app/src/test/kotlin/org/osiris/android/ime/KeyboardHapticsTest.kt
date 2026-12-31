package org.osiris.android.ime

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import javax.xml.parsers.DocumentBuilderFactory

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

    @Test fun appAndKeyboardManifestsDeclareVibratePermissionWithoutLeakingInternetToKeyboard() {
        val androidRoot = listOf(File("."), File(".."), File("android"))
            .map { it.canonicalFile }
            .firstOrNull { File(it, "app/src/main/AndroidManifest.xml").isFile }
            ?: error("Unable to locate android/ root directory")

        val appPerms = extractDeclaredPermissions(File(androidRoot, "app/src/main/AndroidManifest.xml"))
        assertTrue(
            "android/app/src/main/AndroidManifest.xml must declare android.permission.VIBRATE",
            "android.permission.VIBRATE" in appPerms
        )

        val kbManifest = File(androidRoot, "keyboard/src/main/AndroidManifest.xml")
        if (kbManifest.isFile) {
            val kbPerms = extractDeclaredPermissions(kbManifest)
            assertTrue(
                "android/keyboard/src/main/AndroidManifest.xml must declare android.permission.VIBRATE",
                "android.permission.VIBRATE" in kbPerms
            )
            assertFalse(
                "android/keyboard must remain 100% network-free (no INTERNET permission)",
                "android.permission.INTERNET" in kbPerms
            )
        }
    }

    @Test fun missingPermissionOrUnavailableVibratorDegradesGracefullyWithoutCallingVibrate() {
        var vibrateCalls = 0
        val denied = playKeyboardHapticSafely(
            durationMs = 14,
            hasVibratePermission = { false },
            hasVibratorHardware = { true },
            vibrateOneShot = { vibrateCalls++ }
        )
        assertFalse(denied)
        assertEquals(0, vibrateCalls)

        val noHardware = playKeyboardHapticSafely(
            durationMs = 14,
            hasVibratePermission = { true },
            hasVibratorHardware = { false },
            vibrateOneShot = { vibrateCalls++ }
        )
        assertFalse(noHardware)
        assertEquals(0, vibrateCalls)

        val nonPositive = playKeyboardHapticSafely(
            durationMs = 0,
            hasVibratePermission = { true },
            hasVibratorHardware = { true },
            vibrateOneShot = { vibrateCalls++ }
        )
        assertFalse(nonPositive)
        assertEquals(0, vibrateCalls)
    }

    @Test fun securityAndBinderRuntimeFailuresNeverCrashHapticCaller() {
        assertFalse(
            playKeyboardHapticSafely(
                durationMs = 15,
                hasVibratePermission = { throw SecurityException("permission check failed") },
                hasVibratorHardware = { true },
                vibrateOneShot = {}
            )
        )
        assertFalse(
            playKeyboardHapticSafely(
                durationMs = 15,
                hasVibratePermission = { true },
                hasVibratorHardware = { throw IllegalStateException("vibrator service dead") },
                vibrateOneShot = {}
            )
        )
        assertFalse(
            playKeyboardHapticSafely(
                durationMs = 15,
                hasVibratePermission = { true },
                hasVibratorHardware = { true },
                vibrateOneShot = { throw SecurityException("Neither user nor process has VIBRATE") }
            )
        )
        assertFalse(
            playKeyboardHapticSafely(
                durationMs = 15,
                hasVibratePermission = { true },
                hasVibratorHardware = { true },
                vibrateOneShot = { throw RuntimeException("DeadSystemRuntimeException") }
            )
        )

        val deliveredMs = mutableListOf<Long>()
        val ok = playKeyboardHapticSafely(
            durationMs = 80,
            hasVibratePermission = { true },
            hasVibratorHardware = { true },
            vibrateOneShot = { deliveredMs += it }
        )
        assertTrue(ok)
        assertEquals(listOf(45L), deliveredMs)
    }

    private fun extractDeclaredPermissions(manifestFile: File): Set<String> {
        val dbf = DocumentBuilderFactory.newInstance().apply { isNamespaceAware = true }
        val doc = dbf.newDocumentBuilder().parse(manifestFile)
        val nodes = doc.getElementsByTagName("uses-permission")
        val perms = mutableSetOf<String>()
        val androidNs = "http://schemas.android.com/apk/res/android"
        for (i in 0 until nodes.length) {
            val el = nodes.item(i)
            val attr = el.attributes?.getNamedItemNS(androidNs, "name")?.nodeValue
                ?: el.attributes?.getNamedItem("android:name")?.nodeValue
            if (!attr.isNullOrBlank()) perms += attr
        }
        return perms
    }
}
