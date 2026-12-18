package org.osiris.android.keyboard.ime

import android.app.Activity
import android.content.ComponentName
import android.content.Intent
import android.os.Bundle
import android.widget.Toast

/**
 * IME settings entry point for the standalone keyboard package.
 *
 * The keyboard ships as its own APK with no `INTERNET` grant, so it cannot host the full
 * settings UI (which lives in `:app`). Android launches an IME's `settingsActivity` inside the
 * IME's own package, so this bridge forwards to the app's exported settings screen by explicit
 * component and fails with a visible message if the app is not installed.
 */
class KeyboardSettingsBridgeActivity : Activity() {

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val target = ComponentName(APP_PACKAGE, APP_SETTINGS_CLASS)
        val intent = Intent(Intent.ACTION_MAIN).setComponent(target)
        try {
            startActivity(intent)
        } catch (e: Exception) {
            Toast.makeText(
                this,
                "Install the OSIRIS app to open keyboard settings",
                Toast.LENGTH_LONG
            ).show()
        } finally {
            finish()
        }
    }

    companion object {
        const val APP_PACKAGE = "org.osiris.android"
        const val APP_SETTINGS_CLASS =
            "org.osiris.android.app.settings.OsirisKeyboardSettingsActivity"
    }
}
