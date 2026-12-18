package org.osiris.android.keyboard.memory

import android.content.ComponentCallbacks2
import android.content.Context
import android.os.Build

enum class MemoryPressureAction {
    NONE,
    TRIM_EPHEMERAL_CACHES,
    ZEROIZE_ALL_BUFFERS
}

data class HeapTelemetrySnapshot(
    val usedBytes: Long,
    val maxBytes: Long,
    val utilizationRatio: Double,
    val profilingApiAvailable: Boolean
)

/**
 * Android 17 (API 37) RAM-scaled runtime memory & ProfilingManager guardrail for Node Alpha (12 GB Fold 8).
 * Bounds IME undo/inline/clipboard caches and triggers deterministic zeroization under low-RAM pressure.
 */
object EdgeMemoryAndProfilingGuard {

    private const val HIGH_HEAP_UTILIZATION_THRESHOLD = 0.82

    fun evaluateTrimLevel(level: Int): MemoryPressureAction = when {
        level >= ComponentCallbacks2.TRIM_MEMORY_BACKGROUND ||
            level == ComponentCallbacks2.TRIM_MEMORY_RUNNING_CRITICAL -> MemoryPressureAction.ZEROIZE_ALL_BUFFERS
        level >= ComponentCallbacks2.TRIM_MEMORY_RUNNING_LOW ||
            level == ComponentCallbacks2.TRIM_MEMORY_UI_HIDDEN -> MemoryPressureAction.TRIM_EPHEMERAL_CACHES
        else -> MemoryPressureAction.NONE
    }

    fun inspectJvmHeap(sdkInt: Int = Build.VERSION.SDK_INT): HeapTelemetrySnapshot {
        val rt = Runtime.getRuntime()
        val used = (rt.totalMemory() - rt.freeMemory()).coerceAtLeast(0L)
        val max = rt.maxMemory().coerceAtLeast(1L)
        val ratio = used.toDouble() / max.toDouble()
        val profilingPresent = sdkInt >= 35 && runCatching {
            Class.forName("android.os.ProfilingManager")
            true
        }.getOrDefault(false)
        return HeapTelemetrySnapshot(
            usedBytes = used,
            maxBytes = max,
            utilizationRatio = ratio,
            profilingApiAvailable = profilingPresent
        )
    }

    fun shouldPreemptivelyTrimHeap(snapshot: HeapTelemetrySnapshot = inspectJvmHeap()): Boolean =
        snapshot.utilizationRatio >= HIGH_HEAP_UTILIZATION_THRESHOLD

    /**
     * Queries Android 15-17 (API 35-37) ProfilingManager availability and registers load-run memory trigger support
     * without failing on minSdk 33 devices.
     */
    fun probeProfilingManagerService(context: Context): Boolean {
        if (Build.VERSION.SDK_INT < 35) return false
        return runCatching {
            val cls = Class.forName("android.os.ProfilingManager")
            context.getSystemService(cls) != null
        }.getOrDefault(false)
    }
}
