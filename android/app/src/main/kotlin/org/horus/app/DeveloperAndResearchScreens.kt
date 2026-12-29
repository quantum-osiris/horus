package org.horus.app

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.MoreVert
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.intOrNull
import org.osiris.android.sdk.WorkloadCapability
import org.osiris.android.sdk.arr
import org.osiris.android.sdk.bool
import org.osiris.android.sdk.int
import org.osiris.android.sdk.obj
import org.osiris.android.sdk.str
import org.osiris.android.sdk.strList

private fun sessionBadgeColor(state: String, running: Boolean): Color = when {
    running -> HorusPalette.AccentCyan
    state == "VERIFIED_SUCCESS" -> HorusPalette.VerifiedGreen
    state in setOf("FAILED", "ERROR") -> HorusPalette.ErrorRose
    state in setOf("INTERRUPTED", "BLOCKED") -> HorusPalette.WarningAmber
    else -> HorusPalette.TextMuted
}

private fun noticeColor(tone: NoticeTone): Color = when (tone) {
    NoticeTone.INFO -> HorusPalette.AccentCyan
    NoticeTone.SUCCESS -> HorusPalette.VerifiedGreen
    NoticeTone.WARNING -> HorusPalette.WarningAmber
    NoticeTone.ERROR -> HorusPalette.ErrorRose
}

/** One status line: the plain cause in the notice's tone, then the raw detail in muted monospace. */
@Composable
private fun NoticeLine(notice: SessionNotice) {
    Text(
        text = buildAnnotatedString {
            withStyle(SpanStyle(color = noticeColor(notice.tone))) { append(notice.display) }
            if (notice.detail.isNotBlank()) {
                withStyle(SpanStyle(color = HorusPalette.TextMuted, fontFamily = FontFamily.Monospace, fontSize = 10.5.sp)) {
                    append("  " + notice.detail)
                }
            }
        },
        fontSize = 11.5.sp,
    )
}

/**
 * Phase F & G: Developer Mode.
 * Adaptive Fold 8 coding workbench supporting live HORUS sessions, 1-tap `/checkpoint` and `/resume`,
 * persistent missions with live lifecycle actions, repository file navigation, and unified diffs.
 */
@Composable
fun DeveloperScreen(
    coordinator: HorusWorkstationCoordinator,
    incomingDraft: String,
    onConsumeIncomingDraft: () -> Unit,
    onActiveSessionChanged: (String?) -> Unit,
    onPromoteSeed: (MissionDraftSeed) -> Unit,
) {
    val scope = rememberCoroutineScope()
    var pane by rememberSaveable { mutableStateOf(MissionsPane.CHAT) }
    LaunchedEffect(incomingDraft) {
        if (incomingDraft.isNotBlank()) pane = MissionsPane.CHAT
    }
    var sessionsPayload by remember { mutableStateOf<JsonObject?>(null) }
    var missionsPayload by remember { mutableStateOf<JsonObject?>(null) }
    var selectedSessionId by rememberSaveable { mutableStateOf<String?>(null) }
    var selectedRepo by rememberSaveable { mutableStateOf("") }
    var hideEmptySessions by rememberSaveable { mutableStateOf(true) }
    var reloadTick by remember { mutableIntStateOf(0) }
    var problem by remember { mutableStateOf<String?>(null) }

    LaunchedEffect(reloadTick) {
        while (true) {
            withContext(Dispatchers.IO) {
                runCatching {
                    val sdk = coordinator.requireSdk(WorkloadCapability.REPOSITORY_ENGINEERING)
                    val s = sdk.sessions()
                    val m = sdk.missions()
                    sessionsPayload = s
                    missionsPayload = m
                    val repos = s.strList("repos")
                    if (selectedRepo.isBlank() && repos.isNotEmpty()) selectedRepo = repos.first()
                    if (selectedSessionId == null) {
                        val allSessions = s.arr("sessions")
                        val preferred = allSessions.firstOrNull { it.str("last_objective").isNotBlank() }
                            ?: allSessions.firstOrNull()
                        val firstId = preferred?.str("session_id").orEmpty()
                        if (firstId.isNotBlank()) {
                            selectedSessionId = firstId
                            onActiveSessionChanged(firstId)
                        }
                    }
                    problem = null
                }.onFailure { err ->
                    problem = err.message
                }
            }
            delay(5_000)
        }
    }

    val repos = sessionsPayload?.strList("repos").orEmpty()
    val allSessions = sessionsPayload?.arr("sessions").orEmpty()
    val visibleSessions = remember(allSessions, hideEmptySessions, selectedSessionId) {
        if (!hideEmptySessions) allSessions
        else allSessions.filter { s ->
            s.str("last_objective").isNotBlank() || s.str("session_id") == selectedSessionId
        }
    }
    val missions = missionsPayload?.arr("missions").orEmpty()

    Column(Modifier.fillMaxSize().padding(horizontal = 10.dp, vertical = 6.dp)) {
        Row(
            modifier = Modifier.horizontalScroll(rememberScrollState()),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            for (p in MissionsPane.entries) {
                FilterChip(
                    selected = pane == p,
                    onClick = { pane = p },
                    label = { Text(MissionsChatModel.paneLabel(p, missions.size)) },
                )
            }
            TextButton(onClick = { reloadTick++ }) { Text("Refresh", fontSize = 12.sp) }
        }
        problem?.let { Text(it, color = HorusPalette.WarningAmber, fontSize = 12.sp, modifier = Modifier.padding(vertical = 2.dp)) }

        when (pane) {
            MissionsPane.CHAT -> {
                BoxWithConstraints(Modifier.fillMaxSize()) {
                    val wide = maxWidth >= 600.dp
                    Row(Modifier.fillMaxSize()) {
                        if (wide || selectedSessionId == null) {
                            LazyColumn(
                                modifier = if (wide) Modifier.width(275.dp).fillMaxHeight().padding(end = 10.dp) else Modifier.fillMaxSize(),
                                verticalArrangement = Arrangement.spacedBy(6.dp),
                            ) {
                                item {
                                    Row(
                                        modifier = Modifier.horizontalScroll(rememberScrollState()),
                                        horizontalArrangement = Arrangement.spacedBy(6.dp),
                                        verticalAlignment = Alignment.CenterVertically,
                                    ) {
                                        if (allSessions.size > visibleSessions.size || !hideEmptySessions) {
                                            FilterChip(
                                                selected = hideEmptySessions,
                                                onClick = { hideEmptySessions = !hideEmptySessions },
                                                label = { Text(if (hideEmptySessions) "Non-empty" else "All (${allSessions.size})", fontSize = 11.sp) },
                                            )
                                        }
                                        for (repo in repos) {
                                            Button(
                                                onClick = {
                                                    scope.launch {
                                                        withContext(Dispatchers.IO) {
                                                            runCatching {
                                                                val created = coordinator.requireSdk().createSession(repo = repo)
                                                                val sid = created.str("session_id")
                                                                selectedRepo = repo
                                                                selectedSessionId = sid
                                                                onActiveSessionChanged(sid)
                                                                reloadTick++
                                                            }.onFailure { problem = it.message }
                                                        }
                                                    }
                                                },
                                            ) {
                                                Text("+ ${repo.substringAfterLast('/')}", fontSize = 12.sp)
                                            }
                                        }
                                    }
                                }
                                items(visibleSessions) { s ->
                                    val sid = s.str("session_id")
                                    val active = sid == selectedSessionId
                                    val running = s["running"] != null && s.str("running").isNotBlank() && s.str("running") != "null"
                                    val accState = s.str("acceptance_state", "IDLE")
                                    val stateLabel = if (running) "WORKING" else accState
                                    Surface(
                                        shape = RoundedCornerShape(12.dp),
                                        color = if (active) HorusPalette.BgElevated else HorusPalette.BgCard,
                                        border = BorderStroke(
                                            1.dp,
                                            if (active) HorusPalette.AccentCyan else HorusPalette.BorderSubtle,
                                        ),
                                        modifier = Modifier.fillMaxWidth().clickable {
                                            selectedSessionId = sid
                                            selectedRepo = s.str("workspace_path")
                                            onActiveSessionChanged(sid)
                                        },
                                    ) {
                                        Column(Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                                            Text(
                                                text = s.str("last_objective").ifBlank { "New interactive session" },
                                                maxLines = 2,
                                                overflow = TextOverflow.Ellipsis,
                                                fontSize = 13.sp,
                                                fontWeight = if (active) FontWeight.SemiBold else FontWeight.Normal,
                                                color = HorusPalette.TextPrimary,
                                            )
                                            Row(verticalAlignment = Alignment.CenterVertically) {
                                                Text(
                                                    text = s.str("workspace_path").substringAfterLast('/'),
                                                    fontSize = 11.sp,
                                                    fontFamily = FontFamily.Monospace,
                                                    color = HorusPalette.TextMuted,
                                                    modifier = Modifier.weight(1f),
                                                )
                                                StatusBadge(stateLabel, sessionBadgeColor(accState, running))
                                            }
                                        }
                                    }
                                }
                            }
                        }
                        val activeId = selectedSessionId
                        if (activeId != null) {
                            val meta = allSessions.firstOrNull { it.str("session_id") == activeId }
                            key(activeId) {
                                SessionConsolePane(
                                    coordinator = coordinator,
                                    sessionId = activeId,
                                    sessionMeta = meta,
                                    showBackButton = !wide,
                                    onBack = { selectedSessionId = null },
                                    incomingDraft = incomingDraft,
                                    onConsumeIncomingDraft = onConsumeIncomingDraft,
                                    onPromoteSeed = onPromoteSeed,
                                    onRefreshSessions = { reloadTick++ },
                                )
                            }
                        } else if (wide) {
                            Text("Select or create a HORUS session.", Modifier.padding(20.dp), color = HorusPalette.TextMuted)
                        }
                    }
                }
            }

            MissionsPane.MISSIONS -> {
                MissionsListPane(
                    coordinator = coordinator,
                    missions = missions,
                    offlineDrafts = coordinator.prefs.loadOfflineDrafts(),
                    onSyncOffline = {
                        scope.launch {
                            withContext(Dispatchers.IO) { coordinator.flushOfflineDrafts() }
                            reloadTick++
                        }
                    },
                    onOpenSession = { sid ->
                        selectedSessionId = sid
                        onActiveSessionChanged(sid)
                        pane = MissionsPane.CHAT
                    },
                    onCreateMission = {
                        onPromoteSeed(MissionDraftSeed(title = "", objective = "", repo = selectedRepo))
                    },
                    onRefreshMissions = { reloadTick++ },
                )
            }

            MissionsPane.FILES -> {
                RepoInspectorPane(
                    coordinator = coordinator,
                    repos = repos,
                    initialRepo = selectedRepo,
                    onPromoteSeed = onPromoteSeed,
                )
            }
        }
    }
}

