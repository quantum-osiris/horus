package org.osiris.android.ime.hud

import org.osiris.android.ime.bridge.SubstrateTarget

/**
 * Two-tap confirmation before Enhance or Advance sends text beyond the
 * handset (β:8790 workstation or the cloud provider). JVM unit-testable.
 *
 * The first tap only arms the gate and tells the operator where the text
 * would go. A second tap of the same chip, for the same destination, app and
 * editor session, within [windowMs], lets the dispatch proceed. Anything else
 * (another chip, another destination, another field, a timeout, a dismiss)
 * starts over. When recent clips go along, they are listed first, the tap
 * confirms exactly that list, and there is a minute to read it. Text that stays on the handset never needs a confirmation.
 */
class OffHandsetConfirmGate(
    private val windowMs: Long = DEFAULT_WINDOW_MS,
    private val clock: () -> Long = System::currentTimeMillis
) {
    data class Key(
        val mode: String,
        val destination: SubstrateTarget,
        val targetPackage: String,
        val sessionId: Long,
        /** [org.osiris.android.ime.context.PendingSend.digest] of the approved source and items. */
        val contextDigest: String = ""
    )

    enum class Outcome { PROCEED, NEEDS_CONFIRMATION }

    private var armedKey: Key? = null
    private var armedAtMs: Long = 0L
    private var armedWindowMs: Long = windowMs

    /** Where a tap of [mode] actually sends text. Advance always runs on β:8790. */
    fun destinationFor(mode: String, selected: SubstrateTarget): SubstrateTarget =
        if (mode == MODE_ADVANCE) SubstrateTarget.BETA_WORKSTATION_8790 else selected

    @Synchronized
    fun check(
        mode: String,
        selected: SubstrateTarget,
        targetPackage: String,
        sessionId: Long,
        contextDigest: String = "",
        previewShown: Boolean = contextDigest.isNotEmpty()
    ): Outcome {
        val destination = destinationFor(mode, selected)
        if (!HudChipLabels.leavesHandset(destination)) {
            reset()
            return Outcome.PROCEED
        }
        val key = Key(mode, destination, targetPackage, sessionId, contextDigest)
        val now = clock()
        val confirmed = armedKey == key && now - armedAtMs in 0..armedWindowMs
        return if (confirmed) {
            reset()
            Outcome.PROCEED
        } else {
            armedKey = key
            armedAtMs = now
            // Reading a list of clips takes longer than reading one line.
            armedWindowMs = if (previewShown) PREVIEW_WINDOW_MS else windowMs
            Outcome.NEEDS_CONFIRMATION
        }
    }

    /** The operator changed what goes along; the next tap must confirm that selection instead. */
    @Synchronized
    fun rearm(contextDigest: String) {
        armedKey = armedKey?.copy(contextDigest = contextDigest)
        armedAtMs = clock()
    }

    @Synchronized
    fun reset() {
        armedKey = null
        armedAtMs = 0L
    }

    @Synchronized
    fun armedMode(): String? = armedKey?.mode

    companion object {
        const val DEFAULT_WINDOW_MS = 5_000L
        const val PREVIEW_WINDOW_MS = 60_000L
        const val MODE_ENHANCE = "enhance"
        const val MODE_ADVANCE = "advance"

        /** Banner text shown after the first tap. */
        fun confirmPrompt(mode: String, destination: SubstrateTarget): String {
            val where = when (destination) {
                SubstrateTarget.CLOUD_FRONTIER_HTTPS -> "the cloud provider"
                else -> "β:8790 (off this phone)"
            }
            val chip = if (mode == MODE_ADVANCE) "⚡ Advance" else "✨ Enhance"
            return "This sends your text to $where. Tap $chip again within " +
                "${DEFAULT_WINDOW_MS / 1000} s to send it."
        }
    }
}
