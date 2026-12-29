package org.osiris.android.ime.hud

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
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
import androidx.compose.ui.platform.LocalContext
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
import kotlinx.coroutines.TimeoutCancellationException
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.last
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
import org.osiris.android.ime.ai.AutoRefinement
import org.osiris.android.ime.clipboard.ClipSecretFilter
import org.osiris.android.ime.bridge.LoopbackSubstrateDispatcher
import org.osiris.android.ime.bridge.SubstrateHealthSnapshot
import org.osiris.android.ime.bridge.SubstrateTarget
import org.osiris.android.ime.cloud.CloudFrontierClient
import org.osiris.android.ime.cloud.CloudProvider
import org.osiris.android.ime.cloud.SovereignApiKeyVault
import org.osiris.android.ime.clipboard.SavedClip
import org.osiris.android.ime.context.ContextSource
import org.osiris.android.ime.context.ContextSources
import org.osiris.android.ime.context.EnhanceContext
import org.osiris.android.ime.context.EnhanceSurface
import org.osiris.android.ime.context.PendingSend
import org.osiris.android.ime.governance.Sys021ReceiptLedger
import org.osiris.android.ime.governance.Sys021TextSanitizer
import org.osiris.android.ime.prefs.AiBackendMode
import org.osiris.android.ime.prefs.ImeThemePalette
import org.osiris.android.ime.privacy.PrivacyDecision

/** Longest text the ✨ actions send at once. */
const val MAX_AI_SOURCE_CHARS = 6_000

/** Termux: how recent the last copy must be to be worked on when the field reads as empty. */
const val TERMINAL_CLIP_MAX_AGE_MS = 10 * 60_000L

const val TERMINAL_EMPTY_NOTE =
    "Termux doesn't let a keyboard read its text. Copy it in Termux first, then tap Enhance."

const val TERMINAL_NO_CLIPS_NOTE =
    "Termux doesn't let a keyboard read its text. Turn on saving in the keyboard's clipboard, copy the text in " +
        "Termux, then tap Enhance."