@Composable
private fun SessionConsolePane(
    coordinator: HorusWorkstationCoordinator,
    sessionId: String,
    sessionMeta: JsonObject?,
    showBackButton: Boolean,
    onBack: () -> Unit,
    incomingDraft: String,
    onConsumeIncomingDraft: () -> Unit,
    onPromoteSeed: (MissionDraftSeed) -> Unit,
    onRefreshSessions: () -> Unit,
) {
    val context = LocalContext.current
    val lines = remember { mutableStateListOf<TranscriptLine>() }
    var liveText by remember { mutableStateOf("") }
    var running by remember { mutableStateOf(false) }
    var draft by rememberSaveable(sessionId) { mutableStateOf("") }
    var engineeringTaskMode by rememberSaveable { mutableStateOf(false) }
    var diffModalText by remember { mutableStateOf<String?>(null) }
    var statusBanner by remember { mutableStateOf<SessionNotice?>(null) }
    var linkNotice by remember { mutableStateOf<SessionNotice?>(null) }
    var menuOpen by remember { mutableStateOf(false) }
    val listState = rememberLazyListState()
    val scope = rememberCoroutineScope()

    fun runCheckpoint() {
        scope.launch {
            withContext(Dispatchers.IO) {
                runCatching {
                    coordinator.requireSdk().checkpoint(sessionId)
                    statusBanner = SessionNotice(NoticeTone.INFO, "Checkpoint accepted — repository state synced.")
                    onRefreshSessions()
                }.onFailure { statusBanner = actionFailedNotice(it) }
            }
        }
    }

    fun showDiff() {
        scope.launch {
            withContext(Dispatchers.IO) {
                runCatching {
                    val d = coordinator.requireSdk().diff(sessionId)
                    val untracked = d.strList("untracked")
                    diffModalText = buildString {
                        append(d.str("diff"))
                        untracked.forEach { append("\nNew file: $it") }
                        if (d.bool("truncated")) append("\n… diff truncated")
                    }.ifBlank { "Working tree clean (no changes)." }
                }.onFailure { statusBanner = actionFailedNotice(it) }
            }
        }
    }

    fun saveAsMission() {
        val validCandidate = draft.ifBlank {
            lines.lastOrNull {
                it.who in setOf(TranscriptLine.Who.HORUS, TranscriptLine.Who.YOU) &&
                    !it.text.startsWith("[Stopped without a final answer")
            }?.text.orEmpty()
        }
        onPromoteSeed(
            MissionDraftSeed(
                title = validCandidate.lineSequence().firstOrNull()?.take(64).orEmpty(),
                objective = validCandidate,
                originSessionId = sessionId,
                repo = sessionMeta?.str("workspace_path").orEmpty(),
            )
        )
    }

    LaunchedEffect(incomingDraft) {
        if (incomingDraft.isNotBlank()) {
            draft = (draft + "\n" + incomingDraft).trim()
            onConsumeIncomingDraft()
        }
    }

    LaunchedEffect(sessionId) {
        var after = 0
        while (true) {
            try {
                val reply = withContext(Dispatchers.IO) {
                    coordinator.requireSdk().events(sessionId, after, liveText.length, waitSeconds = 15)
                }
                val newLines = reply.arr("events").mapNotNull(::transcriptLineFor)
                appendTranscriptLines(lines, newLines)
                after = reply.int("after", after)
                liveText = reply.str("live_text")
                running = reply["running"] != null && reply.str("running") != "null" && reply.obj("running").isNotEmpty()
                linkNotice = null
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                linkNotice = eventsPollNotice(e, linkNotice)
                delay(3_000)
            }
        }
    }

    LaunchedEffect(lines.size, liveText.length) {
        val last = listState.layoutInfo.totalItemsCount - 1
        if (last >= 0) listState.scrollToItem(last)
    }

    val needsCheckpoint = lines.lastOrNull()?.needsCheckpoint == true
    val isInterrupted = sessionMeta?.str("acceptance_state") == "INTERRUPTED"

    Column(Modifier.fillMaxSize().imePadding(), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Surface(
            shape = RoundedCornerShape(12.dp),
            color = HorusPalette.BgCard,
            border = BorderStroke(1.dp, HorusPalette.BorderSubtle),
        ) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(6.dp),
                modifier = Modifier.fillMaxWidth().padding(horizontal = 10.dp, vertical = 6.dp),
            ) {
                if (showBackButton) {
                    TextButton(onClick = onBack) { Text("← List") }
                }
                Column(Modifier.weight(1f)) {
                    Text(
                        text = sessionMeta?.str("workspace_path")?.substringAfterLast('/')?.ifBlank { sessionId } ?: sessionId,
                        fontWeight = FontWeight.SemiBold,
                        fontSize = 13.5.sp,
                    )
                    Text(
                        text = "$sessionId • ${sessionMeta?.str("model")?.ifBlank { "local-ollama" } ?: "local-ollama"}",
                        fontSize = 10.5.sp,
                        fontFamily = FontFamily.Monospace,
                        color = HorusPalette.TextMuted,
                    )
                }
                if (isInterrupted) {
                    Button(onClick = {
                        scope.launch {
                            withContext(Dispatchers.IO) {
                                runCatching {
                                    coordinator.requireSdk().resume(sessionId, acceptCurrentFiles = true)
                                    statusBanner = SessionNotice(NoticeTone.INFO, "Resumed interrupted work.")
                                    onRefreshSessions()
                                }.onFailure { statusBanner = actionFailedNotice(it) }
                            }
                        }
                    }) { Text("Resume", fontSize = 11.5.sp) }
                }
                Box {
                    IconButton(onClick = { menuOpen = true }) {
                        Icon(Icons.Default.MoreVert, contentDescription = "More chat actions")
                    }
                    DropdownMenu(expanded = menuOpen, onDismissRequest = { menuOpen = false }) {
                        for (action in ChatMenuAction.entries) {
                            DropdownMenuItem(
                                text = { Text(action.label) },
                                onClick = {
                                    menuOpen = false
                                    when (action) {
                                        ChatMenuAction.CHECKPOINT -> runCheckpoint()
                                        ChatMenuAction.DIFF -> showDiff()
                                        ChatMenuAction.SAVE_AS_MISSION -> saveAsMission()
                                    }
                                },
                            )
                        }
                    }
                }
            }
        }

        if (needsCheckpoint) {
            SectionCard(
                title = "Workspace Changed Outside Session",
                subtitle = "Accept current repository files before applying source mutations",
                badge = "DRIFT",
                badgeColor = HorusPalette.WarningAmber,
                accentBorder = HorusPalette.WarningAmber.copy(alpha = 0.5f),
            ) {
                Button(onClick = {
                    scope.launch {
                        withContext(Dispatchers.IO) {
                            runCatching {
                                coordinator.requireSdk().checkpoint(sessionId, label = "accept_outside_edits")
                                statusBanner = SessionNotice(NoticeTone.INFO, "Checkpoint recorded — session unblocked.")
                                onRefreshSessions()
                            }.onFailure { statusBanner = actionFailedNotice(it) }
                        }
                    }
                }) { Text("Accept Current Files (/checkpoint)") }
            }
        }

        LazyColumn(
            state = listState,
            modifier = Modifier.weight(1f),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            if (lines.isEmpty() && liveText.isEmpty() && !running) {
                item {
                    SectionCard(
                        title = "HORUS Engineering Session Ready",
                        subtitle = "Read-only questions inspect code safely; toggle Engineering Task to edit & verify",
                        badge = "READY",
                        badgeColor = HorusPalette.VerifiedGreen,
                    ) {
                        QuickPromptRow(
                            prompts = listOf(
                                "Summarize repo" to "In 3 concise bullet points, summarize the architecture and test layout of this repository. Do not modify files.",
                                "Inspect recent changes" to "What changed in the working tree and latest commit? Do not modify files.",
                                "Check sprint focus" to "Inspect AGILE/Backlog/roadmap.json and summarize the top priority story. Do not modify files.",
                            ),
                            onSelect = { draft = it },
                        )
                    }
                }
            }
            items(lines) { line ->
                when (line.who) {
                    TranscriptLine.Who.YOU -> {
                        Surface(
                            shape = RoundedCornerShape(12.dp),
                            color = HorusPalette.BgElevated,
                            border = BorderStroke(1.dp, HorusPalette.AccentCyan.copy(alpha = 0.4f)),
                            modifier = Modifier.fillMaxWidth(),
                        ) {
                            Column(Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                                Text("OPERATOR", fontSize = 10.sp, fontFamily = FontFamily.Monospace, color = HorusPalette.AccentCyan)
                                SelectionContainer {
                                    Text(line.text, fontSize = 13.5.sp, color = HorusPalette.TextPrimary)
                                }
                            }
                        }
                    }

                    TranscriptLine.Who.HORUS -> {
                        Surface(
                            shape = RoundedCornerShape(12.dp),
                            color = HorusPalette.BgCard,
                            border = BorderStroke(1.dp, HorusPalette.BorderSubtle),
                            modifier = Modifier.fillMaxWidth(),
                        ) {
                            Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                                Row(verticalAlignment = Alignment.CenterVertically) {
                                    StatusBadge("HORUS", HorusPalette.VerifiedGreen)
                                    Spacer(Modifier.weight(1f))
                                    TextButton(onClick = { copyToClipboard(context, "HORUS Session", line.text) }) {
                                        Text("Copy", fontSize = 11.sp)
                                    }
                                    if (!line.text.startsWith("[Stopped without a final answer")) {
                                        TextButton(onClick = {
                                            onPromoteSeed(
                                                MissionDraftSeed(
                                                    title = line.text.lineSequence().firstOrNull()?.take(64).orEmpty(),
                                                    objective = line.text,
                                                    originSessionId = sessionId,
                                                    repo = sessionMeta?.str("workspace_path").orEmpty(),
                                                )
                                            )
                                        }) { Text("→Mission", fontSize = 11.sp) }
                                    }
                                }
                                FormattedAiMessage(line.text)
                            }
                        }
                    }

                    TranscriptLine.Who.TOOL -> {
                        Surface(
                            shape = RoundedCornerShape(8.dp),
                            color = HorusPalette.BgCode,
                            border = BorderStroke(1.dp, HorusPalette.BorderSubtle),
                            modifier = Modifier.fillMaxWidth(),
                        ) {
                            Text(
                                text = line.text,
                                color = HorusPalette.TextSecondary,
                                fontFamily = FontFamily.Monospace,
                                fontSize = 11.5.sp,
                                modifier = Modifier.padding(horizontal = 10.dp, vertical = 6.dp),
                            )
                        }
                    }

                    TranscriptLine.Who.VERIFY -> {
                        Surface(
                            shape = RoundedCornerShape(10.dp),
                            color = noticeColor(line.tone).copy(alpha = 0.12f),
                            border = BorderStroke(1.dp, noticeColor(line.tone).copy(alpha = 0.45f)),
                            modifier = Modifier.fillMaxWidth(),
                        ) {
                            Text(line.text, color = noticeColor(line.tone), fontSize = 12.5.sp, modifier = Modifier.padding(10.dp))
                        }
                    }

                    TranscriptLine.Who.ERROR -> {
                        Surface(
                            shape = RoundedCornerShape(10.dp),
                            color = HorusPalette.ErrorRose.copy(alpha = 0.12f),
                            border = BorderStroke(1.dp, HorusPalette.ErrorRose.copy(alpha = 0.45f)),
                            modifier = Modifier.fillMaxWidth(),
                        ) {
                            Column(Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                                Text(line.text, color = HorusPalette.ErrorRose, fontSize = 12.5.sp)
                                val meta = listOfNotNull(
                                    line.code.ifBlank { null },
                                    if (line.repeats > 1) "×${line.repeats}" else null,
                                ).joinToString(" · ")
                                if (meta.isNotEmpty()) {
                                    Text(meta, color = HorusPalette.TextMuted, fontSize = 10.5.sp, fontFamily = FontFamily.Monospace)
                                }
                            }
                        }
                    }

                    TranscriptLine.Who.NOTE -> {
                        Text(
                            text = if (line.repeats > 1) "${line.text} ×${line.repeats}" else line.text,
                            color = HorusPalette.TextMuted,
                            fontSize = 12.sp,
                            modifier = Modifier.padding(horizontal = 4.dp),
                        )
                    }
                }
            }
            if (liveText.isNotEmpty()) {
                item {
                    Surface(
                        shape = RoundedCornerShape(12.dp),
                        color = HorusPalette.BgCard,
                        border = BorderStroke(1.dp, HorusPalette.AccentCyan),
                        modifier = Modifier.fillMaxWidth(),
                    ) {
                        Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                            StatusBadge("STREAMING LIVE…", HorusPalette.AccentCyan, showDot = true)
                            FormattedAiMessage(liveText)
                        }
                    }
                }
            }
        }

        if (running) LinearProgressIndicator(Modifier.fillMaxWidth())
        linkNotice?.let { NoticeLine(it) }
        statusBanner?.let { NoticeLine(it) }

        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            FilterChip(
                selected = engineeringTaskMode,
                onClick = { engineeringTaskMode = !engineeringTaskMode },
                label = { Text(MissionsChatModel.modeLabel(engineeringTaskMode)) },
            )
            Spacer(Modifier.weight(1f))
            if (running) {
                OutlinedButton(onClick = {
                    scope.launch {
                        withContext(Dispatchers.IO) { runCatching { coordinator.requireSdk().cancel(sessionId) } }
                    }
                }) { Text("Stop") }
            }
        }

        Row(verticalAlignment = Alignment.Bottom, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedTextField(
                value = draft,
                onValueChange = { draft = it },
                placeholder = { Text(if (engineeringTaskMode) "Specify code change & verification…" else "Ask about code or type /checkpoint…") },
                maxLines = 5,
                modifier = Modifier.weight(1f),
            )
            Button(
                enabled = draft.isNotBlank() && !running,
                onClick = {
                    val sent = draft.trim()
                    draft = ""
                    scope.launch {
                        withContext(Dispatchers.IO) {
                            runCatching {
                                coordinator.requireSdk().sendMessage(sessionId, sent, task = engineeringTaskMode)
                                statusBanner = null
                                onRefreshSessions()
                            }.onFailure { err ->
                                draft = sent
                                statusBanner = actionFailedNotice(err)
                            }
                        }
                    }
                },
            ) { Text("Send") }
        }
    }

    diffModalText?.let { text ->
        AlertDialog(
            onDismissRequest = { diffModalText = null },
            confirmButton = { TextButton(onClick = { diffModalText = null }) { Text("Close") } },
            title = { Text("Repository Diff") },
            text = {
                Text(
                    text = text,
                    fontFamily = FontFamily.Monospace,
                    fontSize = 11.sp,
                    softWrap = false,
                    modifier = Modifier.verticalScroll(rememberScrollState()).horizontalScroll(rememberScrollState()),
                )
            },
        )
    }
}

