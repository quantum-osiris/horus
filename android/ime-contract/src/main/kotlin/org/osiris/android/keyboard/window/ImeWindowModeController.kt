package org.osiris.android.keyboard.window

import android.inputmethodservice.InputMethodService
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlin.math.abs
import kotlin.math.roundToInt

enum class PostureBucket {
    COVER_COMPACT,      // Folded cover screen (sw < 600dp)
    INNER_UNFOLDED,     // Unfolded 7.6" main display (FLAT, sw >= 600dp)
    TABLETOP,           // HALF_OPENED (cmd device_state 2 / horizontal hinge)
    EXTERNAL_DEX        // DisplayManager external monitor / DeX
}

enum class ImeWindowMode {
    DOCKED_STANDARD,
    DOCKED_SPLIT,
    DOCKED_SPLIT_SPINE,
    ONE_HANDED_RIGHT,
    ONE_HANDED_LEFT,
    FLOATING_DRAGGABLE,
    TABLETOP_HALF_OPENED,
    DEX_EXTERNAL_BAR
}

/**
 * Pure Kotlin pixel rectangle so off-device JVM unit tests never hit mocked android.graphics.Rect zeroes.
 */
data class WindowBoundsPx(
    val leftPx: Int = 0,
    val topPx: Int = 0,
    val rightPx: Int = 0,
    val bottomPx: Int = 0
) {
    val widthPx: Int get() = (rightPx - leftPx).coerceAtLeast(0)
    val heightPx: Int get() = (bottomPx - topPx).coerceAtLeast(0)
}

data class ComputedImeInsets(
    val contentTopInsetsPx: Int,
    val visibleTopInsetsPx: Int,
    val touchableBoundsPx: WindowBoundsPx,
    val touchableMode: Int
)

data class CompositePostureSignal(
    val smallestScreenWidthDp: Int,
    val screenWidthDp: Int,
    val screenHeightDp: Int,
    val isHalfOpened: Boolean = false,
    val isExternalDisplay: Boolean = false,
    val hardwareKeyboardAttached: Boolean = false,
    val isBubbleOrMultiWindow: Boolean = false,
    val hasWindowFocus: Boolean = true,
    val hingeBoundsPx: WindowBoundsPx? = null
) {
    fun resolveBucket(): PostureBucket = when {
        isExternalDisplay -> PostureBucket.EXTERNAL_DEX
        isHalfOpened -> PostureBucket.TABLETOP
        // Android 17 App Bubbles / narrow multi-window panes behave cleanly as compact layout
        isBubbleOrMultiWindow && screenWidthDp < 600 -> PostureBucket.COVER_COMPACT
        smallestScreenWidthDp >= 600 || screenWidthDp >= 600 -> PostureBucket.INNER_UNFOLDED
        else -> PostureBucket.COVER_COMPACT
    }
}

data class ImeWindowUiState(
    val activeBucket: PostureBucket = PostureBucket.INNER_UNFOLDED,
    val activeMode: ImeWindowMode = ImeWindowMode.DOCKED_SPLIT,
    val heightScale: Float = 1.0f,
    val splitGutterDp: Int = 80,
    val floatingOffsetXPx: Int? = null,
    val floatingOffsetYPx: Int? = null,
    val isInDockSnapZone: Boolean = false,
    val extraMorphHeightDp: Int = 0,
    val isBubbleOrMultiWindow: Boolean = false,
    val hasWindowFocus: Boolean = true,
    val activeTouchableBoundsPx: WindowBoundsPx = WindowBoundsPx()
)

class ImeWindowModeController {

    private val perBucketPreference = mutableMapOf(
        PostureBucket.COVER_COMPACT to ImeWindowMode.DOCKED_STANDARD,
        PostureBucket.INNER_UNFOLDED to ImeWindowMode.DOCKED_SPLIT,
        PostureBucket.TABLETOP to ImeWindowMode.TABLETOP_HALF_OPENED,
        PostureBucket.EXTERNAL_DEX to ImeWindowMode.DEX_EXTERNAL_BAR
    )

    private val _state = MutableStateFlow(ImeWindowUiState())
    val state: StateFlow<ImeWindowUiState> = _state.asStateFlow()

    fun syncBucketPreferences(
        coverMode: ImeWindowMode,
        unfoldedMode: ImeWindowMode,
        tabletopMode: ImeWindowMode,
        heightScale: Float,
        splitGutterDp: Int
    ) {
        perBucketPreference[PostureBucket.COVER_COMPACT] = coverMode
        perBucketPreference[PostureBucket.INNER_UNFOLDED] = unfoldedMode
        perBucketPreference[PostureBucket.TABLETOP] = tabletopMode
        _state.update { current ->
            val targetMode = perBucketPreference[current.activeBucket] ?: current.activeMode
            current.copy(
                activeMode = targetMode,
                heightScale = heightScale.coerceIn(0.85f, 1.20f),
                splitGutterDp = splitGutterDp.coerceIn(48, 112)
            )
        }
    }

