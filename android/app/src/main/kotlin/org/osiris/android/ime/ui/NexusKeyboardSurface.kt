package org.osiris.android.ime.ui

import android.view.inputmethod.InputConnection
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.gestures.detectDragGestures
import androidx.compose.foundation.gestures.detectHorizontalDragGestures
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxScope
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.RowScope
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBars
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.Backspace
import androidx.compose.material.icons.automirrored.filled.KeyboardArrowLeft
import androidx.compose.material.icons.automirrored.filled.KeyboardArrowRight
import androidx.compose.material.icons.automirrored.filled.KeyboardReturn
import androidx.compose.material.icons.filled.Apps
import androidx.compose.material.icons.filled.AutoAwesome
import androidx.compose.material.icons.filled.ContentPaste
import androidx.compose.material.icons.filled.DragHandle
import androidx.compose.material.icons.filled.Keyboard
import androidx.compose.material.icons.filled.Lock
import androidx.compose.material.icons.filled.LockOpen
import androidx.compose.material.icons.filled.Mic
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material.icons.filled.Terminal
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.input.pointer.AwaitPointerEventScope
import androidx.compose.ui.input.pointer.PointerInputChange
import androidx.compose.ui.input.pointer.changedToUpIgnoreConsumed
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.isActive
import org.osiris.android.ime.ai.AospLexicon
import org.osiris.android.ime.clipboard.ClipHistoryRepository
import org.osiris.android.ime.clipboard.ClipSearchStrip
import org.osiris.android.ime.clipboard.EncryptedClipboardRepository
import org.osiris.android.ime.clipboard.NexusClipboardDrawer
import org.osiris.android.ime.context.KeyboardContextClassifier
import org.osiris.android.ime.context.CompletionReadPolicy
import org.osiris.android.ime.context.EnhanceSurface
import org.osiris.android.ime.context.KeyboardContextKind
import org.osiris.android.ime.hud.DualSubstrateHudController
import org.osiris.android.ime.hud.DualSubstrateTerminalHudStrip
import org.osiris.android.ime.prefs.ImeConfig
import org.osiris.android.ime.prefs.ImeLayoutMode
import org.osiris.android.ime.prefs.ImeThemePalette
import org.osiris.android.ime.prefs.resolveImeThemePalette
import org.osiris.android.ime.privacy.PrivacyDecision
import org.osiris.android.ime.privacy.SurfaceTrust
import org.osiris.android.ime.typing.KeyTouch
import org.osiris.android.ime.typing.TouchBoard
import org.osiris.android.ime.typing.TouchZone
import org.osiris.android.ime.voice.VoiceInput
import kotlin.math.abs
import kotlin.math.roundToInt

enum class ShiftState {
    LOWER,
    SHIFTED,
    CAPS_LOCK
}

enum class KeyPage {
    ALPHA,
    SYMBOLS_PRIMARY,
    SYMBOLS_SECONDARY
}

enum class KeyRole {
    ALPHA,
    NUMBER,
    SHIFT,
    BACKSPACE,
    PAGE_SWITCH,
    SPACE,
    ENTER,
    PUNCTUATION,
    SPACER
}

data class KeySpec(
    val primary: String,
    val secondary: String? = null,
    val weight: Float = 1f,
    val role: KeyRole = KeyRole.ALPHA
)

/** Sentence-start capital hint from the service; [tick] re-applies it after every action. */
data class AutoShift(val on: Boolean = false, val tick: Int = 0)

/** Space between keys; it belongs to the neighbouring key's touch area. */
private val KEY_GAP_H = 2.dp
private val KEY_GAP_V = 2.5.dp

interface KeyboardActionListener {
    fun onCommitText(text: String)
    fun onBackspaceChar()
    fun onSwipeDeleteWords(wordCount: Int, finalized: Boolean)
    fun onCancelSwipeDelete()
    fun onMoveCursor(deltaChars: Int, extendSelection: Boolean)
    fun onEnterAction()
    fun onPickSuggestion(prefix: String, word: String)
    fun onToggleVoice()
    fun onDismissVoiceMessage()
    fun onSwitchVoiceIme()
    fun onOpenImeSettings()
    fun onCycleActiveLayoutMode()
    fun onSwapOneHandedSide(toRight: Boolean)
    fun onToggleManualBypassShield()
    fun onHapticTick(strong: Boolean = false)
    fun onSendSpecialKey(keyCode: Int, ctrl: Boolean = false) {}
    /** An editing tile in the split-gap deck. */
    fun onDeckTool(tool: DeckTool) {}
    /** Insert a saved clip, and count it as pasted. */
    fun onInsertClip(text: String) = onCommitText(text)
    /** "This app is…": step to the next label for the app being typed in. */
    fun onNextSurface() {}
    /** The key a tap was meant for, called just before that key is typed. */
    fun onAimedKey(touch: KeyTouch): KeySpec = touch.key.spec
}

/** Every tap types the key it hits: used while Ctrl is armed, when keys are commands and not words. */
private class ExactKeys(behind: KeyboardActionListener) : KeyboardActionListener by behind {
    override fun onAimedKey(touch: KeyTouch): KeySpec = touch.key.spec
}

/** While the clip search is open, keys type into the search line and never into the app. */
private class ClipSearchKeys(
    private val behind: KeyboardActionListener,
    private val query: () -> String,
    private val setQuery: (String) -> Unit,
    private val close: () -> Unit
) : KeyboardActionListener by behind {
    override fun onCommitText(text: String) = setQuery((query() + text).take(80))
    override fun onBackspaceChar() = setQuery(query().dropLast(1))
    override fun onSwipeDeleteWords(wordCount: Int, finalized: Boolean) {
        if (finalized) setQuery("")
    }
    override fun onCancelSwipeDelete() = Unit
    override fun onMoveCursor(deltaChars: Int, extendSelection: Boolean) = Unit
    override fun onEnterAction() = close()
    override fun onPickSuggestion(prefix: String, word: String) = setQuery((query().removeSuffix(prefix) + word).take(80))
    override fun onSendSpecialKey(keyCode: Int, ctrl: Boolean) = Unit
    override fun onDeckTool(tool: DeckTool) = Unit
    override fun onAimedKey(touch: KeyTouch): KeySpec = touch.key.spec
}

private object SamsungFoldKeyMaps {

    val numberLeft = listOf(
        KeySpec("1", "!", role = KeyRole.NUMBER),
        KeySpec("2", "@", role = KeyRole.NUMBER),
        KeySpec("3", "#", role = KeyRole.NUMBER),
        KeySpec("4", "$", role = KeyRole.NUMBER),
        KeySpec("5", "%", role = KeyRole.NUMBER)
    )
    val numberRight = listOf(
        KeySpec("6", "^", role = KeyRole.NUMBER),
        KeySpec("7", "&", role = KeyRole.NUMBER),
        KeySpec("8", "*", role = KeyRole.NUMBER),
        KeySpec("9", "(", role = KeyRole.NUMBER),
        KeySpec("0", ")", role = KeyRole.NUMBER)
    )

    val alphaRow2Left = listOf(
        KeySpec("q", "%"), KeySpec("w", "\\"), KeySpec("e", "|"),
        KeySpec("r", "="), KeySpec("t", "[")
    )
    val alphaRow2Right = listOf(
        KeySpec("y", "]"), KeySpec("u", "<"), KeySpec("i", ">"),
        KeySpec("o", "{"), KeySpec("p", "}")
    )

    // Asymmetric clean home-row split: NO duplicate 'g'
    val alphaRow3Left = listOf(
        KeySpec("a", "@"), KeySpec("s", "#"), KeySpec("d", "$"),
        KeySpec("f", "_"), KeySpec("g", "&")
    )
    val alphaRow3Right = listOf(
        KeySpec("h", "-"), KeySpec("j", "+"),
        KeySpec("k", "("), KeySpec("l", ")")
    )

