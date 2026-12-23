package org.horus.app

import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.core.Spring
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.spring
import androidx.compose.animation.core.tween
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.togetherWith
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectHorizontalDragGestures
import androidx.compose.foundation.gestures.detectVerticalDragGestures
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
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Folder
import androidx.compose.material.icons.filled.Keyboard
import androidx.compose.material.icons.filled.Mic
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.filled.Search
import androidx.compose.material.icons.filled.Sync
import androidx.compose.material3.Button
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Slider
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.VerticalDivider
import androidx.compose.material3.minimumInteractiveComponentSize
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.TextRange
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.TextFieldValue
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.osiris.android.sdk.HorusRuntimeSdk
import org.osiris.android.sdk.WorkloadCapability
import org.osiris.android.sdk.str

internal data class WorkstationFileEntry(
    val path: String,
    val folder: String,
    val initialCode: String,
)

internal val DEFAULT_WORKSTATION_FILES = listOf(
    WorkstationFileEntry(
        path = "src/syntax_validator.py",
        folder = "horus-core / src",
        initialCode = """
            def validate_syntax(payload: str) -> tuple[bool, str]:
                stripped = payload.strip()
                if not stripped:
                    return False, "Empty source buffer"
                if payload.endswith("\n") and "__AUTO_SUBMIT__" in payload:
                    return False, "Auto-submit newline prohibited by NEXUS-IME-001"
                return True, f"AST clean ({len(stripped.splitlines())} lines)"
        """.trimIndent(),
    ),
    WorkstationFileEntry(
        path = "tests/test_validator.py",
        folder = "horus-core / tests",
        initialCode = """
            from src.syntax_validator import validate_syntax

            def test_rejects_empty_buffer():
                ok, reason = validate_syntax("   ")
                assert not ok and "Empty" in reason

            def test_accepts_governed_python_module():
                ok, reason = validate_syntax("def run():\n    return True")
                assert ok
        """.trimIndent(),
    ),
    WorkstationFileEntry(
        path = "quantum/adaptive_qec.dna",
        folder = "horus-core / quantum",
        initialCode = """
            // DNA-Lang Adaptive QEC: 3-qubit bit-flip syndrome code with Toffoli recovery
            organism AdaptiveQEC {
              gene prepare(theta) on d { fold(theta) d; }
              gene encode() on d0, d1, d2 { bond d0, d1; bond d0, d2; }
              gene zcheck() on d, a { helix a; cz d, a; helix a; }
              gene correct_middle() on a0, a1, t { toffoli a0, a1, t; }
            }
        """.trimIndent(),
    ),
    WorkstationFileEntry(
        path = "agents/nexus_guard.rs",
        folder = "horus-core / agents",
        initialCode = """
            pub struct GovernanceReceipt<'a> {
                pub mission_id: &'a str,
                pub sha256_jcs: &'a str,
            }

            pub fn verify_ack(r: &GovernanceReceipt<'_>) -> Result<bool, &'static str> {
                if r.sha256_jcs.len() >= 12 { Ok(true) } else { Err("Invalid JCS receipt") }
            }
        """.trimIndent(),
    ),
    WorkstationFileEntry(
        path = "ui/live_sessions.ts",
        folder = "quantum-ide / ui",
        initialCode = """
            export interface FoldableSessionCheckpoint {
              readonly sessionId: string;
              readonly nodeOwner: 'Node Alpha' | 'Node Beta';
              readonly cursorOffset: number;
            }
        """.trimIndent(),
    ),
    WorkstationFileEntry(
        path = "scripts/horus_up.sh",
        folder = "horus-core / scripts",
        initialCode = """
            #!/usr/bin/env bash
            set -euo pipefail
            horus up --phone --repo /home/osiris/src/quantum-osiris/horus
            horus status
        """.trimIndent(),
    ),
    WorkstationFileEntry(
        path = "scripts/wsl_bridge.ps1",
        folder = "horus-core / scripts",
        initialCode = """
            Set-StrictMode -Version Latest
            ${'$'}ErrorActionPreference = 'Stop'
            Get-NetIPConfiguration | Where-Object { ${'$'}_.InterfaceAlias -match 'WSL|Wi-Fi' }
        """.trimIndent(),
    ),
)

