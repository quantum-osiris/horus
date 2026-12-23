package org.osiris.android.keyboard.ime

import android.content.Context
import android.content.Intent
import android.content.res.Configuration
import android.graphics.Color
import android.hardware.display.DisplayManager
import android.inputmethodservice.InputMethodService
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.provider.Settings
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.util.Size
import android.view.Display
import android.view.KeyEvent
import android.view.View
import android.view.ViewGroup
import android.view.inputmethod.EditorInfo
import android.view.inputmethod.ExtractedTextRequest
import android.view.inputmethod.InlineSuggestionsRequest
import android.view.inputmethod.InlineSuggestionsResponse
import android.widget.LinearLayout
import android.widget.inline.InlinePresentationSpec
import androidx.autofill.inline.UiVersions
import androidx.autofill.inline.v1.InlineSuggestionUi
import androidx.core.view.ViewCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch
import org.osiris.android.governance.AstFirewallSys025
import org.osiris.android.governance.CapabilityGovernanceEngine
import org.osiris.android.governance.ClaimsFirewallSys024
import org.osiris.android.governance.ProvenanceClass
import org.osiris.android.keyboard.broker.KeyboardBrokerBinderClient
import org.osiris.android.keyboard.consumer.GlideGestureDecoder
import org.osiris.android.keyboard.consumer.KeyCenter
import org.osiris.android.keyboard.consumer.KeyboardLocaleSubtype
import org.osiris.android.keyboard.consumer.KeyboardThemeId
import org.osiris.android.keyboard.consumer.OfflineLexiconPredictor
import org.osiris.android.keyboard.consumer.SafeClipboardBuffer
import org.osiris.android.keyboard.consumer.TouchPoint
import org.osiris.android.keyboard.context.AndroidEditorBufferPort
import org.osiris.android.keyboard.context.ContextScope
import org.osiris.android.keyboard.context.EditorContextResolver
import org.osiris.android.keyboard.context.EnhancePreset
import org.osiris.android.keyboard.context.SovereignTextGuard
import org.osiris.android.keyboard.decks.AgentDeckAction
import org.osiris.android.keyboard.decks.DeckId
import org.osiris.android.keyboard.decks.DeckKeySpec
import org.osiris.android.keyboard.decks.LiteralIdentifierGuard
import org.osiris.android.keyboard.decks.ModifierKind
import org.osiris.android.keyboard.devdeck.DeveloperDeck
import org.osiris.android.keyboard.devdeck.IntentPreviewCardState
import org.osiris.android.keyboard.layout.FoldAdaptiveLayoutEngine
import org.osiris.android.keyboard.layout.FoldDisplayContext
import org.osiris.android.keyboard.layout.KeyboardGeometrySpec
import org.osiris.android.keyboard.layout.OneHandedDock
import org.osiris.android.keyboard.memory.EdgeMemoryAndProfilingGuard
import org.osiris.android.keyboard.memory.MemoryPressureAction
import org.osiris.android.keyboard.privacy.EditorFieldMetadata
import org.osiris.android.keyboard.privacy.PrivacyAssessment
import org.osiris.android.keyboard.privacy.PrivacyInputFilter
import org.osiris.android.keyboard.settings.KeyboardPreferencesSnapshot
import org.osiris.android.keyboard.settings.KeyboardPreferencesStore
import org.osiris.android.keyboard.settings.OperatingMode
import org.osiris.android.keyboard.settings.SubstrateRouteMode
import org.osiris.android.keyboard.ui.AdvanceStepPill
import org.osiris.android.keyboard.ui.MorphPreviewState
import org.osiris.android.keyboard.ui.NexusKeyboardSurface
import org.osiris.android.keyboard.ui.RibbonMorphState
import org.osiris.android.keyboard.voice.VoiceCompositionEngine
import org.osiris.android.keyboard.window.CompositePostureSignal
import org.osiris.android.keyboard.window.ImeWindowMode
import org.osiris.android.keyboard.window.ImeWindowModeController
import org.osiris.android.sdk.BrokerAdvanceStepSpec
import org.osiris.android.sdk.BrokerEnhanceRequest
import org.osiris.android.sdk.BrokerSurfaceTrust
import org.osiris.android.sdk.DispatchLifecyclePhase
import org.osiris.android.sdk.DualNodeProbeSnapshot
import org.osiris.android.sdk.ExecutionAdapterType
import org.osiris.android.sdk.ImeRuntimeGateway
import org.osiris.android.sdk.RouteHealthSnapshot
import java.security.SecureRandom
import java.util.concurrent.Executors

/**
 * Pure Kotlin + HostConnection-backed IME Composition Controller (AT-IME-01..07, AT-PERF-03, Reqs 1-5, 9, 10).
 *
 * Guarantees:
 * - Ordinary keyboard operation works 100% offline with zero network imports in `:keyboard`.
 * - Never persists raw keystrokes (`telemetryEvents` is permanently `emptyList()`).
 * - Never captures password/PIN/OTP/incognito fields or polls ClipboardManager in the background.
 * - Literal engineering tokens bypass autocorrect, normalization, smart-quotes, and auto-submit.
 */