    // Row 4 Shift Left & Backspace Right: NO duplicate 'v'
    val alphaRow4Left = listOf(
        KeySpec("⇧", weight = 1.28f, role = KeyRole.SHIFT),
        KeySpec("z", "*"), KeySpec("x", "\""),
        KeySpec("c", "'"), KeySpec("v", ":")
    )
    val alphaRow4Right = listOf(
        KeySpec("b", ";"), KeySpec("n", "!"), KeySpec("m", "?"),
        KeySpec("⌫", weight = 1.28f, role = KeyRole.BACKSPACE)
    )

    val sym1Row2Left = listOf(
        KeySpec("+"), KeySpec("×"), KeySpec("÷"), KeySpec("="), KeySpec("/")
    )
    val sym1Row2Right = listOf(
        KeySpec("_"), KeySpec("<"), KeySpec(">"), KeySpec("["), KeySpec("]")
    )
    val sym1Row3Left = listOf(
        KeySpec("!"), KeySpec("@"), KeySpec("#"), KeySpec("$"), KeySpec("%")
    )
    val sym1Row3Right = listOf(
        KeySpec("^"), KeySpec("&"), KeySpec("*"), KeySpec("("), KeySpec(")")
    )
    val sym1Row4Left = listOf(
        KeySpec("1/2", weight = 1.28f, role = KeyRole.PAGE_SWITCH),
        KeySpec("-"), KeySpec("'"), KeySpec("\""), KeySpec(":")
    )
    val sym1Row4Right = listOf(
        KeySpec(";"), KeySpec(","), KeySpec("?"),
        KeySpec("⌫", weight = 1.28f, role = KeyRole.BACKSPACE)
    )

    val sym2Row2Left = listOf(
        KeySpec("`"), KeySpec("~"), KeySpec("\\"), KeySpec("|"), KeySpec("{")
    )
    val sym2Row2Right = listOf(
        KeySpec("}"), KeySpec("€"), KeySpec("£"), KeySpec("¥"), KeySpec("₩")
    )
    val sym2Row3Left = listOf(
        KeySpec("°"), KeySpec("•"), KeySpec("○"), KeySpec("●"), KeySpec("□")
    )
    val sym2Row3Right = listOf(
        KeySpec("■"), KeySpec("♤"), KeySpec("♡"), KeySpec("♢"), KeySpec("♧")
    )
    val sym2Row4Left = listOf(
        KeySpec("2/2", weight = 1.28f, role = KeyRole.PAGE_SWITCH),
        KeySpec("☆"), KeySpec("▪"), KeySpec("¤"), KeySpec("《")
    )
    val sym2Row4Right = listOf(
        KeySpec("》"), KeySpec("¡"), KeySpec("¿"),
        KeySpec("⌫", weight = 1.28f, role = KeyRole.BACKSPACE)
    )
}

