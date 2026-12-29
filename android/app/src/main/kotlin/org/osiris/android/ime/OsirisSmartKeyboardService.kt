package org.osiris.android.ime

import android.content.BroadcastReceiver
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.res.Configuration
import android.inputmethodservice.InputMethodService
import android.os.Build
import android.os.SystemClock
import android.view.KeyEvent
import android.view.View
import android.view.WindowManager
import android.view.inputmethod.EditorInfo
import android.view.inputmethod.ExtractedTextRequest
import android.view.inputmethod.InputConnection
import android.view.inputmethod.InputMethodManager
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.platform.ComposeView
import androidx.compose.ui.platform.ViewCompositionStrategy
import androidx.core.content.ContextCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleOwner
import androidx.lifecycle.LifecycleRegistry
import androidx.lifecycle.ViewModelStore
import androidx.lifecycle.ViewModelStoreOwner
import androidx.lifecycle.setViewTreeLifecycleOwner
import androidx.lifecycle.setViewTreeViewModelStoreOwner
import androidx.savedstate.SavedStateRegistry
import androidx.savedstate.SavedStateRegistryController
import androidx.savedstate.SavedStateRegistryOwner
import androidx.savedstate.setViewTreeSavedStateRegistryOwner
import androidx.window.layout.FoldingFeature
import androidx.window.layout.WindowInfoTracker
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.osiris.android.ime.ai.LiteRtAutoEnhanceEngine
import org.osiris.android.ime.bridge.LoopbackSubstrateDispatcher
import org.osiris.android.ime.bridge.betaRequestSigner
import org.osiris.android.ime.bridge.signedBetaPoster
import org.osiris.android.ime.clipboard.ClipHistoryRepository
import org.osiris.android.ime.clipboard.EncryptedClipboardRepository
import org.osiris.android.ime.clipboard.PasteDetector
import org.osiris.android.ime.clipboard.osirisClipboardDataStore
import org.osiris.android.ime.cloud.CloudFrontierClient
import org.osiris.android.ime.cloud.SovereignApiKeyVault
import org.osiris.android.ime.context.ContextShelf
import org.osiris.android.ime.context.EnhanceSurface
import org.osiris.android.ime.context.EnhanceSurfaceClassifier
import org.osiris.android.ime.context.PhoneContextSources
import org.osiris.android.ime.context.ScreenshotReader
import org.osiris.android.ime.governance.SovereignEd25519Vault
import org.osiris.android.ime.governance.Sys021ReceiptLedger
import org.osiris.android.ime.hud.DualSubstrateHudController
import org.osiris.android.ime.ai.BrokerAiRuntime
import org.osiris.android.ime.prefs.ImeConfig
import org.osiris.android.ime.prefs.ImeLayoutMode
import org.osiris.android.ime.prefs.ImePreferencesRepository
import org.osiris.android.ime.prefs.SplitLayoutMode
import org.osiris.android.ime.privacy.BypassReason
import org.osiris.android.ime.privacy.PrivacyDecision
import org.osiris.android.ime.privacy.PrivacyInputFilter
import org.osiris.android.ime.privacy.SovereignHostVerifier
import org.osiris.android.ime.privacy.SurfaceTrust
import org.osiris.android.ime.settings.OsirisImeSettingsActivity
import org.osiris.android.ime.ai.AospLexicon
import org.osiris.android.ime.ui.KeySpec
import org.osiris.android.ime.ui.KeyboardActionListener
import org.osiris.android.ime.governance.Sys021TextSanitizer
import org.osiris.android.ime.typing.KeyTouch
import org.osiris.android.ime.typing.SpellFixer
import org.osiris.android.ime.typing.TouchFitStore
import org.osiris.android.ime.typing.TouchTyping
import org.osiris.android.ime.typing.TypingRules
import org.osiris.android.ime.typing.WordModel
import org.osiris.android.ime.ui.AutoShift
import org.osiris.android.ime.ui.DeckTool
import org.osiris.android.ime.ui.SelectionSpan
import org.osiris.android.ime.ui.NexusKeyboardSurface
import org.osiris.android.ime.voice.VoiceInput
import android.Manifest
import android.content.pm.PackageManager
import kotlin.math.abs

/**
 * OSIRIS NEXUS IME v2 (internet-enabled build inside :app / org.osiris.android).
 *
 * SYS-021 invariants held:
 * - `telemetryEvents` is permanently empty — no keystroke/input-event logging exists.
 * - The clipboard is read in the background only while the operator has the clipboard turned on and
 *   not paused: [ClipHistoryRepository] saves copies, encrypted, on this phone only, and skips
 *   private fields, clips marked sensitive and text that looks like a secret. Turned off, the
 *   clipboard is not read at all.
 * - No passive polling of the editor; extraction happens on explicit user gestures. The one other
 *   look is [PasteDetector]'s: when the cursor jumps by exactly the length of the last saved copy,
 *   the text just before it is compared with that copy, to count the paste.
 * - A screenshot's text, a picked file and the open Termux repository are read only on an Enhance tap
 *   or an "Add" tap, after the operator allowed it. They stay in memory ([ContextShelf]), are listed
 *   before anything leaves the phone, and are dropped after 30 minutes or when the screen goes off.
 * - Selection / diff / swipe-delete / volatile clipboard RAM buffers are zeroed in
 *   onFinishInput() and on Intent.ACTION_SCREEN_OFF, which also drops the decrypted clip history
 *   and its key from memory.
 * - Off-device traffic is HTTPS-only ([org.osiris.android.ime.cloud.CloudFrontierClient.assertHttpsOnly])
 *   and opens only on an explicit ✨ Enhance tap with CLOUD_FRONTIER_HTTPS selected and
 *   privacyDecision.bypass == false. Cleartext is permitted only to 127.0.0.1/localhost
 *   via network_security_config; 127.0.0.1:8765 remains strictly handset-local (never forwarded).
 */