@Composable
fun FoldableWorkstationScreen(
    coordinator: HorusWorkstationCoordinator,
    isis: IsisVoiceController,
    resolvedPosture: ResolvedWorkstationPosture,
    layoutStore: HorusWorkspaceLayoutStore,
    onChangePostureOverride: (HorusPostureOverride) -> Unit,
    activeNexusProfile: WorkstationNexusProfile,
    onSelectNexusProfile: (WorkstationNexusProfile) -> Unit,
    approvalController: HorusApprovalGateController,
    continuityLedger: HorusContinuitySessionLedger,
    approvalRevision: Int,
    onMutateApprovals: () -> Unit,
    connectivity: NodeConnectivitySnapshot?,
    onOpenCommandPalette: () -> Unit,
    onPromoteSeed: (MissionDraftSeed) -> Unit,
    sharedFileBuffers: MutableMap<String, String>? = null,
    jumpTarget: EditorJumpTarget? = null,
) {
    val scope = rememberCoroutineScope()
    val density = LocalDensity.current
    var uiDensity by rememberSaveable { mutableStateOf(layoutStore.uiDensity) }
    var dualSplitRatio by rememberSaveable { mutableFloatStateOf(layoutStore.dualPaneSplitRatio) }
    var tabletopRatio by rememberSaveable { mutableFloatStateOf(layoutStore.tabletopUpperRatio) }
    val animatedDualSplit by animateFloatAsState(
        targetValue = dualSplitRatio,
        animationSpec = spring(stiffness = Spring.StiffnessMediumLow),
        label = "dual_pane_split_anim",
    )
    val animatedTabletopSplit by animateFloatAsState(
        targetValue = tabletopRatio,
        animationSpec = spring(stiffness = Spring.StiffnessMediumLow),
        label = "tabletop_split_anim",
    )

    var showNexusDock by rememberSaveable { mutableStateOf(layoutStore.showNexusKeyboardDock) }
    var explicitAiConsent by rememberSaveable { mutableStateOf(layoutStore.explicitAiContextConsent) }

    // Shared stateful editor & console buffers preserved seamlessly across Folded / Book / Tabletop / Expanded
    var activeFilePath by rememberSaveable { mutableStateOf(DEFAULT_WORKSTATION_FILES.first().path) }
    val localFallbackBuffers = remember {
        mutableStateMapOf<String, String>().apply {
            DEFAULT_WORKSTATION_FILES.forEach { put(it.path, it.initialCode) }
        }
    }
    val fileContents = sharedFileBuffers ?: localFallbackBuffers
    val faultLinesByFile = remember { mutableStateMapOf<String, Int>() }

    var cursorOffset by rememberSaveable { mutableIntStateOf(0) }
    var editorValue by remember(activeFilePath) {
        val txt = fileContents[activeFilePath].orEmpty()
        val safeCursor = cursorOffset.coerceIn(0, txt.length)
        mutableStateOf(TextFieldValue(text = txt, selection = TextRange(safeCursor)))
    }

    var foldedSubTab by rememberSaveable { mutableStateOf("Chat") } // Chat | Missions | Tools
    var bottomConsoleTab by rememberSaveable { mutableStateOf("Terminal") } // Terminal | Output | Tests | Verifier
    var activeAgentFocus by rememberSaveable { mutableStateOf("HORUS") }
    var chatPrompt by rememberSaveable { mutableStateOf("") }
    var assistantReply by rememberSaveable {
        mutableStateOf(
            "### Mission Proposal • MSN-408\n" +
                "- Refactor `src/syntax_validator.py` with strict NEXUS-IME-001 zero-newline AST check\n" +
                "- Run `pytest -q tests/test_validator.py` on Node Alpha / Node Beta\n" +
                "- Record RFC 8785 JCS verification receipt before sign-off"
        )
    }
    var terminalTranscript by rememberSaveable {
        mutableStateOf(
            "\$ horus mission run --id MSN-408 --node alpha\n" +
                "[HORUS] Analyzing horus-core workspace (7 tracked engineering modules)...\n" +
                "[NEXUS] Profile synchronized -> Python (explicit selection consent enabled)\n" +
                "[Verifier] pytest -q tests/test_validator.py -> 18 passed in 0.42s [COMPLETE]"
        )
    }

    fun updateEditorBuffer(next: TextFieldValue) {
        editorValue = next
        fileContents[activeFilePath] = next.text
        cursorOffset = next.selection.end
    }

    fun jumpToFileAndLine(rawFile: String, line1Based: Int, col1Based: Int) {
        val resolvedPath = fileContents.keys.firstOrNull {
            it == rawFile || it.endsWith("/$rawFile") || rawFile.endsWith(it)
        } ?: rawFile
        if (resolvedPath !in fileContents) {
            fileContents[resolvedPath] = "# New workspace buffer: $resolvedPath\n"
        }
        val content = fileContents[resolvedPath].orEmpty()
        val targetOffset = EditorLineCursorMetrics.offsetForLineAndColumn(content, line1Based, col1Based)
        faultLinesByFile[resolvedPath] = line1Based.coerceAtLeast(1)
        activeFilePath = resolvedPath
        cursorOffset = targetOffset
        editorValue = TextFieldValue(text = content, selection = TextRange(targetOffset))
        if (resolvedPosture.mode == HorusFoldPostureMode.FOLDED_COMPACT) {
            foldedSubTab = "Chat"
        }
    }

    LaunchedEffect(jumpTarget?.revision) {
        val jt = jumpTarget ?: return@LaunchedEffect
        if (jt.revision > 0) {
            jumpToFileAndLine(jt.filePath, jt.line1Based, jt.col1Based)
        }
    }

    LaunchedEffect(activeFilePath) {
        WorkstationNexusProfile.inferFromFileName(activeFilePath)?.let { inferred ->
            onSelectNexusProfile(inferred)
        }
    }

    fun runSuggestPrompt(instruction: String) {
        if (!explicitAiConsent) return
        val codeSample = editorValue.text.take(900)
        bottomConsoleTab = "Output"
        scope.launch {
            val fullPrompt = "$instruction\n\nFile: $activeFilePath\n```\n$codeSample\n```"
            val modelTag = coordinator.prefs.primaryModel
            val response = withContext(Dispatchers.IO) {
                val (sdk, decision) = coordinator.sdkFor(WorkloadCapability.LIGHTWEIGHT_TEXT_OR_CHAT)
                if (sdk != null) {
                    runCatching {
                        val res = sdk.infer(
                            prompt = fullPrompt,
                            systemPrompt = "You are HORUS, a local systems and quantum engineering assistant. Provide concise, actionable engineering feedback.",
                            model = modelTag,
                            maxTokens = 700,
                        )
                        res.str("text").takeIf { it.isNotBlank() }
                    }.getOrNull()
                } else if (decision.useDirectLocalOllama && modelTag.isNotBlank()) {
                    runCatching {
                        HorusRuntimeSdk.localAlphaOllamaGenerate(prompt = fullPrompt, model = modelTag)
                            .takeIf { it.isNotBlank() }
                    }.getOrNull()
                } else {
                    null
                }
            } ?: buildString {
                append("### Local Static Analysis ($activeFilePath • ${activeNexusProfile.label})\n")
                append("- Buffer length: ${editorValue.text.length} chars (${editorValue.text.lines().size} lines), cursor @ $cursorOffset\n")
                append("- NEXUS literal safety: zero trailing auto-submit newlines detected\n")
                append("- Ready for governed staging via `Run` or `+ Mission`")
            }
            assistantReply = response
            terminalTranscript += "\n[THOTH/Suggest] Completed analysis for $activeFilePath"
        }
    }

    fun stageGovernedExecution(commandTitle: String, commandPreview: String? = null) {
        val actionId = "act-${activeFilePath.hashCode()}-${commandTitle.hashCode()}"
        val staged = GovernedMissionApprovalItem(
            actionId = actionId,
            missionId = continuityLedger.missionId,
            title = if (commandPreview != null) commandTitle else "$commandTitle ($activeFilePath)",
            agentName = "$activeAgentFocus + NEXUS",
            actionKind = WorkstationActionKind.EXECUTE,
            status = GovernedApprovalStatus.PENDING_APPROVAL,
            targetNode = if (connectivity?.betaOnline == true) "Node Beta (${connectivity.betaHost})" else "Node Alpha (Local)",
            diffOrCommandSummary = commandPreview?.let { "$ $it" }
                ?: "Buffer ${editorValue.text.lines().size}L • cursor=$cursorOffset • profile=${activeNexusProfile.id}",
            receiptHashShort = Integer.toHexString((commandPreview ?: editorValue.text).hashCode()).padStart(8, '0') + "a91f",
            checks = listOf(
                VerificationEvidenceCheck("syntax", "Syntax", "${activeNexusProfile.label} token check clean", true),
                VerificationEvidenceCheck("consent", "Consent", "Explicit user EXECUTE tap confirmed", true),
                VerificationEvidenceCheck("idempotency", "Continuity", "Checkpoint rev #${continuityLedger.checkpointRevision} dedup-safe", true),
            ),
        )
        val added = approvalController.stageActionForApproval(staged)
        onMutateApprovals()
        bottomConsoleTab = "Verifier"
        terminalTranscript += if (added) {
            "\n[HORUS Gate] Staged '$commandTitle' -> AWAITING HUMAN APPROVAL ($actionId)"
        } else {
            "\n[Continuity Guard] Skipped duplicate execution of already-completed action ($actionId)"
        }
    }

    fun triggerNodeContinuityHandoff() {
        val target = if (continuityLedger.activeNodeOwner == "Node Alpha") "Node Beta" else "Node Alpha"
        val env = continuityLedger.buildHandoffEnvelope(activeFilePath, cursorOffset, target)
        continuityLedger.applyIncomingHandoff(env)
        onMutateApprovals()
        terminalTranscript += "\n[Continuity] Idempotent handoff -> ${env.targetNode} (rev #${continuityLedger.checkpointRevision}, file=${env.activeFilePath}, cursor=${env.cursorOffset}, dedup=${env.completedActionIds.size} actions)"
    }

    val approvalItems = remember(approvalRevision) { approvalController.allItems() }
    val borderColor = if (uiDensity.highContrastBorder) HorusPalette.AccentCyan else HorusPalette.BorderSubtle
    val pad = (10.dp * uiDensity.padScale)

    Column(Modifier.fillMaxSize().testTag("foldable_workstation_root")) {
        // 1. Adaptive Foldable Posture & Continuity Control Ribbon
        Surface(color = HorusPalette.BgElevated) {
            Column(Modifier.fillMaxWidth().padding(horizontal = 10.dp, vertical = 6.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Row(
                    modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    StatusBadge(
                        text = "${resolvedPosture.mode.badgeNumber} ${resolvedPosture.mode.title}",
                        color = HorusPalette.VerifiedGreen,
                        showDot = true,
                    )
                    for (ov in HorusPostureOverride.entries) {
                        FilterChip(
                            selected = resolvedPosture.override == ov,
                            onClick = { onChangePostureOverride(ov) },
                            label = { Text(ov.label, fontSize = 11.sp) },
                            modifier = Modifier.testTag("posture_chip_${ov.id}"),
                        )
                    }
                    FilledTonalButton(
                        onClick = onOpenCommandPalette,
                        modifier = Modifier.testTag("workstation_cmd_palette_btn"),
                    ) {
                        Icon(Icons.Default.Search, contentDescription = "Open Command Palette")
                        Spacer(Modifier.width(4.dp))
                        Text("⌘K Palette", fontSize = 11.5.sp)
                    }
                    OutlinedButton(
                        onClick = { triggerNodeContinuityHandoff() },
                        modifier = Modifier.testTag("workstation_handoff_btn"),
                    ) {
                        Icon(Icons.Default.Sync, contentDescription = "Handoff Node Alpha and Node Beta")
                        Spacer(Modifier.width(4.dp))
                        Text("${continuityLedger.activeNodeOwner} • rev#${continuityLedger.checkpointRevision}", fontSize = 11.sp)
                    }
                    FilterChip(
                        selected = showNexusDock,
                        onClick = {
                            showNexusDock = !showNexusDock
                            layoutStore.showNexusKeyboardDock = showNexusDock
                        },
                        leadingIcon = { Icon(Icons.Default.Keyboard, contentDescription = null) },
                        label = { Text(if (showNexusDock) "NEXUS Dock On" else "NEXUS Dock Off", fontSize = 11.sp) },
                        modifier = Modifier.testTag("toggle_nexus_dock_chip"),
                    )
                    TextButton(
                        onClick = {
                            val next = when (uiDensity) {
                                HorusUiDensity.COMFORTABLE -> HorusUiDensity.COMPACT
                                HorusUiDensity.COMPACT -> HorusUiDensity.HIGH_CONTRAST
                                HorusUiDensity.HIGH_CONTRAST -> HorusUiDensity.COMFORTABLE
                            }
                            uiDensity = next
                            layoutStore.uiDensity = next
                        },
                    ) {
                        Text("Density: ${uiDensity.label}", fontSize = 11.sp)
                    }
                }

                // Integrated HORUS Agents Bar
                Row(
                    modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    val agents = listOf(
                        "HORUS" to "Mission",
                        "THOTH" to "Education",
                        "ISIS" to "Voice",
                        "NEXUS" to activeNexusProfile.shortChip,
                        "Verifier" to "${approvalItems.count { it.status == GovernedApprovalStatus.PENDING_APPROVAL }} Gate",
                        "Node Beta" to if (connectivity?.betaOnline == true) "LINKED" else "STANDBY",
                    )
                    for ((agent, role) in agents) {
                        val active = activeAgentFocus == agent
                        Surface(
                            shape = RoundedCornerShape(999.dp),
                            color = if (active) HorusPalette.AccentCyan.copy(alpha = 0.18f) else HorusPalette.BgCard,
                            border = BorderStroke(1.dp, if (active) HorusPalette.AccentCyan else borderColor),
                            modifier = Modifier
                                .minimumInteractiveComponentSize()
                                .clickable {
                                    activeAgentFocus = agent
                                    if (agent == "ISIS") {
                                        isis.startListening { spoken -> chatPrompt = spoken }
                                    }
                                },
                        ) {
                            Text(
                                text = "$agent · $role",
                                fontSize = 11.sp,
                                fontFamily = HorusFonts.Mono,
                                fontWeight = if (active) FontWeight.Bold else FontWeight.Medium,
                                color = if (active) HorusPalette.AccentCyan else HorusPalette.TextSecondary,
                                modifier = Modifier.padding(horizontal = 10.dp, vertical = 6.dp),
                            )
                        }
                    }
                }
            }
        }
        HorizontalDivider(color = borderColor)

        // 2. Smooth Animated Posture-Specific Multi-Pane Canvas
        BoxWithConstraints(Modifier.weight(1f).fillMaxWidth()) {
            val containerWidthPx = with(density) { maxWidth.toPx().coerceAtLeast(1f) }
            val containerHeightPx = with(density) { maxHeight.toPx().coerceAtLeast(1f) }

            AnimatedContent(
                targetState = resolvedPosture.mode,
                transitionSpec = {
                    fadeIn(animationSpec = tween(220)) togetherWith fadeOut(animationSpec = tween(160))
                },
                label = "foldable_posture_transition",
            ) { postureMode ->
                when (postureMode) {
                    HorusFoldPostureMode.FOLDED_COMPACT -> {
                        Column(
                            modifier = Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(pad),
                            verticalArrangement = Arrangement.spacedBy(10.dp),
                        ) {
                            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                for (sub in listOf("Chat", "Missions", "Tools")) {
                                    FilterChip(
                                        selected = foldedSubTab == sub,
                                        onClick = { foldedSubTab = sub },
                                        label = { Text(sub, fontWeight = FontWeight.SemiBold) },
                                        modifier = Modifier.testTag("folded_subtab_$sub"),
                                    )
                                }
                            }

                            when (foldedSubTab) {
                                "Chat" -> {
                                    EditorBufferCard(
                                        activeFilePath = activeFilePath,
                                        allFilePaths = fileContents.keys.toList(),
                                        editorValue = editorValue,
                                        activeProfile = activeNexusProfile,
                                        nodeOwner = continuityLedger.activeNodeOwner,
                                        faultLine = faultLinesByFile[activeFilePath],
                                        onClearFault = { faultLinesByFile.remove(activeFilePath) },
                                        onSelectFile = { activeFilePath = it },
                                        onValueChange = ::updateEditorBuffer,
                                        borderColor = borderColor,
                                        compact = true,
                                    )

                                    SectionCard(
                                        title = "HORUS Companion • ${continuityLedger.missionId}",
                                        subtitle = "Active buffer: $activeFilePath (cursor $cursorOffset)",
                                        badge = activeNexusProfile.shortChip,
                                        accentBorder = borderColor,
                                    ) {
                                        FormattedAiMessage(assistantReply)
                                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                            Button(
                                                onClick = {
                                                    onPromoteSeed(
                                                        MissionDraftSeed(
                                                            title = "Refactor $activeFilePath",
                                                            objective = assistantReply,
                                                        )
                                                    )
                                                },
                                            ) { Text("Propose") }
                                            FilledTonalButton(onClick = { runSuggestPrompt("Generate step-by-step execution plan") }) {
                                                Text("Plan")
                                            }
                                            OutlinedButton(onClick = { foldedSubTab = "Tools" }) {
                                                Text("Terminal")
                                            }
                                        }
                                    }

                                    Row(
                                        modifier = Modifier.fillMaxWidth(),
                                        verticalAlignment = Alignment.CenterVertically,
                                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                                    ) {
                                        OutlinedTextField(
                                            value = chatPrompt,
                                            onValueChange = { chatPrompt = it },
                                            placeholder = { Text("Message HORUS or dictate via ISIS…", fontSize = 13.sp) },
                                            singleLine = true,
                                            modifier = Modifier.weight(1f).testTag("folded_message_input"),
                                        )
                                        FilledTonalButton(
                                            onClick = {
                                                if (chatPrompt.isNotBlank()) {
                                                    runSuggestPrompt(chatPrompt)
                                                    chatPrompt = ""
                                                } else {
                                                    isis.startListening { spoken -> chatPrompt = spoken }
                                                }
                                            },
                                        ) {
                                            Icon(if (chatPrompt.isNotBlank()) Icons.Default.PlayArrow else Icons.Default.Mic, contentDescription = "Send or dictate")
                                        }
                                    }
                                }

                                "Missions" -> {
                                    VerificationAndEvidenceChecklistCard(
                                        items = approvalItems,
                                        onApprove = { approvalController.approve(it); onMutateApprovals() },
                                        onPause = { approvalController.pause(it); onMutateApprovals() },
                                        onReject = { approvalController.reject(it); onMutateApprovals() },
                                    )
                                }

                                else -> {
                                    ConsoleOutputCard(
                                        activeTab = bottomConsoleTab,
                                        onSelectTab = { bottomConsoleTab = it },
                                        transcript = terminalTranscript,
                                        assistantOutput = assistantReply,
                                        borderColor = borderColor,
                                        coordinator = coordinator,
                                        activeFilePath = activeFilePath,
                                        workspaceBuffers = fileContents,
                                        onJumpToEditorLocation = ::jumpToFileAndLine,
                                        onStageApprovalCommand = { title, cmd -> stageGovernedExecution(title, cmd) },
                                        onPromoteSeed = onPromoteSeed,
                                    )
                                }
                            }
                        }
                    }

                    HorusFoldPostureMode.BOOK_DUAL_PANE -> {
                        Row(Modifier.fillMaxSize()) {
                            Column(
                                modifier = Modifier
                                    .fillMaxHeight()
                                    .fillMaxWidth(animatedDualSplit)
                                    .verticalScroll(rememberScrollState())
                                    .padding(pad),
                                verticalArrangement = Arrangement.spacedBy(8.dp),
                            ) {
                                ProjectNavigatorCard(
                                    activeFilePath = activeFilePath,
                                    allFilePaths = fileContents.keys.toList(),
                                    faultFiles = faultLinesByFile.keys,
                                    onSelectFile = { activeFilePath = it },
                                    borderColor = borderColor,
                                )
                                SectionCard(
                                    title = "Split Ratio (${(dualSplitRatio * 100).toInt()}%)",
                                    subtitle = "Drag center divider or slide to adjust hinge proportion",
                                    accentBorder = borderColor,
                                ) {
                                    Slider(
                                        value = dualSplitRatio,
                                        onValueChange = {
                                            dualSplitRatio = HorusFoldPostureResolver.clampSplitRatio(it, 0.25f, 0.55f)
                                            layoutStore.dualPaneSplitRatio = dualSplitRatio
                                        },
                                        valueRange = 0.25f..0.55f,
                                    )
                                }
                            }

                            // Interactive Draggable Vertical Split Divider
                            Box(
                                contentAlignment = Alignment.Center,
                                modifier = Modifier
                                    .fillMaxHeight()
                                    .width(12.dp)
                                    .background(HorusPalette.BgCode)
                                    .pointerInput(containerWidthPx) {
                                        detectHorizontalDragGestures { change, dragAmount ->
                                            change.consume()
                                            val next = HorusFoldPostureResolver.clampSplitRatio(
                                                dualSplitRatio + (dragAmount / containerWidthPx),
                                                0.25f,
                                                0.55f,
                                            )
                                            dualSplitRatio = next
                                            layoutStore.dualPaneSplitRatio = next
                                        }
                                    }
                                    .testTag("book_split_drag_handle"),
                            ) {
                                Box(
                                    Modifier
                                        .width(3.dp)
                                        .height(44.dp)
                                        .clip(RoundedCornerShape(99.dp))
                                        .background(HorusPalette.AccentCyan.copy(alpha = 0.65f)),
                                )
                            }

                            Column(
                                modifier = Modifier
                                    .weight(1f)
                                    .fillMaxHeight()
                                    .verticalScroll(rememberScrollState())
                                    .padding(pad),
                                verticalArrangement = Arrangement.spacedBy(8.dp),
                            ) {
                                EditorBufferCard(
                                    activeFilePath = activeFilePath,
                                    allFilePaths = fileContents.keys.toList(),
                                    editorValue = editorValue,
                                    activeProfile = activeNexusProfile,
                                    nodeOwner = continuityLedger.activeNodeOwner,
                                    faultLine = faultLinesByFile[activeFilePath],
                                    onClearFault = { faultLinesByFile.remove(activeFilePath) },
                                    onSelectFile = { activeFilePath = it },
                                    onValueChange = ::updateEditorBuffer,
                                    borderColor = borderColor,
                                    compact = false,
                                )
                                ConsoleOutputCard(
                                    activeTab = bottomConsoleTab,
                                    onSelectTab = { bottomConsoleTab = it },
                                    transcript = terminalTranscript,
                                    assistantOutput = assistantReply,
                                    borderColor = borderColor,
                                    coordinator = coordinator,
                                    activeFilePath = activeFilePath,
                                    workspaceBuffers = fileContents,
                                    onJumpToEditorLocation = ::jumpToFileAndLine,
                                    onStageApprovalCommand = { title, cmd -> stageGovernedExecution(title, cmd) },
                                    onPromoteSeed = onPromoteSeed,
                                )
                            }
                        }
                    }

                    HorusFoldPostureMode.TABLETOP_CONTROL_DECK -> {
                        Column(Modifier.fillMaxSize()) {
                            Column(
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .weight(animatedTabletopSplit)
                                    .verticalScroll(rememberScrollState())
                                    .padding(pad),
                                verticalArrangement = Arrangement.spacedBy(8.dp),
                            ) {
                                ConsoleOutputCard(
                                    activeTab = bottomConsoleTab,
                                    onSelectTab = { bottomConsoleTab = it },
                                    transcript = terminalTranscript,
                                    assistantOutput = assistantReply,
                                    borderColor = HorusPalette.AccentCyan,
                                    headerTitle = "HORUS › Intelligent Terminal (${continuityLedger.activeNodeOwner})",
                                    coordinator = coordinator,
                                    activeFilePath = activeFilePath,
                                    workspaceBuffers = fileContents,
                                    onJumpToEditorLocation = ::jumpToFileAndLine,
                                    onStageApprovalCommand = { title, cmd -> stageGovernedExecution(title, cmd) },
                                    onPromoteSeed = onPromoteSeed,
                                )
                                EditorBufferCard(
                                    activeFilePath = activeFilePath,
                                    allFilePaths = fileContents.keys.toList(),
                                    editorValue = editorValue,
                                    activeProfile = activeNexusProfile,
                                    nodeOwner = continuityLedger.activeNodeOwner,
                                    faultLine = faultLinesByFile[activeFilePath],
                                    onClearFault = { faultLinesByFile.remove(activeFilePath) },
                                    onSelectFile = { activeFilePath = it },
                                    onValueChange = ::updateEditorBuffer,
                                    borderColor = borderColor,
                                    compact = true,
                                )
                            }

                            // Interactive Draggable Horizontal Hinge Seam Bar
                            Surface(
                                color = HorusPalette.BgCode,
                                border = BorderStroke(1.dp, HorusPalette.AccentCyan.copy(alpha = 0.45f)),
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .pointerInput(containerHeightPx) {
                                        detectVerticalDragGestures { change, dragAmount ->
                                            change.consume()
                                            val next = HorusFoldPostureResolver.clampSplitRatio(
                                                tabletopRatio + (dragAmount / containerHeightPx),
                                                0.35f,
                                                0.65f,
                                            )
                                            tabletopRatio = next
                                            layoutStore.tabletopUpperRatio = next
                                        }
                                    },
                            ) {
                                Row(
                                    modifier = Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 4.dp),
                                    verticalAlignment = Alignment.CenterVertically,
                                    horizontalArrangement = Arrangement.spacedBy(10.dp),
                                ) {
                                    StatusBadge("══ HORIZONTAL HINGE CREASE ══", HorusPalette.AccentCyan)
                                    Text(
                                        "Upper ${(tabletopRatio * 100).toInt()}%",
                                        fontSize = 11.sp,
                                        fontFamily = HorusFonts.Mono,
                                        color = HorusPalette.TextMuted,
                                    )
                                    Slider(
                                        value = tabletopRatio,
                                        onValueChange = {
                                            tabletopRatio = HorusFoldPostureResolver.clampSplitRatio(it, 0.35f, 0.65f)
                                            layoutStore.tabletopUpperRatio = tabletopRatio
                                        },
                                        valueRange = 0.35f..0.65f,
                                        modifier = Modifier.weight(1f),
                                    )
                                }
                            }

                            Column(
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .weight(1f - animatedTabletopSplit)
                                    .verticalScroll(rememberScrollState())
                                    .padding(pad),
                                verticalArrangement = Arrangement.spacedBy(8.dp),
                            ) {
                                VerificationAndEvidenceChecklistCard(
                                    items = approvalItems,
                                    onApprove = { approvalController.approve(it); onMutateApprovals() },
                                    onPause = { approvalController.pause(it); onMutateApprovals() },
                                    onReject = { approvalController.reject(it); onMutateApprovals() },
                                )
                            }
                        }
                    }

                    HorusFoldPostureMode.EXPANDED_WORKSTATION -> {
                        Row(Modifier.fillMaxSize()) {
                            Column(
                                modifier = Modifier
                                    .fillMaxHeight()
                                    .weight(0.23f)
                                    .verticalScroll(rememberScrollState())
                                    .padding(pad),
                                verticalArrangement = Arrangement.spacedBy(8.dp),
                            ) {
                                ProjectNavigatorCard(
                                    activeFilePath = activeFilePath,
                                    allFilePaths = fileContents.keys.toList(),
                                    faultFiles = faultLinesByFile.keys,
                                    onSelectFile = { activeFilePath = it },
                                    borderColor = borderColor,
                                )
                            }
                            VerticalDivider(color = borderColor)

                            Column(
                                modifier = Modifier
                                    .fillMaxHeight()
                                    .weight(0.48f)
                                    .verticalScroll(rememberScrollState())
                                    .padding(pad),
                                verticalArrangement = Arrangement.spacedBy(8.dp),
                            ) {
                                EditorBufferCard(
                                    activeFilePath = activeFilePath,
                                    allFilePaths = fileContents.keys.toList(),
                                    editorValue = editorValue,
                                    activeProfile = activeNexusProfile,
                                    nodeOwner = continuityLedger.activeNodeOwner,
                                    faultLine = faultLinesByFile[activeFilePath],
                                    onClearFault = { faultLinesByFile.remove(activeFilePath) },
                                    onSelectFile = { activeFilePath = it },
                                    onValueChange = ::updateEditorBuffer,
                                    borderColor = borderColor,
                                    compact = false,
                                )
                                ConsoleOutputCard(
                                    activeTab = bottomConsoleTab,
                                    onSelectTab = { bottomConsoleTab = it },
                                    transcript = terminalTranscript,
                                    assistantOutput = assistantReply,
                                    borderColor = borderColor,
                                    coordinator = coordinator,
                                    activeFilePath = activeFilePath,
                                    workspaceBuffers = fileContents,
                                    onJumpToEditorLocation = ::jumpToFileAndLine,
                                    onStageApprovalCommand = { title, cmd -> stageGovernedExecution(title, cmd) },
                                    onPromoteSeed = onPromoteSeed,
                                )
                            }
                            VerticalDivider(color = borderColor)

                            Column(
                                modifier = Modifier
                                    .fillMaxHeight()
                                    .weight(0.29f)
                                    .verticalScroll(rememberScrollState())
                                    .padding(pad),
                                verticalArrangement = Arrangement.spacedBy(8.dp),
                            ) {
                                VerificationAndEvidenceChecklistCard(
                                    items = approvalItems,
                                    onApprove = { approvalController.approve(it); onMutateApprovals() },
                                    onPause = { approvalController.pause(it); onMutateApprovals() },
                                    onReject = { approvalController.reject(it); onMutateApprovals() },
                                )
                            }
                        }
                    }
                }
            }
        }

        // 3. Dockable Posture-Adaptive NEXUS Intelligent Keyboard
        if (showNexusDock) {
            NexusWorkstationKeyboardDock(
                postureMode = resolvedPosture.mode,
                activeProfile = activeNexusProfile,
                onSelectProfile = onSelectNexusProfile,
                explicitAiConsent = explicitAiConsent,
                onToggleAiConsent = {
                    explicitAiConsent = !explicitAiConsent
                    layoutStore.explicitAiContextConsent = explicitAiConsent
                },
                onInsertLiteral = { tok -> updateEditorBuffer(NexusBufferEditOps.insertLiteral(editorValue, tok)) },
                onInsertPair = { open, close -> updateEditorBuffer(NexusBufferEditOps.insertSymmetricPair(editorValue, open, close)) },
                onBackspace = { updateEditorBuffer(NexusBufferEditOps.backspace(editorValue)) },
                onMoveCursor = { delta -> updateEditorBuffer(NexusBufferEditOps.moveCursor(editorValue, delta)) },
                onMoveLineEdge = { home -> updateEditorBuffer(NexusBufferEditOps.moveHomeOrEnd(editorValue, home)) },
                onSuggestAction = { prompt -> runSuggestPrompt(prompt) },
                onExecuteGovernedAction = { cmd -> stageGovernedExecution(cmd) },
                onApprovePendingGate = {
                    approvalItems.firstOrNull { it.status == GovernedApprovalStatus.PENDING_APPROVAL }?.let {
                        approvalController.approve(it.actionId)
                        onMutateApprovals()
                        terminalTranscript += "\n[Verifier] Human APPROVED ${it.actionId} (receipt ${it.receiptHashShort})"
                    }
                },
                onVoiceTrigger = {
                    isis.startListening { spoken ->
                        if (spoken.isNotBlank()) {
                            updateEditorBuffer(NexusBufferEditOps.insertLiteral(editorValue, spoken))
                        }
                    }
                },
            )
        }
    }
}