@Composable
fun NexusKeyboardSurface(
    config: ImeConfig,
    isUnfoldedWidePosture: Boolean,
    privacyDecision: PrivacyDecision,
    hudController: DualSubstrateHudController,
    clipboardRepository: EncryptedClipboardRepository,
    clipHistory: ClipHistoryRepository,
    listener: KeyboardActionListener,
    inputConnectionProvider: () -> InputConnection?,
    autoShiftFlow: StateFlow<AutoShift> = remember { MutableStateFlow(AutoShift()) },
    voiceState: StateFlow<VoiceInput.State> = remember { MutableStateFlow(VoiceInput.State.Idle) },
    /** Counts finished text fields, so per-field UI can close itself. */
    fieldChangeFlow: StateFlow<Int> = remember { MutableStateFlow(0) },
    /** Selection indices from onUpdateSelection, for the deck's "n characters selected" line. */
    selectionFlow: StateFlow<SelectionSpan> = remember { MutableStateFlow(SelectionSpan()) },
    /** What Enhance does in this app. */
    surfaceFlow: StateFlow<EnhanceSurface> = remember { MutableStateFlow(EnhanceSurface.OTHER) }
) {
    val surface by surfaceFlow.collectAsState()
    val autoShift by autoShiftFlow.collectAsState()
    val selection by selectionFlow.collectAsState()
    val voice by voiceState.collectAsState()
    val fieldChange by fieldChangeFlow.collectAsState()
    var autoShifted by remember { mutableStateOf(false) }
    var showAiPanel by remember { mutableStateOf(false) }
    // The ✨ panel belongs to one field; its proposal is already discarded with the field.
    LaunchedEffect(fieldChange) { showAiPanel = false }
    val palette = resolveImeThemePalette(config.themePreset)
    val activeMode = if (isUnfoldedWidePosture) {
        config.unfoldedLayoutMode
    } else {
        config.foldedLayoutMode
    }

    val contextKind = KeyboardContextClassifier.classify(privacyDecision.targetPackage)
    val context = LocalContext.current
    val lexicon = remember { AospLexicon.loadFromAssets(context) }
    var composingPrefix by remember { mutableStateOf("") }
    var prevWord by remember { mutableStateOf("") }

    var shiftState by remember { mutableStateOf(ShiftState.LOWER) }
    var keyPage by remember { mutableStateOf(KeyPage.ALPHA) }
    var lastShiftTapMs by remember { mutableStateOf(0L) }
    var showToolDrawer by remember { mutableStateOf(true) }
    var selectedDeckTab by remember { mutableStateOf(NexusDeckTab.SUGGEST) }
    var ctrlArmed by remember { mutableStateOf(false) }

    // Completion reads are gated: no reads in sensitive-bypass fields
    // (passwords, OTP, PIN), terminals, or while the completion bar is hidden.
    // Restarts whenever the gate inputs change; cached words are cleared when closed.
    val mayReadForCompletions = CompletionReadPolicy.mayReadTextBeforeCursor(
        sensitiveBypass = privacyDecision.bypass,
        contextKind = contextKind,
        completionBarVisible = showToolDrawer
    )
    LaunchedEffect(mayReadForCompletions) {
        if (!mayReadForCompletions) {
            composingPrefix = ""
            prevWord = ""
            return@LaunchedEffect
        }
        while (isActive) {
            val before = inputConnectionProvider()
                ?.getTextBeforeCursor(64, 0)?.toString().orEmpty()
            composingPrefix = Regex("[A-Za-z']+$").find(before)?.value.orEmpty()
            prevWord = Regex("[A-Za-z']+").findAll(before).lastOrNull()?.value.orEmpty()
            delay(250L)
        }
    }
    var showClipboardDrawer by remember { mutableStateOf(false) }
    // Null: not searching. Otherwise what has been typed into the clip search so far.
    var clipQuery by remember { mutableStateOf<String?>(null) }
    LaunchedEffect(fieldChange) { clipQuery = null }
    val keyListener = if (clipQuery == null) listener else ClipSearchKeys(
        behind = listener,
        query = { clipQuery.orEmpty() },
        setQuery = { clipQuery = it },
        close = { clipQuery = null }
    )
    val matrixListener = if (ctrlArmed) ExactKeys(keyListener) else keyListener

    LaunchedEffect(privacyDecision.bypass) {
        if (privacyDecision.bypass) {
            showClipboardDrawer = false
            clipQuery = null
            showAiPanel = false
        }
    }

    // Capitalize the next letter at the start of a sentence; never fight a manual shift.
    LaunchedEffect(autoShift) {
        if (autoShift.on && shiftState == ShiftState.LOWER) {
            shiftState = ShiftState.SHIFTED
            autoShifted = true
        } else if (!autoShift.on && autoShifted && shiftState == ShiftState.SHIFTED) {
            shiftState = ShiftState.LOWER
            autoShifted = false
        }
    }

    val isTermuxHost = privacyDecision.surfaceTrust == SurfaceTrust.SOVEREIGN_LOCAL_TERMINAL ||
        privacyDecision.targetPackage == "com.termux"
    var manualHudToggle by remember(isTermuxHost) {
        mutableStateOf(isTermuxHost && config.showTerminalHudInTermux)
    }

    var floatOffsetX by remember { mutableFloatStateOf(0f) }
    var floatOffsetY by remember { mutableFloatStateOf(0f) }

    val rowsCount = if (config.showNumberRow) 5 else 4
    val matrixHeightDp = ((config.keyHeightDp * rowsCount) + (rowsCount * 5) + 12).dp

    val handleKeyTap: (KeySpec, Boolean) -> Unit = { spec, isLongPress ->
        when (spec.role) {
            KeyRole.SPACER -> Unit
            KeyRole.SHIFT -> {
                autoShifted = false
                listener.onHapticTick()
                val now = System.currentTimeMillis()
                shiftState = when {
                    isLongPress -> ShiftState.CAPS_LOCK
                    shiftState == ShiftState.SHIFTED && (now - lastShiftTapMs) < 380L ->
                        ShiftState.CAPS_LOCK
                    shiftState == ShiftState.LOWER -> ShiftState.SHIFTED
                    else -> ShiftState.LOWER
                }
                lastShiftTapMs = now
            }

            KeyRole.PAGE_SWITCH -> {
                listener.onHapticTick()
                keyPage = when (spec.primary) {
                    "!#1" -> KeyPage.SYMBOLS_PRIMARY
                    "1/2" -> KeyPage.SYMBOLS_SECONDARY
                    "2/2" -> KeyPage.SYMBOLS_PRIMARY
                    else -> KeyPage.ALPHA
                }
            }

            KeyRole.ENTER -> {
                listener.onHapticTick(strong = true)
                keyListener.onEnterAction()
            }

            KeyRole.SPACE -> {
                listener.onHapticTick()
                keyListener.onCommitText(" ")
            }

            KeyRole.BACKSPACE -> {
                listener.onHapticTick()
                keyListener.onBackspaceChar()
            }

            KeyRole.ALPHA, KeyRole.NUMBER, KeyRole.PUNCTUATION -> {
                listener.onHapticTick(strong = isLongPress)
                val out = if (isLongPress && spec.secondary != null) {
                    spec.secondary
                } else if (keyPage == KeyPage.ALPHA && shiftState != ShiftState.LOWER) {
                    spec.primary.uppercase()
                } else {
                    spec.primary
                }
                val ctrlKeyCode = if (ctrlArmed && out.length == 1) {
                    NexusDeckCatalog.asciiLetterToKeyCode(out[0])
                } else {
                    null
                }
                if (ctrlKeyCode != null) {
                    ctrlArmed = false
                    keyListener.onSendSpecialKey(ctrlKeyCode, ctrl = true)
                } else {
                    ctrlArmed = false
                    keyListener.onCommitText(out)
                }
                if (shiftState == ShiftState.SHIFTED && keyPage == KeyPage.ALPHA) {
                    shiftState = ShiftState.LOWER
                }
            }
        }
    }

    // The gap starts as a short strip; Decks opens the tabbed deck (CenterDeckModel.showsStrip).
    var decksOpen by remember { mutableStateOf(false) }

    // ✨ in the toolbar and on the deck's rail: the HUD in terminals, the panel elsewhere.
    val triggerAiActions: () -> Unit = {
        listener.onHapticTick(strong = true)
        showClipboardDrawer = false
        if (contextKind == KeyboardContextKind.TERMINAL) {
            manualHudToggle = true
            hudController.submitSelectedTextForProcessing(
                ic = inputConnectionProvider(),
                privacyDecision = privacyDecision,
                mode = "enhance"
            )
        } else if (!privacyDecision.bypass) {
            showAiPanel = !showAiPanel
            if (showAiPanel) manualHudToggle = false else hudController.discardProposal()
        }
    }

    val rootModifier = if (activeMode == ImeLayoutMode.FLOATING) {
        Modifier
            .offset { IntOffset(floatOffsetX.roundToInt(), floatOffsetY.roundToInt()) }
            .padding(horizontal = 24.dp, vertical = 8.dp)
            .width(if (isUnfoldedWidePosture) 460.dp else 340.dp)
            .clip(RoundedCornerShape(18.dp))
            .border(1.dp, palette.keyBorder, RoundedCornerShape(18.dp))
            .background(palette.keyboardBackground)
    } else {
        Modifier
            .fillMaxWidth()
            .background(palette.keyboardBackground)
            .windowInsetsPadding(WindowInsets.navigationBars)
    }

    KeyboardColumn(rootModifier) { screenWidthDp ->
        val effectiveLayout = KeyboardLayoutModel.effectiveLayout(
            splitMode = config.splitLayoutMode,
            isWidePosture = isUnfoldedWidePosture,
            isFloating = activeMode == ImeLayoutMode.FLOATING,
            screenWidthDp = screenWidthDp
        )

        // The split gap: AI actions, editing keys and HORUS hand-offs between the two halves.
        val gutterDp = KeyboardLayoutModel.splitGapDp(
            screenWidthDp, config.gutterDpFor(isUnfoldedWidePosture)
        )
        val deckMode = CenterDeckModel.modeFor(
            enabled = config.centerDeckEnabled,
            isSplit = effectiveLayout == EffectiveLayout.SPLIT,
            gutterDp = gutterDp,
            oneHandedOrFloating = activeMode == ImeLayoutMode.ONE_HANDED_LEFT ||
                activeMode == ImeLayoutMode.ONE_HANDED_RIGHT ||
                activeMode == ImeLayoutMode.FLOATING,
            clipboardOpen = showClipboardDrawer
        )

        if (activeMode == ImeLayoutMode.FLOATING) {
            Box(
                modifier = Modifier
                    .fillMaxWidth()
                    .height(22.dp)
                    .background(palette.ribbonBackground)
                    .pointerInput(Unit) {
                        detectDragGestures { change, dragAmount ->
                            change.consume()
                            floatOffsetX += dragAmount.x
                            floatOffsetY = (floatOffsetY + dragAmount.y).coerceAtMost(0f)
                        }
                    },
                contentAlignment = Alignment.Center
            ) {
                Icon(
                    imageVector = Icons.Default.DragHandle,
                    contentDescription = "Drag Floating Keyboard",
                    tint = palette.keyLabelSecondary,
                    modifier = Modifier.size(18.dp)
                )
            }
        }

        GboardQuickRibbonHeader(
            palette = palette,
            activeMode = activeMode,
            privacyDecision = privacyDecision,
            manualShieldOn = config.forceManualBypassMask,
            hudExpanded = manualHudToggle,
            clipboardOpen = showClipboardDrawer,
            aiPanelOpen = showAiPanel,
            listening = voice is VoiceInput.State.Listening,
            onToggleToolDrawer = {
                listener.onHapticTick()
                showToolDrawer = !showToolDrawer
            },
            onToggleClipboardDrawer = {
                if (!privacyDecision.bypass) {
                    listener.onHapticTick()
                    val opening = !showClipboardDrawer
                    showAiPanel = false
                    clipQuery = null
                    showClipboardDrawer = opening
                    if (opening) {
                        clipHistory.load()
                        clipboardRepository.captureCurrentSystemClipExplicit(privacyDecision)
                    }
                }
            },
            onCycleLayoutMode = {
                listener.onHapticTick()
                showClipboardDrawer = false
                listener.onCycleActiveLayoutMode()
            },
            onTriggerAutoEnhance = triggerAiActions,
            onToggleTerminalHud = {
                listener.onHapticTick()
                showAiPanel = false
                manualHudToggle = !manualHudToggle
            },
            onToggleManualShield = {
                listener.onHapticTick(strong = true)
                listener.onToggleManualBypassShield()
            },
            onOpenSettings = {
                listener.onHapticTick()
                listener.onOpenImeSettings()
            },
            onSwitchVoice = {
                listener.onHapticTick()
                listener.onToggleVoice()
            }
        )

        VoiceStatusBar(
            state = voice,
            palette = palette,
            onDone = { listener.onToggleVoice() },
            onDismiss = { listener.onDismissVoiceMessage() }
        )

        if (showAiPanel && !privacyDecision.bypass) {
            AiActionsPanel(
                controller = hudController,
                privacyDecision = privacyDecision,
                palette = palette,
                inputConnectionProvider = inputConnectionProvider,
                onClose = { showAiPanel = false },
                surface = surface,
                surfaceChosen = config.surfaceChoices.containsKey(privacyDecision.targetPackage),
                onNextSurface = {
                    listener.onHapticTick()
                    listener.onNextSurface()
                }
            )
        }

        AnimatedVisibility(visible = showToolDrawer && !showAiPanel && !privacyDecision.bypass) {
            NexusEngineeringDeckBar(
                selectedTab = selectedDeckTab,
                onSelectTab = {
                    listener.onHapticTick()
                    selectedDeckTab = it
                },
                ctrlArmed = ctrlArmed,
                onToggleCtrl = {
                    listener.onHapticTick()
                    ctrlArmed = !ctrlArmed
                },
                onSendKeyEvent = { code, withCtrl ->
                    listener.onHapticTick()
                    ctrlArmed = false
                    listener.onSendSpecialKey(code, withCtrl)
                },
                onInsertText = { token ->
                    listener.onHapticTick()
                    ctrlArmed = false
                    listener.onCommitText(token)
                },
                privacyDecision = privacyDecision,
                contextKind = contextKind,
                activeMode = activeMode,
                effectiveLayout = effectiveLayout,
                palette = palette,
                inputConnectionProvider = inputConnectionProvider,
                suggestContent = {
                    ContextRibbonStrip(
                        palette = palette,
                        contextKind = contextKind,
                        config = config,
                        lexicon = lexicon,
                        composingPrefix = composingPrefix,
                        prevWord = prevWord,
                        onInsertToken = { token ->
                            listener.onHapticTick()
                            listener.onCommitText(token)
                        },
                        onInsertCompletion = { prefix, word ->
                            listener.onHapticTick()
                            listener.onPickSuggestion(prefix, word)
                        }
                    )
                }
            )
        }

        AnimatedVisibility(visible = manualHudToggle && !privacyDecision.bypass) {
            DualSubstrateTerminalHudStrip(
                controller = hudController,
                privacyDecision = privacyDecision,
                palette = palette,
                inputConnectionProvider = inputConnectionProvider,
                terminalContext = contextKind == KeyboardContextKind.TERMINAL,
                surface = surface
            )
        }

        // A deck too narrow to show a result shows it here, above the keys.
        if (CenterDeckModel.reviewAboveKeys(deckMode, decksOpen) &&
            !showAiPanel && !manualHudToggle && !privacyDecision.bypass
        ) {
            DeckReviewStrip(
                controller = hudController,
                privacyDecision = privacyDecision,
                palette = palette,
                inputConnectionProvider = inputConnectionProvider,
                terminalContext = contextKind == KeyboardContextKind.TERMINAL
            )
        }

        clipQuery?.let { query ->
            ClipSearchStrip(
                history = clipHistory,
                query = query,
                palette = palette,
                onInsertClip = { text ->
                    listener.onHapticTick()
                    clipQuery = null
                    listener.onInsertClip(text)
                },
                onClose = { clipQuery = null }
            )
        }

        if (showClipboardDrawer && !privacyDecision.bypass) {
            NexusClipboardDrawer(
                repository = clipboardRepository,
                history = clipHistory,
                privacyDecision = privacyDecision,
                palette = palette,
                drawerHeight = matrixHeightDp,
                isWideUnfolded = isUnfoldedWidePosture,
                onInsertSnippet = { snippet ->
                    listener.onHapticTick()
                    listener.onInsertClip(snippet)
                },
                onSearch = {
                    listener.onHapticTick()
                    showClipboardDrawer = false
                    clipQuery = ""
                },
                onPinCurrentSelectionFromEditor = {
                    inputConnectionProvider()?.getSelectedText(0)?.toString()
                },
                onCloseDrawer = {
                    listener.onHapticTick()
                    showClipboardDrawer = false
                }
            )
        } else {
            when {
                activeMode == ImeLayoutMode.ONE_HANDED_LEFT ||
                    activeMode == ImeLayoutMode.ONE_HANDED_RIGHT -> {
                    val dockedRight = activeMode == ImeLayoutMode.ONE_HANDED_RIGHT
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        if (dockedRight) {
                            OneHandedDockSwapRail(
                                palette = palette,
                                pointRight = false,
                                heightDp = (config.keyHeightDp * 4.8f).dp,
                                onSwap = { listener.onSwapOneHandedSide(toRight = false) }
                            )
                        }
                        Box(modifier = Modifier.weight(1f)) {
                            StandardStaggeredKeyMatrix(
                                config = config,
                                palette = palette,
                                shiftState = shiftState,
                                keyPage = keyPage,
                                terminalContext = contextKind == KeyboardContextKind.TERMINAL,
                                onKeyTap = handleKeyTap,
                                listener = matrixListener
                            )
                        }
                        if (!dockedRight) {
                            OneHandedDockSwapRail(
                                palette = palette,
                                pointRight = true,
                                heightDp = (config.keyHeightDp * 4.8f).dp,
                                onSwap = { listener.onSwapOneHandedSide(toRight = true) }
                            )
                        }
                    }
                }

                effectiveLayout == EffectiveLayout.SPLIT -> {
                    SamsungSplitKeyMatrix(
                        config = config,
                        gutterDp = gutterDp,
                        palette = palette,
                        shiftState = shiftState,
                        keyPage = keyPage,
                        terminalContext = contextKind == KeyboardContextKind.TERMINAL,
                        onKeyTap = handleKeyTap,
                        listener = matrixListener,
                        showCenterDeck = deckMode != CenterDeckMode.HIDDEN,
                        centerDeck = {
                            CenterDeck(
                                mode = deckMode,
                                gutterDp = gutterDp,
                                contextKind = contextKind,
                                privacyDecision = privacyDecision,
                                controller = hudController,
                                palette = palette,
                                selection = selection,
                                reviewHere = !showAiPanel && !manualHudToggle,
                                inputConnectionProvider = inputConnectionProvider,
                                onTool = { tool -> listener.onDeckTool(tool) },
                                onOpenAiPanel = triggerAiActions,
                                onHaptic = { listener.onHapticTick() },
                                decksOpen = decksOpen,
                                onToggleDecks = { decksOpen = !decksOpen },
                                surface = surface
                            )
                        }
                    )
                }

                else -> {
                    StandardStaggeredKeyMatrix(
                        config = config,
                        palette = palette,
                        shiftState = shiftState,
                        keyPage = keyPage,
                        terminalContext = contextKind == KeyboardContextKind.TERMINAL,
                        onKeyTap = handleKeyTap,
                        listener = matrixListener
                    )
                }
            }
        }
    }
}

