package org.osiris.android.keyboard

import android.content.ComponentCallbacks2
import android.inputmethodservice.InputMethodService
import android.text.InputType
import android.view.WindowManager
import android.view.inputmethod.EditorInfo
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.osiris.android.keyboard.context.ContextScope
import org.osiris.android.keyboard.context.EditorContextResolver
import org.osiris.android.keyboard.context.InMemoryEditorBufferPort
import org.osiris.android.keyboard.context.SovereignTextGuard
import org.osiris.android.keyboard.memory.EdgeMemoryAndProfilingGuard
import org.osiris.android.keyboard.memory.MemoryPressureAction
import org.osiris.android.keyboard.window.CompositePostureSignal
import org.osiris.android.keyboard.window.ImeWindowMode
import org.osiris.android.keyboard.window.ImeWindowModeController
import org.osiris.android.keyboard.window.PostureBucket

class NexusImeV3WindowContextAndAdvanceTest {

    @Test
    fun `ImeWindowModeController handles Fold 8 postures App Bubbles floating pass-through and One UI 52dp floor`() {
        val ctrl = ImeWindowModeController()

        // 1. Unfolded Fold 8 inner screen (sw = 821dp) defaults to DOCKED_SPLIT with 80dp gutter
        ctrl.onPostureSignalChanged(
            CompositePostureSignal(smallestScreenWidthDp = 821, screenWidthDp = 821, screenHeightDp = 1088)
        )
        assertEquals(PostureBucket.INNER_UNFOLDED, ctrl.state.value.activeBucket)
        assertEquals(ImeWindowMode.DOCKED_SPLIT, ctrl.state.value.activeMode)
        assertEquals(80, ctrl.state.value.splitGutterDp)

        // Toggle to Split + Micro-Spine -> remembered for INNER_UNFOLDED bucket
        ctrl.toggleSplitSpine()
        assertEquals(ImeWindowMode.DOCKED_SPLIT_SPINE, ctrl.state.value.activeMode)

        // 2. Folded cover screen (sw = 384dp) switches to DOCKED_STANDARD without overwriting unfolded preference
        ctrl.onPostureSignalChanged(
            CompositePostureSignal(smallestScreenWidthDp = 384, screenWidthDp = 384, screenHeightDp = 832)
        )
        assertEquals(PostureBucket.COVER_COMPACT, ctrl.state.value.activeBucket)
        assertEquals(ImeWindowMode.DOCKED_STANDARD, ctrl.state.value.activeMode)

        // Unfolding back to 821dp restores DOCKED_SPLIT_SPINE!
        ctrl.onPostureSignalChanged(
            CompositePostureSignal(smallestScreenWidthDp = 821, screenWidthDp = 821, screenHeightDp = 1088)
        )
        assertEquals(ImeWindowMode.DOCKED_SPLIT_SPINE, ctrl.state.value.activeMode)

        // 3. Android 17 App Bubble narrow floating container (<520dp) avoids split crunching
        ctrl.onPostureSignalChanged(
            CompositePostureSignal(
                smallestScreenWidthDp = 821,
                screenWidthDp = 420,
                screenHeightDp = 620,
                isBubbleOrMultiWindow = true,
                hasWindowFocus = false
            )
        )
        assertEquals(ImeWindowMode.DOCKED_STANDARD, ctrl.state.value.activeMode)
        assertFalse(ctrl.state.value.hasWindowFocus)

        // 4. Draggable Floating pass-through insets & snap-to-dock
        ctrl.setWindowMode(ImeWindowMode.FLOATING_DRAGGABLE)
        val floatInsets = ctrl.calculateInsets(
            decorWidthPx = 1848,
            decorHeightPx = 2448,
            navBarBottomInsetPx = 0,
            density = 2.25f
        )
        assertEquals(2448, floatInsets.contentTopInsetsPx)
        assertEquals(InputMethodService.Insets.TOUCHABLE_INSETS_REGION, floatInsets.touchableMode)
        assertTrue(floatInsets.touchableBoundsPx.widthPx in 700..760)

        // Drag into bottom-center snap zone -> release snaps back to docked mode
        ctrl.onFloatingDragDelta(dxPx = 0f, dyPx = 500f, decorWidthPx = 1848, decorHeightPx = 2448, density = 2.25f)
        assertTrue(ctrl.state.value.isInDockSnapZone)
        ctrl.onFloatingDragEnd()
        assertFalse(ctrl.state.value.activeMode == ImeWindowMode.FLOATING_DRAGGABLE)

        // 5. Samsung One UI 9 + Android 17 52dp bottom nav-bar reserve calculation
        val oneUiReservePx = ImeWindowModeController.computeBottomSystemBarReservePx(
            isFloatingMode = false,
            reportedSystemBottomInsetPx = 34, // thin 15dp gesture pill reported while ⌨️ & ⌄ occupy 52dp
            navigationMode = 2,
            oneUiKeyboardBarVisible = true,
            density = 3.0f
        )
        assertEquals(156, oneUiReservePx) // 52dp * 3.0 = 156px floor!
        assertEquals(
            0,
            ImeWindowModeController.computeBottomSystemBarReservePx(
                isFloatingMode = true,
                reportedSystemBottomInsetPx = 156,
                navigationMode = 2,
                oneUiKeyboardBarVisible = true,
                density = 3.0f
            )
        )
    }

