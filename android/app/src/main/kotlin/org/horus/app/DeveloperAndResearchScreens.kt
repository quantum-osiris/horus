package org.horus.app

import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.ListItem
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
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
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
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

private enum class DevPane { CONSOLE, MISSIONS, FILES }

/**
 * Phase F & G: Developer Mode.
 * Adaptive Fold 8 coding workbench supporting live HORUS sessions, 1-tap `/checkpoint` and `/resume`,
 * persistent missions, repository file navigation, code inspection, and unified diffs.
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
    var pane by rememberSaveable { mutableStateOf(DevPane.CONSOLE) }
    var sessionsPayload by remember { mutableStateOf<JsonObject?>(null) }
    var missionsPayload by remember { mutableStateOf<JsonObject?>(null) }
    var selectedSessionId by rememberSaveable { mutableStateOf<String?>(null) }
    var selectedRepo by rememberSaveable { mutableStateOf("") }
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
                        val firstId = s.arr("sessions").firstOrNull()?.str("session_id").orEmpty()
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
            delay(6_000)
        }
    }

    val repos = sessionsPayload?.strList("repos").orEmpty()
    val sessions = sessionsPayload?.arr("sessions").orEmpty()
    val missions = missionsPayload?.arr("missions").orEmpty()

    Column(Modifier.fillMaxSize().padding(horizontal = 10.dp, vertical = 6.dp)) {
        Row(
            modifier = Modifier.horizontalScroll(rememberScrollState()),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            FilterChip(selected = pane == DevPane.CONSOLE, onClick = { pane = DevPane.CONSOLE }, label = { Text("Sessions (${sessions.size})") })
            FilterChip(selected = pane == DevPane.MISSIONS, onClick = { pane = DevPane.MISSIONS }, label = { Text("Missions (${missions.size})") })
            FilterChip(selected = pane == DevPane.FILES, onClick = { pane = DevPane.FILES }, label = { Text("Repo Files") })
            TextButton(onClick = {
                onPromoteSeed(MissionDraftSeed(title = "Engineering Task", objective = "", repo = selectedRepo))
            }) { Text("+ Mission") }
        }
        problem?.let { Text(it, color = HorusPalette.WarningAmber, fontSize = 12.sp, modifier = Modifier.padding(vertical = 2.dp)) }

        when (pane) {
            DevPane.CONSOLE -> {
                BoxWithConstraints(Modifier.fillMaxSize()) {
                    val wide = maxWidth >= 600.dp
                    Row(Modifier.fillMaxSize()) {
                        if (wide || selectedSessionId == null) {
                            LazyColumn(
                                modifier = if (wide) Modifier.width(260.dp).fillMaxHeight().padding(end = 8.dp) else Modifier.fillMaxSize(),
                                verticalArrangement = Arrangement.spacedBy(6.dp),
                            ) {
                                items(repos) { repo ->
                                    OutlinedButton(
                                        modifier = Modifier.fillMaxWidth(),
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
                                        Text("+ Session in ${repo.substringAfterLast('/')}", fontSize = 12.sp)
                                    }
                                }
                                items(sessions) { s ->
                                    val sid = s.str("session_id")
                                    val active = sid == selectedSessionId
                                    val running = s["running"] != null && s.str("running").isNotBlank() && s.str("running") != "null"
                                    val stateLabel = if (running) "WORKING…" else s.str("acceptance_state", "IDLE")
                                    ListItem(
                                        headlineContent = {
                                            Text(
                                                s.str("last_objective").ifBlank { "Interactive session" },
                                                maxLines = 2,
                                                fontWeight = if (active) FontWeight.Bold else FontWeight.Normal,
                                            )
                                        },
                                        supportingContent = {
                                            Text("${s.str("workspace_path").substringAfterLast('/')} • $stateLabel", fontSize = 11.5.sp)
                                        },
                                        modifier = Modifier.clickable {
                                            selectedSessionId = sid
                                            selectedRepo = s.str("workspace_path")
                                            onActiveSessionChanged(sid)
                                        },
                                    )
                                }
                            }
                        }
                        val activeId = selectedSessionId
                        if (activeId != null) {
                            val meta = sessions.firstOrNull { it.str("session_id") == activeId }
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

            DevPane.MISSIONS -> {
                MissionsListPane(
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
                        pane = DevPane.CONSOLE
                    },
                    onCreateMission = {
                        onPromoteSeed(MissionDraftSeed(title = "", objective = "", repo = selectedRepo))
                    },
                )
            }

            DevPane.FILES -> {
                RepoInspectorPane(
                    coordinator = coordinator,
                    repos = repos,
                    initialRepo = selectedRepo,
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
    val lines = remember { mutableStateListOf<TranscriptLine>() }
    var liveText by remember { mutableStateOf("") }
    var running by remember { mutableStateOf(false) }
    var draft by rememberSaveable(sessionId) { mutableStateOf("") }
    var engineeringTaskMode by rememberSaveable { mutableStateOf(false) }
    var diffModalText by remember { mutableStateOf<String?>(null) }
    var statusBanner by remember { mutableStateOf<String?>(null) }
    val listState = rememberLazyListState()
    val scope = rememberCoroutineScope()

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
                lines.addAll(newLines)
                after = reply.int("after", after)
                liveText = reply.str("live_text")
                running = reply["running"] != null && reply.str("running") != "null" && reply.obj("running").isNotEmpty()
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                statusBanner = e.message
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

    Column(Modifier.fillMaxSize().imePadding()) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            if (showBackButton) {
                TextButton(onClick = onBack) { Text("← Sessions") }
            }
            Text(
                text = sessionMeta?.str("workspace_path")?.substringAfterLast('/')?.ifBlank { sessionId } ?: sessionId,
                fontWeight = FontWeight.SemiBold,
                fontSize = 13.5.sp,
                modifier = Modifier.weight(1f),
            )
            TextButton(onClick = {
                scope.launch {
                    withContext(Dispatchers.IO) {
                        runCatching {
                            coordinator.requireSdk().checkpoint(sessionId)
                            statusBanner = "Workspace checkpoint accepted."
                            onRefreshSessions()
                        }.onFailure { statusBanner = it.message }
                    }
                }
            }) { Text("Checkpoint") }
            if (isInterrupted) {
                Button(onClick = {
                    scope.launch {
                        withContext(Dispatchers.IO) {
                            runCatching {
                                coordinator.requireSdk().resume(sessionId, acceptCurrentFiles = true)
                                statusBanner = "Resumed interrupted work."
                                onRefreshSessions()
                            }.onFailure { statusBanner = it.message }
                        }
                    }
                }) { Text("Resume") }
            }
        }

        if (needsCheckpoint) {
            SectionCard(
                title = "Workspace Changed Outside Session",
                subtitle = "Accept current repository files to unblock source edits",
                badge = "DRIFT",
                badgeColor = HorusPalette.WarningAmber,
            ) {
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Button(onClick = {
                        scope.launch {
                            withContext(Dispatchers.IO) {
                                runCatching {
                                    coordinator.requireSdk().checkpoint(sessionId, label = "accept_outside_edits")
                                    statusBanner = "Checkpoint recorded — session unblocked."
                                    onRefreshSessions()
                                }.onFailure { statusBanner = it.message }
                            }
                        }
                    }) { Text("Accept Current Files (/checkpoint)") }
                }
            }
        }

        SelectionContainer(Modifier.weight(1f)) {
            LazyColumn(state = listState, verticalArrangement = Arrangement.spacedBy(6.dp)) {
                items(lines) { line ->
                    val color = when (line.who) {
                        TranscriptLine.Who.YOU -> HorusPalette.AccentCyan
                        TranscriptLine.Who.VERIFY -> HorusPalette.VerifiedGreen
                        TranscriptLine.Who.ERROR -> HorusPalette.ErrorRose
                        TranscriptLine.Who.TOOL, TranscriptLine.Who.NOTE -> HorusPalette.TextMuted
                        TranscriptLine.Who.HORUS -> HorusPalette.TextPrimary
                    }
                    Text(
                        text = line.text,
                        color = color,
                        fontFamily = if (line.who == TranscriptLine.Who.TOOL) FontFamily.Monospace else FontFamily.Default,
                        fontSize = if (line.who == TranscriptLine.Who.TOOL) 12.sp else 14.5.sp,
                        modifier = Modifier.fillMaxWidth().padding(vertical = 2.dp),
                    )
                }
                if (liveText.isNotEmpty()) {
                    item {
                        Text(liveText, color = HorusPalette.TextPrimary, fontSize = 14.5.sp)
                    }
                }
            }
        }

        if (running) LinearProgressIndicator(Modifier.fillMaxWidth())
        statusBanner?.let { Text(it, color = HorusPalette.AccentCyan, fontSize = 11.5.sp) }

        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            FilterChip(
                selected = engineeringTaskMode,
                onClick = { engineeringTaskMode = !engineeringTaskMode },
                label = { Text(if (engineeringTaskMode) "Engineering Task" else "Chat") },
            )
            TextButton(onClick = {
                val latestText = draft.ifBlank { lines.lastOrNull()?.text.orEmpty() }
                onPromoteSeed(
                    MissionDraftSeed(
                        title = latestText.lineSequence().firstOrNull()?.take(64).orEmpty(),
                        objective = latestText,
                        originSessionId = sessionId,
                        repo = sessionMeta?.str("workspace_path").orEmpty(),
                    )
                )
            }) { Text("→Mission") }
            Spacer(Modifier.weight(1f))
            TextButton(onClick = {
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
                        }.onFailure { statusBanner = it.message }
                    }
                }
            }) { Text("Changes") }
            if (running) {
                TextButton(onClick = {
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
                placeholder = { Text("Instruct HORUS or type /checkpoint…") },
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
                            }.onFailure { err ->
                                draft = sent
                                statusBanner = err.message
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
    missions: List<JsonObject>,
    offlineDrafts: List<org.osiris.android.sdk.OfflineMissionDraft>,
    onSyncOffline: () -> Unit,
    onOpenSession: (String) -> Unit,
    onCreateMission: () -> Unit,
) {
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
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text("Persistent HORUS Missions", fontWeight = FontWeight.SemiBold, modifier = Modifier.weight(1f))
                Button(onClick = onCreateMission) { Text("+ Promote Objective") }
            }
        }
        if (missions.isEmpty()) {
            item {
                Text("No missions created yet. Promote any conversation, brief story, or keyboard selection.", color = HorusPalette.TextMuted)
            }
        }
        items(missions) { m ->
            val mid = m.str("mission_id").ifBlank { m.str("task_id") }
            val status = m.str("status", "queued")
            val sid = m.str("execution_session_id").ifBlank { m.str("origin_session_id") }
            SectionCard(
                title = m.str("title").ifBlank { mid },
                subtitle = "$mid • Surface: ${m.str("source_surface", "horus")} • Kind: ${m.str("kind", "engineering")}",
                badge = status.uppercase(),
                badgeColor = if (status in setOf("completed", "verified", "done")) HorusPalette.VerifiedGreen else HorusPalette.AccentCyan,
            ) {
                Text(m.str("objective"), fontSize = 13.sp, maxLines = 4)
                val criteria = m.strList("acceptance_criteria")
                if (criteria.isNotEmpty()) {
                    Text("EQD gates: ${criteria.joinToString(" • ")}", fontSize = 11.5.sp, color = HorusPalette.TextMuted)
                }
                if (sid.isNotBlank()) {
                    TextButton(onClick = { onOpenSession(sid) }) { Text("Inspect Session ($sid)") }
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
) {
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
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(
                text = "/${currentDir}",
                fontFamily = FontFamily.Monospace,
                fontSize = 12.5.sp,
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
        error?.let { Text(it, color = MaterialTheme.colorScheme.error, fontSize = 12.sp) }

        val opened = fileView
        if (opened != null) {
            SectionCard(
                title = opened.str("path"),
                subtitle = "${opened.int("total_lines")} lines • SHA-256: ${opened.str("sha256").take(12)}",
                badge = if (opened.bool("truncated")) "TRUNCATED" else "SOURCE",
            ) {
                SelectionContainer {
                    Text(
                        text = opened.str("content"),
                        fontFamily = FontFamily.Monospace,
                        fontSize = 11.5.sp,
                        softWrap = false,
                        modifier = Modifier
                            .fillMaxSize()
                            .verticalScroll(rememberScrollState())
                            .horizontalScroll(rememberScrollState()),
                    )
                }
            }
        } else {
            LazyColumn(Modifier.fillMaxSize()) {
                items(entries) { entry ->
                    val name = entry.str("name")
                    val path = entry.str("path")
                    val isDir = entry.str("kind") == "dir"
                    ListItem(
                        headlineContent = {
                            Text(if (isDir) "📁 $name/" else "📄 $name", fontFamily = FontFamily.Monospace, fontSize = 13.sp)
                        },
                        supportingContent = if (!isDir) {
                            { Text("${entry.int("size_bytes")} bytes", fontSize = 11.sp) }
                        } else null,
                        modifier = Modifier.clickable {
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
                    )
                    HorizontalDivider(color = HorusPalette.BorderSubtle)
                }
            }
        }
    }
}

/**
 * Phase F: Research Mode.
 * DNA-Lang circuit editor, OpenQASM 3 compilation, Qiskit-Aer simulation (`CLASSICAL_SIMULATION`),
 * deterministic replay verification, and saved experiment receipts (`horus.experiment.v1`).
 */