class ImeCompositionSession(
    val developerDeck: DeveloperDeck = DeveloperDeck(),
    val voiceEngine: VoiceCompositionEngine = VoiceCompositionEngine(),
    val predictor: OfflineLexiconPredictor = OfflineLexiconPredictor(),
    val clipboardBuffer: SafeClipboardBuffer = SafeClipboardBuffer(),
    val governanceEngine: CapabilityGovernanceEngine = CapabilityGovernanceEngine(),
    private var hostConnection: ImeHostConnection? = null,
    var runtimeGateway: ImeRuntimeGateway? = null
) {
    private val textBuffer = StringBuilder()
    private var composingStart: Int = -1
    private var composingEnd: Int = -1
    private val sessionAckHmacKey = ByteArray(32).also { SecureRandom().nextBytes(it) }

    var cursorPosition: Int = 0
        private set

    var activeDeck: DeckId = DeckId.CONSUMER
        private set
    var activeLocale: KeyboardLocaleSubtype = KeyboardLocaleSubtype.EN_US
        private set
    var activeTheme: KeyboardThemeId = KeyboardThemeId.OSIRIS_OBSIDIAN
        private set
    var isShiftLatched: Boolean = false
        private set
    var isCapsLock: Boolean = false
        private set
    var stickyCtrlLatched: Boolean = false
        private set
    var stickyAltLatched: Boolean = false
        private set
    var preferredAdapterTarget: ExecutionAdapterType = ExecutionAdapterType.REMOTE_CLOUD_WORKER
        private set
    var lastNodeProbe: DualNodeProbeSnapshot = DualNodeProbeSnapshot()
        private set

    var activeFieldMetadata: EditorFieldMetadata = EditorFieldMetadata(
        hostPackageName = "org.osiris.android",
        inputTypeFlags = PrivacyInputFilter.TYPE_CLASS_TEXT,
        isPasswordOrPinVariation = false
    )
        private set

    var currentPrivacyAssessment: PrivacyAssessment = PrivacyInputFilter.evaluateField(activeFieldMetadata)
        private set

    // Immutable empty list: keystroke & input-event logging is permanently disabled.
    val telemetryEvents: List<String> = emptyList()

    val isOfflineTypingSupported: Boolean = true

    fun bindHostConnection(connection: ImeHostConnection?) {
        hostConnection = connection
    }

    fun selectDeck(deck: DeckId) {
        if (deck != activeDeck) {
            finishComposingSpan()
            activeDeck = deck
            stickyCtrlLatched = false
            stickyAltLatched = false
        }
    }

    fun selectLocale(locale: KeyboardLocaleSubtype) {
        finishComposingSpan()
        activeLocale = locale
    }

    fun selectTheme(theme: KeyboardThemeId) {
        activeTheme = theme
    }

    fun toggleShift(doubleTapCaps: Boolean = false) {
        if (doubleTapCaps) {
            isCapsLock = !isCapsLock
            isShiftLatched = isCapsLock
        } else if (isCapsLock) {
            isCapsLock = false
            isShiftLatched = false
        } else {
            isShiftLatched = !isShiftLatched
        }
    }

    fun toggleStickyModifier(kind: ModifierKind) {
        when (kind) {
            ModifierKind.CTRL -> stickyCtrlLatched = !stickyCtrlLatched
            ModifierKind.ALT -> stickyAltLatched = !stickyAltLatched
        }
    }

    fun toggleSubstrateTarget(): ExecutionAdapterType {
        preferredAdapterTarget = if (preferredAdapterTarget == ExecutionAdapterType.LOCAL_TERMUX) {
            ExecutionAdapterType.REMOTE_CLOUD_WORKER
        } else {
            ExecutionAdapterType.LOCAL_TERMUX
        }
        return preferredAdapterTarget
    }

    fun setSubstrateTarget(target: ExecutionAdapterType) {
        preferredAdapterTarget = target
    }

    fun submitSelectedTextForProcessing(
        selectedText: String,
        explicitUserTap: Boolean
    ): String {
        PrivacyInputFilter.assertIntentConversionPermitted(activeFieldMetadata, explicitUserTap)
        val trimmed = selectedText.trim()
        require(trimmed.isNotEmpty()) { "Explicit non-empty text selection is required." }
        ClaimsFirewallSys024.requireClean(trimmed, ProvenanceClass.SIMULATED)
        AstFirewallSys025.requireSafeCodePayload(trimmed, enforceZeroStubs = false)
        return trimmed
    }

    /**
     * Stages an OSIRIS CLI slash command (`/status`, `/enhance`, `/ask`, `/diff`, `/ledger`, `/sync`)
     * into [DeveloperDeck] (`PREVIEW_STAGED`) — NEVER auto-executing until explicit Confirm tap!
     */
    fun stageCliSlashIntent(
        slashCommand: String,
        requiresSelectionOrDraft: Boolean
    ): IntentPreviewCardState? {
        if (currentPrivacyAssessment.isRedactedSensitiveField) return null
        val contextSnippet = hostConnection?.getExplicitSelection()?.takeIf { it.isNotBlank() }
            ?: getCurrentText().takeIf { it.isNotBlank() }
        val composedPrompt = if (requiresSelectionOrDraft) {
            val body = contextSnippet ?: return null
            "$slashCommand ${body.trim()}"
        } else if (!contextSnippet.isNullOrBlank() && slashCommand in setOf("/ask", "/enhance")) {
            "$slashCommand ${contextSnippet.trim()}"
        } else {
            slashCommand.trim()
        }
        val clean = submitSelectedTextForProcessing(composedPrompt, explicitUserTap = true)
        return developerDeck.openIntentPreview(
            draftText = clean,
            fieldMetadata = activeFieldMetadata,
            explicitUserTap = true,
            adapterTarget = preferredAdapterTarget
        )
    }

    /**
     * Confirms the active preview and, when [runtimeGateway] is bound, executes the governed
     * dispatch through full cryptographic [VerifiedRuntimeAck] verification.
     */
    fun confirmAndExecuteStagedIntent(): IntentPreviewCardState? {
        val cur = developerDeck.getActivePreview() ?: return null
        val confirmed = if (cur.lifecyclePhase == DispatchLifecyclePhase.PREVIEW_STAGED) {
            developerDeck.confirmIntentPreview()
        } else {
            cur
        }
        val gw = runtimeGateway ?: return confirmed
        val outcome = gw.dispatchConfirmedIntent(
            intent = confirmed.previewIntent,
            intentDigestSha256 = confirmed.intentDigestSha256,
            hmacKey = sessionAckHmacKey
        )
        return developerDeck.applyDispatchOutcome(outcome, sessionAckHmacKey)
    }

    fun probeDualNodes(): DualNodeProbeSnapshot {
        val snap = runtimeGateway?.probeDualNodeStatus() ?: DualNodeProbeSnapshot(checkedAtEpochMs = System.currentTimeMillis())
        lastNodeProbe = snap
        return snap
    }

    fun cancelStagedOrRunningIntent(): IntentPreviewCardState? {
        val cur = developerDeck.getActivePreview() ?: return null
        runtimeGateway?.cancelInFlight(cur.previewIntent.taskId)
        return developerDeck.dismissPreview()
    }

    fun insertExplicitlySelectedResult(
        resultText: String,
        explicitUserTap: Boolean
    ): Long {
        PrivacyInputFilter.assertIntentConversionPermitted(activeFieldMetadata, explicitUserTap)
        val safeNoNewline = LiteralIdentifierGuard.sanitizeNoAutoNewline(resultText)
        return commitLiteralToken(safeNoNewline)
    }

    fun onStartInputField(metadata: EditorFieldMetadata): PrivacyAssessment {
        activeFieldMetadata = metadata
        currentPrivacyAssessment = PrivacyInputFilter.evaluateField(metadata)
        if (currentPrivacyAssessment.isRedactedSensitiveField) {
            clearBuffer()
            developerDeck.clearSensitiveSessionState()
        }
        return currentPrivacyAssessment
    }

    /**
     * NEXUS-IME-001 Section 2: Fold / unfold / tabletop / floating / rotation transition handler.
     * Adapts layout mode while strictly preserving active composing text, cursor offset,
     * and staged intent previews with zero unintended keystrokes.
     */
    fun onFoldPostureTransition(
        isInnerDisplayUnfolded: Boolean,
        screenWidthDp: Int,
        isHalfOpenedTabletop: Boolean = false,
        isLandscape: Boolean = false,
        isFloating: Boolean = false,
        oneHandedSide: String? = null,
        isExternalDisplay: Boolean = false
    ): org.osiris.android.keyboard.devdeck.KeyboardFoldLayoutMode {
        return developerDeck.updatePosture(
            isInnerDisplayUnfolded = isInnerDisplayUnfolded,
            screenWidthDp = screenWidthDp,
            isHalfOpenedTabletop = isHalfOpenedTabletop,
            isLandscape = isLandscape,
            isFloating = isFloating,
            oneHandedSide = oneHandedSide,
            isExternalDisplay = isExternalDisplay
        )
    }

    /**
     * Executes a registered NEXUS macro without ever bypassing HORUS governance (`NK-005`, `NK-012`):
     * - Blocked on redacted sensitive fields (`TYPE_NULL`, password, PIN, incognito).
     * - `INSERT` macros commit exact literal text with zero trailing submission newline.
     * - `SUGGEST` / `EXECUTE` / `APPROVE` macros stage into `DeveloperDeck.openIntentPreview` (`PREVIEW_STAGED`).
     */
    fun triggerNexusMacro(macroId: String, explicitUserTap: Boolean = true): IntentPreviewCardState? {
        if (!explicitUserTap || currentPrivacyAssessment.isRedactedSensitiveField) return null
        val macro = developerDeck.getMacro(macroId) ?: return null
        val safePayload = LiteralIdentifierGuard.sanitizeNoAutoNewline(macro.payload)
        return when (macro.category) {
            org.osiris.android.keyboard.devdeck.NexusActionCategory.INSERT -> {
                commitLiteralToken(safePayload, 1)
                null
            }
            org.osiris.android.keyboard.devdeck.NexusActionCategory.SUGGEST,
            org.osiris.android.keyboard.devdeck.NexusActionCategory.EXECUTE,
            org.osiris.android.keyboard.devdeck.NexusActionCategory.APPROVE -> {
                val validated = submitSelectedTextForProcessing(safePayload, explicitUserTap = true)
                developerDeck.openIntentPreview(
                    draftText = validated,
                    fieldMetadata = activeFieldMetadata,
                    explicitUserTap = true,
                    adapterTarget = preferredAdapterTarget,
                    actionCategory = macro.category
                )
            }
        }
    }

    fun onSelectionUpdated(newSelStart: Int, newSelEnd: Int, candidatesStart: Int, candidatesEnd: Int) {
        if (!currentPrivacyAssessment.isRedactedSensitiveField) {
            cursorPosition = newSelEnd.coerceIn(0, textBuffer.length)
            composingStart = candidatesStart
            composingEnd = candidatesEnd
        }
    }

    fun commitLiteralToken(rawToken: String, newCursorPosition: Int = 1): Long {
        val startNs = System.nanoTime()
        finishComposingSpan()
        hostConnection?.commitLiteral(rawToken, newCursorPosition)
        if (!currentPrivacyAssessment.isRedactedSensitiveField) {
            val safePos = cursorPosition.coerceIn(0, textBuffer.length)
            textBuffer.insert(safePos, rawToken)
            cursorPosition = if (newCursorPosition > 0) {
                (safePos + rawToken.length).coerceIn(0, textBuffer.length)
            } else {
                safePos
            }
        }
        if (!isCapsLock) isShiftLatched = false
        return System.nanoTime() - startNs
    }

    fun commitText(text: String, newCursorPosition: Int = 1): Long {
        val startNs = System.nanoTime()
        hostConnection?.commitLiteral(text, newCursorPosition)
        if (!currentPrivacyAssessment.isRedactedSensitiveField) {
            if (composingStart >= 0 && composingEnd >= composingStart && composingEnd <= textBuffer.length) {
                textBuffer.replace(composingStart, composingEnd, text)
                cursorPosition = composingStart + text.length
                composingStart = -1
                composingEnd = -1
            } else {
                val safePos = cursorPosition.coerceIn(0, textBuffer.length)
                textBuffer.insert(safePos, text)
                cursorPosition = (safePos + text.length).coerceIn(0, textBuffer.length)
            }
            if (newCursorPosition <= 0) {
                cursorPosition = (cursorPosition - text.length).coerceAtLeast(0)
            }
        }
        if (!isCapsLock) isShiftLatched = false
        return System.nanoTime() - startNs
    }

    fun setComposingText(text: String): Long {
        val startNs = System.nanoTime()
        if (currentPrivacyAssessment.isRedactedSensitiveField || activeDeck.bypassAutocorrect) {
            return commitLiteralToken(text, 1)
        }
        hostConnection?.setComposing(text, 1)
        if (composingStart < 0) {
            composingStart = cursorPosition.coerceIn(0, textBuffer.length)
            composingEnd = composingStart
        }
        val safeEnd = composingEnd.coerceAtMost(textBuffer.length)
        textBuffer.replace(composingStart.coerceAtMost(safeEnd), safeEnd, text)
        composingEnd = composingStart + text.length
        cursorPosition = composingEnd
        return System.nanoTime() - startNs
    }

    fun finishComposingSpan() {
        hostConnection?.finishComposing()
        composingStart = -1
        composingEnd = -1
    }

    fun handleConsumerCharacterKey(rawChar: String): Long {
        if ((stickyCtrlLatched || stickyAltLatched) && rawChar.length == 1) {
            val upper = rawChar[0].uppercaseChar()
            if (upper in 'A'..'Z') {
                val keyCode = KeyEvent.KEYCODE_A + (upper - 'A')
                var meta = 0
                if (stickyCtrlLatched) meta = meta or KeyEvent.META_CTRL_ON or KeyEvent.META_CTRL_LEFT_ON
                if (stickyAltLatched) meta = meta or KeyEvent.META_ALT_ON or KeyEvent.META_ALT_LEFT_ON
                hostConnection?.sendHardwareKey(keyCode, meta)
                stickyCtrlLatched = false
                stickyAltLatched = false
                return 0L
            }
        }
        val cased = if (isShiftLatched || isCapsLock) rawChar.uppercase() else rawChar
        if (currentPrivacyAssessment.isRedactedSensitiveField || activeDeck.bypassAutocorrect) {
            return commitLiteralToken(cased, 1)
        }
        if (cased.length == 1 && cased[0].isLetter()) {
            val currentComp = activeComposingWord()
            return setComposingText(currentComp + cased)
        }
        finishComposingSpan()
        return commitLiteralToken(cased, 1)
    }

    fun handleDeckKey(spec: DeckKeySpec): IntentPreviewCardState? {
        return when (spec) {
            is DeckKeySpec.LiteralToken -> {
                commitLiteralToken(spec.rawText, 1)
                null
            }
            is DeckKeySpec.SymmetricPair -> {
                finishComposingSpan()
                val ok = hostConnection?.insertSymmetricPair(spec.open, spec.close) ?: false
                if (!ok && !currentPrivacyAssessment.isRedactedSensitiveField) {
                    val safePos = cursorPosition.coerceIn(0, textBuffer.length)
                    textBuffer.insert(safePos, spec.open + spec.close)
                    cursorPosition = safePos + spec.open.length
                } else if (!currentPrivacyAssessment.isRedactedSensitiveField) {
                    textBuffer.clear()
                    if (hostConnection is InMemoryHostConnection) {
                        textBuffer.append((hostConnection as InMemoryHostConnection).text())
                        cursorPosition = (hostConnection as InMemoryHostConnection).selectionEnd
                    }
                }
                null
            }
            is DeckKeySpec.HardwareKeyChord -> {
                finishComposingSpan()
                var meta = spec.metaState()
                if (stickyCtrlLatched) meta = meta or KeyEvent.META_CTRL_ON or KeyEvent.META_CTRL_LEFT_ON
                if (stickyAltLatched) meta = meta or KeyEvent.META_ALT_ON or KeyEvent.META_ALT_LEFT_ON
                hostConnection?.sendHardwareKey(spec.keyCode, meta)
                stickyCtrlLatched = false
                stickyAltLatched = false
                null
            }
            is DeckKeySpec.StickyModifier -> {
                toggleStickyModifier(spec.modifier)
                null
            }
            is DeckKeySpec.StageCliSlashCommand -> {
                stageCliSlashIntent(spec.slashCommand, spec.requiresSelectionOrDraft)
            }
            is DeckKeySpec.GovernedControlAction -> {
                when (spec.actionId) {
                    AgentDeckAction.STAGE_SELECTION_AS_INTENT -> {
                        val selected = hostConnection?.getExplicitSelection()?.takeIf { it.isNotBlank() }
                            ?: getCurrentText().takeIf { it.isNotBlank() }
                            ?: return null
                        val clean = submitSelectedTextForProcessing(selected, explicitUserTap = true)
                        developerDeck.openIntentPreview(
                            draftText = clean,
                            fieldMetadata = activeFieldMetadata,
                            explicitUserTap = true,
                            adapterTarget = preferredAdapterTarget
                        )
                    }
                    AgentDeckAction.CONFIRM_STAGED_INTENT -> confirmAndExecuteStagedIntent()
                    AgentDeckAction.DISMISS_STAGED_INTENT -> developerDeck.dismissPreview()
                    AgentDeckAction.TOGGLE_SUBSTRATE_TARGET -> {
                        toggleSubstrateTarget()
                        developerDeck.getActivePreview()
                    }
                    AgentDeckAction.PROBE_SANDBOX_AND_MODELS -> {
                        probeDualNodes()
                        developerDeck.getActivePreview()
                    }
                    AgentDeckAction.INSERT_VERIFIED_RESULT -> {
                        val out = developerDeck.getActivePreview()?.lastOutputText
                        if (!out.isNullOrBlank()) {
                            insertExplicitlySelectedResult(out, explicitUserTap = true)
                            developerDeck.dismissPreview()
                        } else {
                            developerDeck.getActivePreview()
                        }
                    }
                    AgentDeckAction.EMERGENCY_REVOKE_ALL_GRANTS -> {
                        cancelStagedOrRunningIntent()
                    }
                }
            }
        }
    }

    fun currentPredictions(limit: Int = 3): List<String> {
        if (currentPrivacyAssessment.isRedactedSensitiveField ||
            !currentPrivacyAssessment.predictionsEnabled ||
            activeDeck.bypassAutocorrect
        ) {
            return emptyList()
        }
        val comp = activeComposingWord()
        return predictor.suggest(
            currentPrefix = comp,
            previousWord = previousWordBeforeCursor(),
            predictionsAllowed = true,
            limit = limit
        )
    }

    fun acceptPrediction(word: String) {
        if (currentPrivacyAssessment.isRedactedSensitiveField) return
        commitText("$word ", 1)
    }

    fun handleGlideTrail(trail: List<TouchPoint>, keyCenters: List<KeyCenter>): String? {
        if (currentPrivacyAssessment.isRedactedSensitiveField || activeDeck.bypassAutocorrect) {
            return null
        }
        val decoded = GlideGestureDecoder.decodeGesture(
            trail = trail,
            keyCenters = keyCenters,
            dictionary = predictor.vocabularySnapshot(),
            gestureAllowed = currentPrivacyAssessment.predictionsEnabled
        ).firstOrNull() ?: return null
        finishComposingSpan()
        commitText("$decoded ", 1)
        return decoded
    }

    fun deleteSurroundingText(beforeLength: Int, afterLength: Int) {
        hostConnection?.deleteSurrounding(beforeLength, afterLength)
        if (!currentPrivacyAssessment.isRedactedSensitiveField) {
            val startDelete = (cursorPosition - beforeLength).coerceAtLeast(0)
            val endDelete = (cursorPosition + afterLength).coerceAtMost(textBuffer.length)
            if (endDelete > startDelete) {
                textBuffer.delete(startDelete, endDelete)
                cursorPosition = startDelete
            }
        }
        composingStart = -1
        composingEnd = -1
    }

    fun moveCursor(delta: Int): Int {
        hostConnection?.moveCursorBy(delta)
        cursorPosition = (cursorPosition + delta).coerceIn(0, textBuffer.length)
        return cursorPosition
    }

    fun performExplicitEnterAction(imeOptions: Int) {
        finishComposingSpan()
        val action = imeOptions and EditorInfo.IME_MASK_ACTION
        val noEnterAction = (imeOptions and EditorInfo.IME_FLAG_NO_ENTER_ACTION) != 0
        if (!noEnterAction && action in listOf(
                EditorInfo.IME_ACTION_GO,
                EditorInfo.IME_ACTION_SEARCH,
                EditorInfo.IME_ACTION_SEND,
                EditorInfo.IME_ACTION_NEXT,
                EditorInfo.IME_ACTION_DONE
            )
        ) {
            hostConnection?.performEditorAction(action)
        } else {
            commitLiteralToken("\n", 1)
        }
    }

    fun getCurrentText(): String = textBuffer.toString()

    fun clearBuffer() {
        textBuffer.clear()
        composingStart = -1
        composingEnd = -1
        cursorPosition = 0
    }

    private fun activeComposingWord(): String {
        if (composingStart >= 0 && composingEnd > composingStart && composingEnd <= textBuffer.length) {
            return textBuffer.substring(composingStart, composingEnd)
        }
        return ""
    }

    private fun previousWordBeforeCursor(): String? {
        val end = if (composingStart >= 0) composingStart else cursorPosition.coerceAtMost(textBuffer.length)
        if (end <= 0) return null
        val prefix = textBuffer.substring(0, end).trimEnd()
        val lastSpace = prefix.lastIndexOfAny(charArrayOf(' ', '\n', '\t'))
        return if (lastSpace >= 0) prefix.substring(lastSpace + 1) else prefix.ifEmpty { null }
    }
}