class OsirisSmartKeyboardService :
    InputMethodService(),
    LifecycleOwner,
    ViewModelStoreOwner,
    SavedStateRegistryOwner,
    KeyboardActionListener {

    // Zero-telemetry invariant: permanently empty
    val telemetryEvents: List<Nothing> = emptyList()

    private val lifecycleRegistry = LifecycleRegistry(this)
    private val store = ViewModelStore()
    private val savedStateController = SavedStateRegistryController.create(this)

    override val lifecycle: Lifecycle get() = lifecycleRegistry
    override val viewModelStore: ViewModelStore get() = store
    override val savedStateRegistry: SavedStateRegistry
        get() = savedStateController.savedStateRegistry

    private val serviceScope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private var postureObserverJob: Job? = null

    private lateinit var prefsRepository: ImePreferencesRepository
    private lateinit var hostVerifier: SovereignHostVerifier
    private lateinit var ed25519Vault: SovereignEd25519Vault
    private lateinit var receiptLedger: Sys021ReceiptLedger
    private lateinit var liteRtEngine: LiteRtAutoEnhanceEngine
    private lateinit var loopbackDispatcher: LoopbackSubstrateDispatcher
    private lateinit var apiKeyVault: SovereignApiKeyVault
    private lateinit var cloudClient: CloudFrontierClient
    private lateinit var hudController: DualSubstrateHudController
    private lateinit var clipboardRepository: EncryptedClipboardRepository
    private lateinit var clipHistory: ClipHistoryRepository
    private var clipboardManager: ClipboardManager? = null
    private val clipListener = ClipboardManager.OnPrimaryClipChangedListener { captureClip(justCopied = true) }
    /** The next cursor jump comes from a paste the keyboard already counted. */
    private var ownPasteUntilMs = 0L
    private val surfaceFlow = MutableStateFlow(EnhanceSurface.OTHER)

    private val latestConfigFlow = MutableStateFlow(ImeConfig())
    private val isWideUnfoldedFlow = MutableStateFlow(true)
    private val privacyDecisionFlow = MutableStateFlow(
        PrivacyDecision(
            bypass = true,
            surfaceTrust = SurfaceTrust.SENSITIVE_BYPASS,
            reason = BypassReason.MISSING_EDITOR_INFO,
            targetPackage = "",
            disableComposingBuffer = true,
            aiAndLoopbackAllowed = false
        )
    )

    private var swipeDeleteAnchorEnd: Int = -1
    private var currentEditorInfo: EditorInfo? = null

    private lateinit var spellFixer: SpellFixer
    private val touchTyping = TouchTyping()
    private lateinit var touchFitStore: TouchFitStore
    private lateinit var voiceInput: VoiceInput
    private val autoShiftFlow = MutableStateFlow(AutoShift())
    private val fieldChangeFlow = MutableStateFlow(0)
    /** Selection indices only (from onUpdateSelection); the deck never reads the field's text. */
    private val selectionFlow = MutableStateFlow(SelectionSpan())

    /** The autocorrection just made, which the next backspace undoes. */
    private data class Correction(val original: String, val applied: String)
    private var lastCorrection: Correction? = null

    /** Words the operator restored after a correction; not corrected again. Memory only. */
    private val rejectedWords = mutableSetOf<String>()

    private val screenOffReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context?, intent: Intent?) {
            if (intent?.action == Intent.ACTION_SCREEN_OFF) {
                clipboardRepository.purgeVolatileEphemeral(null)
                clipHistory.lock()
                ContextShelf.shared.clear()
                ScreenshotReader.forget()
                hudController.clearEphemeralBuffers()
                ed25519Vault.zeroMemoryCache()
            }
        }
    }

    // Prevent unfolded Fold 8 landscape split-screen from collapsing into fullscreen extract mode
    override fun onEvaluateFullscreenMode(): Boolean = false

    override fun onCreate() {
        super.onCreate()
        savedStateController.performRestore(null)
        lifecycleRegistry.handleLifecycleEvent(Lifecycle.Event.ON_CREATE)

        prefsRepository = ImePreferencesRepository(applicationContext)
        hostVerifier = SovereignHostVerifier(applicationContext)
        ed25519Vault = SovereignEd25519Vault(applicationContext)
        receiptLedger = Sys021ReceiptLedger(applicationContext, ed25519Vault)
        // Phase-4: the LiteRT-LM engine lives inside the broker process, not the IME view tree
        liteRtEngine = BrokerAiRuntime.getOrCreate(applicationContext)
        // ACT-03: β:8790 worker requires SEC-010 signed client auth.
        val betaSigner = betaRequestSigner(applicationContext)
        loopbackDispatcher = LoopbackSubstrateDispatcher(
            betaPoster = signedBetaPoster(betaSigner),
            clientShortCode = betaSigner.shortCode
        )
        apiKeyVault = SovereignApiKeyVault(applicationContext)
        cloudClient = CloudFrontierClient(apiKeyVault)
        hudController = DualSubstrateHudController(
            scope = serviceScope,
            liteRtEngine = liteRtEngine,
            dispatcher = loopbackDispatcher,
            receiptLedger = receiptLedger,
            cloudClient = cloudClient,
            apiKeyVault = apiKeyVault,
            activeProviderSupplier = { latestConfigFlow.value.activeCloudProvider },
            backendModeSupplier = { latestConfigFlow.value.aiBackendMode },
            allowLocalFallbackSupplier = { latestConfigFlow.value.allowLocalLoopbackFallback },
            surfaceSupplier = { surfaceFlow.value },
            privacySupplier = { privacyDecisionFlow.value },
            clipsSupplier = { clipHistory.state.value.clips },
            useClipsSupplier = {
                latestConfigFlow.value.enhanceUsesClips && clipboardRepository.state.value.optInEnabled
            },
            sources = PhoneContextSources(applicationContext, serviceScope, { latestConfigFlow.value })
        )
        clipboardRepository = EncryptedClipboardRepository(
            appContext = applicationContext,
            dataStore = applicationContext.osirisClipboardDataStore,
            scope = serviceScope
        )
        clipHistory = ClipHistoryRepository(applicationContext, serviceScope)
        clipboardManager = getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager
        clipboardManager?.addPrimaryClipChangedListener(clipListener)
        serviceScope.launch {
            // Also runs once at the start, when the saved setting has been read.
            clipboardRepository.state.map { it.optInEnabled }.distinctUntilChanged().collect { on ->
                if (on) captureClip() else clipHistory.lock()
            }
        }

        spellFixer = SpellFixer(this)
        touchFitStore = TouchFitStore(applicationContext, touchTyping.fit)
        serviceScope.launch {
            touchTyping.words = withContext(Dispatchers.Default) {
                AospLexicon.loadFromAssets(applicationContext)?.let { WordModel(it.wordsByRank, it.followers) }
            }
        }
        voiceInput = VoiceInput(this) { commitDictation(it) }

        ContextCompat.registerReceiver(
            this,
            screenOffReceiver,
            IntentFilter(Intent.ACTION_SCREEN_OFF),
            ContextCompat.RECEIVER_NOT_EXPORTED
        )

        updatePostureFromConfiguration(resources.configuration)

        serviceScope.launch {
            prefsRepository.configFlow.collect { cfg ->
                latestConfigFlow.value = cfg
                hostVerifier.operatorPinnedCertDigests =
                    setOfNotNull(SovereignHostVerifier.normalizeCertDigest(cfg.pinnedTermuxCertSha256))
                reEvaluatePrivacy(currentEditorInfo, cfg)
                refreshSurface(currentEditorInfo, cfg)
            }
        }
    }

    override fun onCreateInputView(): View {
        lifecycleRegistry.handleLifecycleEvent(Lifecycle.Event.ON_START)
        lifecycleRegistry.handleLifecycleEvent(Lifecycle.Event.ON_RESUME)

        // Attach ViewTree owners to SoftInputWindow decorView BEFORE ComposeView mounts
        window?.window?.decorView?.let { decor ->
            decor.setViewTreeLifecycleOwner(this)
            decor.setViewTreeViewModelStoreOwner(this)
            decor.setViewTreeSavedStateRegistryOwner(this)
        }

        observeFoldPosture()

        return ComposeView(this).apply {
            setViewCompositionStrategy(ViewCompositionStrategy.DisposeOnDetachedFromWindow)
            setViewTreeLifecycleOwner(this@OsirisSmartKeyboardService)
            setViewTreeViewModelStoreOwner(this@OsirisSmartKeyboardService)
            setViewTreeSavedStateRegistryOwner(this@OsirisSmartKeyboardService)

            setContent {
                val cfg by latestConfigFlow.collectAsState()
                val isWide by isWideUnfoldedFlow.collectAsState()
                val privacy by privacyDecisionFlow.collectAsState()

                NexusKeyboardSurface(
                    config = cfg,
                    isUnfoldedWidePosture = isWide,
                    privacyDecision = privacy,
                    hudController = hudController,
                    clipboardRepository = clipboardRepository,
                    clipHistory = clipHistory,
                    listener = this@OsirisSmartKeyboardService,
                    inputConnectionProvider = { currentInputConnection },
                    autoShiftFlow = autoShiftFlow,
                    voiceState = voiceInput.state,
                    fieldChangeFlow = fieldChangeFlow,
                    selectionFlow = selectionFlow,
                    surfaceFlow = surfaceFlow
                )
            }
        }
    }

    override fun onConfigurationChanged(newConfig: Configuration) {
        super.onConfigurationChanged(newConfig)
        updatePostureFromConfiguration(newConfig)
    }

    override fun onStartInputView(editorInfo: EditorInfo?, restarting: Boolean) {
        super.onStartInputView(editorInfo, restarting)
        // ACT-08: a changed host app / input type invalidates every in-flight
        // inference proposal (stale-response rejection).
        val prev = currentEditorInfo
        if (!restarting || prev == null ||
            prev.fieldId != editorInfo?.fieldId ||
            prev.packageName != editorInfo.packageName ||
            prev.inputType != editorInfo.inputType
        ) {
            hudController.invalidateSession()
        }
        currentEditorInfo = editorInfo
        selectionFlow.value = SelectionSpan(
            editorInfo?.initialSelStart ?: -1,
            editorInfo?.initialSelEnd ?: -1
        )
        swipeDeleteAnchorEnd = -1
        lastCorrection = null
        voiceInput.cancel()
        reEvaluatePrivacy(editorInfo, latestConfigFlow.value)
        refreshSurface(editorInfo, latestConfigFlow.value)
        refreshAutoShift()
        captureClip()

        if (!privacyDecisionFlow.value.bypass) {
            hudController.refreshLoopbackAndModelHealth()
        }
    }

    override fun onUpdateSelection(
        oldSelStart: Int, oldSelEnd: Int, newSelStart: Int, newSelEnd: Int,
        candidatesStart: Int, candidatesEnd: Int
    ) {
        super.onUpdateSelection(oldSelStart, oldSelEnd, newSelStart, newSelEnd, candidatesStart, candidatesEnd)
        selectionFlow.value = SelectionSpan(newSelStart, newSelEnd)
        countAppPaste(oldSelStart, oldSelEnd, newSelStart, newSelEnd)
        refreshAutoShift()
    }

    /** Saves the current clipboard if the operator wants copies saved. Safe to call often. */
    private fun captureClip(justCopied: Boolean = false) {
        if (!clipboardRepository.state.value.optInEnabled) return
        val field = currentEditorInfo
        clipHistory.captureSystemClip(
            privateField = latestConfigFlow.value.forceManualBypassMask ||
                (field != null && privacyDecisionFlow.value.bypass),
            app = field?.packageName.orEmpty(),
            justCopied = justCopied
        )
        // Enhance reads the clips from memory; screen-off drops them.
        if (field != null && !privacyDecisionFlow.value.bypass && clipHistory.state.value.clips.isEmpty()) {
            clipHistory.load()
        }
    }

    private fun inTerminal(decision: PrivacyDecision): Boolean =
        decision.surfaceTrust == SurfaceTrust.SOVEREIGN_LOCAL_TERMINAL || decision.targetPackage == "com.termux"

    /** Count a paste made from the app's own menu. See [PasteDetector]. */
    private fun countAppPaste(oldStart: Int, oldEnd: Int, newStart: Int, newEnd: Int) {
        // After the screen was off only the history knows the last copy; the text check below decides.
        val clip = clipHistory.currentClip ?: clipHistory.state.value.clips.firstOrNull()?.text ?: return
        val decision = privacyDecisionFlow.value
        if (decision.bypass || inTerminal(decision) || !clipboardRepository.state.value.optInEnabled) return
        if (SystemClock.uptimeMillis() < ownPasteUntilMs) return
        if (!PasteDetector.lengthMatches(oldStart, oldEnd, newStart, newEnd, clip.length)) return
        val before = currentInputConnection
            ?.getTextBeforeCursor(clip.length.coerceAtMost(PasteDetector.MAX_LOOK_CHARS), 0)
        if (PasteDetector.textMatches(before, clip)) clipHistory.recordPaste(clip, decision.targetPackage)
    }

    private fun countOwnPaste(text: String) {
        ownPasteUntilMs = SystemClock.uptimeMillis() + 1_500L
        clipHistory.recordPaste(text, privacyDecisionFlow.value.targetPackage)
    }

    private fun refreshSurface(editorInfo: EditorInfo?, cfg: ImeConfig) {
        surfaceFlow.value = EnhanceSurfaceClassifier.classify(
            targetPackage = editorInfo?.packageName.orEmpty(),
            fieldHints = listOf(editorInfo?.hintText?.toString(), editorInfo?.label?.toString()),
            choices = cfg.surfaceChoices
        )
    }

    override fun onNextSurface() {
        val pkg = privacyDecisionFlow.value.targetPackage
        val now = latestConfigFlow.value.surfaceChoices[pkg]
        prefsRepository.setSurfaceChoice(pkg, EnhanceSurfaceClassifier.nextChoice(now))
    }

    override fun onInsertClip(text: String) {
        if (privacyDecisionFlow.value.bypass) return
        countOwnPaste(text)
        onCommitText(text)
    }

    override fun onWindowHidden() {
        voiceInput.cancel()
        super.onWindowHidden()
    }

    override fun onFinishInput() {
        fieldChangeFlow.value++
        selectionFlow.value = SelectionSpan()
        swipeDeleteAnchorEnd = -1
        lastCorrection = null
        spellFixer.clear()
        touchTyping.reset()
        touchFitStore.save()
        voiceInput.cancel()
        currentEditorInfo = null
        hudController.invalidateSession()
        clipboardRepository.onFieldTransitionOrLockout(
            enteringSensitiveBypass = privacyDecisionFlow.value.bypass,
            isFinishingInput = true
        )
        hudController.clearEphemeralBuffers()
        ed25519Vault.zeroMemoryCache()
        super.onFinishInput()
    }

    override fun onDestroy() {
        runCatching { unregisterReceiver(screenOffReceiver) }
        postureObserverJob?.cancel()
        clipboardManager?.removePrimaryClipChangedListener(clipListener)
        clipboardRepository.purgeVolatileEphemeral(null)
        clipHistory.close()
        hudController.clearEphemeralBuffers()
        BrokerAiRuntime.release(liteRtEngine)
        spellFixer.close()
        touchFitStore.close()
        voiceInput.destroy()
        ed25519Vault.zeroMemoryCache()
        lifecycleRegistry.handleLifecycleEvent(Lifecycle.Event.ON_DESTROY)
        store.clear()
        serviceScope.cancel()
        super.onDestroy()
    }

    private fun updatePostureFromConfiguration(cfg: Configuration) {
        isWideUnfoldedFlow.value = cfg.smallestScreenWidthDp >= 600
    }

    private fun observeFoldPosture() {
        postureObserverJob?.cancel()
        postureObserverJob = serviceScope.launch {
            runCatching {
                val win = window?.window ?: return@launch
                WindowInfoTracker.getOrCreate(this@OsirisSmartKeyboardService)
                    .windowLayoutInfo(win.context)
                    .collect { layoutInfo ->
                        val fold = layoutInfo.displayFeatures
                            .filterIsInstance<FoldingFeature>()
                            .firstOrNull()
                        if (fold != null) {
                            isWideUnfoldedFlow.value = fold.state == FoldingFeature.State.FLAT &&
                                resources.configuration.smallestScreenWidthDp >= 600
                        } else {
                            updatePostureFromConfiguration(resources.configuration)
                        }
                    }
            }.onFailure {
                updatePostureFromConfiguration(resources.configuration)
            }
        }
    }

    private fun reEvaluatePrivacy(editorInfo: EditorInfo?, cfg: ImeConfig) {
        // An IME cannot read the host app's window flags: window?.window is the
        // keyboard's own window, so its FLAG_SECURE says nothing about the app.
        // Host FLAG_SECURE is therefore not an input here (hostWindowFlags = 0).
        val decision = PrivacyInputFilter.evaluateEditorInfo(
            editorInfo = editorInfo,
            hostVerifier = hostVerifier,
            policy = PrivacyInputFilter.PolicyOptions(
                allowVerifiedTermuxRawInput = cfg.allowVerifiedTermuxRawInput,
                allowTermuxNoPersonalizedFlag = cfg.allowTermuxNoPersonalizedFlag,
                forceManualBypassMask = cfg.forceManualBypassMask
            ),
            hostWindowFlags = 0
        )
        privacyDecisionFlow.value = decision
        applyKeyboardWindowSecurity(decision)
        clipboardRepository.onFieldTransitionOrLockout(enteringSensitiveBypass = decision.bypass)
        if (decision.bypass) {
            hudController.clearEphemeralBuffers()
        }
    }

    /**
     * While a sensitive field is focused, mark the keyboard's own window
     * FLAG_SECURE so screenshots, screen recording and casting show it blank
     * and key presses cannot be read from captured frames. Cleared again for
     * ordinary fields.
     */
    private fun applyKeyboardWindowSecurity(decision: PrivacyDecision) {
        val win = window?.window ?: return
        if (PrivacyInputFilter.keyboardWindowShouldBeSecure(decision)) {
            win.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
        } else {
            win.clearFlags(WindowManager.LayoutParams.FLAG_SECURE)
        }
    }

    /** Autocorrect, capitals and double-space apply only to ordinary text fields. */
    private fun typingHelpAllowed(): Boolean {
        val decision = privacyDecisionFlow.value
        return !decision.bypass &&
            decision.surfaceTrust != SurfaceTrust.SOVEREIGN_LOCAL_TERMINAL &&
            decision.targetPackage != "com.termux" &&
            TypingRules.fieldAllowsCorrection(currentEditorInfo?.inputType ?: 0)
    }

    /** Slightly-off taps count for the key they were aimed at, in the same fields as autocorrect. */
    override fun onAimedKey(touch: KeyTouch): KeySpec {
        val ic = currentInputConnection
        if (ic == null || !latestConfigFlow.value.smartTouchEnabled || !typingHelpAllowed()) {
            touchTyping.reset()
            return touch.key.spec
        }
        val openWord = if (touch.key.isLetter) {
            TypingRules.openWord(ic.getTextBeforeCursor(48, 0)?.toString().orEmpty())
        } else {
            null
        }
        return touchTyping.resolve(touch, openWord)
    }

    override fun onCommitText(text: String) {
        val ic = currentInputConnection ?: return
        lastCorrection = null
        if (!typingHelpAllowed()) {
            ic.commitText(text, 1)
        } else if (text in TypingRules.SEPARATORS) {
            commitSeparator(ic, text)
        } else {
            ic.commitText(text, 1)
            if (text.length == 1 && text[0].isLetter()) {
                val word = TypingRules.finishedWord(ic.getTextBeforeCursor(48, 0)?.toString().orEmpty())
                touchTyping.onLetter(word)
                if (latestConfigFlow.value.autoCorrectEnabled && TypingRules.correctable(word)) {
                    spellFixer.consider(word)
                }
            } else {
                touchTyping.reset()
            }
        }
        refreshAutoShift()
    }

    private fun commitSeparator(ic: InputConnection, separator: String) {
        val config = latestConfigFlow.value
        val before = ic.getTextBeforeCursor(LOOK_BACK, 0)?.toString().orEmpty()
        if (separator == " " && config.doubleSpacePeriodEnabled && TypingRules.spaceBecomesPeriod(before)) {
            ic.beginBatchEdit()
            ic.deleteSurroundingText(1, 0)
            ic.commitText(". ", 1)
            ic.endBatchEdit()
            touchTyping.reset()
            return
        }
        // Spaces guessed on the way here are read again, with their words, now that this one is certain.
        val run = touchTyping.takeIf { config.autoCorrectEnabled && config.smartTouchEnabled && !it.guessing }
            ?.openRun()?.takeIf { before.endsWith(it) && it.lowercase() !in rejectedWords }
        val rerun = run?.let { touchTyping.correctRun(TypingRules.wordBefore(before, it)) }
        val word = if (rerun != null) run else TypingRules.finishedWord(before)
        val fixed = rerun ?: if (config.autoCorrectEnabled) correctionFor(word, separator, before) else null
        touchTyping.onWordFinished(word, fixed)
        if (fixed == null) {
            ic.commitText(separator, 1)
            return
        }
        ic.beginBatchEdit()
        ic.deleteSurroundingText(word.length, 0)
        ic.commitText(fixed + separator, 1)
        ic.endBatchEdit()
        lastCorrection = Correction(original = word + separator, applied = fixed + separator)
    }

    private fun correctionFor(word: String, separator: String, before: String): String? {
        if (word.isEmpty() || word.lowercase() in rejectedWords) return null
        TypingRules.tableFix(word, separator)?.let { return it }
        // Where the taps landed says more than the letters alone, so it goes before the spell checker.
        if (latestConfigFlow.value.smartTouchEnabled && TypingRules.correctable(word)) {
            touchTyping.correct(
                typed = word,
                previous = TypingRules.wordBefore(before, word),
                suggestion = spellFixer.suggestionFor(word),
                checkerSaysWrong = spellFixer.saysWrong(word)
            )?.let { return it }
        }
        val suggestion = spellFixer.suggestionFor(word) ?: return null
        return if (TypingRules.closeEnough(word, suggestion)) {
            TypingRules.matchCase(word, suggestion)
        } else {
            null
        }
    }

    /** Backspace right after a correction puts back what was typed. */
    private fun undoCorrection(ic: InputConnection): Boolean {
        val correction = lastCorrection ?: return false
        lastCorrection = null
        val before = ic.getTextBeforeCursor(correction.applied.length, 0)?.toString()
        if (before != correction.applied) return false
        ic.beginBatchEdit()
        ic.deleteSurroundingText(correction.applied.length, 0)
        ic.commitText(correction.original, 1)
        ic.endBatchEdit()
        rejectedWords += correction.original.dropLast(1).lowercase()
        touchTyping.onUndo()
        return true
    }

    private fun refreshAutoShift() {
        val info = currentEditorInfo
        val on = latestConfigFlow.value.autoCapsEnabled && info != null && typingHelpAllowed() &&
            (currentInputConnection?.getCursorCapsMode(info.inputType) ?: 0) != 0
        autoShiftFlow.value = AutoShift(on, autoShiftFlow.value.tick + 1)
    }

    private fun commitDictation(spoken: String) {
        val ic = currentInputConnection ?: return
        val decision = privacyDecisionFlow.value
        if (decision.bypass) return
        lastCorrection = null
        touchTyping.reset()
        val terminal = decision.surfaceTrust == SurfaceTrust.SOVEREIGN_LOCAL_TERMINAL ||
            decision.targetPackage == "com.termux"
        val clean = Sys021TextSanitizer.sanitizeForCommit(spoken, terminal)
        val before = ic.getTextBeforeCursor(1, 0)?.toString().orEmpty()
        val text = if (before.isNotEmpty() && !before.last().isWhitespace()) " $clean" else clean
        ic.commitText(text, 1)
        refreshAutoShift()
    }

    override fun onBackspaceChar() {
        val ic = currentInputConnection ?: return
        if (undoCorrection(ic)) {
            refreshAutoShift()
            return
        }
        touchTyping.onBackspace()
        if (privacyDecisionFlow.value.surfaceTrust == SurfaceTrust.SOVEREIGN_LOCAL_TERMINAL) {
            sendDownUpKeyEvents(KeyEvent.KEYCODE_DEL)
            return
        }
        val selected = ic.getSelectedText(0)
        if (!selected.isNullOrEmpty()) {
            ic.commitText("", 1)
        } else {
            // Delete a whole emoji or accented pair, never half of one.
            val before = ic.getTextBeforeCursor(2, 0)?.toString().orEmpty()
            val pair = before.length == 2 && Character.isSurrogatePair(before[0], before[1])
            ic.deleteSurroundingText(if (pair) 2 else 1, 0)
        }
        refreshAutoShift()
    }

    override fun onSwipeDeleteWords(wordCount: Int, finalized: Boolean) {
        val ic = currentInputConnection ?: return
        lastCorrection = null
        touchTyping.reset()
        if (privacyDecisionFlow.value.surfaceTrust == SurfaceTrust.SOVEREIGN_LOCAL_TERMINAL) {
            if (finalized) {
                repeat(wordCount.coerceAtMost(12)) {
                    val now = System.currentTimeMillis()
                    ic.sendKeyEvent(
                        KeyEvent(now, now, KeyEvent.ACTION_DOWN, KeyEvent.KEYCODE_W, 0, KeyEvent.META_CTRL_ON)
                    )
                    ic.sendKeyEvent(
                        KeyEvent(now, now, KeyEvent.ACTION_UP, KeyEvent.KEYCODE_W, 0, KeyEvent.META_CTRL_ON)
                    )
                }
            }
            return
        }

        val extracted = ic.getExtractedText(ExtractedTextRequest(), 0) ?: return
        val fullText = extracted.text?.toString() ?: return
        if (swipeDeleteAnchorEnd < 0) {
            swipeDeleteAnchorEnd = maxOf(extracted.selectionStart, extracted.selectionEnd)
                .coerceIn(0, fullText.length)
        }

        val targetStart = findNthWordStartBackward(fullText, swipeDeleteAnchorEnd, wordCount)
        if (!finalized) {
            ic.setSelection(targetStart, swipeDeleteAnchorEnd)
        } else {
            ic.beginBatchEdit()
            try {
                ic.setSelection(targetStart, swipeDeleteAnchorEnd)
                ic.commitText("", 1)
            } finally {
                ic.endBatchEdit()
                swipeDeleteAnchorEnd = -1
            }
        }
    }

    override fun onCancelSwipeDelete() {
        val ic = currentInputConnection
        if (ic != null && swipeDeleteAnchorEnd >= 0) {
            ic.setSelection(swipeDeleteAnchorEnd, swipeDeleteAnchorEnd)
        }
        swipeDeleteAnchorEnd = -1
    }

    override fun onMoveCursor(deltaChars: Int, extendSelection: Boolean) {
        val ic = currentInputConnection ?: return
        lastCorrection = null
        touchTyping.reset()
        if (privacyDecisionFlow.value.surfaceTrust == SurfaceTrust.SOVEREIGN_LOCAL_TERMINAL) {
            val code = if (deltaChars < 0) KeyEvent.KEYCODE_DPAD_LEFT else KeyEvent.KEYCODE_DPAD_RIGHT
            repeat(abs(deltaChars).coerceAtMost(8)) { sendDownUpKeyEvents(code) }
            return
        }

        val extracted = ic.getExtractedText(ExtractedTextRequest(), 0)
        if (extracted?.text != null) {
            val len = extracted.text.length
            val start = extracted.selectionStart.coerceIn(0, len)
            val end = extracted.selectionEnd.coerceIn(0, len)
            val nextEnd = (end + deltaChars).coerceIn(0, len)
            if (extendSelection) ic.setSelection(start, nextEnd) else ic.setSelection(nextEnd, nextEnd)
        } else {
            val code = if (deltaChars < 0) KeyEvent.KEYCODE_DPAD_LEFT else KeyEvent.KEYCODE_DPAD_RIGHT
            sendDownUpKeyEvents(code)
        }
    }

    override fun onEnterAction() {
        val ic = currentInputConnection ?: return
        lastCorrection = null
        touchTyping.reset()
        val info = currentEditorInfo
        if (privacyDecisionFlow.value.surfaceTrust == SurfaceTrust.SOVEREIGN_LOCAL_TERMINAL) {
            sendDownUpKeyEvents(KeyEvent.KEYCODE_ENTER)
            return
        }
        val actionId = (info?.imeOptions ?: 0) and EditorInfo.IME_MASK_ACTION
        val noEnterAction = ((info?.imeOptions ?: 0) and EditorInfo.IME_FLAG_NO_ENTER_ACTION) != 0
        if (!noEnterAction && actionId != EditorInfo.IME_ACTION_NONE &&
            actionId != EditorInfo.IME_ACTION_UNSPECIFIED
        ) {
            ic.performEditorAction(actionId)
        } else {
            sendDownUpKeyEvents(KeyEvent.KEYCODE_ENTER)
        }
    }

    override fun onToggleVoice() {
        if (voiceInput.listening) {
            voiceInput.stop()
            return
        }
        if (privacyDecisionFlow.value.bypass) return
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            startActivity(
                Intent(this, OsirisImeSettingsActivity::class.java)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                    .putExtra(OsirisImeSettingsActivity.EXTRA_REQUEST_MICROPHONE, true)
            )
            return
        }
        voiceInput.start()
    }

    override fun onDismissVoiceMessage() = voiceInput.dismiss()

    /** A tapped suggestion replaces the partial word and, in ordinary text, adds a space. */
    override fun onPickSuggestion(prefix: String, word: String) {
        val ic = currentInputConnection ?: return
        lastCorrection = null
        touchTyping.reset()
        val cased = if (prefix.isNotEmpty()) {
            TypingRules.matchCase(prefix, word)
        } else if (autoShiftFlow.value.on) {
            word.replaceFirstChar { it.uppercase() }
        } else {
            word
        }
        ic.beginBatchEdit()
        if (prefix.isNotEmpty()) ic.deleteSurroundingText(prefix.length, 0)
        ic.commitText(if (typingHelpAllowed()) "$cased " else cased, 1)
        ic.endBatchEdit()
        refreshAutoShift()
    }

    override fun onSwitchVoiceIme() {
        val imm = getSystemService(Context.INPUT_METHOD_SERVICE) as? InputMethodManager ?: return
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
            switchToNextInputMethod(false)
        } else {
            @Suppress("DEPRECATION")
            imm.showInputMethodPicker()
        }
    }

    override fun onOpenImeSettings() {
        val intent = Intent(this, OsirisImeSettingsActivity::class.java).apply {
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        }
        startActivity(intent)
    }

    override fun onCycleActiveLayoutMode() {
        // Phase-1.2: the ribbon layout button cycles the split-layout policy
        // (AUTO_POSTURE -> ALWAYS_SPLIT -> ALWAYS_UNIFIED); posture + floating
        // guards are resolved in KeyboardLayoutModel.effectiveLayout().
        val modes = SplitLayoutMode.entries
        val next = modes[(latestConfigFlow.value.splitLayoutMode.ordinal + 1) % modes.size]
        serviceScope.launch { prefsRepository.setSplitLayoutMode(next) }
    }

    override fun onSwapOneHandedSide(toRight: Boolean) {
        val target = if (toRight) ImeLayoutMode.ONE_HANDED_RIGHT else ImeLayoutMode.ONE_HANDED_LEFT
        val isWide = isWideUnfoldedFlow.value
        serviceScope.launch {
            if (isWide) prefsRepository.setUnfoldedLayoutMode(target)
            else prefsRepository.setFoldedLayoutMode(target)
        }
    }

    override fun onToggleManualBypassShield() {
        val next = !latestConfigFlow.value.forceManualBypassMask
        serviceScope.launch { prefsRepository.setForceManualBypassMask(next) }
    }

    override fun onHapticTick(strong: Boolean) {
        val cfg = latestConfigFlow.value
        if (!cfg.hapticsEnabled) return
        val duration = if (strong) cfg.hapticDurationMs + 6 else cfg.hapticDurationMs
        playKeyboardHaptic(this, duration)
    }

    override fun onSendSpecialKey(keyCode: Int, ctrl: Boolean) {
        val ic = currentInputConnection ?: return
        lastCorrection = null
        val now = android.os.SystemClock.uptimeMillis()
        val meta = if (ctrl) KeyEvent.META_CTRL_ON or KeyEvent.META_CTRL_LEFT_ON else 0
        ic.sendKeyEvent(KeyEvent(now, now, KeyEvent.ACTION_DOWN, keyCode, 0, meta))
        ic.sendKeyEvent(KeyEvent(now, now, KeyEvent.ACTION_UP, keyCode, 0, meta))
    }

    /**
     * Editing tiles in the split-gap deck. They ask the app's own field to act
     * (performContextMenuAction), so the keyboard never reads or holds the text; Copy and Cut
     * go to the system clipboard exactly as the app's own menu would. Terminals get cursor
     * keys only.
     */
    override fun onDeckTool(tool: DeckTool) {
        val ic = currentInputConnection ?: return
        val decision = privacyDecisionFlow.value
        if (decision.bypass) return
        val terminal = decision.surfaceTrust == SurfaceTrust.SOVEREIGN_LOCAL_TERMINAL ||
            decision.targetPackage == "com.termux"
        if (terminal && tool != DeckTool.CURSOR_LEFT && tool != DeckTool.CURSOR_RIGHT) return
        lastCorrection = null
        when (tool) {
            DeckTool.CURSOR_LEFT -> onMoveCursor(-1, extendSelection = false)
            DeckTool.CURSOR_RIGHT -> onMoveCursor(1, extendSelection = false)
            DeckTool.SELECT_ALL -> ic.performContextMenuAction(android.R.id.selectAll)
            DeckTool.COPY -> ic.performContextMenuAction(android.R.id.copy)
            DeckTool.CUT -> ic.performContextMenuAction(android.R.id.cut)
            DeckTool.PASTE -> {
                val clip = clipHistory.currentClip
                if (ic.performContextMenuAction(android.R.id.paste) && clip != null) countOwnPaste(clip)
            }
            DeckTool.UNDO -> onSendSpecialKey(KeyEvent.KEYCODE_Z, ctrl = true)
        }
        refreshAutoShift()
    }

    override fun onKeyDown(keyCode: Int, event: KeyEvent?): Boolean {
        // Backbone / physical controller shortcut: R2 or Mode/Select + Y launches HORUS Mission handoff
        if (event != null && !privacyDecisionFlow.value.bypass) {
            if (keyCode == KeyEvent.KEYCODE_BUTTON_MODE) {
                val txt = org.osiris.android.ime.ui.HorusAppHandoff.extractEditorOrSelection(currentInputConnection)
                org.osiris.android.ime.ui.HorusAppHandoff.launch(this, privacyDecisionFlow.value, "missions", txt)
                return true
            }
            if (keyCode == KeyEvent.KEYCODE_BUTTON_SELECT) {
                onToggleVoice()
                return true
            }
        }
        return super.onKeyDown(keyCode, event)
    }

    private fun findNthWordStartBackward(text: String, fromIndex: Int, words: Int): Int {
        var idx = fromIndex.coerceIn(0, text.length)
        var remaining = words.coerceAtLeast(1)
        while (idx > 0 && remaining > 0) {
            while (idx > 0 && text[idx - 1].isWhitespace()) idx--
            while (idx > 0 && !text[idx - 1].isWhitespace()) idx--
            remaining--
        }
        return idx
    }

    private companion object {
        /** Text before the cursor that a finished word may need: a few words run together. */
        const val LOOK_BACK = 96
    }
}
