package org.osiris.android.ime

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.os.VibrationEffect
import android.os.VibratorManager

// The app targets minSdk 33. A missed haptic must never drop the corresponding key.
internal fun playKeyboardHaptic(context: Context, durationMs: Int) {
    if (context.checkSelfPermission(Manifest.permission.VIBRATE) != PackageManager.PERMISSION_GRANTED) return
    deliverHaptic(durationMs) { ms ->
        val vibrator = context.getSystemService(VibratorManager::class.java)?.defaultVibrator
        if (vibrator != null && vibrator.hasVibrator()) {
            vibrator.vibrate(VibrationEffect.createOneShot(ms, VibrationEffect.DEFAULT_AMPLITUDE))
        }
    }
}

internal inline fun deliverHaptic(durationMs: Int, vibrate: (Long) -> Unit) {
    try {
        vibrate(durationMs.coerceIn(1, 45).toLong())
    } catch (_: SecurityException) {
        // Device policy can reject feedback even after a successful permission check.
    }
}
