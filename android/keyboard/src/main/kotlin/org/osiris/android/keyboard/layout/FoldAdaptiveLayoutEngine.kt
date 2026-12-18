package org.osiris.android.keyboard.layout

import kotlinx.serialization.Serializable
import org.osiris.android.keyboard.devdeck.KeyboardFoldLayoutMode

/**
 * Hardware posture & display inputs observed on Samsung Galaxy Z Fold8 (`SM-F971U1`)
 * and standard Android phones, tablets, and external DeX displays (Requirement 2).
 *
 * Fold8 `cmd device_state` mapping:
 *  - 0: CLOSED (Cover display)
 *  - 1: TENT
 *  - 2: HALF_OPENED (Tabletop / Flex mode)
 *  - 3: OPENED (Inner QXGA+ 2448x1848 @ 420dpi ~884x667dp)
 *  - 4: CONCURRENT_INNER_DEFAULT
 *  - 5: CONCURRENT_OUTER_DEFAULT
 */
@Serializable
data class FoldDisplayContext(
    val widthDp: Int,
    val heightDp: Int,
    val densityDpi: Int = 420,
    val deviceStateId: Int? = null,
    val isHalfOpenedHingeHorizontal: Boolean = false,
    val hingeBoundsBottomDp: Int? = null,
    val isLandscape: Boolean = widthDp > heightDp,
    val isExternalDisplay: Boolean = false,
    val userFloatingOverride: Boolean = false,
    val oneHandedDock: OneHandedDock = OneHandedDock.NONE,
    val floatingOffsetXDp: Int = 24,
    val floatingOffsetYDp: Int = 48,
    val showMicroSpine: Boolean = false,
    val customSplitGutterDp: Int? = null,
    val heightScale: Float = 1.0f,
    val isBubbleOrMultiWindow: Boolean = false
)

@Serializable
enum class OneHandedDock {
    NONE,
    LEFT,
    RIGHT
}

@Serializable
data class KeyboardGeometrySpec(
    val mode: KeyboardFoldLayoutMode,
    val containerWidthDp: Int,
    val keyRowHeightDp: Int,
    val splitCenterGapDp: Int,
    val leftPaddingDp: Int,
    val rightPaddingDp: Int,
    val topToolbarHeightDp: Int,
    val deckBarVisible: Boolean,
    val maxHeightBelowHingeDp: Int?,
    val isDraggableFloating: Boolean,
    val floatingXDp: Int,
    val floatingYDp: Int,
    val showMicroSpine: Boolean = false
)

object FoldAdaptiveLayoutEngine {

    fun resolveMode(ctx: FoldDisplayContext): KeyboardFoldLayoutMode {
        if (ctx.isExternalDisplay) {
            return KeyboardFoldLayoutMode.EXTERNAL_DISPLAY_COMPACT
        }
        if (ctx.isBubbleOrMultiWindow && ctx.widthDp < 520 && !ctx.userFloatingOverride) {
            return KeyboardFoldLayoutMode.COVER_COMPACT
        }
        if (ctx.userFloatingOverride) {
            return KeyboardFoldLayoutMode.FLOATING_WINDOW
        }
        if (ctx.oneHandedDock == OneHandedDock.LEFT) {
            return KeyboardFoldLayoutMode.ONE_HANDED_LEFT
        }
        if (ctx.oneHandedDock == OneHandedDock.RIGHT) {
            return KeyboardFoldLayoutMode.ONE_HANDED_RIGHT
        }
        if (ctx.isHalfOpenedHingeHorizontal || ctx.deviceStateId == 2 || ctx.deviceStateId == 1) {
            return KeyboardFoldLayoutMode.TABLETOP_HALF_OPENED
        }
        val isInnerOpen = ctx.deviceStateId == 3 || ctx.deviceStateId == 4 || (ctx.widthDp >= 600 && ctx.heightDp >= 500)
        if (isInnerOpen) {
            return KeyboardFoldLayoutMode.SPLIT_ERGONOMIC_UNFOLDED
        }
        if (ctx.deviceStateId == 0 || ctx.deviceStateId == 5) {
            return if (ctx.isLandscape) KeyboardFoldLayoutMode.LANDSCAPE_FULL else KeyboardFoldLayoutMode.COVER_COMPACT
        }
        if (ctx.isLandscape) {
            return KeyboardFoldLayoutMode.LANDSCAPE_FULL
        }
        return KeyboardFoldLayoutMode.COMPACT_SINGLE_HAND
    }

