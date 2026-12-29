package org.osiris.android.ime.ui

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.view.inputmethod.InputConnection
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Mic
import androidx.compose.material3.Icon
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.delay
import org.osiris.android.ime.ai.AiAction
import org.osiris.android.ime.ai.AutoRefinement
import org.osiris.android.ime.ai.AiOutputKind
import org.osiris.android.ime.ai.GeneratedResultTools
import org.osiris.android.ime.context.ContextSources
import org.osiris.android.ime.context.EnhanceSurface
import org.osiris.android.ime.context.KeyboardContextKind
import org.osiris.android.ime.context.ShelfSlot
import org.osiris.android.ime.hud.DualSubstrateHudController
import org.osiris.android.ime.hud.HudMessage
import org.osiris.android.ime.hud.SendPreviewCard
import org.osiris.android.ime.hud.ProposalInsertion
import org.osiris.android.ime.hud.ReviewedDiffProposal
import org.osiris.android.ime.prefs.ImeThemePalette
import org.osiris.android.ime.privacy.PrivacyDecision
import org.osiris.android.ime.voice.VoiceInput

/**
 * ✨ actions on the selected text, or the whole message: pick an action, review the result,
 * then Replace. Nothing changes in the field until Replace is tapped.
 */
@Composable
fun AiActionsPanel(
    controller: DualSubstrateHudController,
    privacyDecision: PrivacyDecision,
    palette: ImeThemePalette,
    inputConnectionProvider: () -> InputConnection?,
    onClose: () -> Unit,
    surface: EnhanceSurface = EnhanceSurface.CHATBOT,
    /** False while the surface is worked out automatically, true once the operator set it. */
    surfaceChosen: Boolean = false,
    onNextSurface: () -> Unit = {}
) {
    val state by controller.state.collectAsState()
    val context = LocalContext.current
    val proposal = state.activeDiff?.takeIf { it.action != null }

    Column(
        modifier = Modifier
            .fillMaxWidth()
            .background(palette.ribbonBackground)
            .padding(horizontal = 8.dp, vertical = 6.dp),
        verticalArrangement = Arrangement.spacedBy(6.dp)
    ) {
        Row(
            modifier = Modifier.horizontalScroll(rememberScrollState()),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
            verticalAlignment = Alignment.CenterVertically
        ) {
            @Composable
            fun ActionButton(action: AiAction) {
                PanelButton(
                    label = AutoRefinement.label(action) ?: action.label,
                    palette = palette,
                    highlighted = state.pendingOffHandsetConfirm == "ai:${action.name}"
                ) {
                    controller.submitAiAction(
                        inputConnectionProvider(), privacyDecision, action,
                        reviewed = proposal?.takeIf { action == AiAction.ADVANCE && !it.isStreaming }
                    )
                }
            }
            ActionButton(AiAction.ENHANCE_PROMPT)
            ActionButton(AiAction.ADVANCE)
            PanelButton(
                label = "This app: ${surface.label}${if (surfaceChosen) "" else " (auto)"} ▸",
                palette = palette,
                onClick = {
                    controller.discardProposal()
                    onNextSurface()
                }
            )
            CenterDeckModel.actionsFor(KeyboardContextKind.PROSE, surface).forEach { action ->
                if (AutoRefinement.label(action) == null) ActionButton(action)
            }
            PanelButton(label = "→ Task", palette = palette) {
                val payload = proposal?.proposedText?.takeIf { it.isNotBlank() }
                    ?: HorusAppHandoff.extractEditorOrSelection(inputConnectionProvider())
                HorusAppHandoff.launch(context, privacyDecision, "missions", payload)
            }
            PanelButton(label = "→ Research", palette = palette) {
                val payload = proposal?.proposedText?.takeIf { it.isNotBlank() }
                    ?: HorusAppHandoff.extractEditorOrSelection(inputConnectionProvider())
                HorusAppHandoff.launch(context, privacyDecision, "research", payload)
            }
            PanelButton(label = "→ ISIS", palette = palette) {
                val payload = proposal?.proposedText?.takeIf { it.isNotBlank() }
                    ?: HorusAppHandoff.extractEditorOrSelection(inputConnectionProvider())
                HorusAppHandoff.launch(context, privacyDecision, "isis", payload)
            }
            PanelButton(label = "✕", palette = palette) {
                controller.discardProposal()
                onClose()
            }
        }

        controller.sources?.let { ContextSourceRow(it, palette) }

        state.notice?.let { Text(text = it, color = palette.keyLabelSecondary, fontSize = 12.sp) }
        state.errorBanner?.let { HudMessage(it, palette) }

        state.pendingSend?.let { pending ->
            SendPreviewCard(
                pending = pending,
                palette = palette,
                onToggle = controller::togglePendingItem,
                onSend = { controller.confirmPendingSend(inputConnectionProvider(), privacyDecision) },
                onCancel = controller::discardProposal
            )
        }

        if (proposal != null) {
            AiReviewCard(
                controller = controller,
                proposal = proposal,
                privacyDecision = privacyDecision,
                palette = palette,
                inputConnectionProvider = inputConnectionProvider,
                terminalContext = surface == EnhanceSurface.TERMINAL
            )
        }
    }
}

