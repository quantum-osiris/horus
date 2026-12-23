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
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.GridItemSpan
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.ContentPasteGo
import androidx.compose.material.icons.filled.DeleteSweep
import androidx.compose.material.icons.filled.Lock
import androidx.compose.material.icons.filled.PushPin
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
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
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
import org.osiris.android.ime.prefs.ImeThemePalette
import org.osiris.android.ime.privacy.PrivacyDecision

@Composable
fun NexusClipboardDrawer(
    repository: EncryptedClipboardRepository,
    privacyDecision: PrivacyDecision,
    palette: ImeThemePalette,
    drawerHeight: Dp,
    isWideUnfolded: Boolean,
    onInsertSnippet: (String) -> Unit,
    onPinCurrentSelectionFromEditor: () -> String?,
    onCloseDrawer: () -> Unit
) {
    val state by repository.state.collectAsState()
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
                        text = "Sovereign Clipboard & Pinned Snippets",
                        color = palette.keyLabelPrimary,
                        fontSize = 13.sp,
                        fontWeight = FontWeight.Bold
                    )
                    Text(
                        text = if (state.optInEnabled) {
                            "Zero background polling • ${state.keystoreTierLabel}"
                        } else {
                            "Opt-in disabled • Zero clipboard reads"
                        },
                        color = palette.keyLabelSecondary,
                        fontSize = 10.sp
                    )
                }
            }

            Row(verticalAlignment = Alignment.CenterVertically) {
                if (state.optInEnabled) {
                    DrawerActionChip(
                        label = "Capture Clip",
                        icon = Icons.Default.ContentPasteGo,
                        palette = palette,
                        onClick = {
                            repository.captureCurrentSystemClipExplicit(privacyDecision)
                        }
                    )
                    Spacer(Modifier.width(6.dp))
                    DrawerActionChip(
                        label = "Pin Selection",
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
                        onClick = { repository.purgeVolatileEphemeral("RAM clips cleared.") },
                        modifier = Modifier.size(32.dp)
                    ) {
                        Icon(
                            imageVector = Icons.Default.DeleteSweep,
                            contentDescription = "Purge Ephemeral Clips",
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

        state.statusBanner?.let { msg ->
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
                            text = "Turn on Governed Clipboard?",
                            color = palette.keyLabelPrimary,
                            fontWeight = FontWeight.Bold,
                            fontSize = 14.sp
                        )
                        Text(
                            text = "OSIRIS never listens to your clipboard in the background. " +
                                "Clips are captured only when you tap Capture, sensitive password " +
                                "clips are dropped automatically, and pinned snippets are encrypted " +
                                "with Android Keystore AES-256-GCM.",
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
                                text = "Enable Sovereign Clipboard",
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
            if (state.ephemeralItems.isNotEmpty()) {
                item(span = { GridItemSpan(columns) }) {
                    SectionHeaderLabel("RECENT • RAM-ONLY (15m TTL)", palette)
                }
                items(state.ephemeralItems, key = { it.id }) { item ->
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

            item(span = { GridItemSpan(columns) }) {
                SectionHeaderLabel("PINNED • KEYSTORE ENCRYPTED", palette)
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
        }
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
