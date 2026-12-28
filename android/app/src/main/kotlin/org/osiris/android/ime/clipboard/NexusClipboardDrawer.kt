package org.osiris.android.ime.clipboard

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.GridItemSpan
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.DeleteSweep
import androidx.compose.material.icons.filled.Lock
import androidx.compose.material.icons.filled.Pause
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.filled.PushPin
import androidx.compose.material.icons.filled.Search
import androidx.compose.material.icons.outlined.Delete
import androidx.compose.material.icons.outlined.PushPin
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.launch
import org.osiris.android.ime.context.EnhanceContext
import org.osiris.android.ime.prefs.ImeThemePalette
import org.osiris.android.ime.privacy.PrivacyDecision

@Composable
fun NexusClipboardDrawer(
    repository: EncryptedClipboardRepository,
    history: ClipHistoryRepository,
    privacyDecision: PrivacyDecision,
    palette: ImeThemePalette,
    drawerHeight: Dp,
    isWideUnfolded: Boolean,
    onInsertSnippet: (String) -> Unit,
    onPinCurrentSelectionFromEditor: () -> String?,
    onSearch: () -> Unit,
    onCloseDrawer: () -> Unit
) {
    val state by repository.state.collectAsState()
    val saved by history.state.collectAsState()
    var confirmClear by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()

    LaunchedEffect(privacyDecision.bypass) {
        if (privacyDecision.bypass) {
            repository.onFieldTransitionOrLockout(enteringSensitiveBypass = true)
            onCloseDrawer()
        }
    }

    Column(
        modifier = Modifier
            .fillMaxWidth()
            .height(drawerHeight)
            .background(palette.keyboardBackground)
            .padding(horizontal = 8.dp, vertical = 6.dp)
    ) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically
        ) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                IconButton(onClick = onCloseDrawer, modifier = Modifier.size(34.dp)) {
                    Icon(
                        imageVector = Icons.AutoMirrored.Filled.ArrowBack,
                        contentDescription = "Back to Keyboard",
                        tint = palette.keyLabelPrimary,
                        modifier = Modifier.size(19.dp)
                    )
                }
                Spacer(Modifier.width(4.dp))
                Column {
                    Text(
                        text = "Clipboard",
                        color = palette.keyLabelPrimary,
                        fontSize = 13.sp,
                        fontWeight = FontWeight.Bold
                    )
                    Text(
                        text = if (state.optInEnabled) {
                            ClipDrawerText.status(saved.paused, saved.clips.size)
                        } else {
                            "Off. HORUS doesn't read the clipboard."
                        },
                        color = palette.keyLabelSecondary,
                        fontSize = 10.sp
                    )
                }
            }

            Row(verticalAlignment = Alignment.CenterVertically) {
                if (state.optInEnabled) {
                    DrawerActionChip(
                        label = "Search",
                        icon = Icons.Default.Search,
                        palette = palette,
                        onClick = onSearch
                    )
                    Spacer(Modifier.width(6.dp))
                    DrawerActionChip(
                        label = if (saved.paused) "Resume" else "Pause",
                        icon = if (saved.paused) Icons.Default.PlayArrow else Icons.Default.Pause,
                        palette = palette,
                        onClick = { history.setPaused(!saved.paused) }
                    )
                    Spacer(Modifier.width(6.dp))
                    DrawerActionChip(
                        label = "Pin selection",
                        icon = Icons.Default.Add,
                        palette = palette,
                        onClick = {
                            val selected = onPinCurrentSelectionFromEditor()
                            if (!selected.isNullOrBlank()) {
                                scope.launch { repository.addOrPinSnippet(selected) }
                            }
                        }
                    )
                    Spacer(Modifier.width(4.dp))
                    IconButton(
                        onClick = { confirmClear = !confirmClear },
                        modifier = Modifier.size(32.dp)
                    ) {
                        Icon(
                            imageVector = Icons.Default.DeleteSweep,
                            contentDescription = "Clear all saved clips",
                            tint = palette.keyLabelSecondary,
                            modifier = Modifier.size(18.dp)
                        )
                    }
                }
                Switch(
                    checked = state.optInEnabled,
                    onCheckedChange = { enabled ->
                        scope.launch { repository.setOptInEnabled(enabled) }
                    }
                )
            }
        }

        if (state.optInEnabled && confirmClear) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    text = "Delete all ${saved.clips.size} saved clips for good? Pinned snippets stay.",
                    color = palette.bypassBadgeTint,
                    fontSize = 12.sp,
                    modifier = Modifier.weight(1f).padding(horizontal = 8.dp)
                )
                DrawerActionChip("Delete all", Icons.Default.DeleteSweep, palette) {
                    confirmClear = false
                    repository.purgeVolatileEphemeral(null)
                    history.clearAll()
                }
                Spacer(Modifier.width(6.dp))
                DrawerActionChip("Keep", Icons.AutoMirrored.Filled.ArrowBack, palette) { confirmClear = false }
            }
        }

        (saved.note.takeIf { state.optInEnabled } ?: state.statusBanner)?.let { msg ->
            Text(
                text = msg,
                color = palette.bypassBadgeTint,
                fontSize = 11.sp,
                modifier = Modifier.padding(horizontal = 8.dp, vertical = 2.dp)
            )
        }

        if (!state.optInEnabled) {
            Box(
                modifier = Modifier.fillMaxSize(),
                contentAlignment = Alignment.Center
            ) {
                Surface(
                    color = palette.alphaKeyContainer,
                    border = BorderStroke(1.dp, palette.keyBorder),
                    shape = RoundedCornerShape(12.dp),
                    modifier = Modifier.padding(12.dp)
                ) {
                    Column(
                        modifier = Modifier.padding(16.dp),
                        horizontalAlignment = Alignment.CenterHorizontally,
                        verticalArrangement = Arrangement.spacedBy(8.dp)
                    ) {
                        Icon(
                            imageVector = Icons.Default.Lock,
                            contentDescription = null,
                            tint = Color(0xFF38BDF8),
                            modifier = Modifier.size(22.dp)
                        )
                        Text(
                            text = "Save what you copy?",
                            color = palette.keyLabelPrimary,
                            fontWeight = FontWeight.Bold,
                            fontSize = 14.sp
                        )
                        Text(
                            text = ClipDrawerText.OPT_IN,
                            color = palette.keyLabelSecondary,
                            fontSize = 11.sp
                        )
                        Button(
                            onClick = { scope.launch { repository.setOptInEnabled(true) } },
                            colors = ButtonDefaults.buttonColors(
                                containerColor = palette.actionKeyContainer
                            )
                        ) {
                            Text(
                                text = "Turn on",
                                color = palette.actionKeyLabel,
                                fontSize = 12.sp,
                                fontWeight = FontWeight.SemiBold
                            )
                        }
                    }
                }
            }
            return@Column
        }

        val columns = if (isWideUnfolded) 3 else 2
        LazyVerticalGrid(
            columns = GridCells.Fixed(columns),
            contentPadding = PaddingValues(top = 6.dp, bottom = 6.dp),
            horizontalArrangement = Arrangement.spacedBy(6.dp),
            verticalArrangement = Arrangement.spacedBy(6.dp),
            modifier = Modifier.fillMaxSize()
        ) {
            // What the drawer read on opening but the history did not keep (paused, for example).
            val savedTexts = saved.clips.take(ClipDrawerText.LISTED).mapTo(HashSet()) { it.text }
            val unsaved = state.ephemeralItems.filterNot { it.text in savedTexts }
            if (unsaved.isNotEmpty()) {
                item(span = { GridItemSpan(columns) }) {
                    SectionHeaderLabel("NOT SAVED • GONE IN 15 MINUTES", palette)
                }
                items(unsaved, key = { it.id }) { item ->
                    ClipboardCard(
                        item = item,
                        palette = palette,
                        onTapInsert = { onInsertSnippet(item.text) },
                        onInsertExtract = onInsertSnippet,
                        onPinToggle = {
                            scope.launch { repository.addOrPinSnippet(item.text) }
                        },
                        onDelete = {
                            scope.launch { repository.unpinOrDeleteItem(item) }
                        }
                    )
                }
            }

            if (state.pinnedSnippets.isNotEmpty()) item(span = { GridItemSpan(columns) }) {
                SectionHeaderLabel("PINNED", palette)
            }

            items(state.pinnedSnippets, key = { it.id }) { pin ->
                ClipboardCard(
                    item = pin,
                    palette = palette,
                    onTapInsert = { onInsertSnippet(pin.text) },
                    onInsertExtract = onInsertSnippet,
                    onPinToggle = {
                        scope.launch { repository.unpinOrDeleteItem(pin) }
                    },
                    onDelete = {
                        scope.launch { repository.unpinOrDeleteItem(pin) }
                    }
                )
            }

            item(span = { GridItemSpan(columns) }) {
                SectionHeaderLabel(
                    if (saved.clips.isEmpty()) "SAVED • NOTHING YET" else "SAVED • NEWEST FIRST", palette
                )
            }
            items(saved.clips.take(ClipDrawerText.LISTED), key = { "saved-${it.id}" }) { clip ->
                ClipboardCard(
                    item = ClipboardItem(
                        id = "saved-${clip.id}",
                        text = clip.text.take(ClipDrawerText.CARD_CHARS),
                        label = ClipDrawerText.label(clip, System.currentTimeMillis()),
                        createdAtEpochMs = clip.lastAtMs,
                        pinned = false
                    ),
                    palette = palette,
                    onTapInsert = { onInsertSnippet(clip.text) },
                    onInsertExtract = onInsertSnippet,
                    onPinToggle = { scope.launch { repository.addOrPinSnippet(clip.text) } },
                    onDelete = { history.delete(clip.id) }
                )
            }
            if (saved.clips.size > ClipDrawerText.LISTED) {
                item(span = { GridItemSpan(columns) }) {
                    SectionHeaderLabel(
                        "${saved.clips.size - ClipDrawerText.LISTED} OLDER CLIPS • USE SEARCH", palette
                    )
                }
            }
        }
    }
}