/** Measure after navigation insets so the deck and both key panes use the same usable width. */
@Composable
private fun KeyboardColumn(modifier: Modifier, content: @Composable ColumnScope.(Int) -> Unit) {
    BoxWithConstraints(modifier) {
        val widthDp = maxWidth.value.toInt()
        Column(Modifier.fillMaxWidth()) { content(widthDp) }
    }
}

@Composable
private fun GboardQuickRibbonHeader(
    palette: ImeThemePalette,
    activeMode: ImeLayoutMode,
    privacyDecision: PrivacyDecision,
    manualShieldOn: Boolean,
    hudExpanded: Boolean,
    clipboardOpen: Boolean,
    aiPanelOpen: Boolean,
    listening: Boolean,
    onToggleToolDrawer: () -> Unit,
    onToggleClipboardDrawer: () -> Unit,
    onCycleLayoutMode: () -> Unit,
    onTriggerAutoEnhance: () -> Unit,
    onToggleTerminalHud: () -> Unit,
    onToggleManualShield: () -> Unit,
    onOpenSettings: () -> Unit,
    onSwitchVoice: () -> Unit
) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .height(46.dp)
            .background(palette.ribbonBackground)
            .padding(horizontal = 6.dp),
        horizontalArrangement = Arrangement.SpaceBetween,
        verticalAlignment = Alignment.CenterVertically
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            RibbonIconBtn(Icons.Default.Apps, "Tools", palette.keyLabelPrimary, onClick = onToggleToolDrawer)
            RibbonIconBtn(
                icon = Icons.Default.ContentPaste,
                contentDesc = "Governed Clipboard",
                tint = when {
                    privacyDecision.bypass -> palette.keyLabelSecondary.copy(alpha = 0.4f)
                    clipboardOpen -> Color(0xFF38BDF8)
                    else -> palette.keyLabelPrimary
                },
                enabled = !privacyDecision.bypass,
                onClick = onToggleClipboardDrawer
            )
            RibbonIconBtn(
                icon = Icons.Default.Keyboard,
                contentDesc = "Layout: ${activeMode.label}",
                tint = palette.keyLabelPrimary,
                onClick = onCycleLayoutMode
            )
        }

        if (privacyDecision.bypass) {
            Surface(
                shape = RoundedCornerShape(12.dp),
                color = palette.bypassBadgeTint.copy(alpha = 0.16f),
                border = BorderStroke(1.dp, palette.bypassBadgeTint.copy(alpha = 0.5f)),
                modifier = Modifier.clickable(onClick = onToggleManualShield)
            ) {
                Row(
                    modifier = Modifier.padding(horizontal = 8.dp, vertical = 3.dp),
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Icon(
                        imageVector = Icons.Default.Lock,
                        contentDescription = null,
                        tint = palette.bypassBadgeTint,
                        modifier = Modifier.size(12.dp)
                    )
                    Spacer(Modifier.width(4.dp))
                    Text(
                        text = if (manualShieldOn) "Shield ON (Tap to lift)" else "Zero-Telemetry",
                        color = palette.bypassBadgeTint,
                        fontSize = 10.sp,
                        fontWeight = FontWeight.SemiBold
                    )
                }
            }
        }

        Row(verticalAlignment = Alignment.CenterVertically) {
            RibbonIconBtn(
                icon = Icons.Default.AutoAwesome,
                contentDesc = "AI actions",
                tint = when {
                    privacyDecision.bypass -> palette.keyLabelSecondary.copy(alpha = 0.35f)
                    aiPanelOpen -> Color(0xFF34D399)
                    else -> Color(0xFF38BDF8)
                },
                enabled = !privacyDecision.bypass,
                onClick = onTriggerAutoEnhance
            )
            RibbonIconBtn(
                icon = Icons.Default.Terminal,
                contentDesc = "Dual-Substrate HUD",
                tint = when {
                    privacyDecision.bypass -> palette.keyLabelSecondary.copy(alpha = 0.35f)
                    hudExpanded -> Color(0xFF34D399)
                    else -> palette.keyLabelPrimary
                },
                enabled = !privacyDecision.bypass,
                onClick = onToggleTerminalHud
            )
            RibbonIconBtn(
                icon = if (manualShieldOn || privacyDecision.bypass) Icons.Default.Lock
                else Icons.Default.LockOpen,
                contentDesc = "Privacy Shield",
                tint = if (manualShieldOn) palette.bypassBadgeTint else palette.keyLabelSecondary,
                onClick = onToggleManualShield
            )
            RibbonIconBtn(
                icon = Icons.Default.Settings,
                contentDesc = "OSIRIS IME Settings",
                tint = palette.keyLabelPrimary,
                onClick = onOpenSettings
            )
            RibbonIconBtn(
                icon = Icons.Default.Mic,
                contentDesc = if (listening) "Stop dictation" else "Voice typing",
                tint = if (listening) Color(0xFFEF4444) else palette.keyLabelPrimary,
                onClick = onSwitchVoice
            )
        }
    }
}

