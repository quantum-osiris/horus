package org.osiris.android.ime.hud

import android.view.inputmethod.ExtractedTextRequest
import android.view.inputmethod.InputConnection
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import org.osiris.android.ime.ai.AiAction
import org.osiris.android.ime.ai.AiBackendRouter
import org.osiris.android.ime.ai.EnhanceIntent
import org.osiris.android.ime.ai.GeneratedResultTools
import org.osiris.android.ime.ai.LiteRtAutoEnhanceEngine
import org.osiris.android.ime.ai.LocalModelStatus
import org.osiris.android.ime.bridge.GapDisposition
import org.osiris.android.ime.bridge.LoopbackSubstrateDispatcher
import org.osiris.android.ime.bridge.SubstrateHealthSnapshot
import org.osiris.android.ime.bridge.SubstrateTarget
import org.osiris.android.ime.cloud.CloudFrontierClient
import org.osiris.android.ime.cloud.CloudProvider
import org.osiris.android.ime.cloud.SovereignApiKeyVault
import org.osiris.android.ime.governance.Sys021ReceiptLedger
import org.osiris.android.ime.governance.Sys021TextSanitizer
import org.osiris.android.ime.prefs.AiBackendMode
import org.osiris.android.ime.prefs.ImeThemePalette
import org.osiris.android.ime.privacy.PrivacyDecision

/** Longest text the ✨ actions send at once. */
const val MAX_AI_SOURCE_CHARS = 6_000

/** Why a multi-line result can't go into a terminal field. */
const val TERMINAL_MULTILINE_NOTE =
    "This result has several lines and a terminal field takes one, so copy it instead."

data class ReviewedDiffProposal(
    val originalText: String,
    val proposedText: String,
    val selectionStart: Int,
    val selectionEnd: Int,
    val hadExplicitSelection: Boolean,
    val isStreaming: Boolean,
    val sourceBadge: String,
    val receiptHashPrefix: String,
    val dispositionLabel: String = "INSERT_REVIEWED_PROMPT",
    // ACT-08: staleness anchors — a proposal may only be inserted while the
    // editor session and host app are unchanged since dispatch.
    val sessionId: Long = 0L,
    val targetPackage: String = "",
    /** The selected text (or whole field) exactly as it was when sent. */
    val sourceAtDispatch: String = "",
    /** Offset of the extracted text within the editor; selection indices are relative to it. */
    val startOffset: Int = 0,
    /** Set for the ✨ panel's actions. */
    val action: AiAction? = null
)

/** ACT-08: pure staleness check (unit-testable, no Android deps). */
object StaleResponseGuard {
    fun isFresh(
        proposalSession: Long,
        proposalPackage: String,
        currentSession: Long,
        currentPackage: String
    ): Boolean = proposalSession == currentSession &&
        proposalPackage == currentPackage &&
        currentSession >= 0
}

data class HudUiState(
    val selectedSubstrate: SubstrateTarget = SubstrateTarget.ALPHA_ON_DEVICE,
    val selectedIntent: EnhanceIntent = EnhanceIntent.POLISH_PROMPT,
    val modelStatus: LocalModelStatus = LocalModelStatus(),
    val health: SubstrateHealthSnapshot = SubstrateHealthSnapshot(),
    val activeDiff: ReviewedDiffProposal? = null,
    val errorBanner: String? = null,
    val cloudKeyConfigured: Boolean = false,
    /** "enhance" or "advance" while a send beyond the handset waits for its second tap. */
    val pendingOffHandsetConfirm: String? = null
)

