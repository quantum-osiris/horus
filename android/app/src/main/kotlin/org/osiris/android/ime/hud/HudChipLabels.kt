package org.osiris.android.ime.hud

import org.osiris.android.ime.bridge.SubstrateHealthSnapshot
import org.osiris.android.ime.bridge.SubstrateTarget
import org.osiris.android.ime.ai.EnhanceIntent
import org.osiris.android.ime.context.EnhanceSurface

/**
 * Pure text for the HUD chips (JVM unit-testable).
 *
 * The chips state in words what a colour dot only hints at: whether the
 * selected substrate is usable, and where the text goes when Enhance or
 * Advance is tapped.
 */
object HudChipLabels {

    /**
     * Short status suffix for the substrate chip, e.g. "α Loopback :8765 · offline".
     * Returns "" when the substrate is ready.
     */
    fun substrateStatus(
        target: SubstrateTarget,
        health: SubstrateHealthSnapshot,
        localModelReady: Boolean,
        cloudKeyConfigured: Boolean
    ): String = when (target) {
        SubstrateTarget.ALPHA_ON_DEVICE ->
            if (localModelReady) "" else if (health.alphaHud8765Listening) "model not loaded, uses :8765" else "model not loaded"
        SubstrateTarget.ALPHA_TERMUX_8765 ->
            if (health.alphaHud8765Listening) "" else health.alphaHud8765Reason.ifBlank { "offline" }
        SubstrateTarget.BETA_WORKSTATION_8790 ->
            if (health.betaWorker8790Reachable) "" else health.betaWorker8790Reason.ifBlank { "offline" }
        SubstrateTarget.CLOUD_FRONTIER_HTTPS ->
            if (cloudKeyConfigured) "" else "no API key"
    }

    /** Full label for the substrate chip. */
    fun substrateChip(
        target: SubstrateTarget,
        health: SubstrateHealthSnapshot,
        localModelReady: Boolean,
        cloudKeyConfigured: Boolean
    ): String {
        val status = substrateStatus(target, health, localModelReady, cloudKeyConfigured)
        return if (status.isEmpty()) target.label else "${target.label} · $status"
    }

    /**
     * True when Enhance sends the text beyond the handset's own loopback
     * services: β:8790 is reached through a 127.0.0.1 forward to the
     * workstation, and Cloud goes to the provider over HTTPS.
     */
    fun leavesHandset(target: SubstrateTarget): Boolean = when (target) {
        SubstrateTarget.ALPHA_ON_DEVICE, SubstrateTarget.ALPHA_TERMUX_8765 -> false
        SubstrateTarget.BETA_WORKSTATION_8790, SubstrateTarget.CLOUD_FRONTIER_HTTPS -> true
    }

    /**
     * Enhance chip names its destination when the text leaves the handset,
     * and reads "Confirm" while that send waits for its second tap.
     */
    fun enhanceChip(target: SubstrateTarget, awaitingConfirm: Boolean = false): String {
        val verb = if (awaitingConfirm) "✨ Confirm" else "✨ Enhance"
        return when (target) {
            SubstrateTarget.BETA_WORKSTATION_8790 -> "$verb → β:8790"
            SubstrateTarget.CLOUD_FRONTIER_HTTPS -> "$verb → ☁"
            else -> "✨ Enhance"
        }
    }

    /** The mode chip: what Enhance will do here. */
    fun modeChip(auto: Boolean, intent: EnhanceIntent, surface: EnhanceSurface): String =
        if (auto) "Mode: Auto (${surface.label})" else "Mode: ${intent.label}"

    /** Where a send goes, in words. */
    fun destinationName(target: SubstrateTarget, cloudLabel: String): String = when (target) {
        SubstrateTarget.BETA_WORKSTATION_8790 -> "your PC"
        SubstrateTarget.CLOUD_FRONTIER_HTTPS -> "${cloudLabel.removeSuffix(" HTTPS")} (cloud)"
        else -> "this phone"
    }

    /** Advance always runs on β:8790, whatever substrate chip is selected. */
    const val ADVANCE_CHIP = "Auto Advance → β:8790 (≤3)"

    fun advanceChip(awaitingConfirm: Boolean = false): String =
        if (awaitingConfirm) "⚡ Confirm → β:8790 (k<=3)" else ADVANCE_CHIP

    /** Authorization chip shows exactly what will be submitted. */
    fun authorizeChip(draft: String): String =
        "▶ Authorize: ${HorusTaskController.previewOf(draft)}"
}