@Composable
private fun MissionsListPane(
    coordinator: HorusWorkstationCoordinator,
    missions: List<JsonObject>,
    offlineDrafts: List<org.osiris.android.sdk.OfflineMissionDraft>,
    onSyncOffline: () -> Unit,
    onOpenSession: (String) -> Unit,
    onCreateMission: () -> Unit,
    onRefreshMissions: () -> Unit,
) {
    val scope = rememberCoroutineScope()
    var filter by rememberSaveable { mutableStateOf("all") }
    var actionFeedback by remember { mutableStateOf<String?>(null) }

    val filtered = remember(missions, filter) {
        when (filter) {
            "active" -> missions.filter { it.str("status") in setOf("queued", "claimed", "running", "paused") }
            "done" -> missions.filter { it.str("status") == "completed" }
            else -> missions
        }
    }

    fun triggerMissionAction(missionId: String, action: String) {
        scope.launch {
            withContext(Dispatchers.IO) {
                runCatching {
                    val res = coordinator.requireSdk().missionAction(missionId, action)
                    val newSid = res.str("session_id")
                    actionFeedback = "Mission $missionId → ${res.str("status").uppercase()}"
                    onRefreshMissions()
                    if (action == "execute" && newSid.isNotBlank()) {
                        withContext(Dispatchers.Main) { onOpenSession(newSid) }
                    }
                }.onFailure { actionFeedback = it.message }
            }
        }
    }

    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        if (offlineDrafts.isNotEmpty()) {
            item {
                SectionCard(
                    title = "Queued Offline Mission Drafts",
                    subtitle = "Preserved locally while disconnected • Replays idempotently",
                    badge = "${offlineDrafts.size} queued",
                    badgeColor = HorusPalette.WarningAmber,
                    trailing = { Button(onClick = onSyncOffline) { Text("Sync Now") } },
                ) {
                    for (d in offlineDrafts) {
                        Text("• ${d.title} (${d.kind})", fontSize = 12.5.sp)
                    }
                }
            }
        }
        item {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                FilterChip(selected = filter == "all", onClick = { filter = "all" }, label = { Text("All (${missions.size})") })
                FilterChip(selected = filter == "active", onClick = { filter = "active" }, label = { Text("Active") })
                FilterChip(selected = filter == "done", onClick = { filter = "done" }, label = { Text("Completed") })
                Spacer(Modifier.weight(1f))
                Button(onClick = onCreateMission) { Text("+ New Mission") }
            }
            actionFeedback?.let { Text(it, color = HorusPalette.AccentCyan, fontSize = 12.sp) }
        }
        if (filtered.isEmpty()) {
            item {
                SectionCard(
                    title = "No Matching Missions",
                    subtitle = "Promote any Intelligence conclusion, Brief story, or NEXUS selection",
                ) {
                    Text("Persistent missions track requirements, assigned HORUS specialists, execution sessions, and EQD verification receipts.", fontSize = 13.sp, color = HorusPalette.TextSecondary)
                }
            }
        }
        items(filtered) { m ->
            val mid = m.str("mission_id").ifBlank { m.str("task_id") }
            val status = m.str("status", "queued")
            val disp = m.str("display_status").ifBlank { status.uppercase() }
            val activelyRunning = m.bool("actively_running")
            val sid = m.str("execution_session_id").ifBlank { m.str("origin_session_id") }
            val latestOutput = m.str("latest_output")
            val badgeCol = when (disp) {
                "VERIFIED" -> HorusPalette.VerifiedGreen
                "COMPLETED" -> HorusPalette.AccentCyan
                "RUNNING" -> if (activelyRunning) HorusPalette.AccentCyan else HorusPalette.WarningAmber
                "FAILED" -> HorusPalette.ErrorRose
                else -> HorusPalette.WarningAmber
            }
            SectionCard(
                title = m.str("title").ifBlank { mid },
                subtitle = "$mid • ${m.str("project_slug", "horus")} • Kind: ${m.str("kind", "engineering")}",
                badge = disp,
                badgeColor = badgeCol,
            ) {
                Text(m.str("objective"), fontSize = 13.sp, maxLines = 4, overflow = TextOverflow.Ellipsis, color = HorusPalette.TextSecondary)
                val assigned = m.str("assigned_agent_id")
                if (assigned.isNotBlank() && assigned != "null") {
                    Text("Assigned specialist: $assigned", fontSize = 11.5.sp, fontFamily = FontFamily.Monospace, color = HorusPalette.ResearchViolet)
                }
                if (latestOutput.isNotBlank()) {
                    Surface(
                        shape = RoundedCornerShape(10.dp),
                        color = HorusPalette.BgCode,
                        border = BorderStroke(1.dp, HorusPalette.BorderSubtle),
                        modifier = Modifier.fillMaxWidth(),
                    ) {
                        Column(Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                            Text("LATEST SESSION OUTPUT", fontSize = 10.sp, fontFamily = FontFamily.Monospace, color = HorusPalette.AccentCyan)
                            Text(latestOutput, fontSize = 12.sp, maxLines = 4, overflow = TextOverflow.Ellipsis, color = HorusPalette.TextPrimary)
                        }
                    }
                }
                val criteria = m.strList("acceptance_criteria")
                if (criteria.isNotEmpty()) {
                    Text("EQD gates: ${criteria.joinToString(" • ")}", fontSize = 11.5.sp, color = HorusPalette.TextMuted, maxLines = 2)
                }
                Row(
                    modifier = Modifier.horizontalScroll(rememberScrollState()),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    Button(
                        enabled = !activelyRunning,
                        onClick = { triggerMissionAction(mid, "execute") },
                    ) {
                        Text(if (status == "queued") "▶ Execute" else "↻ Re-run", fontSize = 12.sp)
                    }
                    if (sid.isNotBlank()) {
                        OutlinedButton(onClick = { onOpenSession(sid) }) {
                            Text("Inspect Session", fontSize = 12.sp)
                        }
                    }
                    if (status != "completed") {
                        TextButton(onClick = { triggerMissionAction(mid, "complete") }) {
                            Text("✓ Mark Done", fontSize = 12.sp)
                        }
                    }
                    TextButton(onClick = { triggerMissionAction(mid, "archive") }) {
                        Text("Archive", fontSize = 12.sp, color = HorusPalette.TextMuted)
                    }
                }
            }
        }
    }
}