class DualSubstrateHudController(
    private val scope: CoroutineScope,
    private val liteRtEngine: LiteRtAutoEnhanceEngine,
    private val dispatcher: LoopbackSubstrateDispatcher,
    private val receiptLedger: Sys021ReceiptLedger,
    private val cloudClient: CloudFrontierClient,
    private val apiKeyVault: SovereignApiKeyVault,
    private val activeProviderSupplier: () -> CloudProvider,
    private val backendModeSupplier: () -> AiBackendMode,
    private val allowLocalFallbackSupplier: () -> Boolean
) {
    /** ACT-10: HORUS task lifecycle controller (governed 8790 submission). */
    val horusTaskController = HorusTaskController(scope, dispatcher, receiptLedger)
    val horusTask: StateFlow<HorusTaskSnapshot> = horusTaskController.task

    private val _state = MutableStateFlow(HudUiState())
    val state: StateFlow<HudUiState> = _state.asStateFlow()

    private val sessionCounter = java.util.concurrent.atomic.AtomicLong(0)

    /** Two-tap confirmation before text leaves the handset (β:8790 or cloud). */
    private val offHandsetGate = OffHandsetConfirmGate()

    fun currentSession(): Long = sessionCounter.get()

    /** ACT-08: editor/session/app changed -> all in-flight proposals are stale. */
    fun invalidateSession() {
        sessionCounter.incrementAndGet()
        clearEphemeralBuffers()
        // A HORUS draft awaiting authorization is bound to the editor it came from.
        horusTaskController.onEditorChanged()
    }

    private var activeJob: Job? = null

    /**
     * The ✨ panel: run [action] on the selection, or on the whole field. Runs on the phone when a
     * model is installed; otherwise on the PC, after a second tap confirms sending the text there.
     */
    fun submitAiAction(
        ic: InputConnection?,
        privacyDecision: PrivacyDecision,
        action: AiAction,
        overrideSourceText: String? = null,
    ) {
        if (privacyDecision.bypass || !privacyDecision.aiAndLoopbackAllowed) {
            _state.update { it.copy(errorBanner = "Blocked: zero-telemetry privacy shield active.") }
            return
        }
        if (ic == null && overrideSourceText == null) return
        val extracted = ic?.getExtractedText(ExtractedTextRequest(), 0)
        val selection = ic?.getSelectedText(0)?.toString().orEmpty()
        val hasSelection = selection.isNotBlank()
        val rawFieldSource = if (hasSelection) selection else extracted?.text?.toString().orEmpty()
        val source = overrideSourceText ?: rawFieldSource
        val sanitized = Sys021TextSanitizer.sanitize(source).cleanText.trim()
        if (sanitized.isEmpty()) {
            _state.update { it.copy(errorBanner = "Select or type some text first.") }
            return
        }
        if (sanitized.length > MAX_AI_SOURCE_CHARS) {
            _state.update { it.copy(errorBanner = "That's a lot of text. Select a shorter passage.") }
            return
        }

        val onDevice = _state.value.modelStatus.ready
        val destination =
            if (onDevice) SubstrateTarget.ALPHA_ON_DEVICE else SubstrateTarget.BETA_WORKSTATION_8790
        val mode = "ai:${action.name}"
        val gate = offHandsetGate.check(mode, destination, privacyDecision.targetPackage, sessionCounter.get())
        if (gate == OffHandsetConfirmGate.Outcome.NEEDS_CONFIRMATION) {
            _state.update {
                it.copy(
                    activeDiff = null,
                    errorBanner = "This sends your text to your PC (β:8790). " +
                        "Tap ${action.label} again to send it.",
                    pendingOffHandsetConfirm = mode
                )
            }
            return
        }

        val selStart = extracted?.selectionStart?.coerceAtLeast(0) ?: 0
        val selEnd = extracted?.selectionEnd?.coerceAtLeast(0) ?: 0
        val proposal = ReviewedDiffProposal(
            originalText = sanitized,
            proposedText = "",
            selectionStart = minOf(selStart, selEnd),
            selectionEnd = maxOf(selStart, selEnd),
            hadExplicitSelection = hasSelection,
            sessionId = sessionCounter.get(),
            targetPackage = privacyDecision.targetPackage,
            isStreaming = true,
            sourceBadge = if (onDevice) "On this phone" else "On your PC",
            receiptHashPrefix = "",
            sourceAtDispatch = rawFieldSource,
            startOffset = extracted?.startOffset?.coerceAtLeast(0) ?: 0,
            action = action
        )
        _state.update { it.copy(errorBanner = null, pendingOffHandsetConfirm = null, activeDiff = proposal) }

        activeJob?.cancel()
        activeJob = scope.launch {
            try {
                fun mint(text: String) = receiptLedger.mintReceipt(
                    surfaceTrust = privacyDecision.surfaceTrust,
                    targetPackage = privacyDecision.targetPackage,
                    selectionStart = proposal.selectionStart,
                    selectionEnd = proposal.selectionEnd,
                    mode = mode,
                    sanitizedPayloadText = text
                )
                var hashPrefix = ""
                val result = if (onDevice) {
                    hashPrefix = mint(sanitized).eventHash.take(12)
                    var last = ""
                    liteRtEngine.streamWithSystemPrompt(sanitized, action.systemPrompt).collect { partial ->
                        last = partial
                        _state.update { it.copy(activeDiff = it.activeDiff?.copy(proposedText = partial)) }
                    }
                    last
                } else {
                    AiAction.splitForLineKeeping(sanitized, action).map { line ->
                        if (line.isBlank()) {
                            line
                        } else {
                            val receipt = mint(line)
                            hashPrefix = receipt.eventHash.take(12)
                            dispatcher.dispatchBeta8790Enhance(
                                cleanPrompt = line,
                                intentName = "AI_${action.name}",
                                receipt = receipt,
                                preset = action.preset,
                                instruction = action.instruction
                            ).trim()
                        }
                    }.joinToString("\n")
                }
                _state.update {
                    it.copy(
                        activeDiff = proposal.copy(
                            // Code and circuits lose markdown fences before review; prose is trimmed.
                            proposedText = GeneratedResultTools.cleanForReview(action, result),
                            isStreaming = false,
                            receiptHashPrefix = hashPrefix
                        )
                    )
                }
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (err: Throwable) {
                _state.update {
                    it.copy(
                        activeDiff = null,
                        errorBanner = if (err is java.net.ConnectException) {
                            "Can't reach your PC. Plug in the USB cable and check the PC is on."
                        } else {
                            err.message ?: "${action.label} failed"
                        }
                    )
                }
            }
        }
    }

    /** Drop the current proposal or cancel the running one. */
    fun discardProposal() = clearEphemeralBuffers()

    fun refreshLoopbackAndModelHealth() {
        scope.launch {
            val health = dispatcher.probeHealth()
            val model = liteRtEngine.ensureLoaded()
            val keySealed = apiKeyVault.hasKey(activeProviderSupplier())
            _state.update { it.copy(health = health, modelStatus = model, cloudKeyConfigured = keySealed) }
        }
    }

    fun cycleSubstrateTarget() {
        offHandsetGate.reset()
        _state.update { cur ->
            val next = when (cur.selectedSubstrate) {
                SubstrateTarget.ALPHA_ON_DEVICE -> SubstrateTarget.ALPHA_TERMUX_8765
                SubstrateTarget.ALPHA_TERMUX_8765 -> SubstrateTarget.BETA_WORKSTATION_8790
                SubstrateTarget.BETA_WORKSTATION_8790 -> SubstrateTarget.CLOUD_FRONTIER_HTTPS
                SubstrateTarget.CLOUD_FRONTIER_HTTPS -> SubstrateTarget.ALPHA_ON_DEVICE
            }
            cur.copy(
                selectedSubstrate = next,
                errorBanner = null,
                pendingOffHandsetConfirm = null,
                cloudKeyConfigured = apiKeyVault.hasKey(activeProviderSupplier())
            )
        }
    }

    fun cycleEnhanceIntent() {
        _state.update { cur ->
            val all = EnhanceIntent.entries
            val next = all[(cur.selectedIntent.ordinal + 1) % all.size]
            cur.copy(selectedIntent = next)
        }
    }

    fun submitSelectedTextForProcessing(
        ic: InputConnection?,
        privacyDecision: PrivacyDecision,
        mode: String
    ) {
        if (privacyDecision.bypass || !privacyDecision.aiAndLoopbackAllowed) {
            _state.update {
                it.copy(errorBanner = "Blocked: zero-telemetry privacy shield active.")
            }
            return
        }
        if (ic == null) return

        val extracted = ic.getExtractedText(ExtractedTextRequest(), 0)
        val selStart = extracted?.selectionStart?.coerceAtLeast(0) ?: 0
        val selEnd = extracted?.selectionEnd?.coerceAtLeast(0) ?: 0
        val minSel = minOf(selStart, selEnd)
        val maxSel = maxOf(selStart, selEnd)

        val explicitSelection = ic.getSelectedText(0)?.toString().orEmpty()
        val hasSelection = explicitSelection.isNotBlank()
        val sourceDraft = if (hasSelection) {
            explicitSelection
        } else {
            extracted?.text?.toString().orEmpty()
        }

        val sanitized = Sys021TextSanitizer.sanitize(sourceDraft).cleanText.trim()
        if (sanitized.isEmpty()) {
            _state.update {
                it.copy(errorBanner = "Highlight text or type a draft before tapping Enhance.")
            }
            return
        }

        // Text that leaves the handset (β:8790 workstation or cloud) needs a second tap.
        val selectedNow = _state.value.selectedSubstrate
        val gateOutcome = offHandsetGate.check(
            mode = mode,
            selected = selectedNow,
            targetPackage = privacyDecision.targetPackage,
            sessionId = sessionCounter.get()
        )
        if (gateOutcome == OffHandsetConfirmGate.Outcome.NEEDS_CONFIRMATION) {
            _state.update {
                it.copy(
                    errorBanner = OffHandsetConfirmGate.confirmPrompt(
                        mode, offHandsetGate.destinationFor(mode, selectedNow)
                    ),
                    pendingOffHandsetConfirm = mode
                )
            }
            return
        }
        _state.update { it.copy(pendingOffHandsetConfirm = null, errorBanner = null) }

        activeJob?.cancel()
        val dispatchSession = sessionCounter.get()
        val dispatchPackage = privacyDecision.targetPackage
        activeJob = scope.launch {
            try {
                val receipt = receiptLedger.mintReceipt(
                    surfaceTrust = privacyDecision.surfaceTrust,
                    targetPackage = privacyDecision.targetPackage,
                    selectionStart = minSel,
                    selectionEnd = maxSel,
                    mode = mode,
                    sanitizedPayloadText = sanitized
                )

                val target = _state.value.selectedSubstrate
                val intent = _state.value.selectedIntent

                if (mode == "advance") {
                    _state.update {
                        it.copy(
                            errorBanner = null,
                            activeDiff = ReviewedDiffProposal(
                                originalText = sanitized,
                                proposedText = "Running CapabilityGapAnalyzer & β:8790 (k<=3)…",
                                selectionStart = minSel,
                                selectionEnd = maxSel,
                                hadExplicitSelection = hasSelection,
                                sourceAtDispatch = sourceDraft,
                                startOffset = extracted?.startOffset?.coerceAtLeast(0) ?: 0,
                                    sessionId = dispatchSession,
                                    targetPackage = dispatchPackage,                                isStreaming = true,
                                sourceBadge = "β:8790 ADVANCE",
                                receiptHashPrefix = receipt.eventHash.take(12),
                                dispositionLabel = "CAPABILITY_PREFLIGHT"
                            )
                        )
                    }
                    val steps = dispatcher.dispatchBeta8790BoundedAdvance(
                        seedPrompt = sanitized,
                        requestedSteps = 3
                    ) { stepText ->
                        receiptLedger.mintReceipt(
                            surfaceTrust = privacyDecision.surfaceTrust,
                            targetPackage = privacyDecision.targetPackage,
                            selectionStart = minSel,
                            selectionEnd = maxSel,
                            mode = "advance",
                            sanitizedPayloadText = stepText
                        )
                    }
                    val finalStep = steps.last()
                    _state.update {
                        it.copy(
                            activeDiff = ReviewedDiffProposal(
                                originalText = sanitized,
                                proposedText = finalStep.proposedText,
                                selectionStart = minSel,
                                selectionEnd = maxSel,
                                hadExplicitSelection = hasSelection,
                                sourceAtDispatch = sourceDraft,
                                startOffset = extracted?.startOffset?.coerceAtLeast(0) ?: 0,
                                    sessionId = dispatchSession,
                                    targetPackage = dispatchPackage,                                isStreaming = false,
                                sourceBadge = "β:8790 (k=${finalStep.iteration}/3)",
                                receiptHashPrefix = finalStep.actionFingerprint
                                    .ifEmpty { receipt.eventHash }.take(12),
                                dispositionLabel = if (finalStep.disposition == GapDisposition.READY) {
                                    "INSERT_REVIEWED_PROMPT"
                                } else {
                                    "HALTED: ${finalStep.disposition.name}"
                                }
                            )
                        )
                    }
                    return@launch
                }

                when (target) {
                    SubstrateTarget.ALPHA_ON_DEVICE -> {
                        val modelStatus = liteRtEngine.ensureLoaded()
                        val routing = AiBackendRouter.route(
                            mode = backendModeSupplier(),
                            litertlmReady = modelStatus.ready,
                            accelerator = modelStatus.accelerator,
                            allowLocalLoopbackFallback = allowLocalFallbackSupplier(),
                            loopbackReachable = _state.value.health.alphaHud8765Listening,
                            cloudKeySealed = apiKeyVault.hasKey(activeProviderSupplier())
                        )
                        if (modelStatus.ready) {
                            _state.update {
                                it.copy(
                                    errorBanner = null,
                                    modelStatus = modelStatus,
                                    activeDiff = ReviewedDiffProposal(
                                        originalText = sanitized,
                                        proposedText = "",
                                        selectionStart = minSel,
                                        selectionEnd = maxSel,
                                        hadExplicitSelection = hasSelection,
                                        sourceAtDispatch = sourceDraft,
                                        startOffset = extracted?.startOffset?.coerceAtLeast(0) ?: 0,
                                        sessionId = dispatchSession,
                                        targetPackage = dispatchPackage,
                                        isStreaming = true,
                                        sourceBadge = routing.provenanceBadge,
                                        receiptHashPrefix = receipt.eventHash.take(12)
                                    )
                                )
                            }
                            liteRtEngine.streamAutoEnhance(sanitized, intent).collect { partial ->
                                _state.update { cur ->
                                    cur.copy(
                                        activeDiff = cur.activeDiff?.copy(proposedText = partial)
                                    )
                                }
                            }
                            _state.update { cur ->
                                cur.copy(activeDiff = cur.activeDiff?.copy(isStreaming = false))
                            }
                        } else if (!_state.value.health.alphaHud8765Listening) {
                            _state.update {
                                it.copy(
                                    errorBanner = "No on-device model is installed. Tap the substrate " +
                                        "pill to use your PC (β:8790), or use the ✨ actions."
                                )
                            }
                        } else {
                            val fallbackText = dispatcher.dispatchAlpha8765Enhance(
                                cleanPrompt = sanitized,
                                intentName = intent.name,
                                receipt = receipt
                            )
                            _state.update {
                                it.copy(
                                    errorBanner = null,
                                    activeDiff = ReviewedDiffProposal(
                                        originalText = sanitized,
                                        proposedText = fallbackText,
                                        selectionStart = minSel,
                                        selectionEnd = maxSel,
                                        hadExplicitSelection = hasSelection,
                                        sourceAtDispatch = sourceDraft,
                                        startOffset = extracted?.startOffset?.coerceAtLeast(0) ?: 0,
                                        sessionId = dispatchSession,
                                        targetPackage = dispatchPackage,
                                        isStreaming = false,
                                        sourceBadge = "${routing.provenanceBadge} → α:8765",
                                        receiptHashPrefix = receipt.eventHash.take(12)
                                    )
                                )
                            }
                        }
                    }

                    SubstrateTarget.ALPHA_TERMUX_8765 -> {
                        val enhanced = dispatcher.dispatchAlpha8765Enhance(
                            cleanPrompt = sanitized,
                            intentName = intent.name,
                            receipt = receipt
                        )
                        _state.update {
                            it.copy(
                                errorBanner = null,
                                activeDiff = ReviewedDiffProposal(
                                    originalText = sanitized,
                                    proposedText = enhanced,
                                    selectionStart = minSel,
                                    selectionEnd = maxSel,
                                    hadExplicitSelection = hasSelection,
                                    sourceAtDispatch = sourceDraft,
                                    startOffset = extracted?.startOffset?.coerceAtLeast(0) ?: 0,
                                        sessionId = dispatchSession,
                                        targetPackage = dispatchPackage,                                    isStreaming = false,
                                    sourceBadge = "α:8765 LOOPBACK",
                                    receiptHashPrefix = receipt.eventHash.take(12)
                                )
                            )
                        }
                    }

                    SubstrateTarget.BETA_WORKSTATION_8790 -> {
                        // ACT-03: "enhance" is a single signed /v1/enhance round-trip;
                        // "advance" runs the bounded k<=3 governed loop. Both return
                        // text for REVIEW ONLY (INSERT_REVIEWED_PROMPT, never executed).
                        val proposed = if (mode == "enhance") {
                            dispatcher.dispatchBeta8790Enhance(
                                cleanPrompt = sanitized,
                                intentName = intent.name,
                                receipt = receipt
                            )
                        } else {
                            dispatcher.dispatchBeta8790BoundedAdvance(
                                seedPrompt = sanitized,
                                requestedSteps = 1
                            ) { receipt }.last().proposedText
                        }
                        _state.update {
                            it.copy(
                                errorBanner = null,
                                activeDiff = ReviewedDiffProposal(
                                    originalText = sanitized,
                                    proposedText = proposed,
                                    selectionStart = minSel,
                                    selectionEnd = maxSel,
                                    hadExplicitSelection = hasSelection,
                                    sourceAtDispatch = sourceDraft,
                                    startOffset = extracted?.startOffset?.coerceAtLeast(0) ?: 0,
                                        sessionId = dispatchSession,
                                        targetPackage = dispatchPackage,                                    isStreaming = false,
                                    sourceBadge = "β:8790 RTX-5070Ti",
                                    receiptHashPrefix = receipt.eventHash.take(12)
                                )
                            )
                        }
                    }

                    SubstrateTarget.CLOUD_FRONTIER_HTTPS -> {
                        val provider = activeProviderSupplier()
                        val enhanced = cloudClient.enhanceOverHttps(
                            provider = provider,
                            cleanPrompt = sanitized,
                            intent = intent,
                            receipt = receipt
                        )
                        _state.update {
                            it.copy(
                                errorBanner = null,
                                activeDiff = ReviewedDiffProposal(
                                    originalText = sanitized,
                                    proposedText = enhanced,
                                    selectionStart = minSel,
                                    selectionEnd = maxSel,
                                    hadExplicitSelection = hasSelection,
                                    sourceAtDispatch = sourceDraft,
                                    startOffset = extracted?.startOffset?.coerceAtLeast(0) ?: 0,
                                        sessionId = dispatchSession,
                                        targetPackage = dispatchPackage,                                    isStreaming = false,
                                    sourceBadge = "☁ ${provider.name}",
                                    receiptHashPrefix = receipt.eventHash.take(12)
                                )
                            )
                        }
                    }
                }
            } catch (err: Throwable) {
                _state.update {
                    it.copy(
                        activeDiff = null,
                        errorBanner = err.message ?: "Auto-Enhance dispatch failed"
                    )
                }
            }
        }
    }

    /**
     * ACT-08: insert a reviewed proposal. Rejects stale responses (editor,
     * session, or host app changed since dispatch) and strips CR/LF/control
     * sequences in terminal contexts so commitText can never trigger execution.
     */
    fun insertExplicitlySelectedResult(
        ic: InputConnection?,
        currentPackage: String,
        terminalContext: Boolean
    ) {
        val proposal = _state.value.activeDiff ?: return
        if (proposal.isStreaming || proposal.proposedText.isBlank()) return
        if (!StaleResponseGuard.isFresh(
                proposal.sessionId, proposal.targetPackage, sessionCounter.get(), currentPackage
            )
        ) {
            _state.update {
                it.copy(
                    activeDiff = null,
                    errorBanner = "Stale inference response discarded (editor/session changed)."
                )
            }
            return
        }
        val commitText = Sys021TextSanitizer.sanitizeForCommit(proposal.proposedText, terminalContext)
        if (ic != null && proposal.sourceAtDispatch.isNotEmpty() && !sourceUnchanged(ic, proposal)) {
            // Never overwrite text typed or changed after it was sent.
            _state.update {
                it.copy(errorBanner = "The text changed after it was sent, so nothing was replaced.")
            }
            return
        }
        if (ic != null) {
            ic.beginBatchEdit()
            try {
                if (proposal.hadExplicitSelection && proposal.selectionEnd > proposal.selectionStart) {
                    ic.setSelection(
                        proposal.startOffset + proposal.selectionStart,
                        proposal.startOffset + proposal.selectionEnd
                    )
                } else if (proposal.originalText.isNotEmpty()) {
                    val cur = ic.getExtractedText(ExtractedTextRequest(), 0)
                    val len = cur?.text?.length ?: 0
                    if (len > 0) ic.setSelection(0, len)
                }
                ic.commitText(commitText, 1)
            } finally {
                ic.endBatchEdit()
            }
        }
        clearEphemeralBuffers()
    }

    /**
     * Insert below: keep the source and put the reviewed result on a new line after it (after
     * the selection, or at the end of the field). Same staleness and changed-text checks as
     * Replace; in a terminal only a single-line result may go in.
     */
    fun insertProposalBelow(
        ic: InputConnection?,
        currentPackage: String,
        terminalContext: Boolean
    ) {
        val proposal = _state.value.activeDiff ?: return
        if (proposal.isStreaming || proposal.proposedText.isBlank()) return
        if (!StaleResponseGuard.isFresh(
                proposal.sessionId, proposal.targetPackage, sessionCounter.get(), currentPackage
            )
        ) {
            _state.update {
                it.copy(
                    activeDiff = null,
                    errorBanner = "Stale inference response discarded (editor/session changed)."
                )
            }
            return
        }
        if (!ProposalInsertion.mayCommit(terminalContext, proposal.proposedText)) {
            _state.update { it.copy(errorBanner = TERMINAL_MULTILINE_NOTE) }
            return
        }
        if (ic == null) return
        if (proposal.sourceAtDispatch.isNotEmpty() && !sourceUnchanged(ic, proposal)) {
            _state.update {
                it.copy(errorBanner = "The text changed after it was sent, so nothing was inserted.")
            }
            return
        }
        val commitText = Sys021TextSanitizer.sanitizeForCommit(proposal.proposedText, terminalContext)
        val current = ic.getExtractedText(ExtractedTextRequest(), 0)?.text?.toString().orEmpty()
        val cursor = ProposalInsertion.insertBelowCursor(
            hadSelection = proposal.hadExplicitSelection,
            selectionStart = proposal.selectionStart,
            selectionEnd = proposal.selectionEnd,
            startOffset = proposal.startOffset,
            fieldLength = current.length
        )
        val beforeIndex = cursor - proposal.startOffset - 1
        val charBefore = if (beforeIndex in current.indices) current[beforeIndex] else null
        ic.beginBatchEdit()
        try {
            ic.setSelection(cursor, cursor)
            ic.commitText(ProposalInsertion.insertBelowText(commitText, charBefore), 1)
        } finally {
            ic.endBatchEdit()
        }
        clearEphemeralBuffers()
    }

    private fun sourceUnchanged(ic: InputConnection, proposal: ReviewedDiffProposal): Boolean {
        val now = ic.getExtractedText(ExtractedTextRequest(), 0)?.text?.toString() ?: return false
        return if (proposal.hadExplicitSelection) {
            proposal.selectionEnd <= now.length &&
                now.substring(proposal.selectionStart, proposal.selectionEnd) == proposal.sourceAtDispatch
        } else {
            now == proposal.sourceAtDispatch
        }
    }

    fun clearEphemeralBuffers() {
        activeJob?.cancel()
        activeJob = null
        scope.launch { liteRtEngine.cancelInFlight() }
        offHandsetGate.reset()
        _state.update { it.copy(activeDiff = null, errorBanner = null, pendingOffHandsetConfirm = null) }
    }
}

@Composable
fun DualSubstrateTerminalHudStrip(
    controller: DualSubstrateHudController,
    privacyDecision: PrivacyDecision,
    palette: ImeThemePalette,
    inputConnectionProvider: () -> InputConnection?,
    terminalContext: Boolean = false
) {
    val uiState by controller.state.collectAsState()
    val task by controller.horusTask.collectAsState()
    val taskSurface = HorusTaskController.taskSurfaceAllowed(terminalContext, privacyDecision.surfaceTrust)

    Column(
        modifier = Modifier
            .fillMaxWidth()
            .background(palette.ribbonBackground)
    ) {
        AnimatedVisibility(visible = uiState.activeDiff != null) {
            uiState.activeDiff?.let { diff ->
                ReviewedPromptDiffCard(
                    proposal = diff,
                    palette = palette,
                    onAcceptInsert = {
                        controller.insertExplicitlySelectedResult(
                            ic = inputConnectionProvider(),
                            currentPackage = privacyDecision.targetPackage,
                            terminalContext = terminalContext
                        )
                    },
                    onRevertDiscard = {
                        controller.clearEphemeralBuffers()
                    }
                )
            }
        }

        uiState.errorBanner?.let { msg ->
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .background(Color(0xFF3B1219))
                    .padding(horizontal = 10.dp, vertical = 4.dp),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Text(msg, color = Color(0xFFFCA5A5), fontSize = 11.sp, modifier = Modifier.weight(1f))
                Text(
                    text = "✕",
                    color = Color(0xFFFCA5A5),
                    fontSize = 12.sp,
                    modifier = Modifier
                        .padding(start = 8.dp)
                        .clickable { controller.clearEphemeralBuffers() }
                )
            }
        }

        if (!privacyDecision.bypass && uiState.activeDiff == null) {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .horizontalScroll(rememberScrollState())
                    .padding(horizontal = 8.dp, vertical = 4.dp),
                horizontalArrangement = Arrangement.spacedBy(6.dp),
                verticalAlignment = Alignment.CenterVertically
            ) {
                val dotColor = when (uiState.selectedSubstrate) {
                    SubstrateTarget.ALPHA_ON_DEVICE ->
                        if (uiState.modelStatus.ready) Color(0xFF10B981) else Color(0xFFF59E0B)
                    SubstrateTarget.ALPHA_TERMUX_8765 ->
                        if (uiState.health.alphaHud8765Listening) Color(0xFF10B981) else Color(0xFFEF4444)
                    SubstrateTarget.BETA_WORKSTATION_8790 ->
                        if (uiState.health.betaWorker8790Reachable) Color(0xFF38BDF8) else Color(0xFFEF4444)
                    SubstrateTarget.CLOUD_FRONTIER_HTTPS ->
                        if (uiState.cloudKeyConfigured) Color(0xFFA78BFA) else Color(0xFFF59E0B)
                }

                HudPill(
                    palette = palette,
                    highlighted = true,
                    onClick = {
                        controller.cycleSubstrateTarget()
                        controller.refreshLoopbackAndModelHealth()
                    }
                ) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Box(
                            modifier = Modifier
                                .size(7.dp)
                                .clip(CircleShape)
                                .background(dotColor)
                        )
                        Spacer(Modifier.width(5.dp))
                        Text(
                            text = HudChipLabels.substrateChip(
                                target = uiState.selectedSubstrate,
                                health = uiState.health,
                                localModelReady = uiState.modelStatus.ready,
                                cloudKeyConfigured = uiState.cloudKeyConfigured
                            ),
                            color = palette.keyLabelPrimary,
                            fontSize = 11.sp,
                            fontWeight = FontWeight.SemiBold
                        )
                    }
                }

                HudPill(
                    palette = palette,
                    onClick = { controller.cycleEnhanceIntent() }
                ) {
                    Text(
                        text = "Mode: ${uiState.selectedIntent.label}",
                        color = palette.keyLabelSecondary,
                        fontSize = 11.sp
                    )
                }

                HudPill(
                    palette = palette,
                    highlighted = true,
                    onClick = {
                        controller.submitSelectedTextForProcessing(
                            ic = inputConnectionProvider(),
                            privacyDecision = privacyDecision,
                            mode = "enhance"
                        )
                    }
                ) {
                    Text(
                        text = HudChipLabels.enhanceChip(
                            target = uiState.selectedSubstrate,
                            awaitingConfirm = uiState.pendingOffHandsetConfirm == OffHandsetConfirmGate.MODE_ENHANCE
                        ),
                        color = palette.keyLabelPrimary,
                        fontSize = 11.sp,
                        fontWeight = FontWeight.Bold
                    )
                }

                HudPill(
                    palette = palette,
                    onClick = {
                        controller.submitSelectedTextForProcessing(
                            ic = inputConnectionProvider(),
                            privacyDecision = privacyDecision,
                            mode = "advance"
                        )
                    }
                ) {
                    Text(
                        text = HudChipLabels.advanceChip(
                            awaitingConfirm = uiState.pendingOffHandsetConfirm == OffHandsetConfirmGate.MODE_ADVANCE
                        ),
                        color = Color(0xFF38BDF8),
                        fontSize = 11.sp,
                        fontWeight = FontWeight.SemiBold
                    )
                }

                // ACT-10: HORUS task lifecycle — operator-visible state pill
                // (collected as state so every transition recomposes the strip)
                if (task.state == HorusTaskState.DRAFT && task.detail.isNotEmpty()) {
                    HudPill(palette = palette, onClick = {}) {
                        Text(task.detail, color = palette.keyLabelSecondary, fontSize = 11.sp)
                    }
                }
                if (task.state != HorusTaskState.DRAFT) {
                    HudPill(palette = palette, onClick = {}) {
                        val showDetail = task.state in setOf(
                            HorusTaskState.FAILED, HorusTaskState.BLOCKED, HorusTaskState.CANCELLED
                        ) && task.detail.isNotEmpty()
                        Text(
                            text = "🎯 HORUS: ${task.state.label}" +
                                (task.taskId?.let { " #$it" } ?: "") +
                                (if (showDetail) " · ${task.detail.take(80)}" else ""),
                            color = when (task.state) {
                                HorusTaskState.VERIFIED -> Color(0xFF34D399)
                                HorusTaskState.FAILED, HorusTaskState.BLOCKED -> Color(0xFFF87171)
                                HorusTaskState.CANCELLED -> palette.keyLabelSecondary
                                HorusTaskState.AWAITING_AUTHORIZATION -> Color(0xFFFBBF24)
                                else -> Color(0xFF38BDF8)
                            },
                            fontSize = 11.sp,
                            fontWeight = FontWeight.SemiBold
                        )
                    }
                    // Authorization and new tasks are offered only in terminal apps;
                    // the state pill and Cancel stay visible everywhere.
                    if (taskSurface && task.state == HorusTaskState.AWAITING_AUTHORIZATION) {
                        HudPill(
                            palette = palette,
                            highlighted = true,
                            onClick = {
                                controller.horusTaskController.authorizeAndSubmit(
                                    surfaceTrust = privacyDecision.surfaceTrust,
                                    targetPackage = privacyDecision.targetPackage,
                                    currentSessionId = controller.currentSession(),
                                    fromTerminal = taskSurface
                                )
                            }
                        ) {
                            Text(
                                text = HudChipLabels.authorizeChip(task.draft),
                                fontFamily = FontFamily.Monospace,
                                color = Color(0xFFFBBF24),
                                fontSize = 11.sp,
                                fontWeight = FontWeight.Bold
                            )
                        }
                    }
                    if (task.state != HorusTaskState.VERIFIED && task.state != HorusTaskState.CANCELLED) {
                        HudPill(palette = palette, onClick = { controller.horusTaskController.cancel() }) {
                            Text("✕ Cancel", color = palette.keyLabelSecondary, fontSize = 11.sp)
                        }
                    }
                }
                if (taskSurface) HudPill(
                    palette = palette,
                    onClick = {
                        // begin a HORUS task from the current editor draft;
                        // lands in AWAITING_AUTHORIZATION, never auto-executes
                        val ic = inputConnectionProvider()
                        // Some editors return "" instead of null when nothing is selected.
                        val draft = ic?.getSelectedText(0)?.toString()?.takeUnless { it.isBlank() }
                            ?: ic?.getTextBeforeCursor(1500, 0)?.toString()
                            ?: ""
                        controller.horusTaskController.beginTask(
                            draft = draft,
                            sourcePackage = privacyDecision.targetPackage,
                            sessionId = controller.currentSession(),
                            fromTerminal = taskSurface
                        )
                    }
                ) {
                    Text("🎯 Task", color = Color(0xFFA78BFA), fontSize = 11.sp, fontWeight = FontWeight.SemiBold)
                }
            }
        }
    }
}

