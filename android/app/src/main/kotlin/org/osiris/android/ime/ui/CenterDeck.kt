package org.osiris.android.ime.ui

import android.view.inputmethod.InputConnection
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import org.osiris.android.ime.context.EnhanceSurface
import org.osiris.android.ime.context.KeyboardContextKind
import org.osiris.android.ime.hud.DualSubstrateHudController
import org.osiris.android.ime.hud.HudMessage
import org.osiris.android.ime.hud.SendPreviewCard
import org.osiris.android.ime.prefs.ImeThemePalette
import org.osiris.android.ime.privacy.PrivacyDecision

/**
 * The deck in the gap between the two halves of the split keyboard. [CenterDeckModel] decides
 * which [mode] fits the gap and what each mode offers; this draws it.
 *
 * AI tiles run the same ✨ actions as the panel above the keys, through
 * [DualSubstrateHudController.submitAiAction]: on this phone when a model is loaded, otherwise
 * on the PC worker (β:8790) after a second tap. Nothing changes in the field until Replace or
 * Insert below is tapped on the review card.
 */
@Composable
fun CenterDeck(
    mode: CenterDeckMode,
    gutterDp: Int,
    contextKind: KeyboardContextKind,
    privacyDecision: PrivacyDecision,
    controller: DualSubstrateHudController,
    palette: ImeThemePalette,
    selection: SelectionSpan,
    /** False while the ✨ panel or the HUD above the keys already shows the result. */
    reviewHere: Boolean,
    inputConnectionProvider: () -> InputConnection?,
    onTool: (DeckTool) -> Unit,
    onOpenAiPanel: () -> Unit,
    onHaptic: () -> Unit,
    /** False: the short strip; true: the tabbed deck. See [CenterDeckModel.showsStrip]. */
    decksOpen: Boolean = false,
    onToggleDecks: () -> Unit = {},
    surface: EnhanceSurface = EnhanceSurface.CHATBOT
) {
    if (mode == CenterDeckMode.HIDDEN) return
    val state by controller.state.collectAsState()
    val context = LocalContext.current
    val terminal = contextKind == KeyboardContextKind.TERMINAL
    var page by remember { mutableStateOf(CenterDeckPage.AI) }
    val proposal = state.activeDiff?.takeIf { it.action != null }
    val showReview = reviewHere && CenterDeckModel.reviewInsideDeck(mode) && proposal != null
    val columns = CenterDeckModel.columnsFor(mode, gutterDp)
    val dense = mode == CenterDeckMode.COMPACT

    Box(
        modifier = Modifier
            .fillMaxSize()
            .padding(horizontal = 4.dp, vertical = 2.dp)
            .background(palette.ribbonBackground, RoundedCornerShape(12.dp))
            .padding(4.dp)
    ) {
        when {
            privacyDecision.bypass -> Text(
                text = if (mode == CenterDeckMode.RAIL) "Off" else CenterDeckModel.PRIVATE_FIELD_NOTE,
                color = palette.keyLabelSecondary,
                fontSize = 11.sp,
                textAlign = TextAlign.Center,
                modifier = Modifier.align(Alignment.Center)
            )

            mode == CenterDeckMode.RAIL -> Column(
                modifier = Modifier
                    .fillMaxSize()
                    .verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(4.dp)
            ) {
                CenterDeckModel.railItems(contextKind).forEach { item ->
                    DeckTile(
                        label = item.glyph,
                        palette = palette,
                        dense = true,
                        modifier = Modifier.fillMaxWidth(),
                        onClick = {
                            onHaptic()
                            when (item) {
                                is RailItem.OpenAiPanel -> onOpenAiPanel()
                                is RailItem.Tool -> onTool(item.tool)
                            }
                        }
                    )
                }
            }

            CenterDeckModel.showsStrip(mode, decksOpen) -> Column(
                modifier = Modifier
                    .fillMaxSize()
                    .verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(4.dp)
            ) {
                DeckTile(
                    label = CenterDeckModel.STRIP_AI_PANEL_LABEL,
                    palette = palette,
                    dense = true,
                    modifier = Modifier.fillMaxWidth(),
                    onClick = {
                        onHaptic()
                        onOpenAiPanel()
                    }
                )
                CenterDeckModel.stripActions(contextKind, surface).forEach { action ->
                    DeckTile(
                        label = CenterDeckModel.label(action, CenterDeckMode.COMPACT),
                        palette = palette,
                        highlighted = state.pendingOffHandsetConfirm == "ai:${action.name}",
                        dense = true,
                        modifier = Modifier.fillMaxWidth(),
                        onClick = {
                            onHaptic()
                            controller.submitAiAction(inputConnectionProvider(), privacyDecision, action)
                        }
                    )
                }
                DeckTile(
                    label = CenterDeckModel.DECKS_OPEN_LABEL,
                    palette = palette,
                    dense = true,
                    modifier = Modifier.fillMaxWidth(),
                    onClick = {
                        onHaptic()
                        onToggleDecks()
                    }
                )
            }

            showReview && proposal != null -> Column(
                modifier = Modifier
                    .fillMaxSize()
                    .verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(6.dp)
            ) {
                state.errorBanner?.let { HudMessage(it, palette, fontSize = 11.sp) }
                AiReviewCard(
                    controller = controller,
                    proposal = proposal,
                    privacyDecision = privacyDecision,
                    palette = palette,
                    inputConnectionProvider = inputConnectionProvider,
                    terminalContext = terminal,
                    maxTextHeight = 140.dp
                )
            }

            else -> Column(
                modifier = Modifier.fillMaxSize(),
                verticalArrangement = Arrangement.spacedBy(4.dp)
            ) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(4.dp)
                ) {
                    CenterDeckPage.entries.forEach { p ->
                        DeckTile(
                            label = p.label,
                            palette = palette,
                            highlighted = p == page,
                            dense = true,
                            modifier = Modifier.weight(1f),
                            onClick = {
                                onHaptic()
                                page = p
                            }
                        )
                    }
                }

                Column(
                    modifier = Modifier
                        .weight(1f)
                        .fillMaxWidth()
                        .verticalScroll(rememberScrollState()),
                    verticalArrangement = Arrangement.spacedBy(4.dp)
                ) {
                    when (page) {
                        CenterDeckPage.AI -> {
                            Text(
                                text = CenterDeckModel.selectionSummary(selection.start, selection.end),
                                color = palette.keyLabelSecondary,
                                fontSize = 10.sp
                            )
                            Text(
                                text = CenterDeckModel.destinationNote(state.modelStatus.ready),
                                color = palette.keyLabelSecondary,
                                fontSize = 10.sp
                            )
                            // Narrower decks and the open ✨ panel show messages above the keys.
                            if (reviewHere && CenterDeckModel.reviewInsideDeck(mode)) {
                                state.notice?.let {
                                    Text(text = it, color = palette.keyLabelSecondary, fontSize = 11.sp)
                                }
                                state.errorBanner?.let { HudMessage(it, palette, fontSize = 11.sp) }
                                state.pendingSend?.let { pending ->
                                    SendPreviewCard(
                                        pending = pending,
                                        palette = palette,
                                        onToggle = controller::togglePendingItem,
                                        onSend = {
                                            controller.confirmPendingSend(inputConnectionProvider(), privacyDecision)
                                        },
                                        onCancel = controller::discardProposal
                                    )
                                }
                            }
                            if (proposal != null) {
                                Text(
                                    text = "Result ready above the keys",
                                    color = palette.keyLabelPrimary,
                                    fontSize = 11.sp
                                )
                            }
                            TileGrid(
                                tiles = CenterDeckModel.actionsFor(contextKind, surface).map { action ->
                                    DeckTileSpec(
                                        label = CenterDeckModel.label(action, mode),
                                        highlighted = state.pendingOffHandsetConfirm == "ai:${action.name}",
                                        onClick = {
                                            onHaptic()
                                            controller.submitAiAction(
                                                inputConnectionProvider(),
                                                privacyDecision,
                                                action
                                            )
                                        }
                                    )
                                },
                                columns = columns,
                                dense = dense,
                                palette = palette
                            )
                        }

                        CenterDeckPage.EDIT -> TileGrid(
                            tiles = CenterDeckModel.toolsFor(contextKind).map { tool ->
                                DeckTileSpec(
                                    label = CenterDeckModel.label(tool, mode),
                                    highlighted = false,
                                    onClick = {
                                        onHaptic()
                                        onTool(tool)
                                    }
                                )
                            },
                            columns = columns,
                            dense = dense,
                            palette = palette
                        )

                        CenterDeckPage.SEND -> TileGrid(
                            tiles = DeckHandoff.entries.map { handoff ->
                                DeckTileSpec(
                                    label = handoff.label,
                                    highlighted = false,
                                    onClick = {
                                        onHaptic()
                                        val payload = proposal?.proposedText?.takeIf { it.isNotBlank() }
                                            ?: HorusAppHandoff.extractEditorOrSelection(inputConnectionProvider())
                                        HorusAppHandoff.launch(context, privacyDecision, handoff.targetTab, payload)
                                    }
                                )
                            },
                            columns = columns,
                            dense = dense,
                            palette = palette
                        )
                    }
                }

                DeckTile(
                    label = CenterDeckModel.DECKS_CLOSE_LABEL,
                    palette = palette,
                    dense = true,
                    modifier = Modifier.fillMaxWidth(),
                    onClick = {
                        onHaptic()
                        onToggleDecks()
                    }
                )
            }
        }
    }
}