/**
 * Production Android 17 (API 37) InputMethodService for OSIRIS NEXUS Keyboard v3.
 *
 * Enforces:
 * - Samsung One UI 9 + Android 17 edge-to-edge 52dp bottom navigation-bar clearance (`bottomNavSpacerView`).
 * - Six Fold 8 postures + App Bubbles non-exclusive window focus + Floating `TOUCHABLE_INSETS_REGION` pass-through.
 * - OS-mediated `InlineSuggestionsRequest` (Screenshot / autofill chips) with zero passive ClipboardManager polling.
 * - Governed `Auto Enhance` & bounded `Auto Advance` (`k <= 3`, `120s`) with `<80ms` `@β-5070Ti -> @α` failover.
 * - Android 17 RAM-scaled `EdgeMemoryAndProfilingGuard` + mandatory `onFinishInput()` undo zeroization.
 */
class OsirisSmartKeyboardService : InputMethodService() {

    val session = ImeCompositionSession()
    val windowModeController = ImeWindowModeController()
    val contextResolver = EditorContextResolver()

    private val mainHandler = Handler(Looper.getMainLooper())
    private val serviceJob = SupervisorJob()
    private val serviceScope = CoroutineScope(Dispatchers.Main.immediate + serviceJob)
    private val dispatchExecutor = Executors.newSingleThreadExecutor { r ->
        Thread(r, "osiris-nexus-ime-dispatch").apply { isDaemon = true }
    }

