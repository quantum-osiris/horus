package org.osiris.android.keyboard.ui

import android.content.ClipDescription
import android.content.ClipboardManager
import android.content.Context
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.Path
import android.graphics.Typeface
import android.graphics.drawable.Drawable
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.LayerDrawable
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.text.Editable
import android.text.TextUtils
import android.text.TextWatcher
import android.util.TypedValue
import android.view.Gravity
import android.view.HapticFeedbackConstants
import android.view.KeyEvent
import android.view.MotionEvent
import android.view.View
import android.view.ViewConfiguration
import android.view.ViewGroup
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.HorizontalScrollView
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import org.osiris.android.keyboard.consumer.AccessibilityKeyDescriber
import org.osiris.android.keyboard.consumer.KeyCenter
import org.osiris.android.keyboard.consumer.KeyboardLocaleSubtype
import org.osiris.android.keyboard.consumer.KeyboardThemeId
import org.osiris.android.keyboard.consumer.SpacebarTrackpadController
import org.osiris.android.keyboard.consumer.SplitRowPartitioner
import org.osiris.android.keyboard.consumer.TouchPoint
import org.osiris.android.keyboard.context.ContextScope
import org.osiris.android.keyboard.context.EnhancePreset
import org.osiris.android.keyboard.decks.AgentDeckAction
import org.osiris.android.keyboard.decks.DeckId
import org.osiris.android.keyboard.decks.DeckKeySpec
import org.osiris.android.keyboard.decks.EngineeringDeckCatalog
import org.osiris.android.keyboard.decks.LiteralIdentifierGuard
import org.osiris.android.keyboard.decks.ModifierKind
import org.osiris.android.keyboard.devdeck.NexusActionCategory
import org.osiris.android.keyboard.devdeck.NexusDeveloperProfile
import org.osiris.android.keyboard.ime.ImeCompositionSession
import org.osiris.android.keyboard.layers.ClaimsLensSys024
import org.osiris.android.keyboard.layers.DnaLangContextEscaper
import org.osiris.android.keyboard.layers.FailClosedQasm3Linter
import org.osiris.android.keyboard.layers.HostEscapeContext
import org.osiris.android.keyboard.layers.TermReplCommandPalette
import org.osiris.android.keyboard.layout.KeyboardGeometrySpec
import org.osiris.android.keyboard.settings.KeyboardPreferencesSnapshot
import org.osiris.android.keyboard.settings.OperatingMode
import org.osiris.android.keyboard.settings.SubstrateRouteMode
import org.osiris.android.keyboard.window.ImeWindowMode
import org.osiris.android.keyboard.window.ImeWindowUiState
import org.osiris.android.sdk.BrokerGapDisposition
import org.osiris.android.sdk.DispatchLifecyclePhase
import org.osiris.android.sdk.ExecutionAdapterType
import org.osiris.android.sdk.RouteHealthSnapshot
import kotlin.math.abs
import kotlin.math.hypot
import kotlin.math.roundToInt

/**
 * Multi-point Glide / Swipe gesture container for consumer alpha rows.
 * Preserves crisp single-key taps and long-press alternates while decoding continuous
 * finger glides (`>= 22dp`) into offline words via [ImeCompositionSession.handleGlideTrail].
 */
class GlideAlphaGridLayout(
    context: Context,
    private val accentColorHex: Int,
    private val canGlideProvider: () -> Boolean,
    private val onGlideCompleted: (List<TouchPoint>, List<KeyCenter>) -> Unit
) : LinearLayout(context) {

    data class RegisteredAlphaKey(val rawChar: String, val view: TextView)

    val registeredKeys = mutableListOf<RegisteredAlphaKey>()
    private val trailPoints = mutableListOf<TouchPoint>()
    private val glidePath = Path()
    private var downX = 0f
    private var downY = 0f
    private var isGliding = false
    private val glideThresholdPx = TypedValue.applyDimension(
        TypedValue.COMPLEX_UNIT_DIP,
        22f,
        resources.displayMetrics
    )

    private val trailPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = accentColorHex
        style = Paint.Style.STROKE
        strokeWidth = TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, 3.5f, resources.displayMetrics)
        strokeCap = Paint.Cap.ROUND
        strokeJoin = Paint.Join.ROUND
        alpha = 215
    }

    init {
        orientation = VERTICAL
        setWillNotDraw(false)
    }

    override fun onInterceptTouchEvent(ev: MotionEvent): Boolean {
        if (!canGlideProvider()) return false
        when (ev.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                downX = ev.x
                downY = ev.y
                isGliding = false
                trailPoints.clear()
                glidePath.reset()
                trailPoints.add(TouchPoint(ev.x, ev.y, ev.eventTime))
                glidePath.moveTo(ev.x, ev.y)
            }
            MotionEvent.ACTION_MOVE -> {
                val dist = hypot((ev.x - downX).toDouble(), (ev.y - downY).toDouble()).toFloat()
                if (dist >= glideThresholdPx) {
                    isGliding = true
                    return true
                }
            }
            MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                isGliding = false
                trailPoints.clear()
                glidePath.reset()
            }
        }
        return false
    }

    override fun onTouchEvent(ev: MotionEvent): Boolean {
        if (!isGliding) return super.onTouchEvent(ev)
        when (ev.actionMasked) {
            MotionEvent.ACTION_MOVE -> {
                trailPoints.add(TouchPoint(ev.x, ev.y, ev.eventTime))
                glidePath.lineTo(ev.x, ev.y)
                invalidate()
                return true
            }
            MotionEvent.ACTION_UP -> {
                trailPoints.add(TouchPoint(ev.x, ev.y, ev.eventTime))
                val centers = computeKeyCentersRelativeToGrid()
                if (trailPoints.size >= 3 && centers.isNotEmpty()) {
                    onGlideCompleted(trailPoints.toList(), centers)
                }
                clearTrail()
                return true
            }
            MotionEvent.ACTION_CANCEL -> {
                clearTrail()
                return true
            }
        }
        return super.onTouchEvent(ev)
    }

    override fun dispatchDraw(canvas: Canvas) {
        super.dispatchDraw(canvas)
        if (isGliding && !glidePath.isEmpty) {
            canvas.drawPath(glidePath, trailPaint)
        }
    }

    private fun clearTrail() {
        isGliding = false
        trailPoints.clear()
        glidePath.reset()
        invalidate()
    }

    private fun computeKeyCentersRelativeToGrid(): List<KeyCenter> {
        val gridLoc = IntArray(2)
        getLocationOnScreen(gridLoc)
        val keyLoc = IntArray(2)
        return registeredKeys.mapNotNull { reg ->
            val v = reg.view
            if (v.width <= 0 || v.height <= 0) return@mapNotNull null
            v.getLocationOnScreen(keyLoc)
            val cx = (keyLoc[0] - gridLoc[0]) + (v.width / 2f)
            val cy = (keyLoc[1] - gridLoc[1]) + (v.height / 2f)
            KeyCenter(label = reg.rawChar, centerX = cx, centerY = cy)
        }
    }
}

/**
 * OSIRIS NEXUS Keyboard v3 Surface (<1ms Native View Hierarchy).
 *
 * Implements:
 * - Single 44dp Gboard-Style Adaptive Quick-Ribbon + OS InlineSuggestions chip slot (zero ClipboardManager polling)
 * - In-Place +52dp Morphing Auto Enhance & Auto Advance inline bar (fixes `/enhance You` & never blocks keys)
 * - Paginated 2-Page `[::]` Launcher Grid + `<I>` Text Editing D-Pad Deck
 * - Six True Fold 8 Windowing Postures (80dp Clean Split Gutter, 16dp-Buffered Micro-Spine, Cover Standard,
 *   One-Handed L/R with Side Rail, Draggable Pass-Through Floating Card, and External DeX Bar)
 * - Bi-Directional Shift+Spacebar Cursor Trackpad + Reversible Left-Swipe Backspace Word-Delete
 */