@Composable
private fun RibbonIconBtn(
    icon: ImageVector,
    contentDesc: String,
    tint: Color,
    enabled: Boolean = true,
    onClick: () -> Unit
) {
    IconButton(
        onClick = onClick,
        enabled = enabled,
        modifier = Modifier.size(42.dp)
    ) {
        Icon(
            imageVector = icon,
            contentDescription = contentDesc,
            tint = tint,
            modifier = Modifier.size(21.dp)
        )
    }
}

/**
 * Phase-3 context-aware ribbon: TERMINAL contexts get the 1-row scrollable
 * shell snippet strip (inserted without a trailing newline); PROSE contexts
 * get a clean 3-slot AOSP unigram/bigram completion bar. The broken hardcoded
 * `/legit list`, `/status`, `/audit`, `~/src/`, and `dna::}{::lang` chips are gone.
 */
@Composable
private fun ContextRibbonStrip(
    palette: ImeThemePalette,
    contextKind: KeyboardContextKind,
    config: ImeConfig,
    lexicon: AospLexicon?,
    composingPrefix: String,
    prevWord: String,
    onInsertToken: (String) -> Unit,
    onInsertCompletion: (String, String) -> Unit
) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .background(palette.ribbonBackground)
            .horizontalScroll(rememberScrollState())
            .padding(horizontal = 8.dp, vertical = 4.dp),
        horizontalArrangement = Arrangement.spacedBy(6.dp),
        verticalAlignment = Alignment.CenterVertically
    ) {
        if (contextKind == KeyboardContextKind.TERMINAL && config.showTerminalSnippetBar) {
            val snippets = KeyboardContextClassifier.TERMINAL_SNIPPETS + config.customSnippets
            snippets.forEach { snippet ->
                RibbonChip(palette = palette, text = snippet, mono = true) {
                    onInsertToken(snippet)
                }
            }
        } else if (contextKind == KeyboardContextKind.PROSE) {
            val suggestions = if (lexicon != null) {
                val byPrefix = lexicon.completions(composingPrefix, 3)
                if (byPrefix.isNotEmpty()) byPrefix else lexicon.nextWordSuggestions(prevWord, 3)
            } else {
                emptyList()
            }
            if (suggestions.isEmpty()) {
                Text(
                    text = "AOSP lexicon ready — type to get completions",
                    color = palette.keyLabelSecondary,
                    fontSize = 11.sp
                )
            }
            suggestions.forEach { word ->
                RibbonChip(palette = palette, text = word, mono = false) {
                    onInsertCompletion(composingPrefix, word)
                }
            }
        }
    }
}

@Composable
private fun RibbonChip(
    palette: ImeThemePalette,
    text: String,
    mono: Boolean,
    onClick: () -> Unit
) {
    Surface(
        shape = RoundedCornerShape(8.dp),
        color = palette.modifierKeyContainer,
        border = BorderStroke(1.dp, palette.keyBorder),
        modifier = Modifier.clickable(onClick = onClick)
    ) {
        Text(
            text = text,
            color = palette.keyLabelPrimary,
            fontFamily = if (mono) FontFamily.Monospace else FontFamily.Default,
            fontSize = if (mono) 12.sp else 15.sp,
            modifier = Modifier.padding(horizontal = 14.dp, vertical = 7.dp)
        )
    }
}