/** "Add" buttons: a screenshot, the open repo with HORUS memory, or a file. Tap again to take one off. */
@Composable
private fun ContextSourceRow(sources: ContextSources, palette: ImeThemePalette) {
    val shelf by sources.shelf.collectAsState()
    Row(
        modifier = Modifier.horizontalScroll(rememberScrollState()),
        horizontalArrangement = Arrangement.spacedBy(8.dp),
        verticalAlignment = Alignment.CenterVertically
    ) {
        Text(text = "Add:", color = palette.keyLabelSecondary, fontSize = 13.sp)
        ShelfSlot.entries.forEach { slot ->
            val added = slot in shelf.entries
            PanelButton(
                label = when {
                    slot in shelf.loading -> "${slot.label} …"
                    added -> "✓ ${slot.label}"
                    else -> "+ ${slot.label}"
                },
                palette = palette,
                highlighted = added
            ) { sources.toggle(slot) }
        }
    }
    shelf.message?.let { Text(text = it, color = palette.keyLabelSecondary, fontSize = 12.sp) }
}

/**
 * The result of an AI action, for review before anything changes in the field: Replace swaps
 * the source for it, Insert below keeps the source and adds it on a new line. Used by the ✨
 * panel above the keys and by the deck in the split gap.
 */
@Composable
fun AiReviewCard(
    controller: DualSubstrateHudController,
    proposal: ReviewedDiffProposal,
    privacyDecision: PrivacyDecision,
    palette: ImeThemePalette,
    inputConnectionProvider: () -> InputConnection?,
    terminalContext: Boolean,
    maxTextHeight: Dp = 150.dp,
    modifier: Modifier = Modifier
) {
    val context = LocalContext.current
    val action = proposal.action
    val codeLike = action != null && action.output != AiOutputKind.PROSE
    val note = if (action != null && !proposal.isStreaming) {
        GeneratedResultTools.reviewNote(action, proposal.proposedText)
    } else {
        null
    }
    Surface(
        shape = RoundedCornerShape(10.dp),
        color = palette.keyboardBackground,
        border = BorderStroke(1.dp, palette.actionKeyContainer),
        modifier = modifier.fillMaxWidth()
    ) {
        Column(
            modifier = Modifier.padding(10.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp)
        ) {
            Text(
                text = "${action?.let(AutoRefinement::label) ?: action?.label} • ${proposal.sourceBadge}" +
                    if (proposal.isStreaming) " • working…" else "",
                color = palette.keyLabelSecondary,
                fontSize = 11.sp
            )
            listOfNotNull(proposal.refinementNote.ifEmpty { null }, note, proposal.contextNote.ifEmpty { null }).forEach {
                Text(text = it, color = palette.keyLabelSecondary, fontSize = 11.sp)
            }
            Text(
                text = proposal.proposedText.ifEmpty { "…" },
                color = palette.keyLabelPrimary,
                fontSize = if (codeLike) 13.sp else 15.sp,
                fontFamily = if (codeLike) FontFamily.Monospace else FontFamily.Default,
                modifier = Modifier
                    .fillMaxWidth()
                    .heightIn(max = maxTextHeight)
                    .verticalScroll(rememberScrollState())
            )
            Row(
                modifier = Modifier.horizontalScroll(rememberScrollState()),
                horizontalArrangement = Arrangement.spacedBy(8.dp)
            ) {
                if (proposal.isStreaming) {
                    PanelButton(label = "Cancel", palette = palette) {
                        controller.discardProposal()
                    }
                } else {
                    if (ProposalInsertion.mayCommit(terminalContext, proposal.proposedText)) {
                        PanelButton(
                            label = if (proposal.insertAtCursor) "Insert" else "Replace",
                            palette = palette,
                            highlighted = true
                        ) {
                            controller.insertExplicitlySelectedResult(
                                ic = inputConnectionProvider(),
                                currentPackage = privacyDecision.targetPackage,
                                terminalContext = terminalContext
                            )
                        }
                        if (!terminalContext && !proposal.insertAtCursor) PanelButton(label = "Insert below", palette = palette) {
                            controller.insertProposalBelow(
                                ic = inputConnectionProvider(),
                                currentPackage = privacyDecision.targetPackage,
                                terminalContext = terminalContext
                            )
                        }
                    }
                    PanelButton(label = "Auto Advance", palette = palette) {
                        controller.submitAiAction(
                            ic = inputConnectionProvider(),
                            privacyDecision = privacyDecision,
                            action = AiAction.ADVANCE,
                            reviewed = proposal
                        )
                    }
                    PanelButton(label = "→ Mission", palette = palette) {
                        HorusAppHandoff.launch(context, privacyDecision, "missions", proposal.proposedText)
                    }
                    PanelButton(label = "Copy", palette = palette) {
                        val clipboard = context.getSystemService(Context.CLIPBOARD_SERVICE)
                            as ClipboardManager
                        clipboard.setPrimaryClip(
                            ClipData.newPlainText("HORUS", proposal.proposedText)
                        )
                    }
                    PanelButton(label = "Discard", palette = palette) {
                        controller.discardProposal()
                    }
                }
            }
        }
    }
}