/** The drawer's words. Pure Kotlin. */
object ClipDrawerText {
    /** Cards drawn at once; search covers every clip. */
    const val LISTED = 200
    const val CARD_CHARS = 600

    const val OPT_IN =
        "HORUS will save the text you copy and count what you paste, for as long as HORUS is your keyboard. " +
            "It stays on this phone, encrypted. Passwords, codes and access keys it recognises are skipped, " +
            "and so is anything an app marks private. You can pause, search and delete at any time."

    fun status(paused: Boolean, count: Int): String = when {
        paused -> "Paused. New copies aren't saved."
        count == 1 -> "Saving what you copy • 1 clip, encrypted on this phone"
        else -> "Saving what you copy • $count clips, encrypted on this phone"
    }

    /** "Link • 5 minutes ago • copied 2×, pasted 3×" */
    fun label(clip: SavedClip, nowMs: Long): String = listOfNotNull(
        ClipKinds.kindOf(clip.text).label,
        EnhanceContext.ago((nowMs - clip.lastAtMs).coerceAtLeast(0)),
        listOfNotNull(
            "copied ${clip.copies}×".takeIf { clip.copies > 1 },
            "pasted ${clip.pastes}×".takeIf { clip.pastes > 0 }
        ).joinToString(", ").ifEmpty { null }
    ).joinToString(" • ")
}