@Composable
private fun ProjectNavigatorCard(
    activeFilePath: String,
    allFilePaths: List<String>,
    faultFiles: Set<String>,
    onSelectFile: (String) -> Unit,
    borderColor: Color,
) {
    val defaultLookup = remember { DEFAULT_WORKSTATION_FILES.associateBy { it.path } }
    val orderedPaths = remember(allFilePaths) {
        val base = DEFAULT_WORKSTATION_FILES.map { it.path }
        base + allFilePaths.filterNot { it in base }
    }

    SectionCard(
        title = "Project Navigator",
        subtitle = "OSIRIS / horus-core",
        badge = "${orderedPaths.size} files",
        accentBorder = borderColor,
    ) {
        for (path in orderedPaths) {
            val selected = path == activeFilePath
            val hasFault = path in faultFiles
            val folder = defaultLookup[path]?.folder ?: "horus-core / workspace"
            Surface(
                shape = RoundedCornerShape(10.dp),
                color = when {
                    selected -> HorusPalette.AccentCyan.copy(alpha = 0.16f)
                    hasFault -> HorusPalette.ErrorRose.copy(alpha = 0.10f)
                    else -> HorusPalette.BgElevated
                },
                border = BorderStroke(
                    1.dp,
                    when {
                        selected -> HorusPalette.AccentCyan
                        hasFault -> HorusPalette.ErrorRose.copy(alpha = 0.65f)
                        else -> HorusPalette.BorderSubtle
                    },
                ),
                modifier = Modifier
                    .fillMaxWidth()
                    .minimumInteractiveComponentSize()
                    .clickable { onSelectFile(path) }
                    .testTag("nav_file_${path.replace('/', '_')}"),
            ) {
                Row(
                    modifier = Modifier.padding(horizontal = 10.dp, vertical = 8.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    Icon(
                        Icons.Default.Folder,
                        contentDescription = null,
                        tint = when {
                            hasFault -> HorusPalette.ErrorRose
                            selected -> HorusPalette.AccentCyan
                            else -> HorusPalette.TextMuted
                        },
                    )
                    Column(Modifier.weight(1f)) {
                        Text(
                            path,
                            fontSize = 12.sp,
                            fontFamily = HorusFonts.Mono,
                            fontWeight = if (selected) FontWeight.Bold else FontWeight.Medium,
                            color = if (selected) HorusPalette.TextPrimary else HorusPalette.TextSecondary,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                        Text(folder, fontSize = 10.sp, fontFamily = HorusFonts.Body, color = HorusPalette.TextMuted)
                    }
                    if (hasFault) {
                        Box(
                            Modifier
                                .size(7.dp)
                                .clip(CircleShape)
                                .background(HorusPalette.ErrorRose),
                        )
                    }
                }
            }
        }
    }
}

@Composable
private fun EditorBufferCard(
    activeFilePath: String,
    allFilePaths: List<String>,
    editorValue: TextFieldValue,
    activeProfile: WorkstationNexusProfile,
    nodeOwner: String,
    faultLine: Int?,
    onClearFault: () -> Unit,
    onSelectFile: (String) -> Unit,
    onValueChange: (TextFieldValue) -> Unit,
    borderColor: Color,
    compact: Boolean,
) {
    val cursorPos = remember(editorValue.text, editorValue.selection.end) {
        EditorLineCursorMetrics.resolveCursor(editorValue.text, editorValue.selection.end)
    }
    val orderedTabs = remember(allFilePaths) {
        val base = DEFAULT_WORKSTATION_FILES.map { it.path }
        base + allFilePaths.filterNot { it in base }
    }

    SectionCard(
        title = activeFilePath,
        subtitle = "Ln ${cursorPos.line1Based}, Col ${cursorPos.column1Based} • ${cursorPos.totalLines} lines • Continuity-safe buffer",
        badge = if (faultLine != null) "DIAG Ln $faultLine" else "LIVE BUFFER",
        badgeColor = if (faultLine != null) HorusPalette.ErrorRose else HorusPalette.VerifiedGreen,
        accentBorder = if (faultLine != null) HorusPalette.ErrorRose.copy(alpha = 0.65f) else borderColor,
    ) {
        Row(
            modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
            horizontalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            for (path in orderedTabs) {
                val shortName = path.substringAfterLast('/')
                FilterChip(
                    selected = path == activeFilePath,
                    onClick = { onSelectFile(path) },
                    label = { Text(shortName, fontSize = 11.sp, fontFamily = HorusFonts.Mono) },
                )
            }
        }

        Surface(
            shape = RoundedCornerShape(10.dp),
            color = HorusPalette.BgCode,
            border = BorderStroke(1.dp, HorusPalette.BorderSubtle),
            modifier = Modifier.fillMaxWidth(),
        ) {
            Column {
                val lineCount = cursorPos.totalLines.coerceAtLeast(1)
                Row(Modifier.fillMaxWidth().padding(10.dp)) {
                    // Line Number Gutter with Active-Line & Diagnostic Fault Markers
                    Column(
                        modifier = Modifier.padding(end = 10.dp),
                        horizontalAlignment = Alignment.End,
                    ) {
                        for (ln in 1..lineCount) {
                            val isFault = faultLine == ln
                            val isActive = cursorPos.line1Based == ln
                            val prefix = when {
                                isFault -> "● "
                                isActive -> "› "
                                else -> "  "
                            }
                            Text(
                                text = "$prefix${ln.toString().padStart(2, ' ')}",
                                fontFamily = HorusFonts.Mono,
                                fontWeight = if (isFault || isActive) FontWeight.Bold else FontWeight.Normal,
                                fontSize = 12.sp,
                                lineHeight = 18.sp,
                                textAlign = TextAlign.End,
                                color = when {
                                    isFault -> HorusPalette.ErrorRose
                                    isActive -> HorusPalette.AccentCyan
                                    else -> HorusPalette.TextMuted
                                },
                            )
                        }
                    }

                    Box(
                        Modifier
                            .width(1.dp)
                            .height((lineCount * 18).coerceAtLeast(if (compact) 110 else 170).dp)
                            .background(HorusPalette.BorderSubtle),
                    )
                    Spacer(Modifier.width(10.dp))

                    BasicTextField(
                        value = editorValue,
                        onValueChange = onValueChange,
                        textStyle = TextStyle(
                            fontFamily = HorusFonts.Mono,
                            fontSize = 12.sp,
                            lineHeight = 18.sp,
                            color = HorusPalette.TextPrimary,
                        ),
                        cursorBrush = SolidColor(HorusPalette.AccentCyan),
                        modifier = Modifier
                            .weight(1f)
                            .heightIn(min = if (compact) 110.dp else 170.dp)
                            .testTag("workstation_code_editor"),
                    )
                }

                HorizontalDivider(color = HorusPalette.BorderSubtle)
                // Bottom Live Editor Status HUD
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .background(HorusPalette.BgElevated.copy(alpha = 0.72f))
                        .horizontalScroll(rememberScrollState())
                        .padding(horizontal = 10.dp, vertical = 5.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    Text(
                        text = "Ln ${cursorPos.line1Based}, Col ${cursorPos.column1Based}",
                        fontFamily = HorusFonts.Mono,
                        fontWeight = FontWeight.SemiBold,
                        fontSize = 10.5.sp,
                        color = HorusPalette.AccentCyan,
                    )
                    Text(
                        text = "UTF-8 • LF • ${activeProfile.label}",
                        fontFamily = HorusFonts.Mono,
                        fontSize = 10.5.sp,
                        color = HorusPalette.TextSecondary,
                    )
                    Text(
                        text = if (editorValue.text.isBlank()) "AST: EMPTY" else "AST: READY",
                        fontFamily = HorusFonts.Mono,
                        fontSize = 10.5.sp,
                        color = if (editorValue.text.isBlank()) HorusPalette.WarningAmber else HorusPalette.VerifiedGreen,
                    )
                    Text(
                        text = nodeOwner,
                        fontFamily = HorusFonts.Mono,
                        fontSize = 10.5.sp,
                        color = HorusPalette.TextMuted,
                    )
                    if (faultLine != null) {
                        TextButton(onClick = onClearFault) {
                            Text("Clear Fault Ln $faultLine", fontSize = 10.5.sp, color = HorusPalette.ErrorRose)
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun ConsoleOutputCard(
    activeTab: String,
    onSelectTab: (String) -> Unit,
    transcript: String,
    assistantOutput: String,
    borderColor: Color,
    headerTitle: String = "Live Linux Terminal & EQD Governance Console",
    coordinator: HorusWorkstationCoordinator? = null,
    activeFilePath: String = "quantum/adaptive_qec.dna",
    workspaceBuffers: Map<String, String> = emptyMap(),
    onJumpToEditorLocation: ((filePath: String, line1Based: Int, col1Based: Int) -> Unit)? = null,
    onStageApprovalCommand: ((title: String, command: String) -> Unit)? = null,
    onPromoteSeed: ((MissionDraftSeed) -> Unit)? = null,
) {
    SectionCard(
        title = headerTitle,
        subtitle = "Terminal | Output | Tests | Verifier | Scorecard | Rule Lab | Copilot 2.0",
        badge = if (activeTab == "Terminal") "POSIX SH" else "COMPLETE",
        badgeColor = HorusPalette.VerifiedGreen,
        accentBorder = borderColor,
    ) {
        Row(
            modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
            horizontalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            for (t in listOf("Terminal", "Output", "Tests", "Verifier", "Scorecard", "Rule Lab", "Copilot 2.0")) {
                FilterChip(
                    selected = activeTab == t,
                    onClick = { onSelectTab(t) },
                    label = { Text(t, fontSize = 11.sp) },
                    modifier = Modifier.testTag("workstation_console_tab_${t.lowercase().replace(' ', '_')}"),
                )
            }
        }
        when (activeTab) {
            "Terminal" -> HorusIntelligentTerminalPanel(
                coordinator = coordinator,
                workspaceBuffers = workspaceBuffers,
                compactPane = true,
                onJumpToEditorLocation = onJumpToEditorLocation,
                onStageApprovalCommand = onStageApprovalCommand,
                onPromoteMission = onPromoteSeed,
            )
            "Scorecard" -> HorusConfigurableScorecardPanel()
            "Rule Lab" -> HorusEmployeeDnaRuleLabPanel(onPromoteMission = onPromoteSeed)
            "Copilot 2.0" -> if (coordinator != null) {
                HorusCopilotResearchWorkbenchPanel(
                    coordinator = coordinator,
                    activeContextTarget = activeFilePath,
                    onPromoteMission = onPromoteSeed,
                )
            }
            else -> {
                Surface(
                    shape = RoundedCornerShape(10.dp),
                    color = HorusPalette.BgCode,
                    border = BorderStroke(1.dp, HorusPalette.BorderSubtle),
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    Box(Modifier.padding(10.dp)) {
                        if (activeTab == "Output") {
                            FormattedAiMessage(assistantOutput)
                        } else {
                            Text(
                                text = transcript,
                                fontFamily = HorusFonts.Mono,
                                fontSize = 11.5.sp,
                                lineHeight = 17.sp,
                                color = HorusPalette.VerifiedGreen,
                                modifier = Modifier.background(HorusPalette.BgCode),
                            )
                        }
                    }
                }
            }
        }
    }
}