@Composable
private fun RepoInspectorPane(
    coordinator: HorusWorkstationCoordinator,
    repos: List<String>,
    initialRepo: String,
    onPromoteSeed: (MissionDraftSeed) -> Unit,
) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var activeRepo by rememberSaveable { mutableStateOf(initialRepo.ifBlank { repos.firstOrNull().orEmpty() }) }
    var currentDir by rememberSaveable { mutableStateOf("") }
    var entries by remember { mutableStateOf(listOf<JsonObject>()) }
    var fileView by remember { mutableStateOf<JsonObject?>(null) }
    var error by remember { mutableStateOf<String?>(null) }

    LaunchedEffect(activeRepo, currentDir) {
        if (activeRepo.isBlank() && repos.isNotEmpty()) activeRepo = repos.first()
        withContext(Dispatchers.IO) {
            runCatching {
                val res = coordinator.requireSdk().repoTree(repo = activeRepo, dir = currentDir)
                entries = res.arr("entries")
                error = null
            }.onFailure { error = it.message }
        }
    }

    Column(Modifier.fillMaxSize(), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        if (repos.size > 1) {
            Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                for (r in repos) {
                    FilterChip(
                        selected = r == activeRepo,
                        onClick = { activeRepo = r; currentDir = ""; fileView = null },
                        label = { Text(r.substringAfterLast('/')) },
                    )
                }
            }
        }
        Surface(
            shape = RoundedCornerShape(10.dp),
            color = HorusPalette.BgCard,
            border = BorderStroke(1.dp, HorusPalette.BorderSubtle),
        ) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                modifier = Modifier.fillMaxWidth().padding(horizontal = 10.dp, vertical = 4.dp),
            ) {
                Text(
                    text = "${activeRepo.substringAfterLast('/')}/${currentDir}",
                    fontFamily = FontFamily.Monospace,
                    fontSize = 12.5.sp,
                    color = HorusPalette.AccentCyan,
                    modifier = Modifier.weight(1f),
                )
                if (currentDir.isNotEmpty() || fileView != null) {
                    TextButton(onClick = {
                        if (fileView != null) {
                            fileView = null
                        } else {
                            currentDir = currentDir.substringBeforeLast('/', "")
                        }
                    }) { Text("↑ Up") }
                }
            }
        }
        error?.let { Text(it, color = MaterialTheme.colorScheme.error, fontSize = 12.sp) }

        val opened = fileView
        if (opened != null) {
            SectionCard(
                title = opened.str("path"),
                subtitle = "${opened.int("total_lines")} lines • SHA-256: ${opened.str("sha256").take(12)}",
                badge = if (opened.bool("truncated")) "TRUNCATED" else "SOURCE",
                trailing = {
                    Row {
                        TextButton(onClick = { copyToClipboard(context, opened.str("path"), opened.str("content")) }) {
                            Text("Copy")
                        }
                        TextButton(onClick = {
                            onPromoteSeed(
                                MissionDraftSeed(
                                    title = "Review ${opened.str("path").substringAfterLast('/')}",
                                    objective = "Inspect and audit ${opened.str("path")} in ${activeRepo.substringAfterLast('/')}.",
                                    repo = activeRepo,
                                    kind = "research",
                                )
                            )
                        }) { Text("→Mission") }
                    }
                },
            ) {
                Surface(
                    shape = RoundedCornerShape(10.dp),
                    color = HorusPalette.BgCode,
                    modifier = Modifier.fillMaxSize(),
                ) {
                    SelectionContainer {
                        Text(
                            text = opened.str("content"),
                            fontFamily = FontFamily.Monospace,
                            fontSize = 11.5.sp,
                            softWrap = false,
                            color = HorusPalette.TextPrimary,
                            modifier = Modifier
                                .fillMaxSize()
                                .padding(10.dp)
                                .verticalScroll(rememberScrollState())
                                .horizontalScroll(rememberScrollState()),
                        )
                    }
                }
            }
        } else {
            LazyColumn(Modifier.fillMaxSize(), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                items(entries) { entry ->
                    val name = entry.str("name")
                    val path = entry.str("path")
                    val isDir = entry.str("kind") == "dir"
                    Surface(
                        shape = RoundedCornerShape(10.dp),
                        color = HorusPalette.BgCard,
                        border = BorderStroke(1.dp, HorusPalette.BorderSubtle),
                        modifier = Modifier.fillMaxWidth().clickable {
                            if (isDir) {
                                currentDir = path
                            } else {
                                scope.launch {
                                    withContext(Dispatchers.IO) {
                                        runCatching {
                                            fileView = coordinator.requireSdk().repoFile(repo = activeRepo, path = path)
                                        }.onFailure { error = it.message }
                                    }
                                }
                            }
                        },
                    ) {
                        Row(
                            verticalAlignment = Alignment.CenterVertically,
                            modifier = Modifier.padding(horizontal = 12.dp, vertical = 10.dp),
                        ) {
                            Text(
                                text = if (isDir) "📁 $name/" else "📄 $name",
                                fontFamily = FontFamily.Monospace,
                                fontSize = 13.sp,
                                color = if (isDir) HorusPalette.AccentCyan else HorusPalette.TextPrimary,
                                modifier = Modifier.weight(1f),
                            )
                            if (!isDir) {
                                Text("${entry.int("size_bytes")} B", fontSize = 11.sp, fontFamily = FontFamily.Monospace, color = HorusPalette.TextMuted)
                            }
                        }
                    }
                }
            }
        }
    }
}