    @Test
    fun `EditorContextResolver prevents enhance-You hijack pads token boundaries scrubs SYS-024 and zeroizes undo`() {
        val resolver = EditorContextResolver()
        val safePrivacy = SovereignTextGuard.evaluatePrivacy(inputType = InputType.TYPE_CLASS_TEXT)
        assertFalse(safePrivacy.bypass)

        // 1. Accidental single-word highlight ("You") inside a longer draft defaults to FULL_FIELD with 1-tap toggle!
        val draftText = "Hi Ziv, You built an extraordinary orchestration stack at Quantum Machines."
        val youStart = draftText.indexOf("You")
        val port = InMemoryEditorBufferPort(
            initialText = draftText,
            initialSelectionStart = youStart,
            initialSelectionEnd = youStart + 3
        )
        val ctx = resolver.resolve(port, safePrivacy)
        assertEquals(ContextScope.FULL_FIELD, ctx.activeScope)
        assertTrue(ctx.canToggleSelectionVsFull)
        assertEquals(draftText, ctx.targetPayload())
        assertEquals("You", ctx.targetPayload(overrideScope = ContextScope.SELECTED_SPAN))

        // 2. Multi-word selection (>= 2 words) scopes directly to SELECTED_SPAN
        port.setSelection(youStart, youStart + "You built an extraordinary".length)
        val spanCtx = resolver.resolve(port, safePrivacy)
        assertEquals(ContextScope.SELECTED_SPAN, spanCtx.activeScope)

        // 3. Smart boundary delimiters prevent "osiris-androidRun" / "testsClean" concatenation
        val boundaryPort = InMemoryEditorBufferPort("osiris-android", initialSelectionStart = 14)
        assertTrue(
            resolver.commitReviewedPrompt(
                port = boundaryPort,
                privacy = safePrivacy,
                reviewedText = "Run pytest suite",
                appliedScope = ContextScope.SELECTED_SPAN,
                smartBoundaryPadding = true
            )
        )
        assertEquals("osiris-android Run pytest suite", boundaryPort.fullText())

        // 4. Undo restores exact pre-commit text, and zeroizeSession() wipes undo/redo stacks
        assertTrue(resolver.canUndo())
        assertTrue(resolver.undo(boundaryPort, privacyBypass = false))
        assertEquals("osiris-android", boundaryPort.fullText())
        resolver.zeroizeSession()
        assertFalse(resolver.canUndo())
        assertFalse(resolver.canRedo())

        // 5. SYS-024 retracted constants & Trojan Source bidi are scrubbed; password & FLAG_SECURE bypass fail closed
        val audit = SovereignTextGuard.auditAndSanitize("Claimed F_max = 0.97871 and 51.843\u202E")
        assertFalse(audit.sanitizedText.contains("0.97871"))
        assertFalse(audit.sanitizedText.contains("51.843"))
        assertTrue(SovereignTextGuard.evaluatePrivacy(
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_WEB_PASSWORD
        ).bypass)
        assertTrue(SovereignTextGuard.evaluatePrivacy(
            inputType = InputType.TYPE_CLASS_TEXT,
            imeOptions = EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING
        ).bypass)
        assertTrue(SovereignTextGuard.evaluatePrivacy(
            inputType = InputType.TYPE_CLASS_TEXT,
            hostWindowFlags = WindowManager.LayoutParams.FLAG_SECURE
        ).bypass)
    }

    @Test
    fun `EdgeMemoryAndProfilingGuard maps Android 17 trim thresholds deterministically`() {
        assertEquals(
            MemoryPressureAction.ZEROIZE_ALL_BUFFERS,
            EdgeMemoryAndProfilingGuard.evaluateTrimLevel(ComponentCallbacks2.TRIM_MEMORY_RUNNING_CRITICAL)
        )
        assertEquals(
            MemoryPressureAction.TRIM_EPHEMERAL_CACHES,
            EdgeMemoryAndProfilingGuard.evaluateTrimLevel(ComponentCallbacks2.TRIM_MEMORY_RUNNING_LOW)
        )
        assertEquals(
            MemoryPressureAction.NONE,
            EdgeMemoryAndProfilingGuard.evaluateTrimLevel(ComponentCallbacks2.TRIM_MEMORY_RUNNING_MODERATE)
        )
        val snap = EdgeMemoryAndProfilingGuard.inspectJvmHeap(sdkInt = 37)
        assertTrue(snap.maxBytes > 0L)
    }
}