    fun onPostureSignalChanged(signal: CompositePostureSignal) {
        val bucket = signal.resolveBucket()
        val targetMode = when {
            bucket == PostureBucket.EXTERNAL_DEX && signal.hardwareKeyboardAttached -> ImeWindowMode.DEX_EXTERNAL_BAR
            // In Android 17 App Bubbles (< 480dp floating host container), avoid split gutter crunching
            signal.isBubbleOrMultiWindow && signal.screenWidthDp < 520 -> ImeWindowMode.DOCKED_STANDARD
            else -> perBucketPreference[bucket] ?: defaultModeFor(bucket)
        }
        _state.update { current ->
            current.copy(
                activeBucket = bucket,
                activeMode = targetMode,
                isBubbleOrMultiWindow = signal.isBubbleOrMultiWindow,
                hasWindowFocus = signal.hasWindowFocus
            )
        }
    }

    fun onWindowFocusChanged(hasFocus: Boolean) {
        _state.update { it.copy(hasWindowFocus = hasFocus) }
    }

    fun setWindowMode(mode: ImeWindowMode) {
        _state.update { current ->
            perBucketPreference[current.activeBucket] = mode
            current.copy(
                activeMode = mode,
                isInDockSnapZone = false
            )
        }
    }

    fun toggleSplitSpine() {
        val next = when (_state.value.activeMode) {
            ImeWindowMode.DOCKED_SPLIT -> ImeWindowMode.DOCKED_SPLIT_SPINE
            ImeWindowMode.DOCKED_SPLIT_SPINE -> ImeWindowMode.DOCKED_SPLIT
            else -> ImeWindowMode.DOCKED_SPLIT_SPINE
        }
        setWindowMode(next)
    }

    fun flipOneHandedSide() {
        val next = if (_state.value.activeMode == ImeWindowMode.ONE_HANDED_LEFT) {
            ImeWindowMode.ONE_HANDED_RIGHT
        } else {
            ImeWindowMode.ONE_HANDED_LEFT
        }
        setWindowMode(next)
    }

    fun exitSpecialWindowMode() {
        setWindowMode(defaultModeFor(_state.value.activeBucket))
    }

    fun setMorphBarExpanded(expanded: Boolean) {
        _state.update { it.copy(extraMorphHeightDp = if (expanded) 52 else 0) }
    }

    fun setHeightScale(scale: Float) {
        _state.update { it.copy(heightScale = scale.coerceIn(0.85f, 1.20f)) }
    }

    fun setSplitGutterDp(gutterDp: Int) {
        _state.update { it.copy(splitGutterDp = gutterDp.coerceIn(48, 112)) }
    }

    fun onFloatingDragDelta(
        dxPx: Float,
        dyPx: Float,
        decorWidthPx: Int,
        decorHeightPx: Int,
        density: Float
    ) {
        if (_state.value.activeMode != ImeWindowMode.FLOATING_DRAGGABLE) return
        if (decorWidthPx <= 0 || decorHeightPx <= 0) return
        val cardWidthPx = (330f * density).roundToInt().coerceAtMost(decorWidthPx)
        val cardHeightPx = ((244 + _state.value.extraMorphHeightDp) * density).roundToInt()
            .coerceAtMost(decorHeightPx)

        val defaultX = ((decorWidthPx - cardWidthPx) / 2).coerceAtLeast(0)
        val defaultY = (decorHeightPx - cardHeightPx - (96f * density).roundToInt()).coerceAtLeast(0)

        val currentX = _state.value.floatingOffsetXPx ?: defaultX
        val currentY = _state.value.floatingOffsetYPx ?: defaultY

        val clampedX = (currentX + dxPx.roundToInt()).coerceIn(0, (decorWidthPx - cardWidthPx).coerceAtLeast(0))
        val clampedY = (currentY + dyPx.roundToInt()).coerceIn(0, (decorHeightPx - cardHeightPx).coerceAtLeast(0))

        val snapThresholdY = decorHeightPx - cardHeightPx - (36f * density).roundToInt()
        val cardCenterX = clampedX + cardWidthPx / 2
        val inSnapZone = clampedY >= snapThresholdY &&
            abs(cardCenterX - decorWidthPx / 2) <= (96f * density).roundToInt()

        _state.update {
            it.copy(
                floatingOffsetXPx = clampedX,
                floatingOffsetYPx = clampedY,
                isInDockSnapZone = inSnapZone
            )
        }
    }

    fun onFloatingDragEnd() {
        if (_state.value.isInDockSnapZone) {
            exitSpecialWindowMode()
        }
    }