/**
 * Search over every saved clip. The keys stay on screen and type into this line instead of the
 * app; tapping a result inserts it and goes back to normal typing.
 */
@Composable
fun ClipSearchStrip(
    history: ClipHistoryRepository,
    query: String,
    palette: ImeThemePalette,
    onInsertClip: (String) -> Unit,
    onClose: () -> Unit
) {
    val saved by history.state.collectAsState()
    val found = remember(saved.clips, query) { ClipHistory.search(saved.clips, query) }
    Column(
        modifier = Modifier
            .fillMaxWidth()
            .background(palette.ribbonBackground)
            .padding(horizontal = 8.dp, vertical = 6.dp)
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(
                text = "Search clips: $query▏",
                color = palette.keyLabelPrimary,
                fontSize = 14.sp,
                fontWeight = FontWeight.SemiBold,
                maxLines = 1,
                modifier = Modifier.weight(1f)
            )
            Text(
                text = "${found.size} found",
                color = palette.keyLabelSecondary,
                fontSize = 11.sp
            )
            Spacer(Modifier.width(10.dp))
            DrawerActionChip("Done", Icons.AutoMirrored.Filled.ArrowBack, palette, onClose)
        }
        LazyColumn(modifier = Modifier.fillMaxWidth().heightIn(max = 150.dp)) {
            items(found.take(50), key = { it.id }) { clip ->
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .clickable { onInsertClip(clip.text) }
                        .padding(vertical = 6.dp)
                ) {
                    Text(
                        text = ClipSnippet.around(clip.text, query),
                        color = palette.keyLabelPrimary,
                        fontSize = 13.sp,
                        maxLines = 2,
                        overflow = TextOverflow.Ellipsis
                    )
                    Text(
                        text = ClipDrawerText.label(clip, System.currentTimeMillis()),
                        color = palette.keyLabelSecondary,
                        fontSize = 10.sp
                    )
                }
            }
        }
    }
}

