package org.osiris.android.keyboard.ui

import org.osiris.android.keyboard.context.ContextScope
import org.osiris.android.keyboard.context.EnhancePreset
import org.osiris.android.sdk.BrokerGapDisposition

enum class RibbonMorphState {
    TYPING_DEFAULT,
    LAUNCHER_GRID,
    AUTO_ENHANCE_INLINE,
    AUTO_ADVANCE_INLINE,
    TEXT_EDITING_DECK
}

data class AdvanceStepPill(
    val index: Int,
    val label: String,
    val disposition: BrokerGapDisposition,
    val completed: Boolean
)

data class MorphPreviewState(
    val isStreaming: Boolean = false,
    val activeScope: ContextScope = ContextScope.FULL_FIELD,
    val canToggleScope: Boolean = false,
    val activePreset: EnhancePreset = EnhancePreset.GROUNDED_SYS024,
    val draftInstruction: String = "",
    val previewText: String = "",
    val sys024Clean: Boolean = true,
    val droppedClaims: List<String> = emptyList(),
    val provenanceBadge: String = "",
    val receiptSha256Short: String = "",
    val actionFingerprintShort: String = "",
    val routedSubstrateBadge: String = "",
    val warningBanner: String? = null,
    val advanceSteps: List<AdvanceStepPill> = emptyList(),
    val remainingSeconds: Int = 120,
    val statusHint: String = ""
)