const val NO_REPO_NOTE = "No repository was found. In Termux, go to its folder first, then try again."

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
    val action: AiAction? = null,
    /** What was used besides the text, e.g. "Used 2 recent clips". */
    val contextNote: String = "",
    /** The result isn't a new version of the field's text, so it goes in at the cursor and replaces nothing. */
    val insertAtCursor: Boolean = false,
    val editorDigest: String = "",
    val refinementNote: String = ""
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
    val pendingOffHandsetConfirm: String? = null,
    /** The list to read before that second tap, when more than the text itself would be sent. */
    val pendingSend: PendingSend? = null,
    /** True: Enhance follows the app being typed in. False: it uses [selectedIntent]. */
    val autoIntent: Boolean = true,
    /** What is being read before the tap goes on, e.g. the repo in Termux. */
    val notice: String? = null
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
    private val allowLocalFallbackSupplier: () -> Boolean,
    /** What the operator is writing in, for Enhance's automatic mode. */
    private val surfaceSupplier: () -> EnhanceSurface = { EnhanceSurface.OTHER },
    /** Saved clips already in memory, newest first; empty when the history is off or locked. */
    private val clipsSupplier: () -> List<SavedClip> = { emptyList() },
    private val useClipsSupplier: () -> Boolean = { true },
    /** Screenshots, files, the open repository and HORUS memory; null leaves only clips. */
    val sources: ContextSources? = null,
    private val privacySupplier: (() -> PrivacyDecision)? = null,
    private val clock: () -> Long = System::currentTimeMillis
) {
    /** ACT-10: HORUS task lifecycle controller (governed 8790 submission). */
    val horusTaskController = HorusTaskController(scope, dispatcher, receiptLedger)
    val horusTask: StateFlow<HorusTaskSnapshot> = horusTaskController.task

    private val _state = MutableStateFlow(HudUiState())
    val state: StateFlow<HudUiState> = _state.asStateFlow()

    private val sessionCounter = java.util.concurrent.atomic.AtomicLong(0)

    /** Two-tap confirmation before text leaves the handset (β:8790 or cloud). */
    private val offHandsetGate = OffHandsetConfirmGate(clock = clock)

    /** Clips the operator took out of a preview stay out until another field is opened. */
    private val leftOut = mutableSetOf<String>()

    /** Repeats the waiting request, for the preview card's Send button. */
    private var resend: ((InputConnection?, PrivacyDecision) -> Unit)? = null

    fun currentSession(): Long = sessionCounter.get()

    /** The preview card's Send: the same as tapping the action again. */
    fun confirmPendingSend(ic: InputConnection?, privacyDecision: PrivacyDecision) {
        resend?.invoke(ic, privacyDecision)
    }

    /** Take one clip out of what is about to be sent, or put it back. */
    fun togglePendingItem(id: String) {
        val pending = _state.value.pendingSend ?: return
        val next = pending.copy(leftOut = if (id in pending.leftOut) pending.leftOut - id else pending.leftOut + id)
        if (id in next.leftOut) leftOut += id else leftOut -= id
        offHandsetGate.rearm(next.digest)
        _state.update { it.copy(pendingSend = next) }
    }

    private fun offeredContext(usesContext: Boolean, draft: String, target: SubstrateTarget): EnhanceContext =
        if (!usesContext) EnhanceContext.NONE else EnhanceContext.offer(
            work = sources?.items().orEmpty(),
            clips = if (useClipsSupplier()) clipsSupplier() else emptyList(),
            draft = draft,
            budgetChars = EnhanceContext.budgetFor(target),
            nowMs = clock()
        )

    /**
     * Reads a new screenshot or the open repository first, then carries on with [again]. False when
     * there is nothing to read, or a list is already on screen: a list is sent only as shown.
     */
    private fun readFirst(usesContext: Boolean, repoAsked: Boolean, listShown: Boolean, again: () -> Unit): Boolean {
        val from = sources ?: return false
        if (!usesContext || listShown || !from.due(surfaceSupplier(), repoAsked)) return false
        val session = sessionCounter.get()
        val repo = repoAsked || surfaceSupplier() == EnhanceSurface.TERMINAL
        activeJob?.cancel()
        _state.update {
            it.copy(
                activeDiff = null, errorBanner = null,
                notice = if (repo) "Reading your repo in Termux…" else "Checking for a new screenshot…"
            )
        }
        activeJob = scope.launch {
            from.refresh(surfaceSupplier(), repoAsked)
            currentCoroutineContext().ensureActive()
            _state.update { it.copy(notice = null) }
            if (session == sessionCounter.get()) again()
        }
        return true
    }

    /**
     * Termux shows a keyboard an empty field, so there the text to work on is the last thing
     * copied, if that was in the last ten minutes. It is named before it is sent.
     */
    private fun lastCopyForTerminal(): String? =
        if (!useClipsSupplier()) null else clipsSupplier().firstOrNull()?.takeIf {
            surfaceSupplier() == EnhanceSurface.TERMINAL && it.copies > 0 &&
                clock() - it.lastAtMs in 0..TERMINAL_CLIP_MAX_AGE_MS
        }?.text?.takeIf { ClipSecretFilter.reason(it) == null }
            ?.let { Sys021TextSanitizer.sanitize(it).cleanText.trim() }

    private fun emptySourceMessage(): String =
        when {
            surfaceSupplier() != EnhanceSurface.TERMINAL -> "Select or type some text first."
            !useClipsSupplier() -> "Clipboard context is off. Select text or enable clips for Enhance."
            clipsSupplier().isEmpty() -> TERMINAL_NO_CLIPS_NOTE
            else -> TERMINAL_EMPTY_NOTE
        }

    /**
     * True when the text and [offered] may go now. Otherwise the second tap is asked for: with the
     * list of what goes along, or with [plainMessage] when it is only the text.
     */
    private fun confirmed(
        mode: String,
        target: SubstrateTarget,
        privacyDecision: PrivacyDecision,
        shown: PendingSend?,
        offered: EnhanceContext,
        textChars: Int,
        textFromClip: String?,
        plainMessage: String,
        binding: String,
        autoLabel: String? = null,
        repeat: (InputConnection?, PrivacyDecision) -> Unit
    ): Boolean {
        val send = PendingSend(
            mode, HudChipLabels.destinationName(target, activeProviderSupplier().label), textChars, textFromClip,
            offered, leftOut.filterTo(mutableSetOf()) { id -> offered.items.any { it.id == id } },
            binding, autoLabel, if (autoLabel == null) 1 else AutoRefinement.LIMIT
        )
        if (shown != null && shown != send) {
            offHandsetGate.reset()
            if (!HudChipLabels.leavesHandset(target)) {
                discardProposal()
                _state.update { it.copy(errorBanner = "Destination changed. Start again on the phone.") }
                return false
            }
        }
        val needsList = send.offered.items.isNotEmpty() || textFromClip != null || autoLabel != null
        val outcome = offHandsetGate.check(
            mode, target, privacyDecision.targetPackage, sessionCounter.get(), send.digest, previewShown = needsList
        )
        if (outcome == OffHandsetConfirmGate.Outcome.PROCEED) {
            resend = null
            _state.update { it.copy(pendingSend = null) }
            return true
        }
        resend = repeat
        _state.update {
            it.copy(
                activeDiff = null,
                errorBanner = if (needsList) null else plainMessage,
                pendingOffHandsetConfirm = mode,
                pendingSend = send.takeIf { needsList }
            )
        }
        return false
    }

    /** ACT-08: editor/session/app changed -> all in-flight proposals are stale. */
    fun invalidateSession() {
        sessionCounter.incrementAndGet()
        leftOut.clear()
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
        reviewed: ReviewedDiffProposal? = null,
        hudMode: String? = null
    ) {
        // A second tap confirms the previewed draft, including Advance from a result.
        val mode = hudMode ?: "ai:${action.name}"
        if (_state.value.pendingOffHandsetConfirm == mode && resend != null) {
            return confirmPendingSend(ic, privacyDecision)
        }
        startAiAction(ic, privacyDecision, action, reviewed, hudMode)
    }

    private fun startAiAction(
        ic: InputConnection?,
        privacyDecision: PrivacyDecision,
        action: AiAction,
        reviewed: ReviewedDiffProposal?,
        hudMode: String?
    ) {
        if (privacyDecision.bypass || !privacyDecision.aiAndLoopbackAllowed ||
            (privacySupplier != null && privacySupplier.invoke() != privacyDecision)
        ) {
            discardProposal()
            _state.update { it.copy(errorBanner = "Blocked: zero-telemetry privacy shield active.") }
            return
        }
        // The repo check has its own request; the field's text stays out of it.
        val repoCheck = action == AiAction.ANALYZE_REPO
        if (ic == null && !repoCheck) return discardProposal()
        val editor = EditorSnapshot.read(ic)
        val mode = hudMode ?: "ai:${action.name}"
        val autoLabel = AutoRefinement.label(action)
        val surface = surfaceSupplier()
        val session = currentSession()
        val provider = activeProviderSupplier()
        val shown = _state.value.pendingSend?.takeIf { it.mode == mode }
        fun stop(message: String) {
            discardProposal()
            _state.update { it.copy(errorBanner = message) }
        }
        fun sameEditor(): Boolean = session == currentSession() && surface == surfaceSupplier() &&
            (privacySupplier == null || privacySupplier.invoke() == privacyDecision) &&
            EditorSnapshot.read(ic).digest == editor.digest

        if (reviewed != null && (reviewed.isStreaming || reviewed.editorDigest != editor.digest ||
                reviewed.sessionId != session || reviewed.targetPackage != privacyDecision.targetPackage)
        ) return stop("The editor changed. Review the text again before advancing.")

        val given = if (repoCheck) AiAction.ANALYZE_REQUEST else reviewed?.proposedText
        val typed = Sys021TextSanitizer.sanitize(given ?: editor.source).cleanText.trim()
        if (editor.selected && typed.isEmpty()) return stop("Select readable text first.")
        val fromClip = if (typed.isEmpty() && editor.source.isEmpty()) lastCopyForTerminal() else null
        val sanitized = fromClip ?: typed
        if (sanitized.isBlank()) return stop(emptySourceMessage())
        if (autoLabel != null && ClipSecretFilter.reason(sanitized) != null) {
            return stop("Remove sensitive values before refining this text.")
        }
        if (sanitized.length > MAX_AI_SOURCE_CHARS) return stop("That's a lot of text. Select a shorter passage.")

        activeJob?.cancel()
        if (_state.value.pendingOffHandsetConfirm != mode) {
            offHandsetGate.reset()
            resend = null
            _state.update { it.copy(pendingSend = null, pendingOffHandsetConfirm = null, notice = null) }
        }
        if (readFirst(action.usesContext, repoCheck, shown != null) {
                if (sameEditor()) startAiAction(ic, privacyDecision, action, reviewed, hudMode)
                else stop("The field changed while reading context. Start again.")
            }
        ) return

        // The panel uses the installed model or asks to use the PC. The HUD respects its route.
        val ui = _state.value
        val destination = when {
            hudMode == null -> if (ui.modelStatus.ready) SubstrateTarget.ALPHA_ON_DEVICE
                else SubstrateTarget.BETA_WORKSTATION_8790
            mode == OffHandsetConfirmGate.MODE_ADVANCE -> SubstrateTarget.BETA_WORKSTATION_8790
            ui.selectedSubstrate == SubstrateTarget.ALPHA_ON_DEVICE && !ui.modelStatus.ready &&
                ui.health.alphaHud8765Listening && allowLocalFallbackSupplier() -> SubstrateTarget.ALPHA_TERMUX_8765
            else -> ui.selectedSubstrate
        }
        val onDevice = destination == SubstrateTarget.ALPHA_ON_DEVICE
        fun offer() = offeredContext(action.usesContext, sanitized, destination)
            .let { if (repoCheck) it.withoutClips() else it }
        val offered = offer()
        if (repoCheck && offered.items.none { it.source == ContextSource.REPO }) {
            return stop(sources?.shelf?.value?.message ?: NO_REPO_NOTE)
        }
        val binding = PendingSend.binding(
            editor.digest, sanitized, action.name, surface.name, destination.name, provider.name,
            (reviewed != null).toString()
        )
        val mayRun = confirmed(
            mode, destination, privacyDecision, shown, offered, sanitized.length, fromClip,
            plainMessage = "This sends your text to your PC (β:8790). Tap ${action.label} again to send it.",
            binding = binding, autoLabel = autoLabel
        ) { nextIc, decision -> startAiAction(nextIc, decision, action, reviewed, hudMode) }
        if (!mayRun) return
        val context = shown?.context ?: EnhanceContext(offered.items.filterNot { it.id in leftOut })
        // Keep the approved bytes fixed. A removed or expired source must stop further passes.
        fun current(): Boolean {
            if (!sameEditor() || (fromClip != null && fromClip != lastCopyForTerminal())) return false
            if (destination == SubstrateTarget.CLOUD_FRONTIER_HTTPS && activeProviderSupplier() != provider) return false
            if (hudMode != null && ui.selectedSubstrate != _state.value.selectedSubstrate) return false
            if (destination == SubstrateTarget.ALPHA_TERMUX_8765 &&
                ui.selectedSubstrate != destination && !allowLocalFallbackSupplier()) return false
            val available = offer().items.associateBy { it.id }
            return context.items.all { item ->
                val now = available[item.id]
                now != null && item.source == now.source && item.text == now.text &&
                    (item.source == ContextSource.CLIP || item.label == now.label)
            }
        }
        val proposal = ReviewedDiffProposal(
            originalText = sanitized,
            proposedText = "",
            selectionStart = editor.start,
            selectionEnd = editor.end,
            hadExplicitSelection = editor.selected,
            sessionId = sessionCounter.get(),
            targetPackage = privacyDecision.targetPackage,
            isStreaming = true,
            sourceBadge = when (destination) {
                SubstrateTarget.ALPHA_ON_DEVICE -> "On this phone"
                SubstrateTarget.ALPHA_TERMUX_8765 -> "Termux :8765"
                SubstrateTarget.BETA_WORKSTATION_8790 -> "On your PC"
                SubstrateTarget.CLOUD_FRONTIER_HTTPS -> provider.label
            },
            receiptHashPrefix = "",
            sourceAtDispatch = editor.source,
            startOffset = editor.offset,
            editorDigest = editor.digest,
            action = action.takeIf { hudMode == null },
            contextNote = if (context.items.isEmpty()) "" else "Context · ${context.summary}",
            insertAtCursor = repoCheck || reviewed?.insertAtCursor == true
        )
        _state.update { it.copy(errorBanner = null, pendingOffHandsetConfirm = null, activeDiff = proposal, notice = null) }

        activeJob = scope.launch {
            try {
                fun mint(text: String) = receiptLedger.mintReceipt(
                    surfaceTrust = privacyDecision.surfaceTrust,
                    targetPackage = privacyDecision.targetPackage,
                    selectionStart = proposal.selectionStart,
                    selectionEnd = proposal.selectionEnd,
                    mode = if (action == AiAction.ADVANCE) OffHandsetConfirmGate.MODE_ADVANCE else mode,
                    sanitizedPayloadText = text
                )
                var hashPrefix = ""
                var used: Int? = context.items.size
                var refinementNote = ""
                val result = if (autoLabel != null) {
                    val refinement = AutoRefinement.run(action, sanitized, surface, ::current) { pass ->
                        val progress = "$autoLabel · pass ${pass.number}/${AutoRefinement.LIMIT}"
                        _state.update { it.copy(activeDiff = proposal.copy(refinementNote = progress)) }
                        val system = context.systemWith(pass.instruction)
                        val payload = context.promptWith(pass.draft)
                        // The legacy local endpoint has no separate instruction or context fields.
                        val input = if (destination == SubstrateTarget.ALPHA_TERMUX_8765) {
                            "$system\n\n$payload"
                        } else pass.draft
                        val receipt = mint(input)
                        hashPrefix = receipt.eventHash.take(12)
                        when (destination) {
                            SubstrateTarget.ALPHA_ON_DEVICE ->
                                liteRtEngine.streamWithSystemPrompt(payload, system).last()
                            SubstrateTarget.ALPHA_TERMUX_8765 ->
                                dispatcher.dispatchAlpha8765Enhance(input, "POLISH_PROMPT", receipt)
                            SubstrateTarget.BETA_WORKSTATION_8790 ->
                                dispatcher.dispatchBeta8790Enhance(
                                    cleanPrompt = input,
                                    intentName = "AI_${action.name}",
                                    receipt = receipt,
                                    preset = action.preset,
                                    instruction = pass.instruction,
                                    context = context,
                                    advanceIteration = pass.number.takeIf { action == AiAction.ADVANCE }
                                ).also { used = it.contextItemsUsed }.text
                            SubstrateTarget.CLOUD_FRONTIER_HTTPS ->
                                cloudClient.enhanceOverHttps(
                                    provider, payload, EnhanceIntent.POLISH_PROMPT, receipt, systemPrompt = system
                                )
                        }
                    }
                    refinementNote = "$autoLabel · ${refinement.passes}/${AutoRefinement.LIMIT} · ${refinement.stop.label}"
                    refinement.text
                } else if (onDevice) {
                    hashPrefix = mint(sanitized).eventHash.take(12)
                    var last = ""
                    liteRtEngine.streamWithSystemPrompt(
                        context.promptWith(sanitized), context.systemWith(action.systemPrompt)
                    ).collect { partial ->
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
                                instruction = action.instruction,
                                context = context
                            ).also { used = it.contextItemsUsed }.text.trim()
                        }
                    }.joinToString("\n")
                }
                _state.update {
                    it.copy(
                        activeDiff = proposal.copy(
                            // Code and circuits lose markdown fences before review; prose is trimmed.
                            proposedText = GeneratedResultTools.cleanForReview(action, result),
                            isStreaming = false,
                            receiptHashPrefix = hashPrefix,
                            refinementNote = refinementNote,
                            contextNote = contextNote(context, fromClip != null, used)
                        )
                    )
                }
            } catch (timeout: TimeoutCancellationException) {
                currentCoroutineContext().ensureActive()
                _state.update { it.copy(activeDiff = null, errorBanner = "Refinement timed out. No text changed.") }
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (err: Throwable) {
                currentCoroutineContext().ensureActive()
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

    private fun contextNote(context: EnhanceContext, textFromClip: Boolean, used: Int? = context.items.size): String {
        val clips = when {
            context.items.isEmpty() -> ""
            used == null || used == 0 -> "Your PC's HORUS didn't use the extra context. An older version there can't."
            else -> "Used ${context.summary}."
        }
        return listOf(if (textFromClip) "Worked on your last copy." else "", clips)
            .filter { it.isNotEmpty() }.joinToString(" ")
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
        clearEphemeralBuffers()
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
                pendingSend = null,
                cloudKeyConfigured = apiKeyVault.hasKey(activeProviderSupplier())
            )
        }
    }

    fun cycleEnhanceIntent() {
        clearEphemeralBuffers()
        _state.update { cur ->
            val all = EnhanceIntent.entries
            when {
                cur.autoIntent -> cur.copy(autoIntent = false, selectedIntent = all.first())
                cur.selectedIntent == all.last() -> cur.copy(autoIntent = true, selectedIntent = all.first())
                else -> cur.copy(selectedIntent = all[cur.selectedIntent.ordinal + 1])
            }
        }
    }

    fun submitSelectedTextForProcessing(
        ic: InputConnection?,
        privacyDecision: PrivacyDecision,
        mode: String
    ) {
        if (privacyDecision.bypass || !privacyDecision.aiAndLoopbackAllowed) {
            discardProposal()
            _state.update {
                it.copy(errorBanner = "Blocked: zero-telemetry privacy shield active.")
            }
            return
        }
        if (ic == null) return discardProposal()

        if (mode == OffHandsetConfirmGate.MODE_ADVANCE) {
            return submitAiAction(ic, privacyDecision, AiAction.ADVANCE, hudMode = mode)
        }
        if (mode != OffHandsetConfirmGate.MODE_ENHANCE) return
        if (_state.value.autoIntent && surfaceSupplier().action == AiAction.ENHANCE_PROMPT) {
            return submitAiAction(ic, privacyDecision, AiAction.ENHANCE_PROMPT, hudMode = mode)
        }

        val editor = EditorSnapshot.read(ic)
        val minSel = editor.start
        val maxSel = editor.end
        val hasSelection = editor.selected
        val sourceDraft = editor.source
        val shown = _state.value.pendingSend?.takeIf { it.mode == mode }
        val typed = Sys021TextSanitizer.sanitize(sourceDraft).cleanText.trim()
        val fromClip = if (!hasSelection && sourceDraft.isEmpty()) lastCopyForTerminal() else null
        val sanitized = fromClip ?: typed
        if (sanitized.isEmpty()) {
            discardProposal()
            _state.update { it.copy(errorBanner = emptySourceMessage()) }
            return
        }
        if (sanitized.length > MAX_AI_SOURCE_CHARS) {
            discardProposal()
            _state.update { it.copy(errorBanner = "That's a lot of text. Select a shorter passage.") }
            return
        }

        activeJob?.cancel()
        val follows = _state.value.autoIntent &&
            _state.value.selectedSubstrate != SubstrateTarget.ALPHA_TERMUX_8765
        if (readFirst(follows && surfaceSupplier().action.usesContext, repoAsked = false, shown != null) {
                submitSelectedTextForProcessing(ic, privacyDecision, mode)
            }
        ) return

        // Text that leaves the handset (β:8790 workstation or cloud) needs a second tap.
        val selectedNow = _state.value.selectedSubstrate
        val destination = offHandsetGate.destinationFor(mode, selectedNow)
        // Automatic mode does what the ✨ action for this app does; the other modes are fixed.
        val auto = if (_state.value.autoIntent) surfaceSupplier().action else null
        val offered = offeredContext(auto?.usesContext == true && destination != SubstrateTarget.ALPHA_TERMUX_8765, sanitized, destination)
        val mayRun = confirmed(
            mode, destination, privacyDecision, shown, offered, sanitized.length, fromClip,
            plainMessage = OffHandsetConfirmGate.confirmPrompt(mode, destination),
            binding = PendingSend.binding(
                editor.digest, sanitized, _state.value.selectedIntent.name, auto?.name.orEmpty(),
                destination.name, activeProviderSupplier().name
            )
        ) { nextIc, decision -> submitSelectedTextForProcessing(nextIc, decision, mode) }
        if (!mayRun) return
        val context = shown?.context ?: EnhanceContext(offered.items.filterNot { it.id in leftOut })
        val note = contextNote(context, fromClip != null)
        _state.update { it.copy(pendingOffHandsetConfirm = null, errorBanner = null) }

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
                val systemPrompt = context.systemWith(auto?.systemPrompt ?: intent.systemPrompt)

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
                                        startOffset = editor.offset, editorDigest = editor.digest,
                                        sessionId = dispatchSession,
                                        targetPackage = dispatchPackage,
                                        isStreaming = true,
                                        sourceBadge = routing.provenanceBadge,
                                        receiptHashPrefix = receipt.eventHash.take(12)
                                    )
                                )
                            }
                            liteRtEngine.streamWithSystemPrompt(
                                context.promptWith(sanitized), systemPrompt
                            ).collect { partial ->
                                _state.update { cur ->
                                    cur.copy(
                                        activeDiff = cur.activeDiff?.copy(proposedText = partial)
                                    )
                                }
                            }
                            _state.update { cur ->
                                cur.copy(activeDiff = cur.activeDiff?.copy(isStreaming = false, contextNote = note))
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
                                        startOffset = editor.offset, editorDigest = editor.digest,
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
                                    startOffset = editor.offset, editorDigest = editor.digest,
                                        sessionId = dispatchSession,
                                        targetPackage = dispatchPackage,                                    isStreaming = false,
                                    sourceBadge = "α:8765 LOOPBACK",
                                    receiptHashPrefix = receipt.eventHash.take(12)
                                )
                            )
                        }
                    }

                    SubstrateTarget.BETA_WORKSTATION_8790 -> {
                        val reply = dispatcher.dispatchBeta8790Enhance(
                            cleanPrompt = sanitized,
                            intentName = auto?.let { "AI_${it.name}" } ?: intent.name,
                            receipt = receipt,
                            preset = auto?.preset ?: "grounded_sys024",
                            instruction = auto?.instruction ?: intent.systemPrompt,
                            context = context
                        )
                        _state.update {
                            it.copy(
                                errorBanner = null,
                                activeDiff = ReviewedDiffProposal(
                                    originalText = sanitized,
                                    proposedText = reply.text,
                                    selectionStart = minSel,
                                    selectionEnd = maxSel,
                                    hadExplicitSelection = hasSelection,
                                    sourceAtDispatch = sourceDraft,
                                    startOffset = editor.offset, editorDigest = editor.digest,
                                        sessionId = dispatchSession,
                                        targetPackage = dispatchPackage,                                    isStreaming = false,
                                    sourceBadge = "β:8790 RTX-5070Ti",
                                    receiptHashPrefix = receipt.eventHash.take(12),
                                    contextNote = contextNote(context, fromClip != null, reply.contextItemsUsed)
                                )
                            )
                        }
                    }

                    SubstrateTarget.CLOUD_FRONTIER_HTTPS -> {
                        val provider = activeProviderSupplier()
                        val enhanced = cloudClient.enhanceOverHttps(
                            provider = provider,
                            cleanPrompt = context.promptWith(sanitized),
                            intent = intent,
                            receipt = receipt,
                            systemPrompt = systemPrompt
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
                                    startOffset = editor.offset, editorDigest = editor.digest,
                                        sessionId = dispatchSession,
                                        targetPackage = dispatchPackage,                                    isStreaming = false,
                                    sourceBadge = "☁ ${provider.name}",
                                    receiptHashPrefix = receipt.eventHash.take(12),
                                    contextNote = note
                                )
                            )
                        }
                    }
                }
            } catch (cancelled: CancellationException) {
                throw cancelled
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
        if (proposal.isStreaming || proposal.dispositionLabel != "INSERT_REVIEWED_PROMPT") return
        val terminal = terminalContext || surfaceSupplier() == EnhanceSurface.TERMINAL
        if (!ProposalInsertion.mayCommit(terminal, proposal.proposedText)) {
            if (terminal) _state.update { it.copy(errorBanner = TERMINAL_MULTILINE_NOTE) }
            return
        }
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
        val commitText = Sys021TextSanitizer.sanitizeForCommit(proposal.proposedText, terminal)
        if (ic != null && !sourceUnchanged(ic, proposal)) {
            // Never overwrite text typed or changed after it was sent.
            _state.update {
                it.copy(errorBanner = "The text changed after it was sent, so nothing was replaced.")
            }
            return
        }
        if (ic != null) {
            ic.beginBatchEdit()
            try {
                if (proposal.insertAtCursor) {
                    // Collapse a selection first, so committing can't replace it.
                    val end = proposal.startOffset + proposal.selectionEnd
                    if (proposal.selectionEnd > proposal.selectionStart && !ic.setSelection(end, end)) return
                } else if (proposal.hadExplicitSelection) {
                    if (proposal.selectionEnd <= proposal.selectionStart || !ic.setSelection(
                            proposal.startOffset + proposal.selectionStart,
                            proposal.startOffset + proposal.selectionEnd
                        )
                    ) return
                } else if (proposal.sourceAtDispatch.isNotEmpty()) {
                    val start = proposal.startOffset
                    if (!ic.setSelection(start, start + proposal.sourceAtDispatch.length)) return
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
     * Replace. Insert below is never available in a terminal.
     */
    fun insertProposalBelow(
        ic: InputConnection?,
        currentPackage: String,
        terminalContext: Boolean
    ) {
        // Insert below deliberately adds a newline. It is never an operation on a shell.
        if (terminalContext || surfaceSupplier() == EnhanceSurface.TERMINAL) return
        val proposal = _state.value.activeDiff ?: return
        if (proposal.isStreaming || proposal.proposedText.isBlank() ||
            proposal.dispositionLabel != "INSERT_REVIEWED_PROMPT"
        ) return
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
        if (ic == null) return
        if (!sourceUnchanged(ic, proposal)) {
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
            if (!ic.setSelection(cursor, cursor)) return
            ic.commitText(ProposalInsertion.insertBelowText(commitText, charBefore), 1)
        } finally {
            ic.endBatchEdit()
        }
        clearEphemeralBuffers()
    }

    private fun sourceUnchanged(ic: InputConnection, proposal: ReviewedDiffProposal): Boolean {
        val snapshot = EditorSnapshot.read(ic)
        return snapshot.digest == proposal.editorDigest && snapshot.source == proposal.sourceAtDispatch
    }

    fun clearEphemeralBuffers() {
        activeJob?.cancel()
        activeJob = null
        scope.launch { liteRtEngine.cancelInFlight() }
        offHandsetGate.reset()
        resend = null
        _state.update {
            it.copy(
                activeDiff = null, errorBanner = null, pendingOffHandsetConfirm = null, pendingSend = null, notice = null
            )
        }
    }
}

@Composable
fun DualSubstrateTerminalHudStrip(
    controller: DualSubstrateHudController,
    privacyDecision: PrivacyDecision,
    palette: ImeThemePalette,
    inputConnectionProvider: () -> InputConnection?,
    terminalContext: Boolean = false,
    surface: EnhanceSurface = EnhanceSurface.OTHER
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
                    terminalContext = terminalContext,
                    onAdvance = {
                        controller.submitAiAction(
                            inputConnectionProvider(), privacyDecision, AiAction.ADVANCE,
                            reviewed = diff, hudMode = OffHandsetConfirmGate.MODE_ADVANCE
                        )
                    },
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

        uiState.pendingSend?.let { pending ->
            SendPreviewCard(
                pending = pending,
                palette = palette,
                onToggle = controller::togglePendingItem,
                onSend = { controller.confirmPendingSend(inputConnectionProvider(), privacyDecision) },
                onCancel = controller::discardProposal
            )
        }

        uiState.notice?.let {
            Text(
                text = it,
                color = palette.keyLabelSecondary,
                fontSize = 12.sp,
                modifier = Modifier.padding(horizontal = 10.dp, vertical = 4.dp)
            )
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
                HudMessage(
                    msg, palette, color = Color(0xFFFCA5A5), fontSize = 11.sp, modifier = Modifier.weight(1f)
                )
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
                        text = HudChipLabels.modeChip(uiState.autoIntent, uiState.selectedIntent, surface),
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

                if (surface == EnhanceSurface.TERMINAL) {
                    HudPill(
                        palette = palette,
                        highlighted = uiState.pendingOffHandsetConfirm == "ai:${AiAction.ANALYZE_REPO.name}",
                        onClick = {
                            controller.submitAiAction(
                                inputConnectionProvider(), privacyDecision, AiAction.ANALYZE_REPO
                            )
                        }
                    ) {
                        Text("🔍 ${AiAction.ANALYZE_REPO.label}", color = palette.keyLabelPrimary, fontSize = 11.sp)
                    }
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
    terminalContext: Boolean,
    onAdvance: () -> Unit,
    onAcceptInsert: () -> Unit,
    onRevertDiscard: () -> Unit
) {
    val context = LocalContext.current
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

            if (proposal.refinementNote.isNotEmpty()) {
                Text(proposal.refinementNote, color = palette.keyLabelPrimary, fontSize = 12.sp)
            }
            if (proposal.contextNote.isNotEmpty()) {
                Text(text = proposal.contextNote, color = palette.keyLabelSecondary, fontSize = 11.sp)
            }

            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(vertical = 6.dp)
                    .heightIn(max = if (proposal.insertAtCursor) 200.dp else 96.dp)
                    .verticalScroll(rememberScrollState())
                    .clip(RoundedCornerShape(6.dp))
                    .background(palette.alphaKeyContainer)
                    .padding(8.dp)
            ) {
                val annotated = buildWordDiffAnnotatedString(
                    original = if (proposal.insertAtCursor) "" else proposal.originalText,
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
                modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
                horizontalArrangement = Arrangement.End,
                verticalAlignment = Alignment.CenterVertically
            ) {
                OutlinedButton(
                    onClick = onRevertDiscard,
                    border = BorderStroke(1.dp, palette.keyBorder)
                ) {
                    Text("Revert", color = palette.keyLabelSecondary, fontSize = 12.sp)
                }
                if (!proposal.isStreaming && proposal.proposedText.isNotBlank()) {
                    Spacer(Modifier.width(8.dp))
                    OutlinedButton(onClick = onAdvance, border = BorderStroke(1.dp, palette.keyBorder)) {
                        Text("Auto Advance → PC", color = palette.keyLabelPrimary, fontSize = 12.sp)
                    }
                    Spacer(Modifier.width(8.dp))
                    OutlinedButton(
                        onClick = {
                            (context.getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager)
                                ?.setPrimaryClip(ClipData.newPlainText("HORUS", proposal.proposedText))
                        },
                        border = BorderStroke(1.dp, palette.keyBorder)
                    ) {
                        Text("Copy", color = palette.keyLabelPrimary, fontSize = 12.sp)
                    }
                }
                // A several-line repo check is for reading and copying; on a prompt line it would run together.
                if (ProposalInsertion.mayCommit(terminalContext, proposal.proposedText)) {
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