/** The part of a long clip around the first word searched for. */
object ClipSnippet {
    fun around(text: String, query: String, chars: Int = 160): String {
        val flat = text.replace(Regex("\\s+"), " ").trim()
        val word = query.trim().substringBefore(' ')
        val at = if (word.isEmpty()) 0 else flat.indexOf(word, ignoreCase = true).coerceAtLeast(0)
        val from = if (at < chars / 2) 0 else at - chars / 4
        return (if (from > 0) "…" else "") + flat.drop(from).take(chars) + if (from + chars < flat.length) "…" else ""
    }
}

@Composable
private fun SectionHeaderLabel(title: String, palette: ImeThemePalette) {
    Text(
        text = title,
        color = palette.keyLabelSecondary,
        fontSize = 10.sp,
        fontWeight = FontWeight.SemiBold,
        modifier = Modifier.padding(horizontal = 4.dp, vertical = 2.dp)
    )
}

@Composable
private fun ClipboardCard(
    item: ClipboardItem,
    palette: ImeThemePalette,
    onTapInsert: () -> Unit,
    onInsertExtract: (String) -> Unit,
    onPinToggle: () -> Unit,
    onDelete: () -> Unit
) {
    val kind = remember(item.text) { ClipKinds.kindOf(item.text) }
    val extracts = remember(item.text) { ClipKinds.extracts(item.text) }
    Surface(
        color = if (item.pinned) palette.modifierKeyContainer else palette.alphaKeyContainer,
        border = BorderStroke(1.dp, palette.keyBorder),
        shape = RoundedCornerShape(9.dp),
        modifier = Modifier
            .fillMaxWidth()
            .clickable(onClick = onTapInsert)
    ) {
        Column(modifier = Modifier.padding(horizontal = 8.dp, vertical = 6.dp)) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Text(
                    text = item.label ?: (kind.label + if (item.pinned) " • pinned" else ""),
                    color = if (item.pinned) Color(0xFF38BDF8) else palette.keyLabelSecondary,
                    fontSize = 10.sp,
                    fontWeight = FontWeight.Bold,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.weight(1f)
                )
                Row {
                    IconButton(onClick = onPinToggle, modifier = Modifier.size(34.dp)) {
                        Icon(
                            imageVector = if (item.pinned) Icons.Filled.PushPin else Icons.Outlined.PushPin,
                            contentDescription = if (item.pinned) "Unpin" else "Pin Encrypted",
                            tint = if (item.pinned) Color(0xFF38BDF8) else palette.keyLabelSecondary,
                            modifier = Modifier.size(18.dp)
                        )
                    }
                    IconButton(onClick = onDelete, modifier = Modifier.size(34.dp)) {
                        Icon(
                            imageVector = Icons.Outlined.Delete,
                            contentDescription = "Delete",
                            tint = palette.keyLabelSecondary,
                            modifier = Modifier.size(18.dp)
                        )
                    }
                }
            }
            Text(
                text = item.text,
                color = palette.keyLabelPrimary,
                fontFamily = if (kind == ClipKind.CODE) FontFamily.Monospace else FontFamily.Default,
                fontSize = 13.sp,
                lineHeight = 17.sp,
                maxLines = 3,
                overflow = TextOverflow.Ellipsis
            )
            extracts.forEach { part ->
                Text(
                    text = "↳ $part",
                    color = Color(0xFF38BDF8),
                    fontSize = 12.sp,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier
                        .fillMaxWidth()
                        .clickable { onInsertExtract(part) }
                        .padding(vertical = 6.dp)
                )
            }
        }
    }
}

@Composable
private fun DrawerActionChip(
    label: String,
    icon: ImageVector,
    palette: ImeThemePalette,
    onClick: () -> Unit
) {
    Surface(
        color = palette.modifierKeyContainer,
        border = BorderStroke(1.dp, palette.keyBorder),
        shape = RoundedCornerShape(14.dp),
        modifier = Modifier.clickable(onClick = onClick)
    ) {
        Row(
            modifier = Modifier.padding(horizontal = 8.dp, vertical = 4.dp),
            verticalAlignment = Alignment.CenterVertically
        ) {
            Icon(icon, contentDescription = null, tint = palette.keyLabelPrimary, modifier = Modifier.size(13.dp))
            Spacer(Modifier.width(4.dp))
            Text(label, color = palette.keyLabelPrimary, fontSize = 10.sp, fontWeight = FontWeight.SemiBold)
        }
    }
}