/** Shows that the mic is listening, with what has been heard so far. */
@Composable
fun VoiceStatusBar(
    state: VoiceInput.State,
    palette: ImeThemePalette,
    onDone: () -> Unit,
    onDismiss: () -> Unit
) {
    if (state is VoiceInput.State.Idle) return
    if (state is VoiceInput.State.Message) {
        LaunchedEffect(state) {
            delay(4_000L)
            onDismiss()
        }
    }
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .background(palette.ribbonBackground)
            .padding(horizontal = 12.dp, vertical = 6.dp),
        horizontalArrangement = Arrangement.spacedBy(10.dp),
        verticalAlignment = Alignment.CenterVertically
    ) {
        val listening = state is VoiceInput.State.Listening
        Icon(
            imageVector = Icons.Default.Mic,
            contentDescription = null,
            tint = if (listening) Color(0xFFEF4444) else palette.keyLabelSecondary,
            modifier = Modifier.size(18.dp)
        )
        Text(
            text = when (state) {
                is VoiceInput.State.Listening -> state.partial.ifEmpty { "Listening…" }
                is VoiceInput.State.Message -> state.text
                VoiceInput.State.Idle -> ""
            },
            color = palette.keyLabelPrimary,
            fontSize = 13.sp,
            maxLines = 2,
            overflow = TextOverflow.StartEllipsis,
            modifier = Modifier.weight(1f)
        )
        PanelButton(label = if (listening) "Done" else "OK", palette = palette) {
            if (listening) onDone() else onDismiss()
        }
    }
}

@Composable
private fun PanelButton(
    label: String,
    palette: ImeThemePalette,
    highlighted: Boolean = false,
    onClick: () -> Unit
) {
    Surface(
        shape = RoundedCornerShape(9.dp),
        color = if (highlighted) palette.actionKeyContainer else palette.modifierKeyContainer,
        border = BorderStroke(1.dp, palette.keyBorder),
        modifier = Modifier.clickable(onClick = onClick)
    ) {
        Text(
            text = label,
            color = if (highlighted) palette.actionKeyLabel else palette.keyLabelPrimary,
            fontSize = 14.sp,
            fontWeight = FontWeight.Medium,
            modifier = Modifier.padding(horizontal = 14.dp, vertical = 9.dp)
        )
    }
}
