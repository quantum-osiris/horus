package org.horus.app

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
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.AutoFixHigh
import androidx.compose.material.icons.filled.ContentCopy
import androidx.compose.material.icons.filled.DeleteSweep
import androidx.compose.material.icons.filled.KeyboardArrowDown
import androidx.compose.material.icons.filled.KeyboardArrowUp
import androidx.compose.material.icons.filled.OpenInNew
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.filled.Replay
import androidx.compose.material.icons.filled.Security
import androidx.compose.material.icons.filled.Stop
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.minimumInteractiveComponentSize
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.launch
import java.io.File

/**
 * Interactive HORUS Intelligent Linux Terminal component shared across the top-level
 * Terminal screen and Foldable Workstation split console panes.
 */
@Composable
fun HorusIntelligentTerminalPanel(
    coordinator: HorusWorkstationCoordinator?,
    activeSessionId: String? = null,
    workspaceBuffers: Map<String, String> = emptyMap(),
    compactPane: Boolean = false,
    onJumpToEditorLocation: ((filePath: String, line1Based: Int, col1Based: Int) -> Unit)? = null,
    onPromoteMission: ((MissionDraftSeed) -> Unit)? = null,
    modifier: Modifier = Modifier,
    /** True when the caller gives the panel a bounded height (e.g. weight(1f)); output then fills it. */
    fillHeight: Boolean = false,
) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val screenHeightDp = LocalConfiguration.current.screenHeightDp
    val workspaceDir = remember(context) { File(context.filesDir, "horus_workspace") }
    val session = remember(workspaceDir) {
        HorusPosixTerminalSession(
            rootDirectory = workspaceDir,
            initialFiles = workspaceBuffers,
        )
    }

    LaunchedEffect(workspaceBuffers) {
        if (workspaceBuffers.isNotEmpty()) {
            session.syncWorkspaceFiles(workspaceBuffers)
        }
    }

    var commandInput by rememberSaveable { mutableStateOf("") }
    var workingDirLabel by remember { mutableStateOf(session.displayWorkingDir()) }
    var isRunning by remember { mutableStateOf(false) }
    var lastExitCode by rememberSaveable { mutableIntStateOf(0) }
    var history by remember {
        mutableStateOf(
            coordinator?.prefs?.loadTerminalHistory()?.ifEmpty {
                listOf("horus status", "ls -la", "uname -a", "cat src/syntax_validator.py")
            } ?: listOf("horus status", "ls -la", "uname -a")
        )
    }
    var historyCursor by remember { mutableIntStateOf(-1) }
    val blocks = remember { mutableStateListOf<TerminalCommandBlock>() }
    val streamingLines = remember { mutableStateListOf<TerminalOutputLine>() }
    var streamingCommand by remember { mutableStateOf("") }
    var statusBanner by remember { mutableStateOf<String?>(null) }

    fun dispatchCommand(rawCmd: String) {
        val clean = rawCmd.trim()
        if (clean.isEmpty() || isRunning) return
        if (clean == "clear") {
            blocks.clear()
            commandInput = ""
            statusBanner = "Cleared terminal scrollback."
            return
        }
        if (workspaceBuffers.isNotEmpty()) {
            session.syncWorkspaceFiles(workspaceBuffers)
        }
        isRunning = true
        statusBanner = null
        streamingLines.clear()
        streamingCommand = clean
        historyCursor = -1
        coordinator?.prefs?.recordTerminalCommand(clean)
        history = (listOf(clean) + history.filterNot { it == clean }).take(24)

        scope.launch {
            val completed = session.executeCommand(
                rawCommand = clean,
                coordinator = coordinator,
                sessionId = activeSessionId.orEmpty(),
                onStreamLine = { line ->
                    scope.launch { streamingLines.add(line) }
                },
            )
            // A run that printed exactly what an earlier run of the same command printed replaces
            // that card, so repeated `horus status` runs show once with a run count.
            val merged = TerminalScrollback.append(
                blocks = blocks.toList(),
                next = completed,
                sameRun = { earlier, next -> earlier.printedSameAs(next) },
                runsOf = { it.runCount },
                withRuns = { blk, runs -> blk.copy(runCount = runs) },
            )
            blocks.clear()
            blocks.addAll(merged)
            lastExitCode = completed.exitCode ?: 0
            workingDirLabel = session.displayWorkingDir()
            streamingLines.clear()
            streamingCommand = ""
            isRunning = false
        }
    }

    LaunchedEffect(Unit) {
        if (blocks.isEmpty()) {
            dispatchCommand("horus status")
        }
    }

    Column(
        modifier = (if (fillHeight) modifier.fillMaxSize() else modifier.fillMaxWidth()).testTag("horus_intelligent_terminal"),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        // 1. Terminal Header HUD: Live pulse, CWD breadcrumb, Exit status, Stop (^C) & Clear
        Surface(
            shape = RoundedCornerShape(12.dp),
            color = HorusPalette.BgElevated,
            border = BorderStroke(
                1.dp,
                if (lastExitCode == 0) HorusPalette.BorderAccent else HorusPalette.ErrorRose.copy(alpha = 0.65f),
            ),
            modifier = Modifier.fillMaxWidth(),
        ) {
            Row(
                modifier = Modifier.fillMaxWidth().padding(horizontal = 10.dp, vertical = 6.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                Box(
                    Modifier
                        .size(8.dp)
                        .clip(CircleShape)
                        .background(
                            when {
                                isRunning -> HorusPalette.AccentCyan
                                lastExitCode == 0 -> HorusPalette.VerifiedGreen
                                else -> HorusPalette.ErrorRose
                            }
                        ),
                )
                Column(Modifier.weight(1f)) {
                    Text(
                        text = workingDirLabel,
                        fontFamily = HorusFonts.Mono,
                        fontWeight = FontWeight.SemiBold,
                        fontSize = 12.sp,
                        color = HorusPalette.AccentCyan,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                    Text(
                        text = if (activeSessionId != null) {
                            "POSIX sh + HORUS session $activeSessionId"
                        } else {
                            "POSIX sh sandbox • ANSI SGR • Auto-Diagnostics"
                        },
                        fontFamily = HorusFonts.Body,
                        fontSize = 10.5.sp,
                        color = HorusPalette.TextMuted,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                }
                StatusBadge(
                    text = if (isRunning) "STREAMING" else "EXIT $lastExitCode",
                    color = when {
                        isRunning -> HorusPalette.AccentCyan
                        lastExitCode == 0 -> HorusPalette.VerifiedGreen
                        else -> HorusPalette.ErrorRose
                    },
                )
                if (isRunning) {
                    IconButton(
                        onClick = {
                            if (session.interruptActiveProcess()) {
                                statusBanner = "Sent SIGINT (^C) to active shell process."
                            }
                        },
                        modifier = Modifier.testTag("terminal_interrupt_btn"),
                    ) {
                        Icon(
                            Icons.Default.Stop,
                            contentDescription = "Interrupt running process",
                            tint = HorusPalette.ErrorRose,
                        )
                    }
                }
                IconButton(
                    onClick = {
                        blocks.clear()
                        statusBanner = "Cleared terminal output blocks."
                    },
                    modifier = Modifier.testTag("terminal_clear_btn"),
                ) {
                    Icon(
                        Icons.Default.DeleteSweep,
                        contentDescription = "Clear terminal scrollback",
                        tint = HorusPalette.TextMuted,
                    )
                }
            }
        }

        // 2. Quick Command Presets + High-Density POSIX Symbol Strip
        Row(
            modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
            horizontalArrangement = Arrangement.spacedBy(6.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            val presets = listOf(
                "horus status",
                "ls -la",
                "pwd",
                "uname -a",
                "cat src/syntax_validator.py",
                "wc -l src/* quantum/*",
                "agile next",
                "/checkpoint",
            )
            for (preset in presets) {
                FilterChip(
                    selected = commandInput == preset,
                    onClick = {
                        commandInput = preset
                        dispatchCommand(preset)
                    },
                    label = { Text(preset, fontFamily = HorusFonts.Mono, fontSize = 11.sp) },
                )
            }
        }

        // High-density terminal operator & history strip (no auto-newline!)
        Row(
            modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
            horizontalArrangement = Arrangement.spacedBy(5.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            IconButton(
                onClick = {
                    if (history.isNotEmpty()) {
                        historyCursor = (historyCursor + 1).coerceIn(0, history.lastIndex)
                        commandInput = history[historyCursor]
                    }
                },
                modifier = Modifier.testTag("terminal_history_prev_btn"),
            ) {
                Icon(Icons.Default.KeyboardArrowUp, contentDescription = "Previous command in history", tint = HorusPalette.AccentCyan)
            }
            IconButton(
                onClick = {
                    if (historyCursor > 0) {
                        historyCursor -= 1
                        commandInput = history[historyCursor]
                    } else {
                        historyCursor = -1
                        commandInput = ""
                    }
                },
                modifier = Modifier.testTag("terminal_history_next_btn"),
            ) {
                Icon(Icons.Default.KeyboardArrowDown, contentDescription = "Next command in history", tint = HorusPalette.AccentCyan)
            }
            for ((chip, token) in listOf(
                "|" to " | ",
                "&&" to " && ",
                "||" to " || ",
                "--" to " --",
                "2>&1" to " 2>&1",
                "./" to "./",
                "../" to "../",
                "grep" to "grep -rn ",
            )) {
                Surface(
                    shape = RoundedCornerShape(8.dp),
                    color = HorusPalette.BgInteractive,
                    border = BorderStroke(1.dp, HorusPalette.KeycapHighlight),
                    modifier = Modifier
                        .minimumInteractiveComponentSize()
                        .clickable { commandInput += token },
                ) {
                    Text(
                        text = chip,
                        fontFamily = HorusFonts.Mono,
                        fontWeight = FontWeight.SemiBold,
                        fontSize = 11.5.sp,
                        color = HorusPalette.TextPrimary,
                        modifier = Modifier.padding(horizontal = 10.dp, vertical = 7.dp),
                    )
                }
            }
        }

        if (isRunning) {
            LinearProgressIndicator(
                modifier = Modifier.fillMaxWidth(),
                color = HorusPalette.AccentCyan,
                trackColor = HorusPalette.BgElevated,
            )
        }

        statusBanner?.let { msg ->
            Text(msg, fontFamily = HorusFonts.Body, fontSize = 11.5.sp, color = HorusPalette.AccentCyan)
        }

        // 3. Scrollable ANSI Command Output Blocks + Inline Error Diagnostic Cards
        Surface(
            shape = RoundedCornerShape(12.dp),
            color = HorusPalette.BgCode,
            border = BorderStroke(1.dp, HorusPalette.BorderSubtle),
            modifier = if (fillHeight) Modifier.fillMaxWidth().weight(1f) else Modifier.fillMaxWidth(),
        ) {
            // Output grows with the window instead of fixed caps; inside a scrolling parent it is
            // bounded by a share of the screen height so the nested scroll stays measurable.
            val scrollMod = if (fillHeight) {
                Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(10.dp)
            } else {
                val share = if (compactPane) 0.4f else 0.55f
                Modifier
                    .fillMaxWidth()
                    .heightIn(min = 120.dp, max = (screenHeightDp * share).dp)
                    .verticalScroll(rememberScrollState())
                    .padding(10.dp)
            }
            Column(modifier = scrollMod, verticalArrangement = Arrangement.spacedBy(10.dp)) {
                if (blocks.isEmpty() && !isRunning) {
                    Text(
                        text = "Ready. Enter a POSIX shell or HORUS command below.",
                        fontFamily = HorusFonts.Mono,
                        fontSize = 12.sp,
                        color = HorusPalette.TextMuted,
                    )
                }

                for (blk in blocks) {
                    TerminalCommandBlockCard(
                        block = blk,
                        onCopy = {
                            copyToClipboard(
                                context,
                                "HORUS Terminal Block",
                                "$ ${blk.command}\n${blk.plainOutputText()}",
                            )
                        },
                        onReRun = {
                            commandInput = blk.command
                            dispatchCommand(blk.command)
                        },
                        onApplyAutoFixCommand = { fixCmd, requiresGate, _ ->
                            commandInput = fixCmd
                            if (requiresGate) {
                                // A fix that changes things never runs by itself: it waits in the prompt, and
                                // tapping Run is the approval.
                                statusBanner = "Review this command, then tap Run to execute it."
                            } else {
                                dispatchCommand(fixCmd)
                            }
                        },
                        onStageCommandOnly = { fixCmd ->
                            commandInput = fixCmd
                            statusBanner = "Loaded suggested fix into prompt — tap Run to execute."
                        },
                        onJumpToEditorLocation = onJumpToEditorLocation,
                        onPromoteMission = onPromoteMission,
                    )
                }

                // Live streaming block while process is still running
                if (isRunning && streamingCommand.isNotBlank()) {
                    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                        Text(
                            text = "$ $streamingCommand",
                            fontFamily = HorusFonts.Mono,
                            fontWeight = FontWeight.Bold,
                            fontSize = 12.sp,
                            color = HorusPalette.AccentCyan,
                        )
                        for (ln in streamingLines) {
                            val defaultCol = if (ln.stream == TerminalStreamKind.STDERR) HorusPalette.ErrorRose else HorusPalette.TextPrimary
                            Text(
                                text = HorusAnsiParser.toAnnotatedString(ln.rawText, defaultCol),
                                fontFamily = HorusFonts.Mono,
                                fontSize = 11.5.sp,
                                lineHeight = 17.sp,
                            )
                        }
                    }
                }
            }
        }

        // 4. Interactive POSIX Shell Input Prompt
        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            OutlinedTextField(
                value = commandInput,
                onValueChange = { commandInput = it },
                placeholder = {
                    Text(
                        "Enter POSIX / bash or horus command…",
                        fontFamily = HorusFonts.Mono,
                        fontSize = 12.sp,
                    )
                },
                prefix = {
                    Text(
                        "$ ",
                        fontFamily = HorusFonts.Mono,
                        fontWeight = FontWeight.Bold,
                        color = HorusPalette.VerifiedGreen,
                    )
                },
                textStyle = TextStyle(
                    fontFamily = HorusFonts.Mono,
                    fontSize = 12.5.sp,
                    color = HorusPalette.TextPrimary,
                ),
                singleLine = true,
                keyboardOptions = KeyboardOptions(imeAction = ImeAction.Send),
                keyboardActions = KeyboardActions(
                    onSend = {
                        val toRun = commandInput
                        commandInput = ""
                        dispatchCommand(toRun)
                    }
                ),
                modifier = Modifier.weight(1f).testTag("terminal_command_input"),
            )
            Button(
                enabled = commandInput.isNotBlank() && !isRunning,
                onClick = {
                    val toRun = commandInput
                    commandInput = ""
                    dispatchCommand(toRun)
                },
                modifier = Modifier.testTag("terminal_run_btn"),
            ) {
                Icon(Icons.Default.PlayArrow, contentDescription = "Execute command")
                Spacer(Modifier.width(4.dp))
                Text("Run", fontWeight = FontWeight.SemiBold)
            }
        }
    }
}

@Composable
private fun TerminalCommandBlockCard(
    block: TerminalCommandBlock,
    onCopy: () -> Unit,
    onReRun: () -> Unit,
    onApplyAutoFixCommand: (command: String, requiresGate: Boolean, title: String) -> Unit,
    onStageCommandOnly: (command: String) -> Unit,
    onJumpToEditorLocation: ((filePath: String, line1Based: Int, col1Based: Int) -> Unit)?,
    onPromoteMission: ((MissionDraftSeed) -> Unit)?,
) {
    val exit = block.exitCode ?: 0
    val isError = exit != 0 || block.diagnostics.isNotEmpty()
    Surface(
        shape = RoundedCornerShape(10.dp),
        color = HorusPalette.BgCard.copy(alpha = 0.72f),
        border = BorderStroke(
            1.dp,
            if (isError) HorusPalette.ErrorRose.copy(alpha = 0.48f) else HorusPalette.BorderSubtle,
        ),
        modifier = Modifier.fillMaxWidth(),
    ) {
        Column(Modifier.padding(9.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                Text(
                    text = "$ ${block.command}",
                    fontFamily = HorusFonts.Mono,
                    fontWeight = FontWeight.Bold,
                    fontSize = 12.sp,
                    color = if (isError) HorusPalette.WarningAmber else HorusPalette.AccentCyan,
                    modifier = Modifier.weight(1f),
                    maxLines = 2,
                    overflow = TextOverflow.Ellipsis,
                )
                StatusBadge(
                    text = "${block.backendLabel} • ${block.durationMs}ms • exit=$exit" +
                        if (block.runCount > 1) " • ran ${block.runCount}×" else "",
                    color = if (exit == 0) HorusPalette.VerifiedGreen else HorusPalette.ErrorRose,
                )
                IconButton(onClick = onCopy) {
                    Icon(
                        Icons.Default.ContentCopy,
                        contentDescription = "Copy command output block",
                        tint = HorusPalette.TextSecondary,
                        modifier = Modifier.size(18.dp),
                    )
                }
                IconButton(onClick = onReRun) {
                    Icon(
                        Icons.Default.Replay,
                        contentDescription = "Re-run command",
                        tint = HorusPalette.AccentCyan,
                        modifier = Modifier.size(18.dp),
                    )
                }
            }

            if (block.lines.isNotEmpty()) {
                SelectionContainer {
                    Column(
                        modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
                        verticalArrangement = Arrangement.spacedBy(2.dp),
                    ) {
                        for (ln in block.lines) {
                            val defaultColor = when (ln.stream) {
                                TerminalStreamKind.STDERR -> HorusPalette.ErrorRose
                                TerminalStreamKind.SYSTEM -> HorusPalette.AccentCyan
                                TerminalStreamKind.STDOUT -> HorusPalette.TextPrimary
                            }
                            Text(
                                text = HorusAnsiParser.toAnnotatedString(ln.rawText, defaultColor),
                                fontFamily = HorusFonts.Mono,
                                fontSize = 11.5.sp,
                                lineHeight = 17.sp,
                            )
                        }
                    }
                }
            } else {
                Text(
                    text = "(completed with empty stdout)",
                    fontFamily = HorusFonts.Mono,
                    fontSize = 11.sp,
                    color = HorusPalette.TextMuted,
                )
            }

            // Automated Inline Error Diagnostic Cards
            for (diag in block.diagnostics) {
                var showFixPreview by rememberSaveable(diag.id) { mutableStateOf(false) }
                HorizontalDivider(color = HorusPalette.ErrorRose.copy(alpha = 0.3f))
                Surface(
                    shape = RoundedCornerShape(10.dp),
                    color = HorusPalette.ErrorRose.copy(alpha = 0.10f),
                    border = BorderStroke(1.dp, HorusPalette.ErrorRose.copy(alpha = 0.50f)),
                    modifier = Modifier.fillMaxWidth().testTag("terminal_diagnostic_card_${diag.category.name.lowercase()}"),
                ) {
                    Column(Modifier.padding(9.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        Row(
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(6.dp),
                        ) {
                            Icon(
                                Icons.Default.AutoFixHigh,
                                contentDescription = null,
                                tint = HorusPalette.WarningAmber,
                                modifier = Modifier.size(16.dp),
                            )
                            Text(
                                text = diag.summary,
                                fontFamily = HorusFonts.Display,
                                fontWeight = FontWeight.SemiBold,
                                fontSize = 12.5.sp,
                                color = HorusPalette.TextPrimary,
                                modifier = Modifier.weight(1f),
                            )
                            StatusBadge(diag.category.badge, HorusPalette.ErrorRose)
                        }

                        Text(
                            text = diag.rootCause,
                            fontFamily = HorusFonts.Body,
                            fontSize = 11.5.sp,
                            color = HorusPalette.TextSecondary,
                        )

                        AnimatedVisibility(visible = showFixPreview) {
                            Surface(
                                shape = RoundedCornerShape(8.dp),
                                color = HorusPalette.BgCode,
                                border = BorderStroke(1.dp, HorusPalette.BorderAccent),
                                modifier = Modifier.fillMaxWidth(),
                            ) {
                                Column(Modifier.padding(8.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                                    Text(
                                        text = "ADVISORY FIX PREVIEW (SUGGEST — FAIL-CLOSED)",
                                        fontFamily = HorusFonts.Mono,
                                        fontSize = 10.sp,
                                        color = HorusPalette.AccentCyan,
                                    )
                                    diag.suggestedCommand?.let { cmd ->
                                        Text(
                                            text = "$ $cmd",
                                            fontFamily = HorusFonts.Mono,
                                            fontSize = 11.5.sp,
                                            color = HorusPalette.VerifiedGreen,
                                        )
                                    }
                                    diag.suggestedPatchNote?.let { note ->
                                        Text(
                                            text = note,
                                            fontFamily = HorusFonts.Body,
                                            fontSize = 11.sp,
                                            color = HorusPalette.TextSecondary,
                                        )
                                    }
                                }
                            }
                        }

                        Row(
                            modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
                            horizontalArrangement = Arrangement.spacedBy(6.dp),
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            if (diag.targetFile != null && onJumpToEditorLocation != null) {
                                val line = diag.lineNumber ?: 1
                                val col = diag.columnNumber ?: 1
                                Button(
                                    onClick = { onJumpToEditorLocation(diag.targetFile, line, col) },
                                    colors = ButtonDefaults.buttonColors(
                                        containerColor = HorusPalette.AccentCyan,
                                        contentColor = HorusPalette.BgCode,
                                    ),
                                    modifier = Modifier.testTag("diagnostic_jump_editor_btn"),
                                ) {
                                    Icon(Icons.Default.OpenInNew, contentDescription = null, modifier = Modifier.size(15.dp))
                                    Spacer(Modifier.width(4.dp))
                                    Text("Jump to ${diag.targetFile.substringAfterLast('/')}:$line", fontSize = 11.5.sp)
                                }
                            }

                            FilledTonalButton(
                                onClick = { showFixPreview = !showFixPreview },
                            ) {
                                Text(if (showFixPreview) "Hide Fix" else "Preview Fix", fontSize = 11.5.sp)
                            }

                            diag.suggestedCommand?.let { fixCmd ->
                                OutlinedButton(
                                    onClick = {
                                        onApplyAutoFixCommand(fixCmd, diag.requiresApprovalGate, diag.autoFixLabel)
                                    },
                                    modifier = Modifier.testTag("diagnostic_guarded_rerun_btn"),
                                ) {
                                    if (diag.requiresApprovalGate) {
                                        Icon(Icons.Default.Security, contentDescription = null, modifier = Modifier.size(15.dp))
                                        Spacer(Modifier.width(4.dp))
                                        Text("Stage Gate Fix", fontSize = 11.5.sp)
                                    } else {
                                        Text(diag.autoFixLabel, fontSize = 11.5.sp)
                                    }
                                }

                                TextButton(onClick = { onStageCommandOnly(fixCmd) }) {
                                    Text("Edit in Prompt", fontSize = 11.sp)
                                }
                            }

                            if (onPromoteMission != null) {
                                TextButton(
                                    onClick = {
                                        onPromoteMission(
                                            MissionDraftSeed(
                                                title = "Fix: ${diag.summary.take(52)}",
                                                objective = "Command: ${block.command}\nExit: $exit\nRoot cause: ${diag.rootCause}\nOutput:\n${block.plainOutputText().take(600)}",
                                            )
                                        )
                                    },
                                ) {
                                    Text("+ Mission", fontSize = 11.sp)
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}