/**
 * Phase F: Research Mode.
 * DNA-Lang circuit editor, OpenQASM 3 compilation, Qiskit-Aer simulation (`CLASSICAL_SIMULATION`),
 * visual shot-distribution histograms, deterministic replay verification, and local AI analysis.
 */
@Composable
fun ResearchScreen(
    coordinator: HorusWorkstationCoordinator,
    incomingDraft: String,
    onConsumeIncomingDraft: () -> Unit,
    onPromoteSeed: (MissionDraftSeed) -> Unit,
) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var preset by rememberSaveable { mutableStateOf("bell") }
    var customDna by rememberSaveable { mutableStateOf("") }
    var hypothesis by rememberSaveable { mutableStateOf("Bell state yields ~50/50 |00> and |11> parity under ideal Aer simulation") }
    var shotsRaw by rememberSaveable { mutableStateOf("1000") }
    var seedRaw by rememberSaveable { mutableStateOf("7") }
    var availablePresets by remember { mutableStateOf(listOf("bell", "ghz")) }
    var compiledResult by remember { mutableStateOf<JsonObject?>(null) }
    var simResult by remember { mutableStateOf<JsonObject?>(null) }
    var aiAnalysis by remember { mutableStateOf<String?>(null) }
    var analyzingAi by remember { mutableStateOf(false) }
    var recentExperiments by remember { mutableStateOf(listOf<JsonObject>()) }
    var recentCaptures by remember { mutableStateOf(listOf<JsonObject>()) }
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    var reloadTick by remember { mutableIntStateOf(0) }

    fun compileTextToDna(rawPrompt: String) {
        if (rawPrompt.isBlank()) return
        busy = true
        error = null
        scope.launch {
            withContext(Dispatchers.IO) {
                runCatching {
                    val sdk = coordinator.sdkFor(WorkloadCapability.QUANTUM_SIMULATION).first
                    if (sdk != null) {
                        val cap = sdk.resolveCapture(
                            text = rawPrompt,
                            targetMode = "dna_circuit",
                            sourceSurface = "horus_android_lab",
                            simulate = false,
                            model = coordinator.prefs.primaryModel,
                        )
                        val dna = cap.str("source_dna")
                        if (dna.isNotBlank()) customDna = dna
                        val comp = cap.obj("compile")
                        if (comp.bool("ok")) compiledResult = comp
                        reloadTick++
                    } else {
                        customDna = org.osiris.android.sdk.HorusRuntimeSdk.offlineSynthesizeDna(rawPrompt)
                    }
                }.onFailure { error = it.message }
            }
            busy = false
        }
    }

    LaunchedEffect(incomingDraft) {
        if (incomingDraft.isNotBlank()) {
            val autoCompile = incomingDraft.startsWith("__COMPILE_DNA__:")
            val clean = incomingDraft.removePrefix("__COMPILE_DNA__:")
            if ("organism " in clean || "gene " in clean || "OPENQASM" in clean) {
                customDna = clean
            } else {
                hypothesis = clean
                if (autoCompile) compileTextToDna(clean)
            }
            onConsumeIncomingDraft()
        }
    }

    LaunchedEffect(reloadTick) {
        withContext(Dispatchers.IO) {
            runCatching {
                val sdk = coordinator.requireSdk(WorkloadCapability.QUANTUM_SIMULATION)
                val res = sdk.researchExperiments()
                recentExperiments = res.arr("experiments")
                val examples = res.strList("examples").filter { !it.startsWith("np0") }.take(10)
                availablePresets = (listOf("bell", "ghz") + examples).distinct()
                recentCaptures = runCatching { sdk.listCaptures(limit = 10).arr("captures") }.getOrDefault(emptyList())
            }
        }
    }

    LazyColumn(
        modifier = Modifier.fillMaxSize().padding(12.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        item(key = "quantum-agent-lab") {
            Button(
                modifier = Modifier.fillMaxWidth(),
                onClick = { QuantumLabActivity.open(context) },
            ) { Text("Open Quantum Agent Lab") }
        }
        item {
            SectionCard(
                title = "Scientific Research & DNA-Lang Quantum Lab",
                subtitle = "Sandboxed bwrap execution • Qiskit-Aer simulator (hardware: false)",
                badge = "CLASSICAL_SIMULATION",
                badgeColor = HorusPalette.ResearchViolet,
                accentBorder = HorusPalette.BorderAccent,
            ) {
                OutlinedTextField(
                    value = hypothesis,
                    onValueChange = { hypothesis = it },
                    label = { Text("Research hypothesis / natural-language circuit intent") },
                    maxLines = 3,
                    modifier = Modifier.fillMaxWidth(),
                )
                Row(
                    modifier = Modifier.horizontalScroll(rememberScrollState()),
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    androidx.compose.material3.FilledTonalButton(
                        enabled = !busy && hypothesis.isNotBlank(),
                        onClick = { compileTextToDna(hypothesis) },
                    ) {
                        Text("🧬 Compile Text → DNA", fontSize = 11.5.sp)
                    }
                    for (p in availablePresets) {
                        FilterChip(
                            selected = preset == p && customDna.isBlank(),
                            onClick = { preset = p; customDna = "" },
                            label = { Text(p, fontSize = 11.5.sp) },
                        )
                    }
                    TextButton(onClick = {
                        onPromoteSeed(
                            MissionDraftSeed(
                                title = "Research: ${hypothesis.take(52)}",
                                objective = "Investigate hypothesis: $hypothesis\nCircuit: ${customDna.ifBlank { preset }}",
                                kind = "research",
                            )
                        )
                    }) { Text("→Research Mission") }
                }
                if (recentCaptures.isNotEmpty()) {
                    Row(
                        modifier = Modifier.horizontalScroll(rememberScrollState()),
                        horizontalArrangement = Arrangement.spacedBy(6.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Text("Captures:", fontSize = 11.sp, color = HorusPalette.TextMuted, fontFamily = FontFamily.Monospace)
                        for (cap in recentCaptures.take(6)) {
                            val cid = cap.str("capture_id")
                            val cname = cap.str("circuit_name").ifBlank { cid.takeLast(8) }
                            FilterChip(
                                selected = false,
                                onClick = {
                                    val dna = cap.str("source_dna")
                                    if (dna.isNotBlank()) customDna = dna
                                    val st = cap.str("source_text")
                                    if (st.isNotBlank()) hypothesis = st
                                    val comp = cap.obj("compile")
                                    if (comp.bool("ok")) compiledResult = comp
                                },
                                label = { Text("📥 $cname", fontSize = 11.sp) },
                            )
                        }
                    }
                }
                OutlinedTextField(
                    value = customDna,
                    onValueChange = { customDna = it },
                    label = { Text("Optional custom dna::}{::lang source (leave empty for selected preset)") },
                    textStyle = androidx.compose.ui.text.TextStyle(fontFamily = FontFamily.Monospace, fontSize = 12.sp),
                    minLines = 3,
                    maxLines = 7,
                    modifier = Modifier.fillMaxWidth(),
                )
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    OutlinedTextField(
                        value = shotsRaw,
                        onValueChange = { shotsRaw = it.filter(Char::isDigit) },
                        label = { Text("Shots") },
                        singleLine = true,
                        modifier = Modifier.weight(1f),
                    )
                    OutlinedTextField(
                        value = seedRaw,
                        onValueChange = { seedRaw = it.filter(Char::isDigit) },
                        label = { Text("Seed") },
                        singleLine = true,
                        modifier = Modifier.weight(1f),
                    )
                }
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    OutlinedButton(
                        enabled = !busy,
                        onClick = {
                            busy = true
                            error = null
                            scope.launch {
                                withContext(Dispatchers.IO) {
                                    runCatching {
                                        val res = coordinator.requireSdk(WorkloadCapability.QUANTUM_SIMULATION)
                                            .compileDna(circuit = preset, sourceDna = customDna)
                                        if (!res.bool("ok", true)) {
                                            throw IllegalStateException(res.str("error", "DNA-Lang compile error"))
                                        }
                                        compiledResult = res
                                    }.onFailure { error = it.message }
                                }
                                busy = false
                            }
                        },
                    ) { Text("Compile QASM 3") }

                    Button(
                        enabled = !busy,
                        onClick = {
                            busy = true
                            error = null
                            aiAnalysis = null
                            val shots = shotsRaw.toIntOrNull()?.coerceIn(10, 20000) ?: 1000
                            val seed = seedRaw.toIntOrNull()
                            scope.launch {
                                withContext(Dispatchers.IO) {
                                    runCatching {
                                        simResult = coordinator.requireSdk(WorkloadCapability.QUANTUM_SIMULATION)
                                            .simulateDna(
                                                circuit = preset,
                                                sourceDna = customDna,
                                                shots = shots,
                                                seed = seed,
                                                question = hypothesis,
                                                hypothesis = hypothesis,
                                            )
                                        reloadTick++
                                    }.onFailure { error = it.message }
                                }
                                busy = false
                            }
                        },
                    ) { Text("▶ Simulate on Aer") }
                }
                if (busy) LinearProgressIndicator(Modifier.fillMaxWidth())
                error?.let { Text(it, color = MaterialTheme.colorScheme.error, fontSize = 12.sp) }
            }
        }

        compiledResult?.let { comp ->
            item {
                val qasm = comp.str("qasm3").ifBlank { comp.str("openqasm3") }
                SectionCard(
                    title = "Compiled OpenQASM 3 (${comp.str("name", preset)})",
                    subtitle = "${comp.int("qubits")} qubits • ${comp.int("gates")} gates • DNA-Lang ${comp.str("dnalang_version")}",
                    badge = "QASM 3.0",
                    trailing = {
                        TextButton(onClick = { copyToClipboard(context, "OpenQASM 3", qasm) }) { Text("Copy") }
                    },
                ) {
                    FormattedAiMessage("```qasm\n$qasm\n```")
                }
            }
        }

        simResult?.let { sim ->
            val record = sim.obj("record").takeIf { it.isNotEmpty() }
                ?: sim.obj("experiment").takeIf { it.isNotEmpty() }
                ?: sim
            val counts = record.obj("results").obj("counts").takeIf { it.isNotEmpty() }
                ?: record.obj("result").obj("counts").takeIf { it.isNotEmpty() }
                ?: sim.obj("counts")
            val expId = record.str("experiment_id").ifBlank { sim.str("experiment_id") }
            val envObj = record.obj("execution_environment").takeIf { it.isNotEmpty() } ?: record.obj("environment")
            val reproduced = sim["reproduced"] != null && sim.bool("reproduced", false)
            val totalShots = counts.entries.sumOf { (_, v) -> (v as? JsonPrimitive)?.intOrNull ?: 0 }.coerceAtLeast(1)

            item {
                SectionCard(
                    title = "Simulation Receipt • $expId",
                    subtitle = "Backend: ${envObj.str("simulator", envObj.str("backend", "aer_simulator"))} • $totalShots shots • Hardware: false",
                    badge = if (reproduced) "REPRODUCED ✓" else "SIMULATED",
                    badgeColor = HorusPalette.VerifiedGreen,
                    accentBorder = HorusPalette.VerifiedGreen.copy(alpha = 0.4f),
                ) {
                    val sortedCounts = counts.entries
                        .map { (k, v) -> k to ((v as? JsonPrimitive)?.intOrNull ?: 0) }
                        .sortedByDescending { it.second }

                    for ((bitstring, count) in sortedCounts) {
                        val frac = count.toFloat() / totalShots.toFloat()
                        val pct = "%.1f%%".format(frac * 100f)
                        Column(verticalArrangement = Arrangement.spacedBy(3.dp)) {
                            Row(verticalAlignment = Alignment.CenterVertically) {
                                Text(
                                    "|$bitstring⟩",
                                    fontFamily = FontFamily.Monospace,
                                    fontWeight = FontWeight.SemiBold,
                                    fontSize = 13.sp,
                                    color = HorusPalette.AccentCyan,
                                    modifier = Modifier.weight(1f),
                                )
                                Text(
                                    "$count shots ($pct)",
                                    fontFamily = FontFamily.Monospace,
                                    fontSize = 12.sp,
                                    color = HorusPalette.TextSecondary,
                                )
                            }
                            LinearProgressIndicator(
                                progress = { frac.coerceIn(0f, 1f) },
                                modifier = Modifier.fillMaxWidth().height(7.dp),
                                color = HorusPalette.AccentCyan,
                                trackColor = HorusPalette.BgCode,
                            )
                        }
                    }

                    val sha = record.obj("dataset_provenance").str("openqasm3_sha256")
                        .ifBlank { record.obj("artifact").str("qasm3_sha256") }
                    if (sha.isNotBlank()) {
                        Text("QASM3 SHA-256: $sha", fontSize = 10.5.sp, fontFamily = FontFamily.Monospace, color = HorusPalette.TextMuted)
                    }

                    Row(
                        modifier = Modifier.horizontalScroll(rememberScrollState()),
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        if (expId.isNotBlank()) {
                            OutlinedButton(
                                enabled = !busy,
                                onClick = {
                                    busy = true
                                    scope.launch {
                                        withContext(Dispatchers.IO) {
                                            runCatching {
                                                simResult = coordinator.requireSdk(WorkloadCapability.QUANTUM_SIMULATION)
                                                    .rerunExperiment(expId)
                                                reloadTick++
                                            }.onFailure { error = it.message }
                                        }
                                        busy = false
                                    }
                                },
                            ) { Text("↻ Deterministic Replay") }
                        }
                        Button(
                            enabled = !analyzingAi,
                            onClick = {
                                analyzingAi = true
                                val histSummary = sortedCounts.joinToString(", ") { "|${it.first}>=${it.second}" }
                                scope.launch {
                                    withContext(Dispatchers.IO) {
                                        runCatching {
                                            val res = coordinator.requireSdk(WorkloadCapability.LIGHTWEIGHT_TEXT_OR_CHAT)
                                                .infer(
                                                    prompt = "Hypothesis: $hypothesis\nCircuit: $preset\nTotal shots: $totalShots (CLASSICAL_SIMULATION, hardware=false)\nMeasured counts: $histSummary\n\nEvaluate in 3 concise bullets whether the measured counts support or refute the hypothesis, including shot conservation and statistical margin.",
                                                    systemPrompt = "You are a quantum simulation verification analyst. Use only the measured classical simulation counts provided; never claim physical QPU execution.",
                                                    model = coordinator.prefs.primaryModel,
                                                    maxTokens = 400,
                                                )
                                            aiAnalysis = res.str("text")
                                        }.onFailure { error = it.message }
                                    }
                                    analyzingAi = false
                                }
                            },
                        ) { Text(if (analyzingAi) "Analyzing…" else "✨ AI Interpret Histogram") }
                    }

                    if (analyzingAi) LinearProgressIndicator(Modifier.fillMaxWidth())
                    aiAnalysis?.let { analysisText ->
                        HorizontalDivider(color = HorusPalette.BorderSubtle)
                        StatusBadge("LOCAL AI STATISTICAL INTERPRETATION", HorusPalette.ResearchViolet)
                        FormattedAiMessage(analysisText)
                    }
                }
            }
        }

        if (recentExperiments.isNotEmpty()) {
            item {
                SectionCard(
                    title = "Saved Experiment Ledger (horus.experiment.v1)",
                    subtitle = "Reproducible evidence receipts shared with Quantum Agent Lab",
                    badge = "${recentExperiments.size} saved",
                ) {
                    for (e in recentExperiments.take(8)) {
                        val eid = e.str("experiment_id")
                        Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.fillMaxWidth()) {
                            Text(
                                "$eid • ${e.str("circuit")} (${e.int("shots")} shots)",
                                fontSize = 12.sp,
                                fontFamily = FontFamily.Monospace,
                                modifier = Modifier.weight(1f),
                            )
                            TextButton(onClick = {
                                scope.launch {
                                    withContext(Dispatchers.IO) {
                                        runCatching {
                                            val detail = coordinator.requireSdk(WorkloadCapability.QUANTUM_SIMULATION)
                                                .researchExperiments(eid)
                                            simResult = detail
                                            aiAnalysis = null
                                        }
                                    }
                                }
                            }) { Text("Inspect") }
                        }
                    }
                }
            }
        }
    }
}