@Composable
private fun SamsungSplitKeyMatrix(
    config: ImeConfig,
    gutterDp: Int,
    palette: ImeThemePalette,
    shiftState: ShiftState,
    keyPage: KeyPage,
    terminalContext: Boolean,
    onKeyTap: (KeySpec, Boolean) -> Unit,
    listener: KeyboardActionListener,
    showCenterDeck: Boolean = false,
    /** Drawn over the gap between the halves; the key rows themselves are unchanged. */
    centerDeck: @Composable () -> Unit = {}
) {
    val rowHeight = config.keyHeightDp.dp
    val gutterWidth = gutterDp.dp

    val letterPanes = remember(config.showNumberRow, terminalContext) {
        // Phase-2.3 exact split geometry from the pure layout model (5.0f per pane row)
        KeyboardLayoutModel.splitPanes(config.showNumberRow, terminalContext)
    }
    val boards = remember(letterPanes) {
        TouchBoard(letterPanes.first, TouchZone.SPLIT_LEFT) to TouchBoard(letterPanes.second, TouchZone.SPLIT_RIGHT)
    }
    val onLetters = keyPage == KeyPage.ALPHA
    val (leftRows, rightRows) = if (onLetters) {
        letterPanes
    } else {
        // Symbol pages keep the legacy per-page maps, zipped into pane rows.
        val (r2L, r2R) = when (keyPage) {
            KeyPage.ALPHA -> SamsungFoldKeyMaps.alphaRow2Left to SamsungFoldKeyMaps.alphaRow2Right
            KeyPage.SYMBOLS_PRIMARY -> SamsungFoldKeyMaps.sym1Row2Left to SamsungFoldKeyMaps.sym1Row2Right
            KeyPage.SYMBOLS_SECONDARY -> SamsungFoldKeyMaps.sym2Row2Left to SamsungFoldKeyMaps.sym2Row2Right
        }
        val (r3L, r3R) = when (keyPage) {
            KeyPage.ALPHA -> SamsungFoldKeyMaps.alphaRow3Left to SamsungFoldKeyMaps.alphaRow3Right
            KeyPage.SYMBOLS_PRIMARY -> SamsungFoldKeyMaps.sym1Row3Left to SamsungFoldKeyMaps.sym1Row3Right
            KeyPage.SYMBOLS_SECONDARY -> SamsungFoldKeyMaps.sym2Row3Left to SamsungFoldKeyMaps.sym2Row3Right
        }
        val (r4L, r4R) = when (keyPage) {
            KeyPage.ALPHA -> SamsungFoldKeyMaps.alphaRow4Left to SamsungFoldKeyMaps.alphaRow4Right
            KeyPage.SYMBOLS_PRIMARY -> SamsungFoldKeyMaps.sym1Row4Left to SamsungFoldKeyMaps.sym1Row4Right
            KeyPage.SYMBOLS_SECONDARY -> SamsungFoldKeyMaps.sym2Row4Left to SamsungFoldKeyMaps.sym2Row4Right
        }
        val pageSwitchLabel = "ABC"
        val row5Left = listOf(
            KeySpec(pageSwitchLabel, weight = 1.15f, role = KeyRole.PAGE_SWITCH),
            KeySpec(",", "/", weight = 0.95f, role = KeyRole.PUNCTUATION),
            KeySpec("EN(US)", weight = 2.90f, role = KeyRole.SPACE)
        )
        val row5Right = listOf(
            KeySpec("EN(US)", weight = 2.90f, role = KeyRole.SPACE),
            KeySpec(".", "?", weight = 0.95f, role = KeyRole.PUNCTUATION),
            KeySpec("↵", weight = 1.35f, role = KeyRole.ENTER)
        )
        val left = mutableListOf<List<KeySpec>>()
        val right = mutableListOf<List<KeySpec>>()
        if (config.showNumberRow) {
            left += SamsungFoldKeyMaps.numberLeft
            right += SamsungFoldKeyMaps.numberRight
        }
        left += listOf(r2L, r3L, r4L, row5Left)
        right += listOf(r2R, r3R, r4R, row5Right)
        left to right
    }

    Box(modifier = Modifier.fillMaxWidth()) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = KeyboardLayoutModel.SPLIT_EDGE_DP.dp, vertical = 2.5.dp)
        ) {
            leftRows.forEachIndexed { index, lrow ->
                val isNumberRow = index == 0 && config.showNumberRow
                val h = if (isNumberRow) (rowHeight * (config.numberRowHeightPercent / 100f)) else rowHeight
                SplitRowContainer(gutterWidth = gutterWidth, leftContent = {
                    RenderKeyGroup(
                        lrow, h, config, palette, shiftState, keyPage, onKeyTap, listener,
                        board = boards.first.takeIf { onLetters }, rowIndex = index
                    )
                }, rightContent = {
                    RenderKeyGroup(
                        rightRows[index], h, config, palette, shiftState, keyPage, onKeyTap, listener,
                        board = boards.second.takeIf { onLetters }, rowIndex = index
                    )
                })
            }
        }
        // Same size as the rows above and centred on the gap spacer, so it never moves a key.
        if (showCenterDeck && gutterWidth > 0.dp) {
            Box(
                modifier = Modifier
                    .matchParentSize()
                    .padding(vertical = 2.5.dp),
                contentAlignment = Alignment.Center
            ) {
                Box(
                    modifier = Modifier
                        .width(gutterWidth)
                        .fillMaxHeight()
                ) {
                    centerDeck()
                }
            }
        }
    }
}

@Composable
private fun StandardStaggeredKeyMatrix(
    config: ImeConfig,
    palette: ImeThemePalette,
    shiftState: ShiftState,
    keyPage: KeyPage,
    terminalContext: Boolean,
    onKeyTap: (KeySpec, Boolean) -> Unit,
    listener: KeyboardActionListener
) {
    val rowHeight = config.keyHeightDp.dp

    val letterRows = remember(config.showNumberRow, terminalContext) {
        // Phase-2.2 exact unified geometry from the pure layout model (10.0f per row)
        KeyboardLayoutModel.unifiedRows(config.showNumberRow, terminalContext)
    }
    val board = remember(letterRows) { TouchBoard(letterRows) }
    val onLetters = keyPage == KeyPage.ALPHA
    val rows = if (onLetters) {
        letterRows
    } else {
        val r2 = when (keyPage) {
            KeyPage.ALPHA -> SamsungFoldKeyMaps.alphaRow2Left + SamsungFoldKeyMaps.alphaRow2Right
            KeyPage.SYMBOLS_PRIMARY -> SamsungFoldKeyMaps.sym1Row2Left + SamsungFoldKeyMaps.sym1Row2Right
            KeyPage.SYMBOLS_SECONDARY -> SamsungFoldKeyMaps.sym2Row2Left + SamsungFoldKeyMaps.sym2Row2Right
        }
        val r3 = when (keyPage) {
            KeyPage.ALPHA -> SamsungFoldKeyMaps.alphaRow3Left + SamsungFoldKeyMaps.alphaRow3Right
            KeyPage.SYMBOLS_PRIMARY -> SamsungFoldKeyMaps.sym1Row3Left + SamsungFoldKeyMaps.sym1Row3Right
            KeyPage.SYMBOLS_SECONDARY -> SamsungFoldKeyMaps.sym2Row3Left + SamsungFoldKeyMaps.sym2Row3Right
        }
        val r4 = when (keyPage) {
            KeyPage.ALPHA -> SamsungFoldKeyMaps.alphaRow4Left + SamsungFoldKeyMaps.alphaRow4Right
            KeyPage.SYMBOLS_PRIMARY -> SamsungFoldKeyMaps.sym1Row4Left + SamsungFoldKeyMaps.sym1Row4Right
            KeyPage.SYMBOLS_SECONDARY -> SamsungFoldKeyMaps.sym2Row4Left + SamsungFoldKeyMaps.sym2Row4Right
        }
        val r5 = listOf(
            KeySpec("ABC", weight = 1.35f, role = KeyRole.PAGE_SWITCH),
            KeySpec(",", "/", weight = 1.0f, role = KeyRole.PUNCTUATION),
            KeySpec("OSIRIS • EN(US)", weight = 4.9f, role = KeyRole.SPACE),
            KeySpec(".", "?", weight = 1.0f, role = KeyRole.PUNCTUATION),
            KeySpec("↵", weight = 1.45f, role = KeyRole.ENTER)
        )
        val number = if (config.showNumberRow) {
            SamsungFoldKeyMaps.numberLeft + SamsungFoldKeyMaps.numberRight
        } else {
            null
        }
        listOfNotNull(number, r2, r3, r4, r5)
    }

    Column(
        modifier = Modifier
            .fillMaxWidth()
            .padding(horizontal = 2.dp, vertical = 2.5.dp)
    ) {
        rows.forEachIndexed { index, row ->
            val isNumberRow = index == 0 && config.showNumberRow
            val h = if (isNumberRow) (rowHeight * (config.numberRowHeightPercent / 100f)) else rowHeight
            Row(modifier = Modifier.fillMaxWidth()) {
                RenderKeyGroup(
                    row, h, config, palette, shiftState, keyPage, onKeyTap, listener,
                    board = board.takeIf { onLetters }, rowIndex = index
                )
            }
        }
    }
}