class NexusKeyboardSurface(
    context: Context,
    private val session: ImeCompositionSession,
    private val getWindowUiState: () -> ImeWindowUiState,
    private val getPreferences: () -> KeyboardPreferencesSnapshot,
    private val getMorphState: () -> RibbonMorphState,
    private val getMorphPreview: () -> MorphPreviewState,
    private val getInlineSuggestionViews: () -> List<View>,
    private val canUndoProvider: () -> Boolean,
    private val onMorphStateChange: (RibbonMorphState) -> Unit,
    private val onSelectWindowMode: (ImeWindowMode) -> Unit,
    private val onToggleSplitSpine: () -> Unit,
    private val onFlipOneHandedSide: () -> Unit,
    private val onExitSpecialWindowMode: () -> Unit,
    private val onFloatingDragDelta: (dxPx: Float, dyPx: Float) -> Unit,
    private val onFloatingDragEnd: () -> Unit,
    private val onCycleSubstrateRoute: () -> Unit,
    private val onOpenAutoEnhance: () -> Unit,
    private val onOpenAutoAdvance: () -> Unit,
    private val onDraftInstructionChanged: (String) -> Unit,
    private val onRunEnhanceRequest: (instruction: String, scope: ContextScope, preset: EnhancePreset) -> Unit,
    private val onToggleEnhanceScope: () -> Unit,
    private val onSelectPreset: (EnhancePreset) -> Unit,
    private val onCommitReviewedResult: (String) -> Unit,
    private val onUndoTap: () -> Unit,
    private val onSwipeWordPreview: (wordCount: Int) -> Unit,
    private val onSwipeWordCommit: (wordCount: Int) -> Unit,
    private val onScrubSelectionTrackpad: (deltaSteps: Int, extendSelection: Boolean) -> Unit,
    private val onPerformContextMenuAction: (menuId: Int) -> Unit,
    private val onExplicitLearnClipboard: (rawText: String, isSensitiveExtra: Boolean) -> Unit,
    private val onOpenSettingsActivity: () -> Unit,
    private val assist: HorusAssist,
    private val onRequestStructureRebuild: () -> Unit,
    private val onToggleVoiceMic: () -> Unit,
    private val onConfirmDispatchAsync: () -> Unit,
    private val onProbeDualNodesAsync: () -> Unit,
    private val onCancelDispatchAsync: () -> Unit,
    private val getRouteHealthSnapshot: () -> RouteHealthSnapshot = { RouteHealthSnapshot() },
    private val onRunBellSelfTestAsync: () -> Unit = {},
    private val getEditorImeOptions: () -> Int
) : FrameLayout(context) {

    private var activeCodeEscapeContext: HostEscapeContext? = null

    private val uiHandler = Handler(Looper.getMainLooper())
    private val trackpadController = SpacebarTrackpadController(dpPerCursorStep = 12f)

    private var boundGeometry: KeyboardGeometrySpec? = null
    private var boundWindowMode: ImeWindowMode? = null
    private var boundSplitGutterDp: Int = -1
    private var boundDualSpacebars: Boolean = true
    private var boundShowNumberRow: Boolean = true
    private var boundMorphState: RibbonMorphState? = null
    private var boundDeck: DeckId? = null
    private var boundProfile: NexusDeveloperProfile? = null
    private var boundFnExpanded: Boolean = false
    private var boundLocale: KeyboardLocaleSubtype? = null
    private var boundTheme: KeyboardThemeId? = null
    private var launcherPage: Int = 0
    private var selectLatchedInTextEdit: Boolean = false
    private var lastSpaceTapUptimeMs: Long = 0L
    private val alphaKeyBindings = mutableListOf<Pair<String, TextView>>()
    private val stickyModifierViews = LinkedHashMap<ModifierKind, TextView>()
    private val spacebarViews = mutableListOf<TextView>()

    private lateinit var launcherBtn: TextView
    private lateinit var topStatusPill: TextView
    private lateinit var keyPreviewPill: TextView
    private lateinit var centerRibbonStrip: LinearLayout
    private lateinit var undoChip: TextView
    private lateinit var micChip: TextView
    private lateinit var enhanceChip: TextView
    private lateinit var advanceChip: TextView
    private lateinit var morphInlineContainer: LinearLayout
    private var shiftKeyView: TextView? = null
    private var codeToggleKeyView: TextView? = null
    private var backspaceKeyView: TextView? = null
    private var floatingCardContainer: LinearLayout? = null
    private var floatingHandleLabel: TextView? = null

    private val clearKeyPreviewRunnable = Runnable {
        if (::keyPreviewPill.isInitialized) {
            keyPreviewPill.visibility = View.GONE
        }
    }

    init {
        layoutParams = ViewGroup.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT,
            ViewGroup.LayoutParams.WRAP_CONTENT
        )
    }

    fun bindOrUpdate(geom: KeyboardGeometrySpec) {
        val winState = getWindowUiState()
        val prefs = getPreferences()
        val morph = getMorphState()
        val structuralChange = boundGeometry != geom ||
            boundWindowMode != winState.activeMode ||
            boundSplitGutterDp != winState.splitGutterDp ||
            boundDualSpacebars != prefs.dualSpacebars ||
            boundShowNumberRow != prefs.showNumberRow ||
            boundMorphState != morph ||
            boundDeck != session.activeDeck ||
            boundProfile != session.developerDeck.activeProfile ||
            boundFnExpanded != session.developerDeck.functionRowExpanded ||
            boundLocale != session.activeLocale ||
            boundTheme != session.activeTheme ||
            childCount == 0

        if (structuralChange) {
            rebuildStructure(geom, winState, prefs, morph)
        } else {
            updateFloatingOffsetIfNeeded(winState)
            refreshDynamicStateInPlace()
        }
    }

    fun refreshDynamicStateInPlace() {
        if (childCount == 0 || !::topStatusPill.isInitialized) return
        val theme = session.activeTheme
        val prefs = getPreferences()
        val morph = getMorphState()
        val privacyBypass = session.currentPrivacyAssessment.isRedactedSensitiveField
        val aiAllowed = !privacyBypass &&
            prefs.operatingMode != OperatingMode.AIR_GAPPED_STRICT &&
            prefs.substrateRouteMode != SubstrateRouteMode.AIR_GAPPED

        // 1. Launcher [::] button state
        val gridOpen = morph == RibbonMorphState.LAUNCHER_GRID
        launcherBtn.text = if (gridOpen) "✕" else "☷"
        launcherBtn.setTextColor(if (gridOpen) theme.backgroundHex else theme.primaryTextHex)
        launcherBtn.background = cardDrawable(
            if (gridOpen) theme.accentKeyHex else theme.keySurfaceHex,
            12,
            if (gridOpen) null else subtleBorder(theme)
        )

        // 2. Substrate Router Pill ([@β•α Auto] / 🔒 Bypass)
        val probe = session.lastNodeProbe
        val liveDots = buildString {
            if (probe.betaCliWorkerOnline) append("•β")
            if (probe.alphaEdgeBridgeOnline) append("•α")
        }
        topStatusPill.text = if (privacyBypass) "🔒 Bypass" else "${prefs.substrateRouteMode.badge}$liveDots"
        topStatusPill.setTextColor(if (!privacyBypass && aiAllowed) theme.accentKeyHex else theme.secondaryTextHex)

        // 3. Undo & Mic & AI triggers
        val showUndo = canUndoProvider() && !privacyBypass
        undoChip.visibility = if (showUndo) View.VISIBLE else View.GONE

        val micActive = session.voiceEngine.isMicrophoneActive
        micChip.text = if (micActive) "●" else "🎤"
        micChip.isEnabled = !privacyBypass
        micChip.setTextColor(if (micActive) theme.backgroundHex else theme.primaryTextHex)
        micChip.background = cardDrawable(
            if (micActive) theme.accentKeyHex else theme.keySurfaceHex,
            12,
            subtleBorder(theme)
        )

        val enhOpen = morph == RibbonMorphState.AUTO_ENHANCE_INLINE
        enhanceChip.isEnabled = aiAllowed
        enhanceChip.alpha = if (aiAllowed) 1f else 0.42f
        enhanceChip.setTextColor(if (enhOpen) theme.backgroundHex else theme.accentKeyHex)
        enhanceChip.background = cardDrawable(
            if (enhOpen) theme.accentKeyHex else theme.keySurfaceHex,
            12,
            if (enhOpen) null else subtleBorder(theme)
        )

        val advOpen = morph == RibbonMorphState.AUTO_ADVANCE_INLINE
        advanceChip.isEnabled = aiAllowed
        advanceChip.alpha = if (aiAllowed) 1f else 0.42f
        advanceChip.setTextColor(if (advOpen) theme.backgroundHex else theme.accentKeyHex)
        advanceChip.background = cardDrawable(
            if (advOpen) theme.accentKeyHex else theme.keySurfaceHex,
            12,
            if (advOpen) null else subtleBorder(theme)
        )

        // 4. Update alpha key labels in-place on Shift / CapsLock
        val upper = session.isShiftLatched || session.isCapsLock
        for ((rawCh, tv) in alphaKeyBindings) {
            val display = if (upper) rawCh.uppercase() else rawCh
            if (tv.text.toString() != display) {
                tv.text = display
                tv.contentDescription = AccessibilityKeyDescriber.describeKey(display)
            }
        }

        // 5. Sticky CTRL / ALT badges
        stickyModifierViews[ModifierKind.CTRL]?.let { tv ->
            val on = session.stickyCtrlLatched
            tv.setTextColor(if (on) theme.backgroundHex else theme.primaryTextHex)
            tv.background = keycapDrawable(theme, if (on) theme.accentKeyHex else theme.keySurfaceHex, 8, pressed = on)
        }
        stickyModifierViews[ModifierKind.ALT]?.let { tv ->
            val on = session.stickyAltLatched
            tv.setTextColor(if (on) theme.backgroundHex else theme.primaryTextHex)
            tv.background = keycapDrawable(theme, if (on) theme.accentKeyHex else theme.keySurfaceHex, 8, pressed = on)
        }

        // 6. Shift, Deck toggle & Spacebar labels
        shiftKeyView?.let { sv ->
            val latched = session.isShiftLatched || session.isCapsLock
            sv.text = when {
                session.isCapsLock -> "⇪"
                session.isShiftLatched -> "⬆"
                else -> "⇧"
            }
            sv.setTextColor(if (latched) theme.backgroundHex else theme.primaryTextHex)
            sv.background = keycapDrawable(
                theme = theme,
                fillColor = if (latched) theme.accentKeyHex else theme.keySurfaceHex,
                radiusDp = 8,
                pressed = latched
            )
        }
        codeToggleKeyView?.text = if (session.activeDeck == DeckId.CONSUMER) "?123" else "ABC"
        spacebarViews.forEachIndexed { idx, sb ->
            sb.text = if (spacebarViews.size > 1) {
                if (idx == 0) "${session.activeLocale.displayLabel} • Trackpad" else "OSIRIS"
            } else {
                "OSIRIS • ${session.activeLocale.displayLabel} • Slide cursor"
            }
        }

        // 7. Center Ribbon Strip (InlineSuggestions + Offline Trie Predictions) & Inline Morph Bar
        renderCenterRibbonStrip(theme, privacyBypass)
        renderMorphInlineBar(theme)
        updateFloatingOffsetIfNeeded(getWindowUiState())
    }

    private fun updateFloatingOffsetIfNeeded(winState: ImeWindowUiState) {
        if (winState.activeMode != ImeWindowMode.FLOATING_DRAGGABLE) return
        val card = floatingCardContainer ?: return
        val lp = card.layoutParams as? FrameLayout.LayoutParams ?: return
        val newLeft = winState.floatingOffsetXPx ?: dp(36)
        val newTop = winState.floatingOffsetYPx ?: dp(64)
        if (lp.leftMargin != newLeft || lp.topMargin != newTop) {
            lp.leftMargin = newLeft
            lp.topMargin = newTop
            card.layoutParams = lp
        }
        floatingHandleLabel?.text = if (winState.isInDockSnapZone) "Release to dock keyboard" else "═══"
    }

    private fun rebuildStructure(
        geom: KeyboardGeometrySpec,
        winState: ImeWindowUiState,
        prefs: KeyboardPreferencesSnapshot,
        morph: RibbonMorphState
    ) {
        boundGeometry = geom
        boundWindowMode = winState.activeMode
        boundSplitGutterDp = winState.splitGutterDp
        boundDualSpacebars = prefs.dualSpacebars
        boundShowNumberRow = prefs.showNumberRow
        boundMorphState = morph
        boundDeck = session.activeDeck
        boundProfile = session.developerDeck.activeProfile
        boundFnExpanded = session.developerDeck.functionRowExpanded
        boundLocale = session.activeLocale
        boundTheme = session.activeTheme

        val theme = session.activeTheme
        removeAllViews()
        alphaKeyBindings.clear()
        stickyModifierViews.clear()
        spacebarViews.clear()
        shiftKeyView = null
        codeToggleKeyView = null
        backspaceKeyView = null
        floatingCardContainer = null
        floatingHandleLabel = null

        if (winState.activeMode == ImeWindowMode.FLOATING_DRAGGABLE) {
            setBackgroundColor(0x00000000)
            layoutParams = ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT
            )
            val card = LinearLayout(context).apply {
                orientation = LinearLayout.VERTICAL
                background = cardDrawable(theme.backgroundHex, 18, theme.accentKeyHex)
                setPadding(dp(6), dp(4), dp(6), dp(4))
                val cardLp = LayoutParams(dp(330), ViewGroup.LayoutParams.WRAP_CONTENT).apply {
                    gravity = Gravity.TOP or Gravity.START
                    leftMargin = winState.floatingOffsetXPx ?: dp(36)
                    topMargin = winState.floatingOffsetYPx ?: dp(64)
                }
                layoutParams = cardLp
            }
            floatingCardContainer = card
            card.addView(buildSingleQuickRibbon(theme))
            morphInlineContainer = LinearLayout(context).apply {
                orientation = LinearLayout.VERTICAL
                layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
            }
            card.addView(morphInlineContainer)
            card.addView(buildBodyDeck(geom.copy(keyRowHeightDp = 42, splitCenterGapDp = 0), winState, prefs, morph, theme))
            card.addView(buildFloatingDragHandle(theme, winState))
            addView(card)
            refreshDynamicStateInPlace()
            return
        }

        layoutParams = ViewGroup.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT,
            ViewGroup.LayoutParams.WRAP_CONTENT
        )
        setBackgroundColor(theme.backgroundHex)

        val rootCol = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(4), dp(2), dp(4), dp(4))
            layoutParams = LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
        }

        // 1. Single 44dp Gboard-Style Adaptive Quick-Ribbon
        rootCol.addView(buildSingleQuickRibbon(theme))

        // 2. Smooth +52dp In-Place Morph Panel (Auto Enhance / Auto Advance / Staged CLI Preview)
        morphInlineContainer = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
        }
        rootCol.addView(morphInlineContainer)

        // External DeX hardware-keyboard mode collapses strictly to the single ribbon + morph slot!
        if (winState.activeMode == ImeWindowMode.DEX_EXTERNAL_BAR) {
            addView(rootCol)
            refreshDynamicStateInPlace()
            return
        }

        // 3. Optional High-Density Developer / Terminal Quick-Token Sub-Row (zero-telemetry bypass respected)
        val effectiveShowTerminal = showTerminalKeys ?: (prefs.operatingMode == OperatingMode.DEVELOPER_TERMINAL)
        if (effectiveShowTerminal &&
            !session.currentPrivacyAssessment.isRedactedSensitiveField &&
            morph == RibbonMorphState.TYPING_DEFAULT &&
            session.activeDeck == DeckId.CONSUMER
        ) {
            rootCol.addView(buildDeveloperSubRow(theme))
        }

        // 4. Docked Body: Full-Width, Split (80dp gutter), Split+Micro-Spine (16dp buffers), or One-Handed + Side Rail
        val scaledRowHeightDp = (geom.keyRowHeightDp * winState.heightScale).roundToInt().coerceIn(38, 66)
        val effectiveGeom = geom.copy(keyRowHeightDp = scaledRowHeightDp)

        if (winState.activeMode == ImeWindowMode.ONE_HANDED_RIGHT ||
            winState.activeMode == ImeWindowMode.ONE_HANDED_LEFT
        ) {
            val oneHandRow = LinearLayout(context).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
            }
            if (winState.activeMode == ImeWindowMode.ONE_HANDED_RIGHT) {
                oneHandRow.addView(buildOneHandedSideRail(theme))
                oneHandRow.addView(View(context), LinearLayout.LayoutParams(0, 1, 1f))
            }
            val compactDeckHost = LinearLayout(context).apply {
                orientation = LinearLayout.VERTICAL
                layoutParams = LinearLayout.LayoutParams(dp(336), ViewGroup.LayoutParams.WRAP_CONTENT)
            }
            compactDeckHost.addView(
                buildBodyDeck(effectiveGeom.copy(splitCenterGapDp = 0), winState, prefs, morph, theme)
            )
            oneHandRow.addView(compactDeckHost)
            if (winState.activeMode == ImeWindowMode.ONE_HANDED_LEFT) {
                oneHandRow.addView(View(context), LinearLayout.LayoutParams(0, 1, 1f))
                oneHandRow.addView(buildOneHandedSideRail(theme))
            }
            rootCol.addView(oneHandRow)
        } else {
            rootCol.addView(buildBodyDeck(effectiveGeom, winState, prefs, morph, theme))
        }

        addView(rootCol)
        refreshDynamicStateInPlace()
    }

    private var showTerminalKeys: Boolean? = null
    private var quickRibbon: View? = null

    private fun buildSingleQuickRibbon(theme: KeyboardThemeId): View {
        val row = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(44))
            setPadding(dp(4), dp(2), dp(4), dp(2))
        }
        val chipH = dp(34)

        launcherBtn = createPillChip("☷", theme, chipH, bold = true).apply {
            contentDescription = "Open OSIRIS 2-page tool launcher grid"
            setOnClickListener { v ->
                hapticTap(v)
                val next = if (getMorphState() == RibbonMorphState.LAUNCHER_GRID) {
                    RibbonMorphState.TYPING_DEFAULT
                } else {
                    RibbonMorphState.LAUNCHER_GRID
                }
                onMorphStateChange(next)
            }
        }
        row.addView(launcherBtn)

        for ((label, method) in listOf("✨ Enhance" to "fix", "⚡ Advance" to "advance", "🧬 DNA" to "compile_dna")) {
            row.addView(createPillChip(label, theme, chipH, bold = true, accentFill = true).apply {
                setOnClickListener { v -> hapticTap(v); assist.request(method) }
                visibility = if (session.currentPrivacyAssessment.isRedactedSensitiveField) View.GONE else View.VISIBLE
            })
        }

        topStatusPill = createPillChip("@β•α Auto", theme, chipH, bold = true).apply {
            contentDescription = "Cycle OSIRIS AI substrate route"
            setOnClickListener { v ->
                hapticTap(v)
                onCycleSubstrateRoute()
                onProbeDualNodesAsync()
                refreshDynamicStateInPlace()
            }
        }
        row.addView(topStatusPill)

        keyPreviewPill = createPillChip("", theme, chipH, bold = true, accentFill = true).apply {
            visibility = View.GONE
        }
        row.addView(keyPreviewPill)

        val centerScroll = HorizontalScrollView(context).apply {
            isHorizontalScrollBarEnabled = false
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.MATCH_PARENT, 1f)
        }
        centerRibbonStrip = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            layoutParams = ViewGroup.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.MATCH_PARENT)
        }
        centerScroll.addView(centerRibbonStrip)
        row.addView(centerScroll)

        val pasteChip = createPillChip("📋", theme, chipH).apply {
            contentDescription = "Explicit safe clipboard paste"
            setOnClickListener { v ->
                hapticTap(v)
                performExplicitSafePaste(learnToo = getPreferences().explicitClipTrainingEnabled)
                refreshDynamicStateInPlace()
            }
        }
        row.addView(pasteChip)

        undoChip = createPillChip("↶", theme, chipH, bold = true).apply {
            contentDescription = "Undo last AI insert or swipe delete"
            visibility = View.GONE
            setOnClickListener { v ->
                hapticTap(v)
                onUndoTap()
                refreshDynamicStateInPlace()
            }
        }
        row.addView(undoChip)

        micChip = createPillChip("🎤", theme, chipH).apply {
            contentDescription = "Explicit voice dictation"
            setOnClickListener { v ->
                hapticTap(v)
                onToggleVoiceMic()
                refreshDynamicStateInPlace()
            }
        }
        row.addView(micChip)

        enhanceChip = createPillChip("✨", theme, chipH, bold = true).apply {
            contentDescription = "Open inline Auto Enhance bar"
            setOnClickListener { v ->
                hapticTap(v)
                if (getMorphState() == RibbonMorphState.AUTO_ENHANCE_INLINE) {
                    onMorphStateChange(RibbonMorphState.TYPING_DEFAULT)
                } else {
                    onOpenAutoEnhance()
                }
            }
        }
        row.addView(enhanceChip)

        advanceChip = createPillChip("⚡", theme, chipH, bold = true).apply {
            contentDescription = "Open bounded Auto Advance (k<=3)"
            setOnClickListener { v ->
                hapticTap(v)
                if (getMorphState() == RibbonMorphState.AUTO_ADVANCE_INLINE) {
                    onMorphStateChange(RibbonMorphState.TYPING_DEFAULT)
                } else {
                    onOpenAutoAdvance()
                }
            }
        }
        row.addView(advanceChip)

        // One row only: the old route, Enhance and Advance controls stay out of sight.
        for (hidden in listOf(topStatusPill, enhanceChip, advanceChip)) (hidden.parent as ViewGroup).removeView(hidden)

        if (!session.currentPrivacyAssessment.isRedactedSensitiveField) {
            val termActive = showTerminalKeys ?: (getPreferences().operatingMode == OperatingMode.DEVELOPER_TERMINAL)
            row.addView(createPillChip(">_", theme, chipH, bold = true, accentFill = termActive).apply {
                typeface = Typeface.MONOSPACE
                contentDescription = "Toggle high-density POSIX terminal and coding symbol strip"
                setOnClickListener { v ->
                    hapticTap(v)
                    val cur = showTerminalKeys ?: (getPreferences().operatingMode == OperatingMode.DEVELOPER_TERMINAL)
                    showTerminalKeys = !cur
                    boundGeometry?.let { geom -> boundGeometry = null; bindOrUpdate(geom) }
                }
            })
        }

        quickRibbon = row
        return row
    }

    private fun renderCenterRibbonStrip(theme: KeyboardThemeId, privacyBypass: Boolean) {
        centerRibbonStrip.removeAllViews()
        if (privacyBypass) {
            val shield = TextView(context).apply {
                text = "Zero-telemetry sensitive field bypass"
                setTextColor(theme.secondaryTextHex)
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 11.5f)
                setPadding(dp(8), 0, dp(8), 0)
            }
            centerRibbonStrip.addView(shield)
            return
        }

        // 1. OS-mediated InlineSuggestions (Android 17 Screenshot / Autofill chips, zero clipboard polling!)
        for (inlineView in getInlineSuggestionViews()) {
            (inlineView.parent as? ViewGroup)?.removeView(inlineView)
            val host = FrameLayout(context).apply {
                setPadding(dp(2), dp(2), dp(2), dp(2))
                addView(inlineView)
            }
            centerRibbonStrip.addView(host)
        }

        // 2. ABC Offline SYS-024 Claims Lens warning chip while typing outreach/prose
        val liveDraft = session.getCurrentText()
        if (session.activeDeck == DeckId.CONSUMER && liveDraft.isNotBlank()) {
            val claimsScan = ClaimsLensSys024.scanLiveDraft(liveDraft)
            val lensText = claimsScan.ribbonSummaryOrNull()
            if (lensText != null) {
                val warnChip = createPillChip(lensText, theme, dp(30), bold = true).apply {
                    setTextColor(0xFFF5B041.toInt())
                    setOnClickListener { v ->
                        hapticTap(v)
                        onOpenAutoEnhance()
                    }
                }
                centerRibbonStrip.addView(warnChip)
            }
        }

        // 3. Offline Apache-2.0 AOSP + OSIRIS Lexicon Predictions
        for (word in session.currentPredictions(3)) {
            val chip = createPillChip(word, theme, dp(32)).apply {
                setOnClickListener { v ->
                    hapticTap(v)
                    session.acceptPrediction(word)
                    refreshDynamicStateInPlace()
                }
            }
            centerRibbonStrip.addView(chip)
        }

        // 4. Phase E HORUS Intelligence Controls (Task, Research, ISIS, Context, Ask)
        for ((label, action) in listOf(
            "→ Task" to { assist.request("task") },
            "→ Research" to { assist.request("research") },
            "🎙 ISIS" to { assist.launchHorusSurface("isis") },
            "Context" to { assist.request("context") },
            "Ask" to { assist.request("ask") },
        )) {
            centerRibbonStrip.addView(createPillChip(label, theme, dp(30), bold = true).apply {
                setOnClickListener { v -> hapticTap(v); action() }
            })
        }
    }

    private fun renderMorphInlineBar(theme: KeyboardThemeId) {
        morphInlineContainer.removeAllViews()
        // An Ask/Fix result takes the ribbon's place, so the keyboard never grows a second row.
        quickRibbon?.visibility = if (assist.state == null) View.VISIBLE else View.GONE
        assist.state?.let {
            morphInlineContainer.addView(buildAssistRow(theme, it))
            return
        }
        val morph = getMorphState()
        val preview = getMorphPreview()

        when (morph) {
            RibbonMorphState.AUTO_ENHANCE_INLINE -> {
                morphInlineContainer.addView(buildAutoEnhanceInlineView(theme, preview))
                return
            }
            RibbonMorphState.AUTO_ADVANCE_INLINE -> {
                morphInlineContainer.addView(buildAutoAdvanceInlineView(theme, preview))
                return
            }
            else -> Unit
        }

        // Slim fallback card if an engineering slash command was staged via DeckKeySpec.StageCliSlashCommand
        val cliPreview = session.developerDeck.getActivePreview() ?: return
        val row = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            background = cardDrawable(theme.keySurfaceHex, 10, theme.accentKeyHex)
            setPadding(dp(8), dp(4), dp(8), dp(4))
            val lp = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(48))
            lp.setMargins(dp(4), dp(2), dp(4), dp(2))
            layoutParams = lp
        }
        val summary = cliPreview.lastOutputText ?: cliPreview.errorSummary ?: cliPreview.previewIntent.promptBody
        val tv = TextView(context).apply {
            text = "${cliPreview.lifecyclePhase.name}: $summary"
            maxLines = 1
            ellipsize = TextUtils.TruncateAt.END
            setTextColor(theme.primaryTextHex)
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f)
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
        }
        row.addView(tv)
        if (cliPreview.lifecyclePhase == DispatchLifecyclePhase.PREVIEW_STAGED) {
            row.addView(createPillChip("Confirm", theme, dp(28), bold = true, accentFill = true).apply {
                setOnClickListener { v -> hapticTap(v); onConfirmDispatchAsync() }
            })
        }
        if (!cliPreview.lastOutputText.isNullOrBlank()) {
            row.addView(createPillChip("Insert ↵", theme, dp(28), bold = true, accentFill = true).apply {
                setOnClickListener { v ->
                    hapticTap(v)
                    onCommitReviewedResult(cliPreview.lastOutputText)
                    session.developerDeck.dismissPreview()
                    refreshDynamicStateInPlace()
                }
            })
        }
        row.addView(createPillChip("✕", theme, dp(28)).apply {
            setOnClickListener { v ->
                hapticTap(v)
                onCancelDispatchAsync()
                session.developerDeck.dismissPreview()
                refreshDynamicStateInPlace()
            }
        })
        morphInlineContainer.addView(row)
    }

    private fun buildAutoEnhanceInlineView(theme: KeyboardThemeId, preview: MorphPreviewState): View {
        val box = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            background = cardDrawable(theme.keySurfaceHex, 10, theme.accentKeyHex)
            setPadding(dp(8), dp(4), dp(8), dp(5))
            val lp = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
            lp.setMargins(dp(4), dp(2), dp(4), dp(3))
            layoutParams = lp
        }

        val topRow = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        topRow.addView(createPillChip("←", theme, dp(28)).apply {
            setOnClickListener { v -> hapticTap(v); onMorphStateChange(RibbonMorphState.TYPING_DEFAULT) }
        })

        val scopeLabel = when (preview.activeScope) {
            ContextScope.PROMPT_TO_DRAFT -> "Prompt"
            ContextScope.SELECTED_SPAN -> "Selection"
            ContextScope.FULL_FIELD -> "Full Draft"
        }
        topRow.addView(createPillChip(
            if (preview.canToggleScope) "$scopeLabel ⇄" else scopeLabel,
            theme,
            dp(28),
            bold = true,
            accentFill = true
        ).apply {
            isEnabled = preview.canToggleScope
            setOnClickListener { v -> hapticTap(v); onToggleEnhanceScope() }
        })

        val presetScroll = HorizontalScrollView(context).apply {
            isHorizontalScrollBarEnabled = false
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
        }
        val presetRow = LinearLayout(context).apply { orientation = LinearLayout.HORIZONTAL }
        for (preset in EnhancePreset.entries) {
            val active = preview.activePreset == preset
            presetRow.addView(createPillChip(preset.label, theme, dp(28), bold = active, accentFill = active).apply {
                setOnClickListener { v ->
                    hapticTap(v)
                    onSelectPreset(preset)
                    onRunEnhanceRequest(preview.draftInstruction, preview.activeScope, preset)
                }
            })
        }
        presetScroll.addView(presetRow)
        topRow.addView(presetScroll)

        if (preview.previewText.isNotBlank() && !preview.isStreaming) {
            topRow.addView(createPillChip("Insert ↵", theme, dp(28), bold = true, accentFill = true).apply {
                setOnClickListener { v -> hapticTap(v); onCommitReviewedResult(preview.previewText) }
            })
        }
        box.addView(topRow)

        if (preview.activeScope == ContextScope.PROMPT_TO_DRAFT && preview.previewText.isBlank() && !preview.isStreaming) {
            val promptRow = LinearLayout(context).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                setPadding(dp(2), dp(3), dp(2), 0)
            }
            val edit = EditText(context).apply {
                hint = "What do you want to write?"
                setText(preview.draftInstruction)
                setSelection(text.length)
                isSingleLine = true
                background = null
                setTextColor(theme.primaryTextHex)
                setHintTextColor(theme.secondaryTextHex)
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f)
                layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
                addTextChangedListener(object : TextWatcher {
                    override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) = Unit
                    override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) = Unit
                    override fun afterTextChanged(s: Editable?) {
                        onDraftInstructionChanged(s?.toString().orEmpty())
                    }
                })
            }
            promptRow.addView(edit)
            promptRow.addView(createPillChip("Draft →", theme, dp(26), bold = true, accentFill = true).apply {
                setOnClickListener { v ->
                    hapticTap(v)
                    onRunEnhanceRequest(edit.text?.toString().orEmpty(), preview.activeScope, preview.activePreset)
                }
            })
            box.addView(promptRow)
        } else {
            val statusLine = when {
                preview.isStreaming -> "Synthesizing grounded draft (${preview.routedSubstrateBadge.ifEmpty { "broker" }})…"
                preview.previewText.isNotBlank() -> preview.previewText
                preview.statusHint.isNotBlank() -> preview.statusHint
                else -> "Tap a preset above to preview reviewed text (never auto-submits)"
            }
            val prefix = when {
                preview.isStreaming -> "⏳ "
                preview.previewText.isBlank() -> "⚠ "
                preview.sys024Clean -> "✓ "
                else -> "⚠ Grounded (${preview.droppedClaims.size} claim(s) dropped): "
            }
            box.addView(TextView(context).apply {
                text = "$prefix$statusLine"
                maxLines = 2
                ellipsize = TextUtils.TruncateAt.END
                setTextColor(
                    if (preview.sys024Clean && preview.previewText.isNotBlank()) theme.primaryTextHex else 0xFFF5B041.toInt()
                )
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f)
                setPadding(dp(4), dp(3), dp(4), 0)
            })
            val metaParts = mutableListOf<String>()
            if (preview.provenanceBadge.isNotBlank()) metaParts += preview.provenanceBadge
            if (preview.receiptSha256Short.isNotBlank()) metaParts += "rcpt:${preview.receiptSha256Short}"
            if (preview.droppedClaims.isNotEmpty()) {
                metaParts += "dropped: ${preview.droppedClaims.first().take(48)}"
            }
            preview.warningBanner?.takeIf { it.isNotBlank() }?.let { metaParts += it }
            if (metaParts.isNotEmpty()) {
                box.addView(TextView(context).apply {
                    text = metaParts.joinToString(" · ")
                    maxLines = 1
                    ellipsize = TextUtils.TruncateAt.END
                    setTextColor(theme.secondaryTextHex)
                    setTextSize(TypedValue.COMPLEX_UNIT_SP, 10.5f)
                    setPadding(dp(4), dp(1), dp(4), 0)
                })
            }
        }
        return box
    }

    private fun buildAutoAdvanceInlineView(theme: KeyboardThemeId, preview: MorphPreviewState): View {
        val row = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            background = cardDrawable(theme.keySurfaceHex, 10, theme.accentKeyHex)
            setPadding(dp(8), dp(4), dp(8), dp(4))
            val lp = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(50))
            lp.setMargins(dp(4), dp(2), dp(4), dp(3))
            layoutParams = lp
        }
        row.addView(createPillChip("←", theme, dp(28)).apply {
            setOnClickListener { v -> hapticTap(v); onMorphStateChange(RibbonMorphState.TYPING_DEFAULT) }
        })

        val stepScroll = HorizontalScrollView(context).apply {
            isHorizontalScrollBarEnabled = false
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
        }
        val stepStrip = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        if (preview.advanceSteps.isEmpty() && preview.isStreaming) {
            stepStrip.addView(createPillChip("1/3 CapabilityGapAnalyzer…", theme, dp(26)))
        }
        for (step in preview.advanceSteps.take(3)) {
            val ok = step.disposition == BrokerGapDisposition.READY
            val label = if (ok) "${step.index}/3 ${step.label} ✓" else "${step.index}/3 ${step.disposition.name}"
            stepStrip.addView(createPillChip(label, theme, dp(26), bold = ok, accentFill = false).apply {
                setTextColor(if (ok) theme.accentKeyHex else 0xFFF5B041.toInt())
            })
        }
        if (preview.actionFingerprintShort.isNotEmpty()) {
            stepStrip.addView(TextView(context).apply {
                text = " fp:${preview.actionFingerprintShort} • ${preview.remainingSeconds}s "
                setTextColor(theme.secondaryTextHex)
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 11f)
            })
        }
        stepScroll.addView(stepStrip)
        row.addView(stepScroll)

        val halted = preview.advanceSteps.any { it.disposition != BrokerGapDisposition.READY }
        if (!halted && preview.previewText.isNotBlank() && !preview.isStreaming) {
            row.addView(createPillChip("Stage ↵", theme, dp(28), bold = true, accentFill = true).apply {
                setOnClickListener { v -> hapticTap(v); onCommitReviewedResult(preview.previewText) }
            })
        }
        return row
    }

    private fun buildAssistRow(theme: KeyboardThemeId, state: HorusAssist.State): View {
        val row = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(6), dp(2), dp(6), dp(2))
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(48))
        }
        val scroll = ScrollView(context).apply {
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.MATCH_PARENT, 1f)
        }
        val header = if (state.iteration > 1) "[Pass ${state.iteration}] " else ""
        scroll.addView(TextView(context).apply {
            text = state.text?.let { "$header$it" } ?: state.error ?: "HORUS (${state.method})…"
            setTextColor(if (state.error != null) theme.secondaryTextHex else theme.primaryTextHex)
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f)
        })
        row.addView(scroll)
        if (state.text != null) {
            if (state.method == "fix" || state.method == "advance" || state.method == "research" || state.method == "compile_dna") {
                if (state.method == "compile_dna") {
                    row.addView(createPillChip("Lab", theme, dp(32), bold = true).apply {
                        contentDescription = "Open compiled circuit in HORUS Research Lab"
                        setOnClickListener { v -> hapticTap(v); assist.launchHorusSurface("research"); assist.dismiss() }
                    })
                } else {
                    row.addView(createPillChip("↻", theme, dp(32), bold = true).apply {
                        contentDescription = "Recursively advance proposal"
                        setOnClickListener { v -> hapticTap(v); assist.advanceAgain() }
                    })
                }
                row.addView(createPillChip("→Task", theme, dp(32), bold = true).apply {
                    contentDescription = "Promote to HORUS engineering mission"
                    setOnClickListener { v -> hapticTap(v); assist.promotePreviewToTask() }
                })
            }
            if (state.missionId != null) {
                row.addView(createPillChip("Open", theme, dp(32), bold = true, accentFill = true).apply {
                    setOnClickListener { v -> hapticTap(v); assist.launchHorusSurface("developer"); assist.dismiss() }
                })
            } else {
                val label = if (state.replacesSource) "Replace" else "Insert"
                row.addView(createPillChip(label, theme, dp(32), bold = true, accentFill = true).apply {
                    setOnClickListener { v -> hapticTap(v); assist.insert() }
                })
            }
        }
        row.addView(createPillChip("✕", theme, dp(32)).apply {
            setOnClickListener { v -> hapticTap(v); assist.dismiss() }
        })
        return row
    }

    private fun buildDeveloperSubRow(theme: KeyboardThemeId): View {
        val scroll = HorizontalScrollView(context).apply { isHorizontalScrollBarEnabled = false }
        val row = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(3), dp(2), dp(3), dp(3))
        }
        val tokens: List<Pair<String, () -> Unit>> = listOf(
            "ESC" to { session.handleDeckKey(DeckKeySpec.HardwareKeyChord("ESC", KeyEvent.KEYCODE_ESCAPE)); Unit },
            "CTRL" to { session.toggleStickyModifier(ModifierKind.CTRL) },
            "ALT" to { session.toggleStickyModifier(ModifierKind.ALT) },
            "TAB" to { session.handleDeckKey(DeckKeySpec.HardwareKeyChord("TAB", KeyEvent.KEYCODE_TAB)); Unit },
            "|" to { session.commitLiteralToken(" | ", 1) },
            "&&" to { session.commitLiteralToken(" && ", 1) },
            "||" to { session.commitLiteralToken(" || ", 1) },
            "--" to { session.commitLiteralToken("--", 1) },
            "2>&1" to { session.commitLiteralToken(" 2>&1", 1) },
            "./" to { session.commitLiteralToken("./", 1) },
            "~/" to { session.commitLiteralToken("~/", 1) },
            "->" to { session.commitLiteralToken("->", 1) },
            "::}{::" to { session.commitLiteralToken("::}{::", 1) },
            "◀" to { onScrubSelectionTrackpad(-1, session.isShiftLatched || session.isCapsLock) },
            "▶" to { onScrubSelectionTrackpad(1, session.isShiftLatched || session.isCapsLock) },
            "▲" to { session.handleDeckKey(DeckKeySpec.HardwareKeyChord("UP", KeyEvent.KEYCODE_DPAD_UP)); Unit },
            "▼" to { session.handleDeckKey(DeckKeySpec.HardwareKeyChord("DOWN", KeyEvent.KEYCODE_DPAD_DOWN)); Unit }
        )
        for ((label, action) in tokens) {
            val isSticky = label == "CTRL" || label == "ALT"
            val chip = TextView(context).apply {
                text = label
                gravity = Gravity.CENTER
                includeFontPadding = false
                typeface = Typeface.create(Typeface.MONOSPACE, if (isSticky) Typeface.BOLD else Typeface.NORMAL)
                setTextColor(if (isSticky) theme.accentKeyHex else theme.primaryTextHex)
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f)
                background = keycapDrawable(theme, theme.keySurfaceHex, 8)
                setPadding(dp(10), 0, dp(10), 0)
                val lp = LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, dp(32))
                lp.setMargins(dp(2), dp(1), dp(2), dp(1))
                layoutParams = lp
                setOnClickListener { v ->
                    hapticTap(v)
                    action()
                    showEphemeralKeyPreview(label)
                    refreshDynamicStateInPlace()
                }
            }
            if (label == "CTRL") stickyModifierViews[ModifierKind.CTRL] = chip
            if (label == "ALT") stickyModifierViews[ModifierKind.ALT] = chip
            row.addView(chip)
        }
        scroll.addView(row)
        return scroll
    }

    private fun buildBodyDeck(
        geom: KeyboardGeometrySpec,
        winState: ImeWindowUiState,
        prefs: KeyboardPreferencesSnapshot,
        morph: RibbonMorphState,
        theme: KeyboardThemeId
    ): View {
        return when (morph) {
            RibbonMorphState.LAUNCHER_GRID -> buildPaginatedLauncherGrid(winState, theme)
            RibbonMorphState.TEXT_EDITING_DECK -> buildTextEditingCursorDeck(geom, theme)
            else -> {
                val container = LinearLayout(context).apply {
                    orientation = LinearLayout.VERTICAL
                    layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
                }
                val isSplit = (winState.activeMode == ImeWindowMode.DOCKED_SPLIT ||
                    winState.activeMode == ImeWindowMode.DOCKED_SPLIT_SPINE) &&
                    winState.activeMode != ImeWindowMode.FLOATING_DRAGGABLE &&
                    winState.activeMode != ImeWindowMode.ONE_HANDED_LEFT &&
                    winState.activeMode != ImeWindowMode.ONE_HANDED_RIGHT
                val showMicroSpine = winState.activeMode == ImeWindowMode.DOCKED_SPLIT_SPINE

                if (session.activeDeck == DeckId.CONSUMER) {
                    buildConsumerGrid(container, geom, theme, isSplit, showMicroSpine, winState.splitGutterDp, prefs.showNumberRow)
                } else {
                    buildEngineeringGrid(container, geom, theme)
                }
                container.addView(buildBottomBar(geom, theme, isSplit, showMicroSpine, winState.splitGutterDp, prefs))
                container
            }
        }
    }

    private fun buildPaginatedLauncherGrid(winState: ImeWindowUiState, theme: KeyboardThemeId): View {
        val grid = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(8), dp(8), dp(8), dp(8))
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(216))
        }

        fun tileRow(items: List<Pair<String, () -> Unit>>): LinearLayout {
            val r = LinearLayout(context).apply {
                orientation = LinearLayout.HORIZONTAL
                layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f)
            }
            for ((label, action) in items) {
                val btn = TextView(context).apply {
                    text = label
                    gravity = Gravity.CENTER
                    maxLines = 1
                    ellipsize = TextUtils.TruncateAt.END
                    setTextColor(theme.primaryTextHex)
                    setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f)
                    setTypeface(typeface, Typeface.BOLD)
                    background = cardDrawable(theme.keySurfaceHex, 16, subtleBorder(theme))
                    val lp = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.MATCH_PARENT, 1f)
                    lp.setMargins(dp(4), dp(4), dp(4), dp(4))
                    layoutParams = lp
                    setOnClickListener { v ->
                        hapticTap(v)
                        action()
                    }
                }
                r.addView(btn)
            }
            return r
        }

        if (launcherPage == 0) {
            grid.addView(
                tileRow(
                    listOf(
                        "⟨I⟩ Text Edit" to { onMorphStateChange(RibbonMorphState.TEXT_EDITING_DECK) },
                        "◨ One-Handed" to {
                            onSelectWindowMode(ImeWindowMode.ONE_HANDED_RIGHT)
                            onMorphStateChange(RibbonMorphState.TYPING_DEFAULT)
                        },
                        "❐ Floating" to {
                            onSelectWindowMode(ImeWindowMode.FLOATING_DRAGGABLE)
                            onMorphStateChange(RibbonMorphState.TYPING_DEFAULT)
                        }
                    )
                )
            )
            val spineLabel = if (winState.activeMode == ImeWindowMode.DOCKED_SPLIT_SPINE) "⊞ Clean Split" else "⊞ Split+Spine"
            grid.addView(
                tileRow(
                    listOf(
                        spineLabel to {
                            onToggleSplitSpine()
                            onMorphStateChange(RibbonMorphState.TYPING_DEFAULT)
                        },
                        "▭ Full Standard" to {
                            onSelectWindowMode(ImeWindowMode.DOCKED_STANDARD)
                            onMorphStateChange(RibbonMorphState.TYPING_DEFAULT)
                        },
                        "⚙ Settings" to {
                            onMorphStateChange(RibbonMorphState.TYPING_DEFAULT)
                            onOpenSettingsActivity()
                        }
                    )
                )
            )
        } else {
            grid.addView(
                tileRow(
                    listOf(
                        "${'$'}_ Terminal" to {
                            session.selectDeck(DeckId.TERMINAL)
                            onMorphStateChange(RibbonMorphState.TYPING_DEFAULT)
                        },
                        "⚛ OpenQASM 3" to {
                            session.selectDeck(DeckId.QUANTUM)
                            onMorphStateChange(RibbonMorphState.TYPING_DEFAULT)
                        },
                        "🧬 dna::}{::lang" to {
                            session.selectDeck(DeckId.DNALANG)
                            onMorphStateChange(RibbonMorphState.TYPING_DEFAULT)
                        }
                    )
                )
            )
            grid.addView(
                tileRow(
                    listOf(
                        "{ } Code / Ops" to {
                            val next = when (session.activeDeck) {
                                DeckId.PROGRAMMING -> DeckId.AGENT
                                DeckId.AGENT -> DeckId.DEVOPS
                                else -> DeckId.PROGRAMMING
                            }
                            session.selectDeck(next)
                            onMorphStateChange(RibbonMorphState.TYPING_DEFAULT)
                        },
                        "🧠 Learn Clip" to {
                            triggerExplicitClipboardTraining()
                            onMorphStateChange(RibbonMorphState.TYPING_DEFAULT)
                        },
                        "🌐 ${session.activeLocale.displayLabel} / ◐" to {
                            val locales = KeyboardLocaleSubtype.entries
                            session.selectLocale(locales[(locales.indexOf(session.activeLocale) + 1) % locales.size])
                            onRequestStructureRebuild()
                        }
                    )
                )
            )
        }

        val footer = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(34))
        }
        val p1Dot = createPillChip("• 1 Ergonomics", theme, dp(28), bold = launcherPage == 0, accentFill = launcherPage == 0).apply {
            setOnClickListener { v ->
                hapticTap(v)
                launcherPage = 0
                onRequestStructureRebuild()
            }
        }
        val p2Dot = createPillChip("• 2 OSIRIS Decks", theme, dp(28), bold = launcherPage == 1, accentFill = launcherPage == 1).apply {
            setOnClickListener { v ->
                hapticTap(v)
                launcherPage = 1
                onRequestStructureRebuild()
            }
        }
        val abcBtn = createPillChip("ABC Keys", theme, dp(28)).apply {
            setOnClickListener { v ->
                hapticTap(v)
                session.selectDeck(DeckId.CONSUMER)
                onMorphStateChange(RibbonMorphState.TYPING_DEFAULT)
            }
        }
        footer.addView(p1Dot)
        footer.addView(p2Dot)
        footer.addView(abcBtn)
        grid.addView(footer)
        return grid
    }

    private fun buildTextEditingCursorDeck(geom: KeyboardGeometrySpec, theme: KeyboardThemeId): View {
        val root = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            setPadding(dp(6), dp(6), dp(6), dp(6))
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(geom.keyRowHeightDp * 4))
        }

        fun keyBtn(label: String, active: Boolean = false, onClick: () -> Unit): TextView =
            TextView(context).apply {
                text = label
                gravity = Gravity.CENTER
                setTextColor(if (active) theme.backgroundHex else theme.primaryTextHex)
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 13f)
                setTypeface(typeface, Typeface.BOLD)
                background = cardDrawable(if (active) theme.accentKeyHex else theme.keySurfaceHex, 10, subtleBorder(theme))
                val lp = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.MATCH_PARENT, 1f)
                lp.setMargins(dp(3), dp(3), dp(3), dp(3))
                layoutParams = lp
                setOnClickListener { v -> hapticTap(v); onClick() }
            }

        val leftDpad = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.MATCH_PARENT, 1.45f)
        }
        val metaProvider = { if (selectLatchedInTextEdit) KeyEvent.META_SHIFT_ON else 0 }

        val r1 = LinearLayout(context).apply { orientation = LinearLayout.HORIZONTAL; layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f) }
        r1.addView(keyBtn("⇤ Home") { session.handleDeckKey(DeckKeySpec.HardwareKeyChord("HOME", KeyEvent.KEYCODE_MOVE_HOME, shift = selectLatchedInTextEdit)) })
        r1.addView(keyBtn("▲") { session.handleDeckKey(DeckKeySpec.HardwareKeyChord("UP", KeyEvent.KEYCODE_DPAD_UP, shift = selectLatchedInTextEdit)) })
        r1.addView(keyBtn("End ⇥") { session.handleDeckKey(DeckKeySpec.HardwareKeyChord("END", KeyEvent.KEYCODE_MOVE_END, shift = selectLatchedInTextEdit)) })
        leftDpad.addView(r1)

        val r2 = LinearLayout(context).apply { orientation = LinearLayout.HORIZONTAL; layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f) }
        r2.addView(keyBtn("◀") { onScrubSelectionTrackpad(-1, metaProvider() != 0) })
        r2.addView(keyBtn("Select", active = selectLatchedInTextEdit) {
            selectLatchedInTextEdit = !selectLatchedInTextEdit
            onRequestStructureRebuild()
        })
        r2.addView(keyBtn("▶") { onScrubSelectionTrackpad(1, metaProvider() != 0) })
        leftDpad.addView(r2)

        val r3 = LinearLayout(context).apply { orientation = LinearLayout.HORIZONTAL; layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f) }
        r3.addView(keyBtn("← Keys") { onMorphStateChange(RibbonMorphState.TYPING_DEFAULT) })
        r3.addView(keyBtn("▼") { session.handleDeckKey(DeckKeySpec.HardwareKeyChord("DOWN", KeyEvent.KEYCODE_DPAD_DOWN, shift = selectLatchedInTextEdit)) })
        r3.addView(keyBtn("⌫") { session.deleteSurroundingText(1, 0) })
        leftDpad.addView(r3)

        val rightClip = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.MATCH_PARENT, 1f)
        }
        val c1 = LinearLayout(context).apply { orientation = LinearLayout.HORIZONTAL; layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f) }
        c1.addView(keyBtn("Select All") { onPerformContextMenuAction(android.R.id.selectAll) })
        rightClip.addView(c1)

        val c2 = LinearLayout(context).apply { orientation = LinearLayout.HORIZONTAL; layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f) }
        c2.addView(keyBtn("Cut") { onPerformContextMenuAction(android.R.id.cut); selectLatchedInTextEdit = false })
        c2.addView(keyBtn("Copy") { onPerformContextMenuAction(android.R.id.copy); selectLatchedInTextEdit = false })
        rightClip.addView(c2)

        val c3 = LinearLayout(context).apply { orientation = LinearLayout.HORIZONTAL; layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f) }
        c3.addView(keyBtn("Paste") { performExplicitSafePaste(learnToo = getPreferences().explicitClipTrainingEnabled); selectLatchedInTextEdit = false })
        rightClip.addView(c3)

        root.addView(leftDpad)
        root.addView(rightClip)
        return root
    }

    private fun buildOneHandedSideRail(theme: KeyboardThemeId): View {
        val rail = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER
            setPadding(dp(4), dp(8), dp(4), dp(8))
            layoutParams = LinearLayout.LayoutParams(dp(52), ViewGroup.LayoutParams.MATCH_PARENT)
        }
        listOf(
            "⤢" to ("Expand to full keyboard" to onExitSpecialWindowMode),
            "⇄" to ("Flip one-handed side" to onFlipOneHandedSide),
            "❐" to ("Float keyboard card" to { onSelectWindowMode(ImeWindowMode.FLOATING_DRAGGABLE) })
        ).forEach { (icon, pair) ->
            val btn = createPillChip(icon, theme, dp(40), bold = true).apply {
                contentDescription = pair.first
                val lp = LinearLayout.LayoutParams(dp(42), dp(42))
                lp.setMargins(0, dp(6), 0, dp(6))
                layoutParams = lp
                setOnClickListener { v -> hapticTap(v); pair.second() }
            }
            rail.addView(btn)
        }
        return rail
    }

    private fun buildFloatingDragHandle(theme: KeyboardThemeId, winState: ImeWindowUiState): View {
        var lastRawX = 0f
        var lastRawY = 0f
        val bar = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER
            background = cardDrawable(theme.keySurfaceHex, 10, subtleBorder(theme))
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(26)).apply {
                topMargin = dp(3)
            }
            setOnTouchListener { v, ev ->
                when (ev.actionMasked) {
                    MotionEvent.ACTION_DOWN -> {
                        hapticTap(v)
                        lastRawX = ev.rawX
                        lastRawY = ev.rawY
                        true
                    }
                    MotionEvent.ACTION_MOVE -> {
                        val dx = ev.rawX - lastRawX
                        val dy = ev.rawY - lastRawY
                        lastRawX = ev.rawX
                        lastRawY = ev.rawY
                        onFloatingDragDelta(dx, dy)
                        true
                    }
                    MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                        onFloatingDragEnd()
                        true
                    }
                    else -> false
                }
            }
        }
        val lbl = TextView(context).apply {
            text = if (winState.isInDockSnapZone) "Release to dock keyboard" else "═══"
            setTextColor(if (winState.isInDockSnapZone) theme.accentKeyHex else theme.secondaryTextHex)
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 11f)
        }
        floatingHandleLabel = lbl
        bar.addView(lbl)
        return bar
    }

    private fun buildConsumerGrid(
        parent: LinearLayout,
        geom: KeyboardGeometrySpec,
        theme: KeyboardThemeId,
        isSplit: Boolean,
        showMicroSpine: Boolean,
        splitGutterDp: Int,
        showNumberRow: Boolean
    ) {
        val numberRow = listOf("1", "2", "3", "4", "5", "6", "7", "8", "9", "0")
        val numberAltSymbols = mapOf(
            "1" to "!", "2" to "@", "3" to "#", "4" to "$", "5" to "%",
            "6" to "^", "7" to "&", "8" to "*", "9" to "(", "0" to ")"
        )

        if (showNumberRow) {
            parent.addView(
                buildSplitAwareKeyRow(
                    chars = numberRow,
                    geom = geom.copy(keyRowHeightDp = (geom.keyRowHeightDp * 0.88f).roundToInt().coerceAtLeast(36)),
                    theme = theme,
                    rowIndex = 0,
                    isAlphaRow = false,
                    isSplit = isSplit,
                    showMicroSpine = showMicroSpine,
                    splitGutterDp = splitGutterDp,
                    glideGrid = null,
                    altLookup = { ch -> numberAltSymbols[ch] }
                )
            )
        }

        val glideGrid = GlideAlphaGridLayout(
            context = context,
            accentColorHex = theme.accentKeyHex,
            canGlideProvider = {
                session.activeDeck == DeckId.CONSUMER &&
                    !session.currentPrivacyAssessment.isRedactedSensitiveField &&
                    session.currentPrivacyAssessment.predictionsEnabled
            },
            onGlideCompleted = { trail, centers ->
                val word = session.handleGlideTrail(trail, centers)
                if (word != null) {
                    showEphemeralKeyPreview("↝ $word")
                    refreshDynamicStateInPlace()
                }
            }
        )

        for ((idx, rowChars) in session.activeLocale.alphaRows.withIndex()) {
            glideGrid.addView(
                buildSplitAwareKeyRow(
                    chars = rowChars,
                    geom = geom,
                    theme = theme,
                    rowIndex = idx + 1,
                    isAlphaRow = true,
                    isSplit = isSplit,
                    showMicroSpine = showMicroSpine,
                    splitGutterDp = splitGutterDp,
                    glideGrid = glideGrid,
                    altLookup = { ch -> session.activeLocale.longPressAlternates[ch]?.firstOrNull() }
                )
            )
        }
        parent.addView(glideGrid)
    }

    /**
     * Enforces either an unobstructed `splitGutterDp` (80dp default) thumb canyon OR
     * a recessed 56dp micro-spine flanked by 16dp touch dead-zones on both sides.
     */
    private fun buildSplitAwareKeyRow(
        chars: List<String>,
        geom: KeyboardGeometrySpec,
        theme: KeyboardThemeId,
        rowIndex: Int,
        isAlphaRow: Boolean,
        isSplit: Boolean,
        showMicroSpine: Boolean,
        splitGutterDp: Int,
        glideGrid: GlideAlphaGridLayout?,
        altLookup: (String) -> String?
    ): LinearLayout {
        val rowLayout = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            if (!isSplit && chars.size == 9) {
                setPadding(dp(12), 0, dp(12), 0)
            } else if (!isSplit && chars.size <= 7) {
                setPadding(dp(24), 0, dp(24), 0)
            }
        }
        val rowHeightPx = dp(geom.keyRowHeightDp)
        val repeatCenter = isSplit && getPreferences().repeatSplitCenterKeys
        val sequenceToRender: List<String?> = if (isSplit) {
            val (leftHalf, rightHalf) = SplitRowPartitioner.partition(
                chars = chars,
                isAlphaRow = isAlphaRow,
                repeatCenterKeys = repeatCenter
            )
            buildList {
                addAll(leftHalf)
                add(null) // null marker denotes the split thumb canyon / micro-spine
                addAll(rightHalf)
            }
        } else {
            chars
        }

        for (tokenOrNull in sequenceToRender) {
            if (tokenOrNull == null) {
                rowLayout.addView(buildSplitCenterGapOrMicroSpine(rowIndex, rowHeightPx, showMicroSpine, splitGutterDp, theme))
                continue
            }
            val ch = tokenOrNull
            val displayChar = if (isAlphaRow && (session.isShiftLatched || session.isCapsLock)) ch.uppercase() else ch
            val altHint = altLookup(ch)
            val keyView = TextView(context).apply {
                text = displayChar
                gravity = Gravity.CENTER
                includeFontPadding = false
                setTextColor(theme.primaryTextHex)
                setTextSize(TypedValue.COMPLEX_UNIT_SP, if (isAlphaRow) 17.5f else 15f)
                background = keycapDrawable(theme, theme.keySurfaceHex, 8)
                contentDescription = AccessibilityKeyDescriber.describeKey(displayChar)
                val lp = LinearLayout.LayoutParams(0, rowHeightPx, 1f)
                lp.setMargins(dp(2), dp(2), dp(2), dp(2))
                layoutParams = lp

                setOnTouchListener { view, ev ->
                    when (ev.actionMasked) {
                        MotionEvent.ACTION_DOWN -> {
                            hapticTap(view)
                            view.background = keycapDrawable(theme, theme.accentKeyHex, 8, pressed = true)
                            setTextColor(theme.backgroundHex)
                            val shown = if (session.isShiftLatched || session.isCapsLock) ch.uppercase() else ch
                            showEphemeralKeyPreview(if (altHint != null) "$shown · $altHint" else shown)
                        }
                        MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                            view.background = keycapDrawable(theme, theme.keySurfaceHex, 8)
                            setTextColor(theme.primaryTextHex)
                        }
                    }
                    false
                }

                setOnClickListener {
                    if (isAlphaRow) {
                        session.handleConsumerCharacterKey(ch)
                    } else {
                        session.commitLiteralToken(ch, 1)
                    }
                    refreshDynamicStateInPlace()
                }

                setOnLongClickListener { view ->
                    if (altHint != null) {
                        hapticTap(view)
                        val casedAlt = if (isAlphaRow && (session.isShiftLatched || session.isCapsLock)) {
                            altHint.uppercase()
                        } else {
                            altHint
                        }
                        session.commitLiteralToken(casedAlt, 1)
                        showEphemeralKeyPreview(casedAlt)
                        refreshDynamicStateInPlace()
                        true
                    } else {
                        false
                    }
                }
            }

            if (isAlphaRow) {
                alphaKeyBindings.add(ch to keyView)
                glideGrid?.registeredKeys?.add(GlideAlphaGridLayout.RegisteredAlphaKey(ch, keyView))
            }
            rowLayout.addView(keyView)
        }
        return rowLayout
    }

    private fun buildSplitCenterGapOrMicroSpine(
        rowIndex: Int,
        rowHeightPx: Int,
        showMicroSpine: Boolean,
        splitGutterDp: Int,
        theme: KeyboardThemeId
    ): View {
        if (!showMicroSpine) {
            // True unobstructed 80dp split thumb canyon (clickable = true absorbs stray crease taps cleanly)
            return View(context).apply {
                isClickable = true
                isFocusable = false
                layoutParams = LinearLayout.LayoutParams(dp(splitGutterDp), rowHeightPx)
            }
        }

        // 16dp thumb dead-zones flanking recessed 56dp micro-spine
        val container = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            layoutParams = LinearLayout.LayoutParams(dp(88), rowHeightPx)
        }
        container.addView(View(context).apply {
            isClickable = true
            layoutParams = LinearLayout.LayoutParams(dp(16), rowHeightPx)
        })

        val spineCell = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER
            layoutParams = LinearLayout.LayoutParams(dp(56), rowHeightPx - dp(6))
        }

        fun spinePill(label: String, onClick: () -> Unit): TextView = TextView(context).apply {
            text = label
            gravity = Gravity.CENTER
            typeface = Typeface.MONOSPACE
            setTextColor(theme.secondaryTextHex)
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 11f)
            background = cardDrawable(theme.backgroundHex, 10, subtleBorder(theme))
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.MATCH_PARENT, 1f).apply {
                setMargins(dp(1), 0, dp(1), 0)
            }
            setOnClickListener { v -> hapticTap(v); onClick(); refreshDynamicStateInPlace() }
        }

        when (rowIndex) {
            0 -> spineCell.addView(spinePill("Tab") {
                session.handleDeckKey(DeckKeySpec.HardwareKeyChord("TAB", KeyEvent.KEYCODE_TAB))
            })
            1 -> {
                val ctrlBtn = spinePill("Ctrl") { session.toggleStickyModifier(ModifierKind.CTRL) }
                stickyModifierViews[ModifierKind.CTRL] = ctrlBtn
                spineCell.addView(ctrlBtn)
            }
            2 -> {
                spineCell.addView(spinePill("▲") {
                    session.handleDeckKey(DeckKeySpec.HardwareKeyChord("↑", KeyEvent.KEYCODE_DPAD_UP))
                })
                spineCell.addView(spinePill("▼") {
                    session.handleDeckKey(DeckKeySpec.HardwareKeyChord("↓", KeyEvent.KEYCODE_DPAD_DOWN))
                })
            }
            3 -> {
                spineCell.addView(spinePill("◀") { onScrubSelectionTrackpad(-1, session.isShiftLatched || session.isCapsLock) })
                spineCell.addView(spinePill("▶") { onScrubSelectionTrackpad(1, session.isShiftLatched || session.isCapsLock) })
            }
            else -> spineCell.addView(spinePill("::}{") { session.commitLiteralToken("::}{::", 1) })
        }

        container.addView(spineCell)
        container.addView(View(context).apply {
            isClickable = true
            layoutParams = LinearLayout.LayoutParams(dp(16), rowHeightPx)
        })
        return container
    }

    private fun buildLayerSovereignAccessoryStrip(parent: LinearLayout, theme: KeyboardThemeId) {
        val privacyBypass = session.currentPrivacyAssessment.isRedactedSensitiveField
        val scroll = HorizontalScrollView(context).apply { isHorizontalScrollBarEnabled = false }
        val strip = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(4), dp(2), dp(4), dp(2))
        }
        val health = getRouteHealthSnapshot()

        when (session.activeDeck) {
            DeckId.TERMINAL -> {
                for (cmd in TermReplCommandPalette.COMMANDS) {
                    strip.addView(createPillChip(cmd.chipLabel, theme, dp(28), bold = true).apply {
                        typeface = Typeface.MONOSPACE
                        contentDescription = cmd.summary
                        setOnClickListener { v ->
                            hapticTap(v)
                            session.commitLiteralToken(cmd.literalInsert, 1)
                            refreshDynamicStateInPlace()
                        }
                    })
                }
                strip.addView(createPillChip("Hide Termux Extra-Keys", theme, dp(28)).apply {
                    setOnClickListener { v ->
                        hapticTap(v)
                        session.commitLiteralToken(TermReplCommandPalette.TERMUX_EXTRA_KEYS_HINT, 1)
                        refreshDynamicStateInPlace()
                    }
                })
            }

            DeckId.PROGRAMMING -> {
                val inferred = activeCodeEscapeContext ?: DnaLangContextEscaper.inferContext(
                    textBeforeCursor = session.getCurrentText(),
                    hostPackageName = session.activeFieldMetadata.hostPackageName
                )
                val formatted = DnaLangContextEscaper.formatForHost(inferred)
                strip.addView(createPillChip("Insert ${inferred.shortLabel}: $formatted", theme, dp(28), bold = true, accentFill = true).apply {
                    typeface = Typeface.MONOSPACE
                    setOnClickListener { v ->
                        hapticTap(v)
                        session.commitLiteralToken(formatted, 1)
                        refreshDynamicStateInPlace()
                    }
                })
                for (ctx in HostEscapeContext.entries) {
                    val active = ctx == inferred
                    strip.addView(createPillChip(ctx.shortLabel, theme, dp(26), bold = active).apply {
                        setOnClickListener { v ->
                            hapticTap(v)
                            activeCodeEscapeContext = ctx
                            onRequestStructureRebuild()
                        }
                    })
                }
            }

            DeckId.QUANTUM -> {
                val qasmText = session.getCurrentText()
                if (!privacyBypass && qasmText.isNotBlank()) {
                    val report = FailClosedQasm3Linter.lint(qasmText)
                    strip.addView(createPillChip(report.summaryBadge(), theme, dp(28), bold = true).apply {
                        setTextColor(if (report.ok) theme.accentKeyHex else 0xFFF5B041.toInt())
                    })
                }
                strip.addView(createPillChip("⚛ Bell Self-Test (seed=42)", theme, dp(28), bold = true, accentFill = true).apply {
                    setOnClickListener { v ->
                        hapticTap(v)
                        onRunBellSelfTestAsync()
                    }
                })
            }

            DeckId.AGENT -> {
                val bridgeBadge = if (health.edgeBridgeOnline) {
                    "Bridge:8080 (${health.edgeBridgeModel})"
                } else {
                    "Bridge:8080 (offline)"
                }
                val betaBadge = if (health.betaVerifiedOnline) {
                    "Beta:8790 (VERIFIED ${health.betaModels.firstOrNull().orEmpty()})"
                } else {
                    "Beta:8790 (${health.betaStatusReason})"
                }
                strip.addView(createPillChip("AICore: ${health.aiCoreStatus}", theme, dp(26)))
                strip.addView(createPillChip(bridgeBadge, theme, dp(26), bold = health.edgeBridgeModelLoaded))
                strip.addView(createPillChip(betaBadge, theme, dp(26), bold = health.betaVerifiedOnline))
                strip.addView(createPillChip("Advance: read-only (/status /ledger /diff /sync)", theme, dp(26)))
            }

            DeckId.DEVOPS -> {
                val liveSummary = buildString {
                    append("Bridge /readyz: rows=${health.edgeBridgeLedgerRows}")
                    if (health.edgeBridgeHeadHash.isNotBlank()) {
                        append(" head=${health.edgeBridgeHeadHash.take(8)}")
                    }
                    append(" model=${health.edgeBridgeModel}")
                    if (health.lastAnsweringModel != "none") {
                        append(" · last=${health.lastAnsweringModel}")
                    }
                }
                strip.addView(createPillChip(liveSummary, theme, dp(28)))
                if (health.lastReceiptChainTipSha256.isNotBlank()) {
                    val tipShort = health.lastReceiptChainTipSha256.take(10)
                    strip.addView(createPillChip("⛓ Copy Rcpt $tipShort", theme, dp(28), bold = true, accentFill = true).apply {
                        setOnClickListener { v ->
                            hapticTap(v)
                            val cm = context.getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager
                            cm?.setPrimaryClip(
                                android.content.ClipData.newPlainText("OSIRIS Receipt SHA-256", health.lastReceiptChainTipSha256)
                            )
                            showEphemeralKeyPreview("Copied receipt $tipShort")
                        }
                    })
                }
                for (fp in session.clipboardBuffer.listSecretFingerprints()) {
                    strip.addView(createPillChip("🔑 ${fp.displayBadge()}", theme, dp(26)).apply {
                        setTextColor(0xFFF5B041.toInt())
                    })
                }
            }

            else -> return
        }

        if (strip.childCount > 0) {
            scroll.addView(strip)
            parent.addView(scroll)
        }
    }

    private fun buildNexusProfileAndFunctionStrip(parent: LinearLayout, theme: KeyboardThemeId) {
        val scroll = HorizontalScrollView(context).apply { isHorizontalScrollBarEnabled = false }
        val strip = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(4), dp(2), dp(4), dp(2))
        }
        val fnActive = session.developerDeck.functionRowExpanded
        strip.addView(createPillChip(if (fnActive) "Fn F1–12 ▾" else "Fn F1–12 ▸", theme, dp(28), bold = fnActive, accentFill = fnActive).apply {
            typeface = Typeface.MONOSPACE
            contentDescription = "Toggle Esc F1 through F12 function and navigation keys"
            setOnClickListener { v ->
                hapticTap(v)
                session.developerDeck.toggleFunctionRow()
                onRequestStructureRebuild()
            }
        })
        for (profile in NexusDeveloperProfile.entries) {
            val selected = session.activeDeck == DeckId.PROGRAMMING && session.developerDeck.activeProfile == profile
            strip.addView(createPillChip(profile.shortChip, theme, dp(28), bold = selected, accentFill = selected).apply {
                typeface = Typeface.MONOSPACE
                contentDescription = "Select ${profile.displayLabel} developer keyboard profile"
                setOnClickListener { v ->
                    hapticTap(v)
                    session.developerDeck.selectProfile(profile)
                    if (session.activeDeck != DeckId.PROGRAMMING) {
                        session.selectDeck(DeckId.PROGRAMMING)
                    }
                    onRequestStructureRebuild()
                }
            })
        }
        if (!session.currentPrivacyAssessment.isRedactedSensitiveField) {
            for (macro in session.developerDeck.macrosForActiveProfile()) {
                val badgePrefix = when (macro.category) {
                    NexusActionCategory.INSERT -> "⤵"
                    NexusActionCategory.SUGGEST -> "☆"
                    NexusActionCategory.EXECUTE -> "⚡"
                    NexusActionCategory.APPROVE -> "✓"
                }
                val isGoverned = macro.category != NexusActionCategory.INSERT
                strip.addView(createPillChip("$badgePrefix ${macro.label}", theme, dp(28), bold = isGoverned).apply {
                    typeface = Typeface.MONOSPACE
                    contentDescription = "${macro.category.badge} macro ${macro.label}"
                    setOnClickListener { v ->
                        hapticTap(v)
                        session.triggerNexusMacro(macro.id, explicitUserTap = true)
                        showEphemeralKeyPreview("${macro.category.badge}: ${macro.label}")
                        refreshDynamicStateInPlace()
                    }
                })
            }
        }
        scroll.addView(strip)
        parent.addView(scroll)
    }

    private fun buildEngineeringGrid(parent: LinearLayout, geom: KeyboardGeometrySpec, theme: KeyboardThemeId) {
        buildNexusProfileAndFunctionStrip(parent, theme)
        buildLayerSovereignAccessoryStrip(parent, theme)
        val baseRows = if (session.activeDeck == DeckId.PROGRAMMING) {
            EngineeringDeckCatalog.rowsForProfile(session.developerDeck.activeProfile)
        } else {
            EngineeringDeckCatalog.rowsForDeck(session.activeDeck)
        }
        val rows = if (session.developerDeck.functionRowExpanded) {
            EngineeringDeckCatalog.FUNCTION_AND_NAV_ROWS + baseRows
        } else {
            baseRows
        }
        val rowHeightPx = dp(geom.keyRowHeightDp)
        for (rowSpecs in rows) {
            val scroll = HorizontalScrollView(context).apply { isHorizontalScrollBarEnabled = false }
            val rowLayout = LinearLayout(context).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
            }
            for (spec in rowSpecs) {
                val isStickyMod = spec is DeckKeySpec.StickyModifier
                val isAccentAction = spec is DeckKeySpec.StageCliSlashCommand ||
                    (spec is DeckKeySpec.GovernedControlAction &&
                        spec.actionId == AgentDeckAction.CONFIRM_STAGED_INTENT)
                val tv = TextView(context).apply {
                    text = spec.label
                    gravity = Gravity.CENTER
                    includeFontPadding = false
                    typeface = Typeface.MONOSPACE
                    setTextColor(if (isAccentAction) theme.accentKeyHex else theme.primaryTextHex)
                    setTextSize(TypedValue.COMPLEX_UNIT_SP, 13f)
                    background = keycapDrawable(
                        theme = theme,
                        fillColor = theme.keySurfaceHex,
                        radiusDp = 8,
                        strokeColor = if (isAccentAction) theme.accentKeyHex else theme.keyHighlightHex
                    )
                    contentDescription = AccessibilityKeyDescriber.describeKey(spec.spokenDescription)
                    setPadding(dp(12), 0, dp(12), 0)
                    val lp = LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, rowHeightPx)
                    lp.setMargins(dp(3), dp(3), dp(3), dp(3))
                    layoutParams = lp
                    setOnClickListener { v ->
                        hapticTap(v)
                        when {
                            spec is DeckKeySpec.GovernedControlAction &&
                                spec.actionId == AgentDeckAction.CONFIRM_STAGED_INTENT -> onConfirmDispatchAsync()
                            spec is DeckKeySpec.GovernedControlAction &&
                                spec.actionId == AgentDeckAction.PROBE_SANDBOX_AND_MODELS -> onProbeDualNodesAsync()
                            spec is DeckKeySpec.GovernedControlAction &&
                                spec.actionId == AgentDeckAction.EMERGENCY_REVOKE_ALL_GRANTS -> {
                                onCancelDispatchAsync()
                                session.handleDeckKey(spec)
                                refreshDynamicStateInPlace()
                            }
                            else -> {
                                session.handleDeckKey(spec)
                                showEphemeralKeyPreview(spec.label)
                                refreshDynamicStateInPlace()
                            }
                        }
                    }
                }
                if (isStickyMod) {
                    stickyModifierViews[(spec as DeckKeySpec.StickyModifier).modifier] = tv
                }
                rowLayout.addView(tv)
            }
            scroll.addView(rowLayout)
            parent.addView(scroll)
        }
    }

    private fun buildBottomBar(
        geom: KeyboardGeometrySpec,
        theme: KeyboardThemeId,
        isSplit: Boolean,
        showMicroSpine: Boolean,
        splitGutterDp: Int,
        prefs: KeyboardPreferencesSnapshot
    ): View {
        val bottom = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        val rowHeightPx = dp(geom.keyRowHeightDp)

        val shiftView = TextView(context).apply {
            gravity = Gravity.CENTER
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 17f)
            contentDescription = AccessibilityKeyDescriber.describeKey("Shift", session.isShiftLatched)
            val lp = LinearLayout.LayoutParams(0, rowHeightPx, 1.2f)
            lp.setMargins(dp(2), dp(3), dp(2), dp(3))
            layoutParams = lp
            setOnClickListener { v ->
                hapticTap(v)
                session.toggleShift(doubleTapCaps = false)
                refreshDynamicStateInPlace()
            }
            setOnLongClickListener { v ->
                hapticTap(v)
                session.toggleShift(doubleTapCaps = true)
                refreshDynamicStateInPlace()
                true
            }
        }
        shiftKeyView = shiftView
        bottom.addView(shiftView)

        val deckToggle = TextView(context).apply {
            gravity = Gravity.CENTER
            setTextColor(theme.accentKeyHex)
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 13f)
            setTypeface(typeface, Typeface.BOLD)
            background = keycapDrawable(theme, theme.keySurfaceHex, 8)
            contentDescription = "Toggle code symbols and consumer alpha deck"
            val lp = LinearLayout.LayoutParams(0, rowHeightPx, 1.15f)
            lp.setMargins(dp(2), dp(3), dp(2), dp(3))
            layoutParams = lp
            setOnClickListener { v ->
                hapticTap(v)
                session.selectDeck(if (session.activeDeck == DeckId.CONSUMER) DeckId.PROGRAMMING else DeckId.CONSUMER)
                onRequestStructureRebuild()
            }
        }
        codeToggleKeyView = deckToggle
        bottom.addView(deckToggle)

        bottom.addView(createPunctKey(",", theme, rowHeightPx, 0.85f))

        if (isSplit && prefs.dualSpacebars) {
            bottom.addView(createTrackpadSpacebar(theme, rowHeightPx, 2.3f, prefs))
            bottom.addView(buildSplitCenterGapOrMicroSpine(4, rowHeightPx, showMicroSpine, splitGutterDp, theme))
            bottom.addView(createTrackpadSpacebar(theme, rowHeightPx, 2.3f, prefs))
        } else {
            bottom.addView(createTrackpadSpacebar(theme, rowHeightPx, 4.3f, prefs))
        }

        bottom.addView(createPunctKey(".", theme, rowHeightPx, 0.85f))
        bottom.addView(createSwipeDeleteBackspaceKey(theme, rowHeightPx, 1.35f))

        val enterView = TextView(context).apply {
            text = "⏎"
            gravity = Gravity.CENTER
            setTextColor(theme.backgroundHex)
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 17f)
            setTypeface(typeface, Typeface.BOLD)
            background = keycapDrawable(theme, theme.accentKeyHex, 8, strokeColor = theme.accentKeyHex)
            contentDescription = AccessibilityKeyDescriber.describeKey("⏎")
            val lp = LinearLayout.LayoutParams(0, rowHeightPx, 1.35f)
            lp.setMargins(dp(2), dp(3), dp(2), dp(3))
            layoutParams = lp
            setOnClickListener { v ->
                hapticTap(v)
                session.performExplicitEnterAction(getEditorImeOptions())
                refreshDynamicStateInPlace()
            }
        }
        bottom.addView(enterView)
        return bottom
    }

    private fun createTrackpadSpacebar(
        theme: KeyboardThemeId,
        rowHeightPx: Int,
        weight: Float,
        prefs: KeyboardPreferencesSnapshot
    ): TextView {
        var lastX = 0f
        var dragged = false
        val sb = TextView(context).apply {
            gravity = Gravity.CENTER
            maxLines = 1
            ellipsize = TextUtils.TruncateAt.END
            setTextColor(theme.secondaryTextHex)
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 11.5f)
            background = keycapDrawable(theme, theme.keySurfaceHex, 8)
            contentDescription = "Spacebar and horizontal cursor trackpad"
            val lp = LinearLayout.LayoutParams(0, rowHeightPx, weight)
            lp.setMargins(dp(2), dp(3), dp(2), dp(3))
            layoutParams = lp
            setOnTouchListener { v, ev ->
                when (ev.actionMasked) {
                    MotionEvent.ACTION_DOWN -> {
                        hapticTap(v)
                        lastX = ev.x
                        dragged = false
                        trackpadController.reset()
                        v.background = keycapDrawable(theme, theme.accentKeyHex, 8, pressed = true)
                        setTextColor(theme.backgroundHex)
                        true
                    }
                    MotionEvent.ACTION_MOVE -> {
                        val deltaDp = (ev.x - lastX) / resources.displayMetrics.density
                        lastX = ev.x
                        val steps = trackpadController.onHorizontalDrag(deltaDp)
                        if (steps != 0) {
                            dragged = true
                            text = "◀ Scrubbing ▶"
                            val extend = session.isShiftLatched || session.isCapsLock
                            onScrubSelectionTrackpad(steps, extend)
                            hapticTick(v)
                        }
                        true
                    }
                    MotionEvent.ACTION_UP -> {
                        v.background = keycapDrawable(theme, theme.keySurfaceHex, 8)
                        setTextColor(theme.secondaryTextHex)
                        if (!dragged) {
                            handleSpacebarTap(prefs.doubleSpacePeriod)
                        }
                        refreshDynamicStateInPlace()
                        true
                    }
                    MotionEvent.ACTION_CANCEL -> {
                        v.background = keycapDrawable(theme, theme.keySurfaceHex, 8)
                        setTextColor(theme.secondaryTextHex)
                        refreshDynamicStateInPlace()
                        true
                    }
                    else -> false
                }
            }
        }
        spacebarViews.add(sb)
        return sb
    }

    private fun handleSpacebarTap(doubleSpacePeriod: Boolean) {
        val now = SystemClock.uptimeMillis()
        val privacyBypass = session.currentPrivacyAssessment.isRedactedSensitiveField
        if (doubleSpacePeriod && !privacyBypass && (now - lastSpaceTapUptimeMs) <= 280L) {
            val cur = session.getCurrentText()
            if (cur.length >= 2 && cur[cur.length - 1] == ' ' && cur[cur.length - 2].isLetterOrDigit()) {
                session.deleteSurroundingText(1, 0)
                session.commitText(". ", 1)
                lastSpaceTapUptimeMs = 0L
                return
            }
        }
        lastSpaceTapUptimeMs = now
        session.commitText(" ", 1)
    }

    /**
     * Reversible Left-Swipe Backspace Word-Delete + 380ms Stationary Hold Auto-Repeat.
     * Slide left to preview multi-word highlight (`-1w`, `-2w`); slide back right to 0 to cancel!
     */
    private fun createSwipeDeleteBackspaceKey(
        theme: KeyboardThemeId,
        rowHeightPx: Int,
        weight: Float
    ): TextView {
        val swipeSlopPx = dp(14).toFloat()
        val wordStepPx = dp(26).toFloat()
        var downX = 0f
        var enteredSwipe = false
        var didRepeat = false
        var swipedWords = 0
        var repeatTicks = 0

        val bksp = TextView(context).apply {
            text = "⌫"
            gravity = Gravity.CENTER
            setTextColor(theme.primaryTextHex)
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 16.5f)
            background = keycapDrawable(theme, theme.keySurfaceHex, 8)
            contentDescription = AccessibilityKeyDescriber.describeKey("⌫")
            val lp = LinearLayout.LayoutParams(0, rowHeightPx, weight)
            lp.setMargins(dp(2), dp(3), dp(2), dp(3))
            layoutParams = lp
        }
        backspaceKeyView = bksp

        val repeatRunnable = object : Runnable {
            override fun run() {
                if (!bksp.isAttachedToWindow || enteredSwipe) return
                didRepeat = true
                repeatTicks++
                hapticTick(bksp)
                session.deleteSurroundingText(if (repeatTicks > 14) 2 else 1, 0)
                refreshDynamicStateInPlace()
                uiHandler.postDelayed(this, 50L)
            }
        }

        bksp.setOnTouchListener { v, ev ->
            when (ev.actionMasked) {
                MotionEvent.ACTION_DOWN -> {
                    hapticTap(v)
                    downX = ev.x
                    enteredSwipe = false
                    didRepeat = false
                    swipedWords = 0
                    repeatTicks = 0
                    v.background = keycapDrawable(theme, theme.accentKeyHex, 8, pressed = true)
                    bksp.setTextColor(theme.backgroundHex)
                    uiHandler.removeCallbacks(repeatRunnable)
                    uiHandler.postDelayed(repeatRunnable, ViewConfiguration.getLongPressTimeout().toLong().coerceAtMost(380L))
                    true
                }
                MotionEvent.ACTION_MOVE -> {
                    val dx = ev.x - downX
                    if (!enteredSwipe && !didRepeat && dx < -swipeSlopPx) {
                        enteredSwipe = true
                        uiHandler.removeCallbacks(repeatRunnable)
                        onSwipeWordPreview(0)
                    }
                    if (enteredSwipe) {
                        val leftPx = (downX - ev.x).coerceAtLeast(0f)
                        val targetWords = (leftPx / wordStepPx).roundToInt().coerceIn(0, 24)
                        if (targetWords != swipedWords) {
                            swipedWords = targetWords
                            bksp.text = if (targetWords > 0) "-${targetWords}w" else "⌫"
                            v.background = keycapDrawable(
                                theme = theme,
                                fillColor = if (targetWords > 0) 0xFFE05656.toInt() else theme.keySurfaceHex,
                                radiusDp = 8,
                                pressed = targetWords > 0
                            )
                            bksp.setTextColor(theme.primaryTextHex)
                            onSwipeWordPreview(targetWords)
                            hapticTick(v)
                        }
                    }
                    true
                }
                MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                    uiHandler.removeCallbacks(repeatRunnable)
                    bksp.text = "⌫"
                    v.background = keycapDrawable(theme, theme.keySurfaceHex, 8)
                    bksp.setTextColor(theme.primaryTextHex)
                    if (enteredSwipe) {
                        onSwipeWordCommit(if (ev.actionMasked == MotionEvent.ACTION_UP) swipedWords else 0)
                    } else if (!didRepeat && ev.actionMasked == MotionEvent.ACTION_UP) {
                        session.deleteSurroundingText(1, 0)
                    }
                    refreshDynamicStateInPlace()
                    true
                }
                else -> false
            }
        }
        return bksp
    }

    private fun createPunctKey(symbol: String, theme: KeyboardThemeId, heightPx: Int, weight: Float): TextView =
        TextView(context).apply {
            text = symbol
            gravity = Gravity.CENTER
            setTextColor(theme.primaryTextHex)
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 16f)
            background = keycapDrawable(theme, theme.keySurfaceHex, 8)
            contentDescription = symbol
            val lp = LinearLayout.LayoutParams(0, heightPx, weight)
            lp.setMargins(dp(2), dp(3), dp(2), dp(3))
            layoutParams = lp
            setOnClickListener { v ->
                hapticTap(v)
                session.commitLiteralToken(symbol, 1)
                refreshDynamicStateInPlace()
            }
        }

    /**
     * Explicit user-initiated clipboard read (ZERO background OnPrimaryClipChangedListener!).
     */
    private fun performExplicitSafePaste(learnToo: Boolean) {
        if (session.currentPrivacyAssessment.isRedactedSensitiveField) return
        val (raw, isSensitive) = readClipboardExplicitly() ?: return
        if (isSensitive || raw.isBlank()) return
        session.clipboardBuffer.recordCopiedText(
            text = raw,
            isExtraSensitiveFlagSet = false,
            isCurrentFieldSensitive = false
        )
        val clean = LiteralIdentifierGuard.sanitizeNoAutoNewline(raw)
        onCommitReviewedResult(clean)
        if (learnToo) {
            onExplicitLearnClipboard(clean, false)
        }
    }

    private fun triggerExplicitClipboardTraining() {
        if (session.currentPrivacyAssessment.isRedactedSensitiveField) return
        val (raw, isSensitive) = readClipboardExplicitly() ?: return
        onExplicitLearnClipboard(raw, isSensitive)
    }

    private fun readClipboardExplicitly(): Pair<String, Boolean>? {
        val cm = context.getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager ?: return null
        val desc = cm.primaryClipDescription
        val isSensitiveExtra = if (Build.VERSION.SDK_INT >= 33) {
            desc?.extras?.getBoolean(ClipDescription.EXTRA_IS_SENSITIVE, false) ?: false
        } else {
            desc?.extras?.getBoolean("android.content.extra.IS_SENSITIVE", false) ?: false
        }
        if (isSensitiveExtra) return "" to true
        val clip = cm.primaryClip ?: return null
        if (clip.itemCount == 0) return null
        val raw = clip.getItemAt(0)?.text?.toString() ?: return null
        return raw to false
    }

    private fun showEphemeralKeyPreview(text: String) {
        if (session.currentPrivacyAssessment.isRedactedSensitiveField || !::keyPreviewPill.isInitialized) return
        keyPreviewPill.text = text
        keyPreviewPill.visibility = View.VISIBLE
        uiHandler.removeCallbacks(clearKeyPreviewRunnable)
        uiHandler.postDelayed(clearKeyPreviewRunnable, 420L)
    }

    private fun createPillChip(
        label: String,
        theme: KeyboardThemeId,
        heightPx: Int,
        bold: Boolean = false,
        accentFill: Boolean = false
    ): TextView = TextView(context).apply {
        text = label
        gravity = Gravity.CENTER
        includeFontPadding = false
        setTextColor(if (accentFill) theme.backgroundHex else theme.primaryTextHex)
        setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f)
        if (bold) setTypeface(typeface, Typeface.BOLD)
        background = cardDrawable(
            fillColor = if (accentFill) theme.accentKeyHex else theme.keySurfaceHex,
            radiusDp = 12,
            strokeColor = if (accentFill) null else subtleBorder(theme)
        )
        setPadding(dp(9), 0, dp(9), 0)
        val lp = LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, heightPx)
        lp.setMargins(dp(2), dp(2), dp(2), dp(2))
        layoutParams = lp
    }

    private fun subtleBorder(theme: KeyboardThemeId): Int =
        (theme.secondaryTextHex and 0x00FFFFFF) or 0x44000000

    private fun cardDrawable(fillColor: Int, radiusDp: Int = 8, strokeColor: Int? = null): GradientDrawable =
        GradientDrawable().apply {
            shape = GradientDrawable.RECTANGLE
            cornerRadius = dp(radiusDp).toFloat()
            setColor(fillColor)
            if (strokeColor != null) setStroke(dp(1), strokeColor)
        }

    /**
     * Tactile 3D beveled keycap drawable using a dual-layer [LayerDrawable]:
     * - Base plate: recessed [KeyboardThemeId.keyShadowHex] bottom lip
     * - Keycap face: elevated [fillColor] with [KeyboardThemeId.keyHighlightHex] rim (flattens flush on [pressed])
     */
    private fun keycapDrawable(
        theme: KeyboardThemeId,
        fillColor: Int,
        radiusDp: Int = 8,
        strokeColor: Int? = theme.keyHighlightHex,
        pressed: Boolean = false
    ): Drawable {
        val radiusPx = dp(radiusDp).toFloat()
        if (pressed) {
            return GradientDrawable().apply {
                shape = GradientDrawable.RECTANGLE
                cornerRadius = radiusPx
                setColor(fillColor)
                if (strokeColor != null) setStroke(dp(1), strokeColor)
            }
        }
        val baseShadow = GradientDrawable().apply {
            shape = GradientDrawable.RECTANGLE
            cornerRadius = radiusPx
            setColor(theme.keyShadowHex)
        }
        val topFace = GradientDrawable().apply {
            shape = GradientDrawable.RECTANGLE
            cornerRadius = radiusPx
            setColor(fillColor)
            if (strokeColor != null) setStroke(dp(1), strokeColor)
        }
        return LayerDrawable(arrayOf(baseShadow, topFace)).apply {
            setLayerInset(0, 0, dp(1), 0, 0)
            setLayerInset(1, 0, 0, 0, dp(2))
        }
    }

    private fun hapticTap(v: View) {
        if (!v.isHapticFeedbackEnabled) return
        try {
            v.performHapticFeedback(HapticFeedbackConstants.KEYBOARD_TAP)
        } catch (_: RuntimeException) {
            // Never allow missing VIBRATE permission or OEM haptic failure to interrupt typing.
        }
    }

    private fun hapticTick(v: View) {
        if (!v.isHapticFeedbackEnabled) return
        try {
            if (Build.VERSION.SDK_INT >= 34) {
                v.performHapticFeedback(HapticFeedbackConstants.SEGMENT_FREQUENT_TICK)
            } else {
                v.performHapticFeedback(HapticFeedbackConstants.CLOCK_TICK)
            }
        } catch (_: RuntimeException) {
            // Never allow missing VIBRATE permission or OEM haptic failure to interrupt cursor/swipe ticks.
        }
    }

    private fun dp(value: Int): Int =
        TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, value.toFloat(), resources.displayMetrics).toInt()
}