    /**
     * Pure deterministic inset calculation for both JVM unit tests and OsirisSmartKeyboardService.onComputeInsets().
     */
    fun calculateInsets(
        decorWidthPx: Int,
        decorHeightPx: Int,
        navBarBottomInsetPx: Int,
        density: Float,
        measuredWrapperTopYPx: Int? = null
    ): ComputedImeInsets {
        val s = _state.value
        if (decorWidthPx <= 0 || decorHeightPx <= 0) {
            return ComputedImeInsets(
                contentTopInsetsPx = 0,
                visibleTopInsetsPx = 0,
                touchableBoundsPx = WindowBoundsPx(),
                touchableMode = InputMethodService.Insets.TOUCHABLE_INSETS_REGION
            )
        }

        if (s.activeMode == ImeWindowMode.FLOATING_DRAGGABLE) {
            val cardW = (330f * density).roundToInt().coerceAtMost(decorWidthPx)
            val cardH = ((244 + s.extraMorphHeightDp) * density).roundToInt().coerceAtMost(decorHeightPx)
            val left = (s.floatingOffsetXPx ?: ((decorWidthPx - cardW) / 2))
                .coerceIn(0, (decorWidthPx - cardW).coerceAtLeast(0))
            val top = (s.floatingOffsetYPx ?: (decorHeightPx - cardH - (96f * density).roundToInt()))
                .coerceIn(0, (decorHeightPx - cardH).coerceAtLeast(0))
            val bounds = WindowBoundsPx(left, top, left + cardW, top + cardH)
            _state.update { it.copy(activeTouchableBoundsPx = bounds) }
            // Floating card leaves host viewport 100% unshrunk underneath and passes outside touches through!
            return ComputedImeInsets(
                contentTopInsetsPx = decorHeightPx,
                visibleTopInsetsPx = decorHeightPx,
                touchableBoundsPx = bounds,
                touchableMode = InputMethodService.Insets.TOUCHABLE_INSETS_REGION
            )
        }

        val baseKeyHeightDp = when (s.activeMode) {
            ImeWindowMode.DEX_EXTERNAL_BAR -> 52
            else -> (264 * s.heightScale).roundToInt()
        }
        val estimatedTotalHeightPx = ((baseKeyHeightDp + s.extraMorphHeightDp) * density).roundToInt() + navBarBottomInsetPx
        val topY = measuredWrapperTopYPx?.coerceIn(0, decorHeightPx)
            ?: (decorHeightPx - estimatedTotalHeightPx).coerceAtLeast(0)
        val bounds = WindowBoundsPx(0, topY, decorWidthPx, decorHeightPx)
        _state.update { it.copy(activeTouchableBoundsPx = bounds) }
        return ComputedImeInsets(
            contentTopInsetsPx = topY,
            visibleTopInsetsPx = topY,
            touchableBoundsPx = bounds,
            touchableMode = InputMethodService.Insets.TOUCHABLE_INSETS_REGION
        )
    }

    fun computeAndApplyInsets(
        outInsets: InputMethodService.Insets,
        decorWidthPx: Int,
        decorHeightPx: Int,
        navBarBottomInsetPx: Int,
        density: Float,
        measuredWrapperTopYPx: Int? = null
    ): ComputedImeInsets {
        val computed = calculateInsets(
            decorWidthPx = decorWidthPx,
            decorHeightPx = decorHeightPx,
            navBarBottomInsetPx = navBarBottomInsetPx,
            density = density,
            measuredWrapperTopYPx = measuredWrapperTopYPx
        )
        outInsets.contentTopInsets = computed.contentTopInsetsPx
        outInsets.visibleTopInsets = computed.visibleTopInsetsPx
        outInsets.touchableInsets = computed.touchableMode
        outInsets.touchableRegion.set(
            computed.touchableBoundsPx.leftPx,
            computed.touchableBoundsPx.topPx,
            computed.touchableBoundsPx.rightPx,
            computed.touchableBoundsPx.bottomPx
        )
        return computed
    }

    companion object {
        /**
         * Android 17 (SDK 37) + Samsung One UI 9 bottom system-bar clearance calculator.
         * Returns 0px in free-floating mode, or max(reportedBottomPx, 52dp/24dp One UI floor) when docked.
         */
        fun computeBottomSystemBarReservePx(
            isFloatingMode: Boolean,
            reportedSystemBottomInsetPx: Int,
            navigationMode: Int,
            oneUiKeyboardBarVisible: Boolean,
            density: Float
        ): Int {
            if (isFloatingMode) return 0
            val minFloorDp = when {
                navigationMode != 2 -> 52f
                oneUiKeyboardBarVisible -> 52f
                else -> 24f
            }
            val minFloorPx = (minFloorDp * density).roundToInt()
            return maxOf(reportedSystemBottomInsetPx, minFloorPx)
        }
    }

    private fun defaultModeFor(bucket: PostureBucket): ImeWindowMode = when (bucket) {
        PostureBucket.COVER_COMPACT -> ImeWindowMode.DOCKED_STANDARD
        PostureBucket.INNER_UNFOLDED -> ImeWindowMode.DOCKED_SPLIT
        PostureBucket.TABLETOP -> ImeWindowMode.TABLETOP_HALF_OPENED
        PostureBucket.EXTERNAL_DEX -> ImeWindowMode.DEX_EXTERNAL_BAR
    }
}