@Composable
private fun SplitRowContainer(
    gutterWidth: Dp,
    leftContent: @Composable RowScope.() -> Unit,
    rightContent: @Composable RowScope.() -> Unit
) {
    Row(
        modifier = Modifier.fillMaxWidth(),
        verticalAlignment = Alignment.CenterVertically
    ) {
        Row(
            modifier = Modifier.weight(1f),
            verticalAlignment = Alignment.CenterVertically,
            content = leftContent
        )
        Spacer(modifier = Modifier.width(gutterWidth))
        Row(
            modifier = Modifier.weight(1f),
            verticalAlignment = Alignment.CenterVertically,
            content = rightContent
        )
    }
}

@Composable
private fun RowScope.RenderKeyGroup(
    keys: List<KeySpec>,
    rowHeight: Dp,
    config: ImeConfig,
    palette: ImeThemePalette,
    shiftState: ShiftState,
    keyPage: KeyPage,
    onKeyTap: (KeySpec, Boolean) -> Unit,
    listener: KeyboardActionListener,
    /** The letter keys' geometry; null on the symbol pages, where every tap types what it hits. */
    board: TouchBoard? = null,
    rowIndex: Int = 0
) {
    KeyboardLayoutModel.keySlots(keys).forEachIndexed { slotIndex, slot ->
        val spec = slot.spec
        val aim: (Offset, IntSize) -> KeySpec = { at, size ->
            if (board == null || size.width == 0 || size.height == 0) {
                spec
            } else {
                listener.onAimedKey(board.touch(rowIndex, slotIndex, at.x / size.width, at.y / size.height))
            }
        }
        val modifier = Modifier
            .weight(slot.touchWeight)
            .height(rowHeight + KEY_GAP_V * 2)
        when (spec.role) {
            KeyRole.SPACER -> Unit
            KeyRole.SPACE -> SpacebarTrackpadKey(
                slot = slot,
                modifier = modifier,
                config = config,
                palette = palette,
                extendSelection = shiftState != ShiftState.LOWER,
                onTapSpace = { at, size -> onKeyTap(aim(at, size), false) },
                onMoveCursor = { delta, extend -> listener.onMoveCursor(delta, extend) },
                onHapticTick = { listener.onHapticTick() }
            )

            KeyRole.BACKSPACE -> BackspaceSwipeRepeatKey(
                slot = slot,
                modifier = modifier,
                config = config,
                palette = palette,
                onBackspaceChar = {
                    listener.onHapticTick()
                    listener.onBackspaceChar()
                },
                onSwipeDeleteWords = { words, finalized ->
                    listener.onSwipeDeleteWords(words, finalized)
                },
                onCancelSwipe = { listener.onCancelSwipeDelete() },
                onHapticTick = { listener.onHapticTick() }
            )

            else -> StandardTactileKey(
                slot = slot,
                modifier = modifier,
                config = config,
                palette = palette,
                shiftState = shiftState,
                keyPage = keyPage,
                onKeyTap = onKeyTap,
                aim = aim
            )
        }
    }
}

/** The visible key, inset from its touch area by the gap and any folded-in spacer. */
@Composable
private fun KeyFace(
    slot: KeySlot,
    color: Color,
    showBorder: Boolean,
    borderColor: Color,
    content: @Composable BoxScope.() -> Unit
) {
    val shape = RoundedCornerShape(7.dp)
    Row(
        modifier = Modifier
            .fillMaxSize()
            .padding(horizontal = KEY_GAP_H, vertical = KEY_GAP_V)
    ) {
        if (slot.leading > 0f) Spacer(Modifier.weight(slot.leading))
        Box(
            modifier = Modifier
                .weight(slot.spec.weight)
                .fillMaxHeight()
                .clip(shape)
                .background(color)
                .border(1.dp, if (showBorder) borderColor else Color.Transparent, shape),
            contentAlignment = Alignment.Center,
            content = content
        )
        if (slot.trailing > 0f) Spacer(Modifier.weight(slot.trailing))
    }
}

/**
 * True when the finger lifts near where it went down. A small slide still types the key;
 * only a long slide away cancels it.
 */
private suspend fun AwaitPointerEventScope.awaitKeyRelease(
    down: PointerInputChange,
    cancelPx: Float
): Boolean {
    while (true) {
        val change = awaitPointerEvent().changes.firstOrNull { it.id == down.id } ?: return false
        if (change.changedToUpIgnoreConsumed()) {
            change.consume()
            return (change.position - down.position).getDistance() <= cancelPx
        }
        if (!change.pressed) return false
        change.consume()
    }
}

@Composable
private fun StandardTactileKey(
    slot: KeySlot,
    modifier: Modifier,
    config: ImeConfig,
    palette: ImeThemePalette,
    shiftState: ShiftState,
    keyPage: KeyPage,
    onKeyTap: (KeySpec, Boolean) -> Unit,
    /** The key a tap here was meant for; a long press always means the key it is on. */
    aim: (Offset, IntSize) -> KeySpec
) {
    val spec = slot.spec
    val currentOnKeyTap by rememberUpdatedState(onKeyTap)
    val currentAim by rememberUpdatedState(aim)
    var isPressed by remember { mutableStateOf(false) }

    val baseContainer = when (spec.role) {
        KeyRole.NUMBER -> palette.numberKeyContainer
        KeyRole.ENTER -> palette.actionKeyContainer
        KeyRole.SHIFT -> if (shiftState != ShiftState.LOWER) {
            palette.actionKeyContainer.copy(alpha = 0.78f)
        } else {
            palette.modifierKeyContainer
        }
        KeyRole.PAGE_SWITCH, KeyRole.PUNCTUATION -> palette.modifierKeyContainer
        else -> palette.alphaKeyContainer
    }
    val bgColor = if (isPressed) palette.actionKeyContainer.copy(alpha = config.themePreset.pressedAlpha) else baseContainer

    Box(
        modifier = modifier.pointerInput(spec, config.longPressDelayMs) {
            val cancelPx = 80.dp.toPx()
            awaitEachGesture {
                val down = awaitFirstDown(requireUnconsumed = false)
                down.consume()
                isPressed = true
                try {
                    val released = withTimeoutOrNull(config.longPressDelayMs.toLong()) {
                        awaitKeyRelease(down, cancelPx)
                    }
                    if (released == null) {
                        currentOnKeyTap(spec, true)
                        awaitKeyRelease(down, cancelPx)
                    } else if (released) {
                        currentOnKeyTap(currentAim(down.position, size), false)
                    }
                } finally {
                    isPressed = false
                }
            }
        }
    ) {
        KeyFace(slot, bgColor, config.showKeyBorders, palette.keyBorder) {
            when (spec.role) {
                KeyRole.ENTER -> {
                    Icon(
                        imageVector = Icons.AutoMirrored.Filled.KeyboardReturn,
                        contentDescription = "Enter",
                        tint = palette.actionKeyLabel,
                        modifier = Modifier.size(22.dp)
                    )
                }

                KeyRole.SHIFT -> {
                    val shiftLabel = when (shiftState) {
                        ShiftState.LOWER -> "⇧"
                        ShiftState.SHIFTED -> "⬆"
                        ShiftState.CAPS_LOCK -> "⇪"
                    }
                    Text(
                        text = shiftLabel,
                        color = palette.keyLabelPrimary,
                        fontSize = 19.sp,
                        fontWeight = FontWeight.Bold
                    )
                }

                else -> {
                    val displayPrimary = if (keyPage == KeyPage.ALPHA &&
                        spec.role == KeyRole.ALPHA &&
                        shiftState != ShiftState.LOWER
                    ) {
                        spec.primary.uppercase()
                    } else {
                        spec.primary
                    }

                    Text(
                        text = displayPrimary,
                        color = palette.keyLabelPrimary,
                        fontSize = if (displayPrimary.length > 1) {
                            13.sp
                        } else {
                            (config.keyHeightDp * 0.38f).coerceIn(17f, 23f).sp
                        },
                        fontWeight = FontWeight.Medium
                    )

                    if (config.showSecondaryHints && spec.secondary != null) {
                        Text(
                            text = spec.secondary,
                            color = palette.keyLabelSecondary,
                            fontSize = 10.sp,
                            modifier = Modifier
                                .align(Alignment.TopEnd)
                                .padding(top = 2.dp, end = 4.dp)
                        )
                    }
                }
            }
        }
    }
}