    private val brokerClient = KeyboardBrokerBinderClient()

    private var rootImeWrapper: LinearLayout? = null
    private var bottomNavSpacerView: View? = null
    private var surface: NexusKeyboardSurface? = null
    private val assist by lazy {
        org.osiris.android.keyboard.ui.HorusAssist(
            this,
            { currentInputConnection },
            { session.currentPrivacyAssessment.isRedactedSensitiveField },
            { surface?.refreshDynamicStateInPlace() },
        )
    }
    private var speechRecognizer: SpeechRecognizer? = null
    private var currentGeometry: KeyboardGeometrySpec? = null
    private val inlineSuggestionViews = mutableListOf<View>()
    private val tmpWindowLoc = IntArray(2)

    private var activeMorphState: RibbonMorphState = RibbonMorphState.TYPING_DEFAULT
    private var morphPreviewState: MorphPreviewState = MorphPreviewState()
    private var activeAiJob: Job? = null

    private var trackpadAnchor: Int = -1
    private var trackpadFocus: Int = -1
    private var swipeDeleteAnchorEnd: Int = -1
    private var swipeDeleteWordStarts: List<Int> = emptyList()

    override fun onCreate() {
        super.onCreate()
        val prefs = KeyboardPreferencesStore.ensureLoaded(applicationContext)
        session.selectTheme(prefs.theme)
        windowModeController.syncBucketPreferences(
            coverMode = prefs.coverDefaultMode,
            unfoldedMode = prefs.unfoldedDefaultMode,
            tabletopMode = prefs.tabletopDefaultMode,
            heightScale = prefs.heightScale,
            splitGutterDp = prefs.splitGutterDp
        )

        brokerClient.bind(applicationContext)
        session.bindHostConnection(AndroidInputConnectionAdapter { currentInputConnection })
        session.runtimeGateway = brokerClient
        EdgeMemoryAndProfilingGuard.probeProfilingManagerService(applicationContext)

        serviceScope.launch {
            KeyboardPreferencesStore.state.collect { updated ->
                applyPreferencesUpdate(updated)
            }
        }
        triggerDualNodeProbeAsync()
    }

    override fun onCreateInputView(): View {
        configureEdgeToEdgeImeWindow()
        val signal = buildCompositePostureSignal(resources.configuration)
        windowModeController.onPostureSignalChanged(signal)
        val geom = FoldAdaptiveLayoutEngine.computeGeometry(buildFoldDisplayContext(resources.configuration))
        currentGeometry = geom

        val keyboardView = NexusKeyboardSurface(
            context = this,
            session = session,
            getWindowUiState = { windowModeController.state.value },
            getPreferences = { KeyboardPreferencesStore.state.value },
            getMorphState = { activeMorphState },
            getMorphPreview = { morphPreviewState },
            getInlineSuggestionViews = { inlineSuggestionViews.toList() },
            canUndoProvider = { contextResolver.canUndo() },
            onMorphStateChange = { next -> updateMorphState(next) },
            onSelectWindowMode = { mode ->
                windowModeController.setWindowMode(mode)
                syncBottomSystemBarSpacer()
                rebindSurfaceStructure()
                window?.window?.decorView?.requestLayout()
            },
            onToggleSplitSpine = {
                windowModeController.toggleSplitSpine()
                KeyboardPreferencesStore.update(applicationContext) {
                    it.copy(unfoldedDefaultMode = windowModeController.state.value.activeMode)
                }
                rebindSurfaceStructure()
            },
            onFlipOneHandedSide = {
                windowModeController.flipOneHandedSide()
                rebindSurfaceStructure()
            },
            onExitSpecialWindowMode = {
                windowModeController.exitSpecialWindowMode()
                syncBottomSystemBarSpacer()
                rebindSurfaceStructure()
                window?.window?.decorView?.requestLayout()
            },
            onFloatingDragDelta = { dx, dy ->
                val decor = window?.window?.decorView
                if (decor != null) {
                    windowModeController.onFloatingDragDelta(
                        dxPx = dx,
                        dyPx = dy,
                        decorWidthPx = decor.width,
                        decorHeightPx = decor.height,
                        density = resources.displayMetrics.density
                    )
                    surface?.refreshDynamicStateInPlace()
                    decor.requestLayout()
                }
            },
            onFloatingDragEnd = {
                windowModeController.onFloatingDragEnd()
                syncBottomSystemBarSpacer()
                rebindSurfaceStructure()
                window?.window?.decorView?.requestLayout()
            },
            onCycleSubstrateRoute = {
                KeyboardPreferencesStore.update(applicationContext) { prefs ->
                    val nextRoute = prefs.substrateRouteMode.next()
                    session.setSubstrateTarget(
                        if (nextRoute == SubstrateRouteMode.ALPHA_LOCAL) {
                            ExecutionAdapterType.LOCAL_TERMUX
                        } else {
                            ExecutionAdapterType.REMOTE_CLOUD_WORKER
                        }
                    )
                    prefs.copy(substrateRouteMode = nextRoute)
                }
            },
            onOpenAutoEnhance = { handleOpenAutoEnhance() },
            onOpenAutoAdvance = { handleOpenAutoAdvance() },
            onDraftInstructionChanged = { draft ->
                morphPreviewState = morphPreviewState.copy(draftInstruction = draft)
            },
            onRunEnhanceRequest = { instruction, scope, preset ->
                launchEnhanceCoroutine(instruction, scope, preset)
            },
            onToggleEnhanceScope = {
                val nextScope = if (morphPreviewState.activeScope == ContextScope.FULL_FIELD) {
                    ContextScope.SELECTED_SPAN
                } else {
                    ContextScope.FULL_FIELD
                }
                morphPreviewState = morphPreviewState.copy(activeScope = nextScope, previewText = "")
                surface?.refreshDynamicStateInPlace()
            },
            onSelectPreset = { preset ->
                morphPreviewState = morphPreviewState.copy(activePreset = preset)
            },
            onCommitReviewedResult = { reviewed ->
                commitReviewedTextIntoHost(reviewed)
            },
            onUndoTap = {
                contextResolver.undo(currentInputConnection, currentInputEditorInfo)
                surface?.refreshDynamicStateInPlace()
            },
            onSwipeWordPreview = { words -> handleSwipeDeletePreview(words) },
            onSwipeWordCommit = { words -> handleSwipeDeleteCommit(words) },
            onScrubSelectionTrackpad = { steps, extend -> handleTrackpadSelectionScrub(steps, extend) },
            onPerformContextMenuAction = { menuId -> currentInputConnection?.performContextMenuAction(menuId) },
            onExplicitLearnClipboard = { raw, isSens -> handleExplicitClipboardLearn(raw, isSens) },
            assist = assist,
            onOpenSettingsActivity = { launchSettingsActivity() },
            onRequestStructureRebuild = { rebindSurfaceStructure() },
            onToggleVoiceMic = {
                if (session.voiceEngine.isMicrophoneActive) stopVoiceDictation() else startExplicitVoiceDictation()
            },
            onConfirmDispatchAsync = { triggerConfirmedDispatchAsync() },
            onProbeDualNodesAsync = { triggerDualNodeProbeAsync() },
            onCancelDispatchAsync = {
                activeAiJob?.cancel()
                session.cancelStagedOrRunningIntent()
                surface?.refreshDynamicStateInPlace()
            },
            getRouteHealthSnapshot = { brokerClient.latestRouteHealth },
            onRunBellSelfTestAsync = { triggerBellSelfTestAsync() },
            getEditorImeOptions = { currentInputEditorInfo?.imeOptions ?: 0 }
        )
        keyboardView.bindOrUpdate(geom)
        surface = keyboardView

        val spacer = View(this).apply {
            setBackgroundColor(Color.parseColor("#0B0F15"))
            isClickable = true
            isFocusable = false
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                resolveBottomSystemBarInsetPx()
            )
        }
        bottomNavSpacerView = spacer