@Composable
fun ResearchScreen(
    coordinator: HorusWorkstationCoordinator,
    incomingDraft: String,
    onConsumeIncomingDraft: () -> Unit,
    onPromoteSeed: (MissionDraftSeed) -> Unit,
) {
    val scope = rememberCoroutineScope()
    var preset by rememberSaveable { mutableStateOf("bell") }
    var customDna by rememberSaveable { mutableStateOf("") }
    var hypothesis by rememberSaveable { mutableStateOf("Bell state yields ~50/50 |00> and |11> parity under ideal Aer simulation") }
    var shotsRaw by rememberSaveable { mutableStateOf("1000") }
    var seedRaw by rememberSaveable { mutableStateOf("7") }
    var compiledResult by remember { mutableStateOf<JsonObject?>(null) }
    var simResult by remember { mutableStateOf<JsonObject?>(null) }
    var recentExperiments by remember { mutableStateOf(listOf<JsonObject>()) }
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    var reloadTick by remember { mutableIntStateOf(0) }

    LaunchedEffect(incomingDraft) {
        if (incomingDraft.isNotBlank()) {
            if ("organism " in incomingDraft || "gene " in incomingDraft || "OPENQASM" in incomingDraft) {
                customDna = incomingDraft
            } else {
                hypothesis = incomingDraft
            }
            onConsumeIncomingDraft()
        }
    }

    LaunchedEffect(reloadTick) {
        withContext(Dispatchers.IO) {
            runCatching {
                val res = coordinator.requireSdk(WorkloadCapability.QUANTUM_SIMULATION).researchExperiments()
                recentExperiments = res.arr("experiments")
            }
        }
    }

    LazyColumn(
        modifier = Modifier.fillMaxSize().padding(12.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        item {
            SectionCard(
                title = "Scientific Research & DNA-Lang Quantum Lab",
                subtitle = "Sandboxed bwrap execution • Qiskit-Aer simulator (hardware: false)",
                badge = "CLASSICAL_SIMULATION",
                badgeColor = HorusPalette.ResearchViolet,
            ) {
                OutlinedTextField(
                    value = hypothesis,
                    onValueChange = { hypothesis = it },
                    label = { Text("Research hypothesis / experimental question") },
                    maxLines = 3,
                    modifier = Modifier.fillMaxWidth(),
                )
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    FilterChip(selected = preset == "bell" && customDna.isBlank(), onClick = { preset = "bell"; customDna = "" }, label = { Text("Bell Pair") })
                    FilterChip(selected = preset == "ghz" && customDna.isBlank(), onClick = { preset = "ghz"; customDna = "" }, label = { Text("3-Qubit GHZ") })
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
                OutlinedTextField(
                    value = customDna,
                    onValueChange = { customDna = it },
                    label = { Text("Optional custom dna::}{::lang circuit source (leave empty for preset)") },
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
                                        compiledResult = coordinator.requireSdk(WorkloadCapability.QUANTUM_SIMULATION)
                                            .compileDna(circuit = preset, sourceDna = customDna)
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
                    ) { Text("Simulate on Aer") }
                }
                if (busy) LinearProgressIndicator(Modifier.fillMaxWidth())
                error?.let { Text(it, color = MaterialTheme.colorScheme.error, fontSize = 12.sp) }
            }
        }

        compiledResult?.let { comp ->
            item {
                SectionCard(
                    title = "Compiled OpenQASM 3 (${comp.str("name", preset)})",
                    subtitle = "${comp.int("qubits")} qubits • ${comp.int("gates")} gates • DNA-Lang ${comp.str("dnalang_version")}",
                    badge = "QASM 3.0",
                ) {
                    SelectionContainer {
                        Text(comp.str("qasm3"), fontFamily = FontFamily.Monospace, fontSize = 12.sp)
                    }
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
            item {
                SectionCard(
                    title = "Simulation Receipt • $expId",
                    subtitle = "Backend: ${envObj.str("simulator", envObj.str("backend", "aer_simulator"))} • Hardware: false",
                    badge = "VERIFIED",
                    badgeColor = HorusPalette.VerifiedGreen,
                    trailing = {
                        if (expId.isNotBlank()) {
                            TextButton(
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
                            ) { Text("Replay") }
                        }
                    },
                ) {
                    for ((bitstring, rawVal) in counts.entries) {
                        val c = (rawVal as? JsonPrimitive)?.intOrNull ?: 0
                        Text(
                            "|$bitstring⟩ : $c",
                            fontFamily = FontFamily.Monospace,
                            fontSize = 13.sp,
                            color = HorusPalette.AccentCyan,
                        )
                    }
                    val sha = record.obj("dataset_provenance").str("openqasm3_sha256")
                        .ifBlank { record.obj("artifact").str("qasm3_sha256") }
                    if (sha.isNotBlank()) {
                        Text("QASM3 SHA-256: $sha", fontSize = 11.sp, fontFamily = FontFamily.Monospace, color = HorusPalette.TextMuted)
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
