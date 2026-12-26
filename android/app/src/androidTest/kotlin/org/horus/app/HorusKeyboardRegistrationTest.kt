package org.horus.app

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.view.inputmethod.InputMethodManager
import androidx.test.core.app.ApplicationProvider
import androidx.test.ext.junit.runners.AndroidJUnit4
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class HorusKeyboardRegistrationTest {
    @Test
    fun appOwnsOneKeyboardWithSettingsAndHaptics() {
        val context = ApplicationProvider.getApplicationContext<Context>()
        val imm = requireNotNull(context.getSystemService(InputMethodManager::class.java))
        val keyboard = imm.inputMethodList.single { it.packageName == context.packageName }
        assertEquals("org.osiris.android.ime.OsirisSmartKeyboardService", keyboard.serviceName)
        assertEquals(Manifest.permission.BIND_INPUT_METHOD, keyboard.serviceInfo.permission)
        assertEquals("org.osiris.android.ime.settings.OsirisImeSettingsActivity", keyboard.settingsActivity)
        assertTrue((0 until keyboard.subtypeCount).any { index ->
            val subtype = keyboard.getSubtypeAt(index)
            subtype.mode == "keyboard" && subtype.locale == "en_US"
        })
        assertEquals(PackageManager.PERMISSION_GRANTED, context.checkSelfPermission(Manifest.permission.VIBRATE))
    }
}