        val wrapper = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(
                if (isFloatingModeActive()) Color.TRANSPARENT else session.activeTheme.backgroundHex
            )
            layoutParams = ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
            )
            addView(
                keyboardView,
                LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT
                )
            )
            addView(spacer)
        }
        rootImeWrapper = wrapper

        window?.window?.decorView?.let { decor ->
            ViewCompat.setOnApplyWindowInsetsListener(decor) { v, insets ->
                syncBottomSystemBarSpacer()
                ViewCompat.onApplyWindowInsets(v, insets)
            }
            decor.post {
                ViewCompat.requestApplyInsets(decor)
                syncBottomSystemBarSpacer()
            }
        }
        return wrapper
    }

    override fun onWindowShown() {
        super.onWindowShown()
        windowModeController.onWindowFocusChanged(true)
        configureEdgeToEdgeImeWindow()
        syncBottomSystemBarSpacer()
    }

    override fun onWindowHidden() {
        windowModeController.onWindowFocusChanged(false)
        stopVoiceDictation()
        super.onWindowHidden()
    }

    override fun onConfigurationChanged(newConfig: Configuration) {
        super.onConfigurationChanged(newConfig)
        windowModeController.onPostureSignalChanged(buildCompositePostureSignal(newConfig))
        val geom = FoldAdaptiveLayoutEngine.computeGeometry(buildFoldDisplayContext(newConfig))
        currentGeometry = geom
        surface?.bindOrUpdate(geom)
        window?.window?.decorView?.post { syncBottomSystemBarSpacer() }
    }

    override fun onComputeInsets(outInsets: Insets) {
        super.onComputeInsets(outInsets)
        val decor = window?.window?.decorView ?: return
        val wrapper = rootImeWrapper
        val measuredTop = if (!isFloatingModeActive() && wrapper != null && wrapper.height > 0 && decor.height > 0) {
            wrapper.getLocationInWindow(tmpWindowLoc)
            tmpWindowLoc[1].coerceIn(0, decor.height)
        } else {
            null
        }
        windowModeController.computeAndApplyInsets(
            outInsets = outInsets,
            decorWidthPx = decor.width,
            decorHeightPx = decor.height,
            navBarBottomInsetPx = resolveBottomSystemBarInsetPx(),
            density = resources.displayMetrics.density,
            measuredWrapperTopYPx = measuredTop
        )
    }

    override fun onCreateInlineSuggestionsRequest(uiExtras: Bundle): InlineSuggestionsRequest {
        val density = resources.displayMetrics.density
        val minSize = Size((64 * density).toInt(), (30 * density).toInt())
        val maxSize = Size((240 * density).toInt(), (36 * density).toInt())
        val styles = UiVersions.newStylesBuilder()
            .addStyle(InlineSuggestionUi.newStyleBuilder().build())
            .build()
        val spec = InlinePresentationSpec.Builder(minSize, maxSize).setStyle(styles).build()
        return InlineSuggestionsRequest.Builder(listOf(spec)).setMaxSuggestionCount(2).build()
    }

    override fun onInlineSuggestionsResponse(response: InlineSuggestionsResponse): Boolean {
        inlineSuggestionViews.clear()
        if (session.currentPrivacyAssessment.isRedactedSensitiveField) {
            surface?.refreshDynamicStateInPlace()
            return false
        }
        val suggestions = response.inlineSuggestions
        if (suggestions.isEmpty()) {
            surface?.refreshDynamicStateInPlace()
            return false
        }
        val wrapSize = Size(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT)
        suggestions.forEach { suggestion ->
            suggestion.inflate(this, wrapSize, mainExecutor) { inflatedView ->
                if (inflatedView != null && !session.currentPrivacyAssessment.isRedactedSensitiveField) {
                    inlineSuggestionViews.add(inflatedView)
                    surface?.refreshDynamicStateInPlace()
                }
            }
        }
        return true
    }

    override fun onStartInput(attribute: EditorInfo?, restarting: Boolean) {
        if (!restarting) assist.dismiss()
        super.onStartInput(attribute, restarting)
        trackpadAnchor = -1
        trackpadFocus = -1
        swipeDeleteAnchorEnd = -1
        swipeDeleteWordStarts = emptyList()

        session.bindHostConnection(AndroidInputConnectionAdapter { currentInputConnection })
        val pkg = attribute?.packageName ?: "unknown"
        val inputType = attribute?.inputType ?: 0
        val imeOptions = attribute?.imeOptions ?: 0
        val noPersonalizedLearning =
            (imeOptions and PrivacyInputFilter.IME_FLAG_NO_PERSONALIZED_LEARNING) != 0
        val guardEval = SovereignTextGuard.evaluatePrivacy(attribute)
        session.onStartInputField(
            EditorFieldMetadata(
                hostPackageName = pkg,
                inputTypeFlags = inputType,
                isPasswordOrPinVariation = PrivacyInputFilter.isSensitiveInputType(inputType) || guardEval.bypass,
                isNoPersonalizedLearning = noPersonalizedLearning,
                imeOptionsFlags = imeOptions
            )
        )
        if (session.currentPrivacyAssessment.isRedactedSensitiveField) {
            inlineSuggestionViews.clear()
            contextResolver.zeroizeSession()
            updateMorphState(RibbonMorphState.TYPING_DEFAULT)
        }
        surface?.refreshDynamicStateInPlace()
    }

    override fun onStartInputView(info: EditorInfo?, restarting: Boolean) {
        super.onStartInputView(info, restarting)
        configureEdgeToEdgeImeWindow()
        syncBottomSystemBarSpacer()
        triggerDualNodeProbeAsync()
        surface?.refreshDynamicStateInPlace()
    }

    override fun onUpdateSelection(
        oldSelStart: Int,
        oldSelEnd: Int,
        newSelStart: Int,
        newSelEnd: Int,
        candidatesStart: Int,
        candidatesEnd: Int
    ) {
        super.onUpdateSelection(oldSelStart, oldSelEnd, newSelStart, newSelEnd, candidatesStart, candidatesEnd)
        session.onSelectionUpdated(newSelStart, newSelEnd, candidatesStart, candidatesEnd)
    }

    override fun onFinishInput() {
        assist.dismiss()
        activeAiJob?.cancel()
        inlineSuggestionViews.clear()
        contextResolver.zeroizeSession()
        session.finishComposingSpan()
        if (session.currentPrivacyAssessment.isRedactedSensitiveField ||
            EdgeMemoryAndProfilingGuard.shouldPreemptivelyTrimHeap()
        ) {
            session.clearBuffer()
            session.clipboardBuffer.clearAll()
        }
        updateMorphState(RibbonMorphState.TYPING_DEFAULT)
        stopVoiceDictation()
        super.onFinishInput()
    }

    override fun onTrimMemory(level: Int) {
        super.onTrimMemory(level)
        when (EdgeMemoryAndProfilingGuard.evaluateTrimLevel(level)) {
            MemoryPressureAction.ZEROIZE_ALL_BUFFERS -> {
                inlineSuggestionViews.clear()
                contextResolver.zeroizeSession()
                session.clearBuffer()
                session.clipboardBuffer.clearAll()
            }
            MemoryPressureAction.TRIM_EPHEMERAL_CACHES -> {
                inlineSuggestionViews.clear()
                contextResolver.zeroizeSession()
            }
            MemoryPressureAction.NONE -> Unit
        }
    }

    override fun onDestroy() {
        activeAiJob?.cancel()
        stopVoiceDictation()
        contextResolver.zeroizeSession()
        brokerClient.unbind(applicationContext)
        serviceScope.cancel()
        dispatchExecutor.shutdownNow()
        super.onDestroy()
    }

    private fun applyPreferencesUpdate(prefs: KeyboardPreferencesSnapshot) {
        session.selectTheme(prefs.theme)
        windowModeController.syncBucketPreferences(
            coverMode = prefs.coverDefaultMode,
            unfoldedMode = prefs.unfoldedDefaultMode,
            tabletopMode = prefs.tabletopDefaultMode,
            heightScale = prefs.heightScale,
            splitGutterDp = prefs.splitGutterDp
        )
        rootImeWrapper?.setBackgroundColor(
            if (isFloatingModeActive()) Color.TRANSPARENT else prefs.theme.backgroundHex
        )
        bottomNavSpacerView?.setBackgroundColor(
            if (isFloatingModeActive()) Color.TRANSPARENT else prefs.theme.backgroundHex
        )
        rebindSurfaceStructure()
        syncBottomSystemBarSpacer()
    }

    private fun updateMorphState(next: RibbonMorphState) {
        activeMorphState = next
        val expanded = next == RibbonMorphState.AUTO_ENHANCE_INLINE ||
            next == RibbonMorphState.AUTO_ADVANCE_INLINE
        windowModeController.setMorphBarExpanded(expanded)
        rebindSurfaceStructure()
        window?.window?.decorView?.requestLayout()
    }

    private fun handleOpenAutoEnhance() {
        if (session.currentPrivacyAssessment.isRedactedSensitiveField) return
        val fresh = contextResolver.resolve(currentInputConnection, currentInputEditorInfo)
        if (fresh.privacy.bypass) return
        morphPreviewState = MorphPreviewState(
            isStreaming = false,
            activeScope = fresh.activeScope,
            canToggleScope = fresh.canToggleSelectionVsFull,
            activePreset = EnhancePreset.GROUNDED_SYS024,
            draftInstruction = "",
            previewText = "",
            sys024Clean = true,
            statusHint = when (fresh.activeScope) {
                ContextScope.PROMPT_TO_DRAFT -> "Describe what to write below"
                ContextScope.SELECTED_SPAN -> "Tap a preset to refine highlighted selection"
                ContextScope.FULL_FIELD -> "Tap a preset to polish full draft"
            }
        )
        updateMorphState(RibbonMorphState.AUTO_ENHANCE_INLINE)
    }

    private fun launchEnhanceCoroutine(
        instruction: String,
        scope: ContextScope,
        preset: EnhancePreset
    ) {
        if (session.currentPrivacyAssessment.isRedactedSensitiveField) return
        val prefs = KeyboardPreferencesStore.state.value
        if (prefs.operatingMode == OperatingMode.AIR_GAPPED_STRICT ||
            prefs.substrateRouteMode == SubstrateRouteMode.AIR_GAPPED
        ) return

        val resolved = contextResolver.resolve(currentInputConnection, currentInputEditorInfo)
        if (resolved.privacy.bypass) return
        val targetDraft = resolved.targetPayload(overrideScope = scope).ifBlank { session.getCurrentText() }

        activeAiJob?.cancel()
        morphPreviewState = morphPreviewState.copy(
            isStreaming = true,
            activeScope = scope,
            activePreset = preset,
            previewText = "",
            routedSubstrateBadge = prefs.substrateRouteMode.badge
        )
        surface?.refreshDynamicStateInPlace()

        activeAiJob = serviceScope.launch {
            val askBundle = kotlinx.coroutines.withContext(Dispatchers.IO) {
                val queryInput = targetDraft.ifBlank { instruction }.trim()
                if (queryInput.isBlank()) null else runCatching {
                    contentResolver.call(
                        android.net.Uri.parse("content://org.horus.app.ask"),
                        "fix",
                        queryInput,
                        Bundle().apply {
                            putString("preset", preset.wireId)
                            putString("instruction", instruction)
                        },
                    )
                }.getOrNull()
            }
            val askText = askBundle?.getString("text").orEmpty()
            val askErr = askBundle?.getString("error").orEmpty()
            if (askText.isNotBlank()) {
                val audit = SovereignTextGuard.auditAndSanitize(
                    askText,
                    checkAstPrimitives = preset == EnhancePreset.CODE_QASM_DNA
                )
                val modelUsed = askBundle?.getString("model").orEmpty().ifBlank { "local-ollama" }
                val rcpt = askBundle?.getString("receipt_id").orEmpty()
                morphPreviewState = morphPreviewState.copy(
                    isStreaming = false,
                    previewText = audit.sanitizedText,
                    sys024Clean = audit.violations.none { it.startsWith("SYS-024") },
                    droppedClaims = emptyList(),
                    provenanceBadge = "HORUS • $modelUsed",
                    receiptSha256Short = rcpt.takeLast(10),
                    routedSubstrateBadge = "HORUS",
                    warningBanner = "",
                    statusHint = "Ready — tap Replace to insert"
                )
                surface?.refreshDynamicStateInPlace()
                return@launch
            }

            val preferBeta = prefs.substrateRouteMode == SubstrateRouteMode.BETA_5070TI ||
                (prefs.substrateRouteMode == SubstrateRouteMode.AUTO_FAILOVER && prefs.betaPinnedPubkeyEd25519B64.isNotBlank())
            val forceAlpha = prefs.substrateRouteMode == SubstrateRouteMode.ALPHA_LOCAL
            val res = brokerClient.enhance(
                BrokerEnhanceRequest(
                    rawDraftOrPrompt = targetDraft,
                    instructionPrompt = instruction,
                    scopeWireId = scope.name.lowercase(),
                    presetWireId = preset.wireId,
                    preferBetaTunnel = preferBeta,
                    forceAlphaOnly = forceAlpha,
                    allowUnpinnedBetaPerRequest = prefs.allowUnpinnedBetaPerRequest,
                    allowQalCloudPerRequest = prefs.allowQalCloudPerRequest,
                    isForegroundActivity = false,
                    targetPackage = currentInputEditorInfo?.packageName ?: packageName,
                    cursorSelection = scope.name,
                    isRedactedSensitiveField = session.currentPrivacyAssessment.isRedactedSensitiveField
                )
            )
            val audit = SovereignTextGuard.auditAndSanitize(
                res.reviewedInsertText,
                checkAstPrimitives = preset == EnhancePreset.CODE_QASM_DNA
            )
            val combinedClean = res.droppedClaims.isEmpty() && audit.violations.none { it.startsWith("SYS-024") }
            morphPreviewState = morphPreviewState.copy(
                isStreaming = false,
                previewText = if (res.succeeded) audit.sanitizedText else "",
                sys024Clean = combinedClean,
                droppedClaims = res.droppedClaims,
                provenanceBadge = res.provenanceBadge(),
                receiptSha256Short = res.receiptSha256.take(10),
                actionFingerprintShort = res.actionFingerprint.take(10),
                routedSubstrateBadge = res.substrateLabel,
                warningBanner = res.warningBanner,
                statusHint = if (!res.succeeded && askErr.isNotBlank()) askErr else res.nonEmptyStatusOrOutput()
            )
            surface?.refreshDynamicStateInPlace()
        }
    }

    private fun handleOpenAutoAdvance() {
        if (session.currentPrivacyAssessment.isRedactedSensitiveField) return
        val prefs = KeyboardPreferencesStore.state.value
        if (prefs.operatingMode == OperatingMode.AIR_GAPPED_STRICT ||
            prefs.substrateRouteMode == SubstrateRouteMode.AIR_GAPPED
        ) return

        val resolved = contextResolver.resolve(currentInputConnection, currentInputEditorInfo)
        if (resolved.privacy.bypass) return
        val rawCandidate = resolved.targetPayload().ifBlank { session.getCurrentText() }.trim()

        // When advancing a technical prompt/objective (not a raw slash status verb), invoke HORUS local intelligence
        if (rawCandidate.isNotBlank() && !rawCandidate.startsWith("/")) {
            activeAiJob?.cancel()
            morphPreviewState = MorphPreviewState(
                isStreaming = true,
                activeScope = resolved.activeScope,
                advanceSteps = listOf(AdvanceStepPill(1, "Advancing specification…", org.osiris.android.sdk.BrokerGapDisposition.READY, false)),
                remainingSeconds = 90
            )
            updateMorphState(RibbonMorphState.AUTO_ADVANCE_INLINE)
            activeAiJob = serviceScope.launch {
                val bundle = kotlinx.coroutines.withContext(Dispatchers.IO) {
                    runCatching {
                        contentResolver.call(
                            android.net.Uri.parse("content://org.horus.app.ask"),
                            "advance",
                            rawCandidate,
                            Bundle().apply { putInt("iteration", 1) },
                        )
                    }.getOrNull()
                }
                val txt = bundle?.getString("text").orEmpty()
                val err = bundle?.getString("error").orEmpty()
                if (txt.isNotBlank()) {
                    val audit = SovereignTextGuard.auditAndSanitize(txt)
                    morphPreviewState = morphPreviewState.copy(
                        isStreaming = false,
                        previewText = audit.sanitizedText,
                        sys024Clean = audit.violations.none { it.startsWith("SYS-024") },
                        advanceSteps = listOf(AdvanceStepPill(1, "Refined Spec Ready", org.osiris.android.sdk.BrokerGapDisposition.READY, true)),
                        provenanceBadge = "HORUS • ${bundle?.getString("model").orEmpty().ifBlank { "local-ollama" }}",
                        receiptSha256Short = bundle?.getString("receipt_id").orEmpty().takeLast(10),
                        statusHint = "Refined objective ready — tap Insert/Replace"
                    )
                    surface?.refreshDynamicStateInPlace()
                    return@launch
                } else if (err.isNotBlank()) {
                    morphPreviewState = morphPreviewState.copy(
                        isStreaming = false,
                        previewText = "",
                        statusHint = err
                    )
                    surface?.refreshDynamicStateInPlace()
                    return@launch
                }
            }
            return
        }

        val readOnlyVerb = if (rawCandidate.startsWith("/") &&
            org.osiris.android.sdk.AutoAdvancePolicyGuard.isReadOnlyVerbAllowed(rawCandidate)
        ) {
            rawCandidate.split(Regex("\\s+"), limit = 2).first().lowercase()
        } else {
            "/status"
        }

        // NEXUS Invariant 7: Auto Advance stays restricted to read-only worker verbs (/status, /ledger, /diff, /sync)
        val boundedSteps = listOf(
            BrokerAdvanceStepSpec(
                index = 1,
                label = "Node Status",
                verb = readOnlyVerb,
                payload = readOnlyVerb
            ),
            BrokerAdvanceStepSpec(
                index = 2,
                label = "Ledger Chain",
                verb = "/ledger",
                payload = "/ledger"
            )
        )

        activeAiJob?.cancel()
        morphPreviewState = MorphPreviewState(
            isStreaming = true,
            activeScope = if (resolved.fullText.isBlank()) ContextScope.PROMPT_TO_DRAFT else ContextScope.FULL_FIELD,
            advanceSteps = emptyList(),
            remainingSeconds = 120
        )
        updateMorphState(RibbonMorphState.AUTO_ADVANCE_INLINE)

        activeAiJob = serviceScope.launch {
            val preferBeta = prefs.substrateRouteMode == SubstrateRouteMode.BETA_5070TI &&
                prefs.betaPinnedPubkeyEd25519B64.isNotBlank()
            val pills = mutableListOf<AdvanceStepPill>()
            val res = brokerClient.runBoundedAutoAdvance(
                proposedSteps = boundedSteps,
                surfaceTrust = BrokerSurfaceTrust.SOVEREIGN_LOCAL,
                preferBetaTunnel = preferBeta,
                allowUnpinnedBetaPerRequest = prefs.allowUnpinnedBetaPerRequest,
                targetPackage = currentInputEditorInfo?.packageName ?: packageName,
                onStepProgress = { outcome, remSec ->
                    mainHandler.post {
                        pills.removeAll { it.index == outcome.index }
                        pills.add(
                            AdvanceStepPill(
                                index = outcome.index,
                                label = outcome.label,
                                disposition = outcome.disposition,
                                completed = outcome.outputText.isNotBlank()
                            )
                        )
                        morphPreviewState = morphPreviewState.copy(
                            advanceSteps = pills.toList(),
                            actionFingerprintShort = outcome.actionFingerprint.take(10),
                            remainingSeconds = remSec
                        )
                        surface?.refreshDynamicStateInPlace()
                    }
                }
            )
            val audit = SovereignTextGuard.auditAndSanitize(res.reviewedInsertText)
            morphPreviewState = morphPreviewState.copy(
                isStreaming = false,
                previewText = audit.sanitizedText,
                sys024Clean = audit.violations.none { it.startsWith("SYS-024") },
                receiptSha256Short = res.receiptSha256.take(10),
                actionFingerprintShort = res.actionFingerprint.take(10),
                statusHint = res.haltReason ?: ""
            )
            surface?.refreshDynamicStateInPlace()
        }
    }

    private fun commitReviewedTextIntoHost(reviewed: String) {
        if (session.currentPrivacyAssessment.isRedactedSensitiveField) return
        val prefs = KeyboardPreferencesStore.state.value
        val scopeToApply = if (activeMorphState == RibbonMorphState.AUTO_ENHANCE_INLINE) {
            morphPreviewState.activeScope
        } else {
            ContextScope.SELECTED_SPAN
        }
        val committed = contextResolver.commitReviewedPrompt(
            ic = currentInputConnection,
            editorInfo = currentInputEditorInfo,
            reviewedText = reviewed,
            appliedScope = scopeToApply,
            smartBoundaryPadding = prefs.smartBoundaryPadding
        )
        if (!committed) {
            session.insertExplicitlySelectedResult(reviewed, explicitUserTap = true)
        }
        if (activeMorphState == RibbonMorphState.AUTO_ENHANCE_INLINE ||
            activeMorphState == RibbonMorphState.AUTO_ADVANCE_INLINE
        ) {
            updateMorphState(RibbonMorphState.TYPING_DEFAULT)
        } else {
            surface?.refreshDynamicStateInPlace()
        }
    }

    private fun handleTrackpadSelectionScrub(deltaSteps: Int, extendSelection: Boolean) {
        val ic = currentInputConnection ?: return
        if (deltaSteps == 0) return
        val bypass = session.currentPrivacyAssessment.isRedactedSensitiveField
        val extracted = if (!bypass) ic.getExtractedText(ExtractedTextRequest(), 0) else null
        if (extracted != null && extracted.text != null) {
            val maxLen = extracted.text.length
            if (trackpadFocus < 0 || trackpadAnchor < 0) {
                trackpadAnchor = extracted.selectionStart.coerceIn(0, maxLen)
                trackpadFocus = extracted.selectionEnd.coerceIn(0, maxLen)
            }
            trackpadFocus = (trackpadFocus + deltaSteps).coerceIn(0, maxLen)
            if (extendSelection) {
                ic.setSelection(trackpadAnchor.coerceIn(0, maxLen), trackpadFocus)
            } else {
                trackpadAnchor = trackpadFocus
                ic.setSelection(trackpadFocus, trackpadFocus)
            }
        } else {
            val keyCode = if (deltaSteps < 0) KeyEvent.KEYCODE_DPAD_LEFT else KeyEvent.KEYCODE_DPAD_RIGHT
            val meta = if (extendSelection) KeyEvent.META_SHIFT_ON else 0
            val now = SystemClock.uptimeMillis()
            repeat(kotlin.math.abs(deltaSteps).coerceAtMost(8)) {
                ic.sendKeyEvent(KeyEvent(now, now, KeyEvent.ACTION_DOWN, keyCode, 0, meta))
                ic.sendKeyEvent(KeyEvent(now, now, KeyEvent.ACTION_UP, keyCode, 0, meta))
            }
        }
    }

    private fun handleSwipeDeletePreview(wordCount: Int) {
        val ic = currentInputConnection ?: return
        if (session.currentPrivacyAssessment.isRedactedSensitiveField) return
        if (swipeDeleteAnchorEnd < 0) {
            val extracted = ic.getExtractedText(ExtractedTextRequest(), 0) ?: return
            val full = extracted.text?.toString() ?: return
            val end = maxOf(extracted.selectionStart, extracted.selectionEnd).coerceIn(0, full.length)
            swipeDeleteAnchorEnd = end
            val starts = mutableListOf<Int>()
            var idx = end
            while (idx > 0 && starts.size < 24) {
                while (idx > 0 && full[idx - 1].isWhitespace()) idx--
                while (idx > 0 && !full[idx - 1].isWhitespace()) idx--
                starts.add(idx)
            }
            swipeDeleteWordStarts = starts
        }
        if (swipeDeleteWordStarts.isEmpty() || swipeDeleteAnchorEnd < 0) return
        if (wordCount <= 0) {
            ic.setSelection(swipeDeleteAnchorEnd, swipeDeleteAnchorEnd)
        } else {
            val start = swipeDeleteWordStarts[(wordCount - 1).coerceAtMost(swipeDeleteWordStarts.lastIndex)]
            ic.setSelection(start, swipeDeleteAnchorEnd)
        }
    }

    private fun handleSwipeDeleteCommit(wordCount: Int) {
        val ic = currentInputConnection
        val bypass = session.currentPrivacyAssessment.isRedactedSensitiveField
        if (ic != null && !bypass && swipeDeleteAnchorEnd >= 0 && swipeDeleteWordStarts.isNotEmpty()) {
            if (wordCount > 0) {
                val start = swipeDeleteWordStarts[(wordCount - 1).coerceAtMost(swipeDeleteWordStarts.lastIndex)]
                ic.beginBatchEdit()
                try {
                    ic.setSelection(swipeDeleteAnchorEnd, swipeDeleteAnchorEnd)
                    contextResolver.recordSnapshotBeforeDestructiveEdit(AndroidEditorBufferPort(ic), bypass)
                    ic.setSelection(start, swipeDeleteAnchorEnd)
                    ic.commitText("", 1)
                } finally {
                    ic.endBatchEdit()
                }
            } else {
                ic.setSelection(swipeDeleteAnchorEnd, swipeDeleteAnchorEnd)
            }
        }
        swipeDeleteAnchorEnd = -1
        swipeDeleteWordStarts = emptyList()
    }

    private fun handleExplicitClipboardLearn(rawText: String, isSensitiveExtra: Boolean) {
        val bypass = session.currentPrivacyAssessment.isRedactedSensitiveField
        val consent = KeyboardPreferencesStore.state.value.explicitClipTrainingEnabled
        if (!consent || bypass || isSensitiveExtra) return
        dispatchExecutor.execute {
            val outcome = brokerClient.submitExplicitClipForLearning(
                rawClipText = rawText,
                isExtraSensitiveFlagSet = isSensitiveExtra,
                isCurrentFieldSensitive = bypass,
                consentGranted = consent,
                targetPackage = currentInputEditorInfo?.packageName ?: packageName
            )
            if (outcome.accepted && outcome.acceptedVocabularyTerms.isNotEmpty()) {
                session.predictor.learnDynamicTerms(outcome.acceptedVocabularyTerms, consentGranted = consent)
                mainHandler.post { surface?.refreshDynamicStateInPlace() }
            }
        }
    }

    private fun triggerBellSelfTestAsync() {
        if (session.currentPrivacyAssessment.isRedactedSensitiveField) return
        serviceScope.launch {
            val bell = brokerClient.runBellParitySelfTest()
            morphPreviewState = MorphPreviewState(
                isStreaming = false,
                activeScope = ContextScope.SELECTED_SPAN,
                previewText = if (bell.ok) bell.formatSummaryChip() else "",
                sys024Clean = true,
                provenanceBadge = "Bridge:8080 · Sys021BellParity · ${bell.executionClass.name}",
                receiptSha256Short = bell.receiptSha256.take(10),
                statusHint = bell.formatSummaryChip()
            )
            updateMorphState(RibbonMorphState.AUTO_ENHANCE_INLINE)
        }
    }

    private fun launchSettingsActivity() {
        runCatching {
            val cls = Class.forName("org.osiris.android.app.settings.OsirisKeyboardSettingsActivity")
            val intent = Intent(this, cls).apply {
                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            }
            startActivity(intent)
        }
    }

    private fun configureEdgeToEdgeImeWindow() {
        val win = window?.window ?: return
        WindowCompat.setDecorFitsSystemWindows(win, false)
        win.navigationBarColor = Color.TRANSPARENT
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            win.isNavigationBarContrastEnforced = false
        }
    }

    private fun syncBottomSystemBarSpacer() {
        val spacer = bottomNavSpacerView ?: return
        val targetHeightPx = resolveBottomSystemBarInsetPx()
        val lp = spacer.layoutParams ?: return
        val bg = if (isFloatingModeActive()) Color.TRANSPARENT else session.activeTheme.backgroundHex
        spacer.setBackgroundColor(bg)
        rootImeWrapper?.setBackgroundColor(bg)
        if (lp.height != targetHeightPx) {
            lp.height = targetHeightPx
            spacer.layoutParams = lp
            rootImeWrapper?.requestLayout()
        }
    }

    private fun resolveBottomSystemBarInsetPx(): Int {
        val density = resources.displayMetrics.density
        val decor = window?.window?.decorView
        val rootInsets = decor?.let { ViewCompat.getRootWindowInsets(it) }

        // Union all Android 17 navigation, gesture, tappable, and One UI system-overlay inset types
        val insetMask = WindowInsetsCompat.Type.navigationBars() or
            WindowInsetsCompat.Type.systemBars() or
            WindowInsetsCompat.Type.mandatorySystemGestures() or
            WindowInsetsCompat.Type.tappableElement() or
            WindowInsetsCompat.Type.systemOverlays()

        val reportedBottomPx = rootInsets
            ?.getInsetsIgnoringVisibility(insetMask)
            ?.bottom ?: 0

        val navMode = runCatching {
            Settings.Secure.getInt(contentResolver, "navigation_mode", 0)
        }.getOrDefault(0)
        val oneUiKeyboardBarVisible = runCatching {
            Settings.Secure.getInt(contentResolver, "show_keyboard_button", 1) == 1
        }.getOrDefault(true)

        return ImeWindowModeController.computeBottomSystemBarReservePx(
            isFloatingMode = isFloatingModeActive(),
            reportedSystemBottomInsetPx = reportedBottomPx,
            navigationMode = navMode,
            oneUiKeyboardBarVisible = oneUiKeyboardBarVisible,
            density = density
        )
    }

    private fun isFloatingModeActive(): Boolean =
        windowModeController.state.value.activeMode == ImeWindowMode.FLOATING_DRAGGABLE

    private fun rebindSurfaceStructure() {
        val geom = FoldAdaptiveLayoutEngine.computeGeometry(buildFoldDisplayContext(resources.configuration))
        currentGeometry = geom
        surface?.bindOrUpdate(geom)
    }

    private fun triggerDualNodeProbeAsync() {
        serviceScope.launch {
            runCatching { brokerClient.probeRouteHealth(forceBetaChallenge = false) }
            runCatching { session.probeDualNodes() }
            surface?.refreshDynamicStateInPlace()
        }
    }

    private fun triggerConfirmedDispatchAsync() {
        val preview = session.developerDeck.getActivePreview() ?: return
        if (preview.lifecyclePhase == DispatchLifecyclePhase.PREVIEW_STAGED) {
            session.developerDeck.confirmIntentPreview()
            surface?.refreshDynamicStateInPlace()
        }
        dispatchExecutor.execute {
            runCatching { session.confirmAndExecuteStagedIntent() }
            mainHandler.post { surface?.refreshDynamicStateInPlace() }
        }
    }

    private fun buildCompositePostureSignal(config: Configuration): CompositePostureSignal {
        val dm = resources.displayMetrics
        val widthDp = config.screenWidthDp.takeIf { it > 0 } ?: (dm.widthPixels / dm.density).toInt()
        val heightDp = config.screenHeightDp.takeIf { it > 0 } ?: (dm.heightPixels / dm.density).toInt()
        val swDp = config.smallestScreenWidthDp.takeIf { it > 0 } ?: minOf(widthDp, heightDp)
        val displayMgr = getSystemService(Context.DISPLAY_SERVICE) as? DisplayManager
        val activeDisplayId = if (Build.VERSION.SDK_INT >= 30) {
            runCatching { display?.displayId ?: Display.DEFAULT_DISPLAY }.getOrDefault(Display.DEFAULT_DISPLAY)
        } else {
            Display.DEFAULT_DISPLAY
        }
        val isExternal = activeDisplayId != Display.DEFAULT_DISPLAY &&
            (displayMgr?.getDisplay(activeDisplayId) != null)
        val isTabletopAspect = widthDp >= 600 && heightDp in 260..510
        val hwKb = config.keyboard == Configuration.KEYBOARD_QWERTY &&
            config.hardKeyboardHidden == Configuration.HARDKEYBOARDHIDDEN_NO
        val fullScreenWidthDp = (dm.widthPixels / dm.density).toInt()
        val isBubbleOrSplit = widthDp in 180 until (fullScreenWidthDp - 48)
        return CompositePostureSignal(
            smallestScreenWidthDp = swDp,
            screenWidthDp = widthDp,
            screenHeightDp = heightDp,
            isHalfOpened = isTabletopAspect,
            isExternalDisplay = isExternal,
            hardwareKeyboardAttached = hwKb,
            isBubbleOrMultiWindow = isBubbleOrSplit,
            hasWindowFocus = windowModeController.state.value.hasWindowFocus
        )
    }

    private fun buildFoldDisplayContext(config: Configuration): FoldDisplayContext {
        val dm = resources.displayMetrics
        val signal = buildCompositePostureSignal(config)
        val winState = windowModeController.state.value
        val oneHand = when (winState.activeMode) {
            ImeWindowMode.ONE_HANDED_LEFT -> OneHandedDock.LEFT
            ImeWindowMode.ONE_HANDED_RIGHT -> OneHandedDock.RIGHT
            else -> OneHandedDock.NONE
        }
        val isFloat = winState.activeMode == ImeWindowMode.FLOATING_DRAGGABLE
        return FoldDisplayContext(
            widthDp = signal.screenWidthDp,
            heightDp = signal.screenHeightDp,
            densityDpi = dm.densityDpi,
            isHalfOpenedHingeHorizontal = signal.isHalfOpened,
            isLandscape = config.orientation == Configuration.ORIENTATION_LANDSCAPE,
            isExternalDisplay = signal.isExternalDisplay,
            userFloatingOverride = isFloat,
            oneHandedDock = oneHand,
            showMicroSpine = winState.activeMode == ImeWindowMode.DOCKED_SPLIT_SPINE,
            customSplitGutterDp = winState.splitGutterDp,
            heightScale = winState.heightScale,
            isBubbleOrMultiWindow = signal.isBubbleOrMultiWindow
        ).also {
            session.developerDeck.updatePosture(
                isInnerDisplayUnfolded = signal.smallestScreenWidthDp >= 600 || signal.screenWidthDp >= 600,
                screenWidthDp = signal.screenWidthDp,
                isHalfOpenedTabletop = signal.isHalfOpened,
                isLandscape = config.orientation == Configuration.ORIENTATION_LANDSCAPE,
                isFloating = isFloat,
                oneHandedSide = when (oneHand) {
                    OneHandedDock.LEFT -> "LEFT"
                    OneHandedDock.RIGHT -> "RIGHT"
                    OneHandedDock.NONE -> null
                },
                isExternalDisplay = signal.isExternalDisplay
            )
        }
    }

    private fun startExplicitVoiceDictation() {
        if (session.currentPrivacyAssessment.isRedactedSensitiveField) return
        if (!SpeechRecognizer.isRecognitionAvailable(this)) return
        session.voiceEngine.startExplicitVoiceSession()
        val recognizer = SpeechRecognizer.createSpeechRecognizer(this)
        speechRecognizer = recognizer
        recognizer.setRecognitionListener(object : RecognitionListener {
            override fun onReadyForSpeech(params: Bundle?) = Unit
            override fun onBeginningOfSpeech() = Unit
            override fun onRmsChanged(rmsdB: Float) = Unit
            override fun onBufferReceived(buffer: ByteArray?) = Unit
            override fun onEndOfSpeech() {
                session.voiceEngine.stopVoiceSession()
                mainHandler.post { surface?.refreshDynamicStateInPlace() }
            }
            override fun onError(error: Int) {
                session.voiceEngine.stopVoiceSession()
                mainHandler.post { surface?.refreshDynamicStateInPlace() }
            }
            override fun onResults(results: Bundle?) {
                val spoken = results?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull()
                if (!spoken.isNullOrBlank()) {
                    val tempBuf = StringBuilder()
                    val res = session.voiceEngine.processDictationSegment(spoken, tempBuf)
                    if (res.explicitActivationConfirmed && res.transcriptText.isNotEmpty()) {
                        commitReviewedTextIntoHost(LiteralIdentifierGuard.sanitizeNoAutoNewline(res.transcriptText))
                    }
                }
                session.voiceEngine.stopVoiceSession()
                mainHandler.post { surface?.refreshDynamicStateInPlace() }
            }
            override fun onPartialResults(partialResults: Bundle?) = Unit
            override fun onEvent(eventType: Int, params: Bundle?) = Unit
        })
        val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
            putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            putExtra(RecognizerIntent.EXTRA_PREFER_OFFLINE, true)
        }
        recognizer.startListening(intent)
    }

    private fun stopVoiceDictation() {
        session.voiceEngine.stopVoiceSession()
        runCatching {
            speechRecognizer?.stopListening()
            speechRecognizer?.destroy()
        }
        speechRecognizer = null
    }
}