@Composable
private fun ReviewedPromptDiffCard(
    proposal: ReviewedDiffProposal,
    palette: ImeThemePalette,
    onAcceptInsert: () -> Unit,
    onRevertDiscard: () -> Unit
) {
    Surface(
        color = palette.keyboardBackground,
        border = BorderStroke(1.dp, palette.actionKeyContainer),
        shape = RoundedCornerShape(10.dp),
        modifier = Modifier
            .fillMaxWidth()
            .padding(horizontal = 8.dp, vertical = 4.dp)
    ) {
        Column(modifier = Modifier.padding(10.dp)) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Text(
                    text = "${proposal.dispositionLabel} • ${proposal.sourceBadge}",
                    color = Color(0xFF38BDF8),
                    fontSize = 11.sp,
                    fontWeight = FontWeight.Bold
                )
                Text(
                    text = "SYS-021 #${proposal.receiptHashPrefix}",
                    color = palette.keyLabelSecondary,
                    fontFamily = FontFamily.Monospace,
                    fontSize = 10.sp
                )
            }

            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(vertical = 6.dp)
                    .heightIn(max = 96.dp)
                    .verticalScroll(rememberScrollState())
                    .clip(RoundedCornerShape(6.dp))
                    .background(palette.alphaKeyContainer)
                    .padding(8.dp)
            ) {
                val annotated = buildWordDiffAnnotatedString(
                    original = proposal.originalText,
                    proposed = proposal.proposedText
                )
                Text(
                    text = annotated,
                    fontFamily = FontFamily.Monospace,
                    fontSize = 12.sp,
                    lineHeight = 16.sp
                )
            }

            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.End,
                verticalAlignment = Alignment.CenterVertically
            ) {
                OutlinedButton(
                    onClick = onRevertDiscard,
                    border = BorderStroke(1.dp, palette.keyBorder)
                ) {
                    Text("Revert", color = palette.keyLabelSecondary, fontSize = 12.sp)
                }
                Spacer(Modifier.width(8.dp))
                Button(
                    onClick = onAcceptInsert,
                    enabled = !proposal.isStreaming &&
                        proposal.proposedText.isNotBlank() &&
                        proposal.dispositionLabel == "INSERT_REVIEWED_PROMPT",
                    colors = ButtonDefaults.buttonColors(
                        containerColor = palette.actionKeyContainer
                    )
                ) {
                    Text(
                        text = if (proposal.isStreaming) "Synthesizing…" else "Insert (No Submit)",
                        color = palette.actionKeyLabel,
                        fontSize = 12.sp,
                        fontWeight = FontWeight.SemiBold
                    )
                }
            }
        }
    }
}

@Composable
private fun HudPill(
    palette: ImeThemePalette,
    highlighted: Boolean = false,
    onClick: () -> Unit,
    content: @Composable () -> Unit
) {
    Surface(
        shape = RoundedCornerShape(16.dp),
        color = if (highlighted) palette.modifierKeyContainer else palette.alphaKeyContainer,
        border = BorderStroke(1.dp, palette.keyBorder),
        modifier = Modifier.clickable(onClick = onClick)
    ) {
        Box(modifier = Modifier.padding(horizontal = 10.dp, vertical = 5.dp)) {
            content()
        }
    }
}

private fun buildWordDiffAnnotatedString(original: String, proposed: String) = buildAnnotatedString {
    if (original.isNotBlank() && original != proposed) {
        withStyle(
            SpanStyle(
                color = Color(0xFFF87171),
                textDecoration = TextDecoration.LineThrough
            )
        ) {
            append(original)
        }
        append("\n")
    }
    withStyle(
        SpanStyle(
            color = Color(0xFF34D399),
            fontWeight = FontWeight.Medium
        )
    ) {
        append(proposed.ifBlank { "…" })
    }
}