/**
 * Above the keys, for decks too narrow to show a result: any message from the last action and
 * the review card.
 */
@Composable
fun DeckReviewStrip(
    controller: DualSubstrateHudController,
    privacyDecision: PrivacyDecision,
    palette: ImeThemePalette,
    inputConnectionProvider: () -> InputConnection?,
    terminalContext: Boolean
) {
    val state by controller.state.collectAsState()
    val proposal = state.activeDiff?.takeIf { it.action != null }
    val banner = state.errorBanner
    if (proposal == null && banner == null && state.pendingSend == null && state.notice == null) return
    Column(
        modifier = Modifier
            .fillMaxWidth()
            .background(palette.ribbonBackground)
            .padding(horizontal = 8.dp, vertical = 6.dp),
        verticalArrangement = Arrangement.spacedBy(6.dp)
    ) {
        state.notice?.let { Text(text = it, color = palette.keyLabelSecondary, fontSize = 12.sp) }
        if (banner != null) HudMessage(banner, palette)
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
                terminalContext = terminalContext
            )
        }
    }
}

/** One tile: what it says, whether it is armed or selected, and what a tap does. */
private data class DeckTileSpec(
    val label: String,
    val highlighted: Boolean,
    val onClick: () -> Unit
)

/** Tiles in rows of [columns]. */
@Composable
private fun TileGrid(
    tiles: List<DeckTileSpec>,
    columns: Int,
    dense: Boolean,
    palette: ImeThemePalette
) {
    val perRow = columns.coerceAtLeast(1)
    tiles.chunked(perRow).forEach { rowItems ->
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.spacedBy(4.dp)
        ) {
            rowItems.forEach { tile ->
                DeckTile(
                    label = tile.label,
                    palette = palette,
                    highlighted = tile.highlighted,
                    dense = dense,
                    modifier = Modifier.weight(1f),
                    onClick = tile.onClick
                )
            }
            repeat(perRow - rowItems.size) {
                Spacer(modifier = Modifier.weight(1f))
            }
        }
    }
}

@Composable
private fun DeckTile(
    label: String,
    palette: ImeThemePalette,
    highlighted: Boolean = false,
    dense: Boolean = false,
    modifier: Modifier = Modifier,
    onClick: () -> Unit
) {
    Surface(
        shape = RoundedCornerShape(8.dp),
        color = if (highlighted) palette.actionKeyContainer else palette.modifierKeyContainer,
        border = BorderStroke(1.dp, palette.keyBorder),
        modifier = modifier
            .heightIn(min = if (dense) 32.dp else 38.dp)
            .clickable(onClick = onClick)
    ) {
        Box(
            contentAlignment = Alignment.Center,
            modifier = Modifier.padding(horizontal = 6.dp, vertical = 6.dp)
        ) {
            Text(
                text = label,
                color = if (highlighted) palette.actionKeyLabel else palette.keyLabelPrimary,
                fontSize = if (dense) 12.sp else 13.sp,
                fontWeight = FontWeight.Medium,
                maxLines = 2,
                overflow = TextOverflow.Ellipsis,
                textAlign = TextAlign.Center
            )
        }
    }
}