@Composable
private fun SpacebarTrackpadKey(
    slot: KeySlot,
    modifier: Modifier,
    config: ImeConfig,
    palette: ImeThemePalette,
    extendSelection: Boolean,
    onTapSpace: (Offset, IntSize) -> Unit,
    onMoveCursor: (Int, Boolean) -> Unit,
    onHapticTick: () -> Unit
) {
    val density = LocalDensity.current
    val stepPx = with(density) { 14.dp.toPx() }
    val currentOnMove by rememberUpdatedState(onMoveCursor)
    val currentOnTap by rememberUpdatedState(onTapSpace)
    val currentExtend by rememberUpdatedState(extendSelection)
    val currentOnHaptic by rememberUpdatedState(onHapticTick)

    var isTracking by remember { mutableStateOf(false) }

    Box(
        modifier = modifier
            .semantics { contentDescription = "Space" }
            .pointerInput(config.spacebarTrackpadEnabled, stepPx) {
            // A deliberate slide starts the trackpad; a wobbly tap still types a space.
            val startPx = 24.dp.toPx()
            awaitEachGesture {
                val down = awaitFirstDown(requireUnconsumed = false)
                down.consume()
                var dragging = false
                var lastX = down.position.x
                var accumPx = 0f
                try {
                    while (true) {
                        val change = awaitPointerEvent().changes
                            .firstOrNull { it.id == down.id } ?: break
                        if (change.changedToUpIgnoreConsumed()) {
                            change.consume()
                            if (!dragging) currentOnTap(down.position, size)
                            break
                        }
                        if (!change.pressed) break
                        change.consume()
                        if (!dragging && config.spacebarTrackpadEnabled &&
                            abs(change.position.x - down.position.x) > startPx
                        ) {
                            dragging = true
                            isTracking = true
                            lastX = change.position.x
                        }
                        if (dragging) {
                            accumPx += change.position.x - lastX
                            lastX = change.position.x
                            val steps = (accumPx / stepPx).toInt()
                            if (steps != 0) {
                                accumPx -= steps * stepPx
                                currentOnHaptic()
                                currentOnMove(steps, currentExtend)
                            }
                        }
                    }
                } finally {
                    isTracking = false
                }
            }
        }
    ) {
        KeyFace(
            slot,
            if (isTracking) palette.actionKeyContainer.copy(alpha = 0.40f) else palette.alphaKeyContainer,
            config.showKeyBorders,
            palette.keyBorder
        ) {
            Text(
                text = if (isTracking) "◄  Trackpad  ►" else "Space",
                color = palette.keyLabelPrimary,
                maxLines = 1,
                fontSize = 12.sp,
                fontWeight = FontWeight.Medium
            )
        }
    }
}

@Composable
private fun BackspaceSwipeRepeatKey(
    slot: KeySlot,
    modifier: Modifier,
    config: ImeConfig,
    palette: ImeThemePalette,
    onBackspaceChar: () -> Unit,
    onSwipeDeleteWords: (wordCount: Int, finalized: Boolean) -> Unit,
    onCancelSwipe: () -> Unit,
    onHapticTick: () -> Unit
) {
    val density = LocalDensity.current
    val wordStepPx = with(density) { 26.dp.toPx() }
    // Swipe-delete needs a deliberate slide, so a drifting thumb doesn't remove words.
    val swipeStartPx = with(density) { 40.dp.toPx() }

    val currentOnBackspace by rememberUpdatedState(onBackspaceChar)
    val currentOnSwipeWords by rememberUpdatedState(onSwipeDeleteWords)
    val currentOnCancel by rememberUpdatedState(onCancelSwipe)

    var isPressedForRepeat by remember { mutableStateOf(false) }
    var isSwipingLeft by remember { mutableStateOf(false) }
    var activeWordCount by remember { mutableIntStateOf(0) }
    val repeatAfterMs = maxOf(420L, config.longPressDelayMs + 100L)

    LaunchedEffect(isPressedForRepeat, isSwipingLeft) {
        if (isPressedForRepeat && !isSwipingLeft) {
            delay(repeatAfterMs)
            while (isActive && isPressedForRepeat && !isSwipingLeft) {
                currentOnBackspace()
                delay(60L)
            }
        }
    }

    Box(
        modifier = modifier
            .pointerInput(Unit) {
                detectTapGestures(
                    onPress = {
                        isPressedForRepeat = true
                        currentOnBackspace()
                        tryAwaitRelease()
                        isPressedForRepeat = false
                    }
                )
            }
            .then(
                if (config.backspaceSwipeDeleteEnabled) {
                    Modifier.pointerInput(wordStepPx) {
                        var totalDx = 0f
                        detectHorizontalDragGestures(
                            onDragStart = {
                                totalDx = 0f
                                activeWordCount = 0
                            },
                            onDragEnd = {
                                if (isSwipingLeft && activeWordCount > 0) {
                                    currentOnSwipeWords(activeWordCount, true)
                                }
                                isSwipingLeft = false
                                isPressedForRepeat = false
                                activeWordCount = 0
                            },
                            onDragCancel = {
                                if (isSwipingLeft) currentOnCancel()
                                isSwipingLeft = false
                                isPressedForRepeat = false
                                activeWordCount = 0
                            },
                            onHorizontalDrag = { change, dragAmount ->
                                totalDx += dragAmount
                                if (isSwipingLeft || totalDx < -swipeStartPx) {
                                    change.consume()
                                    isSwipingLeft = true
                                    isPressedForRepeat = false
                                    val words = (abs(totalDx) / wordStepPx).toInt().coerceAtLeast(1)
                                    if (words != activeWordCount) {
                                        activeWordCount = words
                                        onHapticTick()
                                        currentOnSwipeWords(words, false)
                                    }
                                }
                            }
                        )
                    }
                } else {
                    Modifier
                }
            )
    ) {
        KeyFace(
            slot,
            if (isPressedForRepeat || isSwipingLeft) Color(0xFF7F1D1D) else palette.modifierKeyContainer,
            config.showKeyBorders,
            palette.keyBorder
        ) {
            if (isSwipingLeft && activeWordCount > 0) {
                Text(
                    text = "-${activeWordCount}w",
                    color = Color(0xFFFECACA),
                    fontSize = 11.sp,
                    fontWeight = FontWeight.Bold
                )
            } else {
                Icon(
                    imageVector = Icons.AutoMirrored.Filled.Backspace,
                    contentDescription = "Backspace",
                    tint = palette.keyLabelPrimary,
                    modifier = Modifier.size(21.dp)
                )
            }
        }
    }
}

@Composable
private fun OneHandedDockSwapRail(
    palette: ImeThemePalette,
    pointRight: Boolean,
    heightDp: Dp,
    onSwap: () -> Unit
) {
    Box(
        modifier = Modifier
            .width(44.dp)
            .height(heightDp)
            .background(palette.ribbonBackground)
            .clickable(
                interactionSource = remember { MutableInteractionSource() },
                indication = null,
                onClick = onSwap
            ),
        contentAlignment = Alignment.Center
    ) {
        Icon(
            imageVector = if (pointRight) {
                Icons.AutoMirrored.Filled.KeyboardArrowRight
            } else {
                Icons.AutoMirrored.Filled.KeyboardArrowLeft
            },
            contentDescription = "Swap One-Handed Side",
            tint = palette.keyLabelPrimary,
            modifier = Modifier.size(26.dp)
        )
    }
}