    fun computeGeometry(ctx: FoldDisplayContext): KeyboardGeometrySpec {
        val mode = resolveMode(ctx)
        val safeW = ctx.widthDp.coerceAtLeast(280)
        val safeH = ctx.heightDp.coerceAtLeast(320)

        return when (mode) {
            KeyboardFoldLayoutMode.COVER_COMPACT,
            KeyboardFoldLayoutMode.COMPACT_SINGLE_HAND -> KeyboardGeometrySpec(
                mode = mode,
                containerWidthDp = safeW,
                keyRowHeightDp = 50,
                splitCenterGapDp = 0,
                leftPaddingDp = 4,
                rightPaddingDp = 4,
                topToolbarHeightDp = 40,
                deckBarVisible = true,
                maxHeightBelowHingeDp = null,
                isDraggableFloating = false,
                floatingXDp = 0,
                floatingYDp = 0
            )

            KeyboardFoldLayoutMode.SPLIT_ERGONOMIC_UNFOLDED -> {
                val centerGap = ctx.customSplitGutterDp?.coerceIn(48, 168) ?: (safeW * 0.16).toInt().coerceIn(88, 168)
                KeyboardGeometrySpec(
                    mode = mode,
                    containerWidthDp = safeW,
                    keyRowHeightDp = 52,
                    splitCenterGapDp = centerGap,
                    leftPaddingDp = 12,
                    rightPaddingDp = 12,
                    topToolbarHeightDp = 44,
                    deckBarVisible = true,
                    maxHeightBelowHingeDp = null,
                    isDraggableFloating = false,
                    floatingXDp = 0,
                    floatingYDp = 0,
                    showMicroSpine = ctx.showMicroSpine
                )
            }

            KeyboardFoldLayoutMode.TABLETOP_HALF_OPENED -> {
                val hingeBottom = ctx.hingeBoundsBottomDp ?: (safeH / 2)
                val availableBelowHinge = (safeH - hingeBottom).coerceAtLeast(200)
                val rowH = ((availableBelowHinge - 84) / 5).coerceIn(38, 48)
                KeyboardGeometrySpec(
                    mode = mode,
                    containerWidthDp = safeW,
                    keyRowHeightDp = rowH,
                    splitCenterGapDp = if (safeW >= 600) 96 else 0,
                    leftPaddingDp = 10,
                    rightPaddingDp = 10,
                    topToolbarHeightDp = 42,
                    deckBarVisible = true,
                    maxHeightBelowHingeDp = availableBelowHinge,
                    isDraggableFloating = false,
                    floatingXDp = 0,
                    floatingYDp = 0,
                    showMicroSpine = ctx.showMicroSpine
                )
            }

            KeyboardFoldLayoutMode.LANDSCAPE_FULL -> KeyboardGeometrySpec(
                mode = mode,
                containerWidthDp = safeW,
                keyRowHeightDp = 40,
                splitCenterGapDp = 0,
                leftPaddingDp = 16,
                rightPaddingDp = 16,
                topToolbarHeightDp = 36,
                deckBarVisible = true,
                maxHeightBelowHingeDp = null,
                isDraggableFloating = false,
                floatingXDp = 0,
                floatingYDp = 0
            )

            KeyboardFoldLayoutMode.FLOATING_WINDOW -> {
                val floatW = 340.coerceAtMost(safeW - 16)
                val maxX = (safeW - floatW).coerceAtLeast(0)
                val maxY = (safeH - 250).coerceAtLeast(0)
                KeyboardGeometrySpec(
                    mode = mode,
                    containerWidthDp = floatW,
                    keyRowHeightDp = 42,
                    splitCenterGapDp = 0,
                    leftPaddingDp = 6,
                    rightPaddingDp = 6,
                    topToolbarHeightDp = 36,
                    deckBarVisible = true,
                    maxHeightBelowHingeDp = null,
                    isDraggableFloating = true,
                    floatingXDp = ctx.floatingOffsetXDp.coerceIn(0, maxX),
                    floatingYDp = ctx.floatingOffsetYDp.coerceIn(0, maxY)
                )
            }

            KeyboardFoldLayoutMode.ONE_HANDED_LEFT -> {
                val dockedW = (safeW * 0.82).toInt().coerceIn(260, 380).coerceAtMost(safeW)
                KeyboardGeometrySpec(
                    mode = mode,
                    containerWidthDp = dockedW,
                    keyRowHeightDp = 48,
                    splitCenterGapDp = 0,
                    leftPaddingDp = 4,
                    rightPaddingDp = (safeW - dockedW).coerceAtLeast(4),
                    topToolbarHeightDp = 40,
                    deckBarVisible = true,
                    maxHeightBelowHingeDp = null,
                    isDraggableFloating = false,
                    floatingXDp = 0,
                    floatingYDp = 0,
                    showMicroSpine = ctx.showMicroSpine
                )
            }

            KeyboardFoldLayoutMode.ONE_HANDED_RIGHT -> {
                val dockedW = (safeW * 0.82).toInt().coerceIn(260, 380).coerceAtMost(safeW)
                KeyboardGeometrySpec(
                    mode = mode,
                    containerWidthDp = dockedW,
                    keyRowHeightDp = 48,
                    splitCenterGapDp = 0,
                    leftPaddingDp = (safeW - dockedW).coerceAtLeast(4),
                    rightPaddingDp = 4,
                    topToolbarHeightDp = 40,
                    deckBarVisible = true,
                    maxHeightBelowHingeDp = null,
                    isDraggableFloating = false,
                    floatingXDp = 0,
                    floatingYDp = 0,
                    showMicroSpine = ctx.showMicroSpine
                )
            }

            KeyboardFoldLayoutMode.EXTERNAL_DISPLAY_COMPACT -> KeyboardGeometrySpec(
                mode = mode,
                containerWidthDp = 520.coerceAtMost(safeW),
                keyRowHeightDp = 38,
                splitCenterGapDp = 0,
                leftPaddingDp = 8,
                rightPaddingDp = 8,
                topToolbarHeightDp = 36,
                deckBarVisible = true,
                maxHeightBelowHingeDp = null,
                isDraggableFloating = true,
                floatingXDp = ctx.floatingOffsetXDp.coerceAtLeast(0),
                floatingYDp = ctx.floatingOffsetYDp.coerceAtLeast(0)
            )
        }
    }
}
