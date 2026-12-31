package org.osiris.android.ime

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.os.Build
import android.os.VibrationEffect
import android.os.Vibrator
import android.os.VibratorManager

// The app targets minSdk 33. A missed haptic must never drop the corresponding key or crash settings/IME.
internal fun playKeyboardHaptic(context: Context, durationMs: Int): Boolean {
    return playKeyboardHapticSafely(
        durationMs = durationMs,
        hasVibratePermission = {
            context.checkSelfPermission(Manifest.permission.VIBRATE) == PackageManager.PERMISSION_GRANTED
        },
        hasVibratorHardware = {
            resolveVibrator(context)?.hasVibrator() == true
        },
        vibrateOneShot = { ms ->
            resolveVibrator(context)?.vibrate(
                VibrationEffect.createOneShot(ms, VibrationEffect.DEFAULT_AMPLITUDE)
            )
        }
    )
}

private fun resolveVibrator(context: Context): Vibrator? {
    val fromManager = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
        context.getSystemService(VibratorManager::class.java)?.defaultVibrator
    } else {
        null
    }
    return fromManager ?: context.getSystemService(Vibrator::class.java)
}

internal fun playKeyboardHapticSafely(
    durationMs: Int,
    hasVibratePermission: () -> Boolean,
    hasVibratorHardware: () -> Boolean,
    vibrateOneShot: (Long) -> Unit,
): Boolean {
    if (durationMs <= 0) return false
    val permitted = try {
        hasVibratePermission()
    } catch (_: RuntimeException) {
        false
    }
    if (!permitted) return false
    val available = try {
        hasVibratorHardware()
    } catch (_: RuntimeException) {
        false
    }
    if (!available) return false
    var delivered = false
    try {
        deliverHaptic(durationMs) { ms ->
            vibrateOneShot(ms)
            delivered = true
        }
    } catch (_: RuntimeException) {
        // Binder / OEM vibrator service failures must degrade cleanly to a silent no-op.
        return false
    }
    return delivered
}

internal inline fun deliverHaptic(durationMs: Int, vibrate: (Long) -> Unit) {
    try {
        vibrate(durationMs.coerceIn(1, 45).toLong())
    } catch (_: SecurityException) {
        // Device policy can reject feedback even after a successful permission check.
    }
}
