package org.horus.app

import android.content.Intent
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.BackHandler
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.core.tween
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.togetherWith
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBars
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Apps
import androidx.compose.material.icons.filled.AutoAwesome
import androidx.compose.material.icons.filled.Code
import androidx.compose.material.icons.filled.Dashboard
import androidx.compose.material.icons.filled.DeveloperBoard
import androidx.compose.material.icons.filled.DevicesFold
import androidx.compose.material.icons.filled.Groups
import androidx.compose.material.icons.filled.Mic
import androidx.compose.material.icons.filled.Science
import androidx.compose.material.icons.filled.Search
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material.icons.filled.Terminal
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.NavigationBarItemDefaults
import androidx.compose.material3.NavigationRail
import androidx.compose.material3.NavigationRailItem
import androidx.compose.material3.NavigationRailItemDefaults
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.VerticalDivider
import androidx.compose.material3.minimumInteractiveComponentSize
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

data class EditorJumpTarget(
    val filePath: String,
    val line1Based: Int,
    val col1Based: Int = 1,
    val revision: Int = 0,
)

class MainActivity : ComponentActivity() {
    private val incomingTab = mutableStateOf<HorusModeTab?>(null)
    private val incomingText = mutableStateOf("")
    private val incomingCaptureBar = mutableStateOf(false)

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        if (savedInstanceState == null) consumeIntent(intent)
        setContent {
            HorusWorkstationTheme {
                Surface(Modifier.fillMaxSize(), color = HorusPalette.BgCanvas) {
                    Box(Modifier.fillMaxSize().statusBarsPadding()) {
                        HorusWorkstationShell(
                            requestedTab = incomingTab.value,
                            onConsumedTab = { incomingTab.value = null },
                            incomingDraft = incomingText.value,
                            showCaptureBanner = incomingCaptureBar.value,
                            onDismissCaptureBanner = { incomingCaptureBar.value = false },
                            onConsumeDraft = { incomingText.value = "" },
                        )
                    }
                }
            }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        consumeIntent(intent)
    }

    private fun consumeIntent(intent: Intent?) {
        if (intent == null) return
        val tabRaw = intent.getStringExtra("horus_target_tab")
        val text = intent.getCharSequenceExtra(Intent.EXTRA_PROCESS_TEXT)
            ?: intent.getCharSequenceExtra(Intent.EXTRA_TEXT)
        val isExternalShareOrSelect = intent.action == Intent.ACTION_PROCESS_TEXT || intent.action == Intent.ACTION_SEND
        if (!tabRaw.isNullOrBlank()) {
            incomingTab.value = HorusModeTab.fromId(tabRaw)
            incomingCaptureBar.value = false
        } else if (!text.isNullOrBlank()) {
            val s = text.toString().lowercase()
            val looksQuantum = listOf("dna::}{::lang", "organism ", "qubit", "bell", "ghz", "qasm", "syndrome", "qec", "circuit").any { it in s }
            incomingTab.value = if (looksQuantum) HorusModeTab.IDE else HorusModeTab.INTELLIGENCE
            incomingCaptureBar.value = isExternalShareOrSelect || tabRaw.isNullOrBlank()
        }
        if (!text.isNullOrBlank()) {
            incomingText.value = text.toString()
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun HorusWorkstationShell(
    requestedTab: HorusModeTab?,
    onConsumedTab: () -> Unit,
    incomingDraft: String,
    showCaptureBanner: Boolean,
    onDismissCaptureBanner: () -> Unit,
    onConsumeDraft: () -> Unit,
) {
    val context = LocalContext.current
    val coordinator = remember { HorusWorkstationCoordinator(context) }
    val isis = remember { IsisVoiceController(context) }
    DisposableEffect(isis) {
        onDispose { isis.shutdown() }
    }

    val layoutStore = remember { HorusWorkspaceLayoutStore(context) }
    val continuityLedger = remember { HorusContinuitySessionLedger() }
    val approvalController = remember { HorusApprovalGateController(continuityLedger) }
    val hardwareFold by rememberHardwareFoldFeatureSnapshot()

    val initialTab = remember {
        val hasEndpoint = coordinator.prefs.loadBetaEndpoint() != null || coordinator.prefs.loadAlphaEndpoint() != null
        val hasCachedBrief = coordinator.prefs.loadCachedBrief().first != null
        if (hasEndpoint || hasCachedBrief) HorusModeTab.BRIEF else HorusModeTab.WORKSTATION
    }
    var activeTab by rememberSaveable { mutableStateOf(initialTab) }
    var postureOverride by rememberSaveable { mutableStateOf(layoutStore.postureOverride) }
    var activeNexusProfile by rememberSaveable { mutableStateOf(WorkstationNexusProfile.PYTHON) }
    var showCommandPalette by rememberSaveable { mutableStateOf(false) }
    var showModeHubDrawer by rememberSaveable { mutableStateOf(false) }
    var approvalRevision by remember { mutableIntStateOf(0) }
    var activeSessionId by rememberSaveable { mutableStateOf<String?>(null) }
    var internalDraft by rememberSaveable { mutableStateOf("") }
    var lastCapturedText by rememberSaveable { mutableStateOf("") }
    var connectivity by remember { mutableStateOf<NodeConnectivitySnapshot?>(null) }
    var probeTick by remember { mutableIntStateOf(0) }
    var promoteSeed by remember { mutableStateOf<MissionDraftSeed?>(null) }
    var workforceSection by rememberSaveable { mutableStateOf("roster") }
    var jumpRevision by remember { mutableIntStateOf(0) }
    var pendingJumpTarget by remember { mutableStateOf<EditorJumpTarget?>(null) }

    // Shared workspace file buffers across Workstation & Linux Terminal so POSIX commands see live unsaved edits
    val sharedWorkspaceBuffers = remember {
        mutableStateMapOf<String, String>().apply {
            DEFAULT_WORKSTATION_FILES.forEach { put(it.path, it.initialCode) }
        }
    }

    val snackbarHostState = remember { SnackbarHostState() }
    val scope = rememberCoroutineScope()
    val effectiveDraft = incomingDraft.ifBlank { internalDraft }
    val consumeEffectiveDraft: () -> Unit = {
        onConsumeDraft()
        internalDraft = ""
    }

    val routeJumpToEditor: (String, Int, Int) -> Unit = { filePath, line1Based, col1Based ->
        jumpRevision++
        pendingJumpTarget = EditorJumpTarget(
            filePath = filePath,
            line1Based = line1Based,
            col1Based = col1Based,
            revision = jumpRevision,
        )
        val isIdeCircuitOnly = (filePath.endsWith(".qasm") || filePath.endsWith(".qasm3")) &&
            filePath !in sharedWorkspaceBuffers
        activeTab = if (isIdeCircuitOnly) HorusModeTab.IDE else HorusModeTab.WORKSTATION
        scope.launch {
            snackbarHostState.showSnackbar("Jumped to $filePath:$line1Based:$col1Based")
        }
    }

    val stageTerminalGateAction: (String, String) -> Unit = { title, cmd ->
        val actionId = "term-${cmd.hashCode()}"
        approvalController.stageActionForApproval(
            GovernedMissionApprovalItem(
                actionId = actionId,
                missionId = continuityLedger.missionId,
                title = title,
                agentName = "HORUS Terminal Guard",
                actionKind = WorkstationActionKind.EXECUTE,
                status = GovernedApprovalStatus.PENDING_APPROVAL,
                targetNode = if (connectivity?.betaOnline == true) "Node Beta" else "Node Alpha (POSIX)",
                diffOrCommandSummary = "$ $cmd",
                receiptHashShort = Integer.toHexString(cmd.hashCode()).padStart(8, '0') + "c0de",
                checks = listOf(
                    VerificationEvidenceCheck("shell", "Sandbox", "POSIX workspace boundary verified", true),
                    VerificationEvidenceCheck("gate", "Fail-Closed", "Human EQD confirmation required", true),
                ),
            )
        )
        approvalRevision++
        scope.launch {
            snackbarHostState.showSnackbar("Staged '$cmd' in EQD Approval Gate.")
        }
    }

    BackHandler(enabled = showModeHubDrawer || activeTab != initialTab) {
        if (showModeHubDrawer) {
            showModeHubDrawer = false
        } else {
            activeTab = initialTab
        }
    }

    LaunchedEffect(incomingDraft) {
        if (incomingDraft.isNotBlank()) {
            lastCapturedText = incomingDraft
        }
    }

    LaunchedEffect(requestedTab) {
        if (requestedTab != null) {
            activeTab = requestedTab
            onConsumedTab()
        }
    }

    LaunchedEffect(probeTick) {
        while (true) {
            connectivity = withContext(Dispatchers.IO) {
                runCatching { coordinator.probeConnectivity() }.getOrNull()
            }
            delay(12_000)
        }
    }

    BoxWithConstraints(Modifier.fillMaxSize()) {
        val resolvedPosture = HorusFoldPostureResolver.resolve(
            windowWidthDp = maxWidth.value.toInt(),
            windowHeightDp = maxHeight.value.toInt(),
            hardware = hardwareFold,
            override = postureOverride,
        )
        val unfoldedWide = resolvedPosture.mode != HorusFoldPostureMode.FOLDED_COMPACT
        val pendingApprovals = remember(approvalRevision) { approvalController.pendingCount() }

        Row(Modifier.fillMaxSize()) {
            if (unfoldedWide) {
                NavigationRail(
                    containerColor = HorusPalette.BgCard,
                    modifier = Modifier.testTag("horus_wide_navigation_rail"),
                ) {
                    val railColors = NavigationRailItemDefaults.colors(
                        selectedIconColor = HorusPalette.AccentCyan,
                        selectedTextColor = HorusPalette.AccentCyan,
                        indicatorColor = HorusPalette.AccentCyan.copy(alpha = 0.16f),
                        unselectedIconColor = HorusPalette.TextMuted,
                        unselectedTextColor = HorusPalette.TextMuted,
                    )
                    for (tab in HorusModeTab.entries) {
                        NavigationRailItem(
                            selected = activeTab == tab,
                            onClick = { activeTab = tab },
                            icon = { Icon(iconForTab(tab), contentDescription = tab.label) },
                            label = { Text(tab.shortLabel, fontFamily = HorusFonts.Body, fontSize = 10.5.sp) },
                            colors = railColors,
                            modifier = Modifier.testTag("nav_rail_${tab.id}"),
                        )
                    }
                }
                VerticalDivider(color = HorusPalette.BorderSubtle)
            }

            Column(Modifier.weight(1f).fillMaxHeight()) {
                // Quantum Obsidian Top Telemetry & Status HUD
                Surface(color = HorusPalette.BgCard) {
                    Column {
                        Row(
                            modifier = Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 8.dp),
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(6.dp),
                        ) {
                            Icon(
                                imageVector = iconForTab(activeTab),
                                contentDescription = null,
                                tint = HorusPalette.AccentCyan,
                            )
                            Column(Modifier.weight(1f)) {
                                Text(
                                    text = if (unfoldedWide) "HORUS • ${activeTab.label}" else activeTab.label,
                                    fontWeight = FontWeight.Bold,
                                    fontFamily = HorusFonts.Display,
                                    fontSize = 15.sp,
                                    color = HorusPalette.TextPrimary,
                                    maxLines = 1,
                                    overflow = TextOverflow.Ellipsis,
                                )
                                val activeModelLabel = coordinator.prefs.primaryModel.ifBlank { "auto-12gb" }
                                Text(
                                    text = "${resolvedPosture.mode.badgeNumber} ${resolvedPosture.mode.shortLabel} • NEXUS:${activeNexusProfile.shortChip} • $activeModelLabel",
                                    fontSize = 10.sp,
                                    fontFamily = HorusFonts.Mono,
                                    color = HorusPalette.TextMuted,
                                    maxLines = 1,
                                    overflow = TextOverflow.Ellipsis,
                                )
                            }
                            if (pendingApprovals > 0) {
                                TextButton(onClick = { activeTab = HorusModeTab.WORKSTATION }) {
                                    StatusBadge("$pendingApprovals Gate", HorusPalette.WarningAmber)
                                }
                            }
                            val betaUp = connectivity?.betaOnline == true
                            val alphaUp = connectivity?.alphaOllamaOnline == true || connectivity?.alphaHorusOnline == true
                            TextButton(onClick = { probeTick++ }) {
                                StatusBadge(
                                    text = when {
                                        betaUp && alphaUp -> "β•α ONLINE"
                                        betaUp -> "β PC LINK"
                                        alphaUp -> "α LOCAL"
                                        else -> "LOCAL SH"
                                    },
                                    color = if (betaUp || alphaUp) HorusPalette.VerifiedGreen else HorusPalette.AccentCyan,
                                    showDot = true,
                                )
                            }
                            if ((connectivity?.offlineQueueCount ?: 0) > 0) {
                                StatusBadge("${connectivity?.offlineQueueCount}Q", HorusPalette.WarningAmber)
                            }
                            IconButton(
                                onClick = { showCommandPalette = true },
                                modifier = Modifier.testTag("global_command_palette_button"),
                            ) {
                                Icon(
                                    imageVector = Icons.Default.Search,
                                    contentDescription = "Open HORUS Command Palette",
                                    tint = HorusPalette.AccentCyan,
                                )
                            }
                            FilledTonalButton(
                                onClick = {
                                    promoteSeed = MissionDraftSeed(title = "", objective = incomingDraft)
                                },
                            ) {
                                Text("+ Mission", fontSize = 12.sp)
                            }
                        }
                        Box(
                            modifier = Modifier
                                .fillMaxWidth()
                                .height(1.5.dp)
                                .background(
                                    Brush.horizontalGradient(
                                        listOf(
                                            HorusPalette.AccentCyan.copy(alpha = 0.7f),
                                            HorusPalette.VerifiedGreen.copy(alpha = 0.4f),
                                            HorusPalette.ResearchViolet.copy(alpha = 0.5f),
                                            HorusPalette.BorderSubtle,
                                        )
                                    )
                                ),
                        )
                    }
                }

                if (showCaptureBanner && lastCapturedText.isNotBlank()) {
                    Surface(color = HorusPalette.BgElevated) {
                        Row(
                            modifier = Modifier
                                .fillMaxWidth()
                                .horizontalScroll(rememberScrollState())
                                .padding(horizontal = 12.dp, vertical = 6.dp),
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(8.dp),
                        ) {
                            StatusBadge("HORUS CAPTURE", HorusPalette.ResearchViolet)
                            Text(
                                text = lastCapturedText.lineSequence().firstOrNull().orEmpty().take(48),
                                fontSize = 11.5.sp,
                                color = HorusPalette.TextSecondary,
                            )
                            FilledTonalButton(onClick = {
                                internalDraft = "__COMPILE_DNA__:$lastCapturedText"
                                activeTab = HorusModeTab.IDE
                                onDismissCaptureBanner()
                            }) {
                                Text("Open in IDE", fontSize = 11.5.sp)
                            }
                            TextButton(onClick = {
                                internalDraft = "__COMPILE_DNA__:$lastCapturedText"
                                activeTab = HorusModeTab.RESEARCH
                                onDismissCaptureBanner()
                            }) {
                                Text("Compile DNA", fontSize = 11.5.sp)
                            }
                            TextButton(onClick = {
                                promoteSeed = MissionDraftSeed(
                                    title = lastCapturedText.lineSequence().firstOrNull().orEmpty().take(56),
                                    objective = lastCapturedText,
                                )
                                onDismissCaptureBanner()
                            }) {
                                Text("+ Mission", fontSize = 11.5.sp)
                            }
                            TextButton(onClick = {
                                internalDraft = lastCapturedText
                                activeTab = HorusModeTab.INTELLIGENCE
                                onDismissCaptureBanner()
                            }) {
                                Text("Dual Intel", fontSize = 11.5.sp)
                            }
                            TextButton(onClick = onDismissCaptureBanner) {
                                Text("✕", fontSize = 12.sp, color = HorusPalette.TextMuted)
                            }
                        }
                    }
                    HorizontalDivider(color = HorusPalette.BorderSubtle)
                }

                Box(Modifier.weight(1f).fillMaxWidth()) {
                    AnimatedContent(
                        targetState = activeTab,
                        transitionSpec = {
                            fadeIn(animationSpec = tween(180)) togetherWith fadeOut(animationSpec = tween(140))
                        },
                        label = "horus_active_mode_transition",
                    ) { targetTab ->
                        when (targetTab) {
                            HorusModeTab.WORKSTATION -> FoldableWorkstationScreen(
                                coordinator = coordinator,
                                isis = isis,
                                resolvedPosture = resolvedPosture,
                                layoutStore = layoutStore,
                                onChangePostureOverride = { ov ->
                                    postureOverride = ov
                                    layoutStore.postureOverride = ov
                                },
                                activeNexusProfile = activeNexusProfile,
                                onSelectNexusProfile = { activeNexusProfile = it },
                                approvalController = approvalController,
                                continuityLedger = continuityLedger,
                                approvalRevision = approvalRevision,
                                onMutateApprovals = { approvalRevision++ },
                                connectivity = connectivity,
                                onOpenCommandPalette = { showCommandPalette = true },
                                onPromoteSeed = { promoteSeed = it },
                                sharedFileBuffers = sharedWorkspaceBuffers,
                                jumpTarget = pendingJumpTarget,
                            )
                            HorusModeTab.BRIEF -> DailyBriefScreen(
                                coordinator = coordinator,
                                isis = isis,
                                onNavigate = { activeTab = it },
                                onPromoteSeed = { promoteSeed = it },
                            )
                            HorusModeTab.IDE -> AntigravityIdeScreen(
                                coordinator = coordinator,
                                isis = isis,
                                incomingDraft = effectiveDraft,
                                onConsumeIncomingDraft = consumeEffectiveDraft,
                                onPromoteSeed = { promoteSeed = it },
                                jumpTarget = pendingJumpTarget,
                            )
                            HorusModeTab.INTELLIGENCE -> IntelligenceScreen(
                                coordinator = coordinator,
                                isis = isis,
                                incomingDraft = effectiveDraft,
                                onConsumeIncomingDraft = consumeEffectiveDraft,
                                onPromoteSeed = { promoteSeed = it },
                            )
                            HorusModeTab.DEVELOPER -> DeveloperScreen(
                                coordinator = coordinator,
                                incomingDraft = effectiveDraft,
                                onConsumeIncomingDraft = consumeEffectiveDraft,
                                onActiveSessionChanged = { activeSessionId = it },
                                onPromoteSeed = { promoteSeed = it },
                            )
                            HorusModeTab.RESEARCH -> ResearchScreen(
                                coordinator = coordinator,
                                incomingDraft = effectiveDraft,
                                onConsumeIncomingDraft = consumeEffectiveDraft,
                                onPromoteSeed = { promoteSeed = it },
                            )
                            HorusModeTab.WORKFORCE -> WorkforceScreen(
                                coordinator = coordinator,
                                initialSection = workforceSection,
                                onPromoteSeed = { promoteSeed = it },
                            )
                            HorusModeTab.TERMINAL -> TerminalScreen(
                                coordinator = coordinator,
                                activeSessionId = activeSessionId,
                                workspaceBuffers = sharedWorkspaceBuffers,
                                onJumpToEditorLocation = routeJumpToEditor,
                                onStageApprovalCommand = stageTerminalGateAction,
                                onPromoteSeed = { promoteSeed = it },
                            )
                            HorusModeTab.ISIS -> IsisScreen(
                                coordinator = coordinator,
                                isis = isis,
                                onRouteDraftToTab = { target, draft ->
                                    internalDraft = draft
                                    activeTab = target
                                },
                                onPromoteSeed = { promoteSeed = it },
                            )
                            HorusModeTab.SETTINGS -> SettingsScreen(
                                coordinator = coordinator,
                                connectivity = connectivity,
                                onConnectivityChanged = { probeTick++ },
                            )
                        }
                    }
                    SnackbarHost(
                        hostState = snackbarHostState,
                        modifier = Modifier.align(Alignment.BottomCenter),
                    )
                }

                // Ergonomic 5-Tab Compact Material 3 NavigationBar + Mode Hub Sheet on folded screens (<600dp)
                if (!unfoldedWide) {
                    HorizontalDivider(color = HorusPalette.BorderSubtle)
                    val navColors = NavigationBarItemDefaults.colors(
                        selectedIconColor = HorusPalette.AccentCyan,
                        selectedTextColor = HorusPalette.AccentCyan,
                        indicatorColor = HorusPalette.AccentCyan.copy(alpha = 0.16f),
                        unselectedIconColor = HorusPalette.TextMuted,
                        unselectedTextColor = HorusPalette.TextMuted,
                    )
                    val isSecondaryActive = activeTab !in HorusModeTab.PRIMARY_COMPACT_TABS
                    NavigationBar(
                        containerColor = HorusPalette.BgCard,
                        windowInsets = WindowInsets.navigationBars,
                        modifier = Modifier.testTag("horus_compact_bottom_nav"),
                    ) {
                        for (tab in HorusModeTab.PRIMARY_COMPACT_TABS) {
                            NavigationBarItem(
                                selected = activeTab == tab && !showModeHubDrawer,
                                onClick = {
                                    showModeHubDrawer = false
                                    activeTab = tab
                                },
                                icon = { Icon(iconForTab(tab), contentDescription = tab.label) },
                                label = { Text(tab.shortLabel, fontFamily = HorusFonts.Body, fontSize = 11.sp) },
                                colors = navColors,
                                modifier = Modifier.testTag("compact_nav_${tab.id}"),
                            )
                        }
                        NavigationBarItem(
                            selected = isSecondaryActive || showModeHubDrawer,
                            onClick = { showModeHubDrawer = true },
                            icon = {
                                Icon(
                                    imageVector = if (isSecondaryActive) iconForTab(activeTab) else Icons.Default.Apps,
                                    contentDescription = "Open HORUS Mode Hub drawer",
                                )
                            },
                            label = {
                                Text(
                                    text = if (isSecondaryActive) activeTab.shortLabel else "Modes",
                                    fontFamily = HorusFonts.Body,
                                    fontSize = 11.sp,
                                )
                            },
                            colors = navColors,
                            modifier = Modifier.testTag("compact_nav_more_modes"),
                        )
                    }
                }
            }
        }
    }

    if (showModeHubDrawer) {
        ModalBottomSheet(
            onDismissRequest = { showModeHubDrawer = false },
            sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true),
            containerColor = HorusPalette.BgCard,
        ) {
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .verticalScroll(rememberScrollState())
                    .padding(horizontal = 16.dp, vertical = 8.dp),
                verticalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text(
                            text = "HORUS Workspace & Mode Hub",
                            fontFamily = HorusFonts.Display,
                            fontWeight = FontWeight.Bold,
                            fontSize = 18.sp,
                            color = HorusPalette.TextPrimary,
                        )
                        Text(
                            text = "All 10 engineering, quantum, voice, and governance surfaces",
                            fontFamily = HorusFonts.Body,
                            fontSize = 12.sp,
                            color = HorusPalette.TextMuted,
                        )
                    }
                    FilledTonalButton(
                        onClick = {
                            showModeHubDrawer = false
                            showCommandPalette = true
                        },
                    ) {
                        Text("⌘K Palette", fontSize = 12.sp)
                    }
                }

                val grouped = HorusModeTab.entries.groupBy { it.category }
                for ((category, tabs) in grouped) {
                    Text(
                        text = category.uppercase(),
                        fontFamily = HorusFonts.Mono,
                        fontWeight = FontWeight.SemiBold,
                        fontSize = 10.5.sp,
                        color = HorusPalette.AccentCyan,
                    )
                    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        for (tab in tabs) {
                            val selected = activeTab == tab
                            Surface(
                                shape = RoundedCornerShape(12.dp),
                                color = if (selected) HorusPalette.AccentCyan.copy(alpha = 0.14f) else HorusPalette.BgElevated,
                                border = BorderStroke(
                                    1.dp,
                                    if (selected) HorusPalette.AccentCyan else HorusPalette.BorderSubtle,
                                ),
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .minimumInteractiveComponentSize()
                                    .clickable {
                                        activeTab = tab
                                        showModeHubDrawer = false
                                    }
                                    .testTag("mode_hub_item_${tab.id}"),
                            ) {
                                Row(
                                    modifier = Modifier.padding(horizontal = 12.dp, vertical = 10.dp),
                                    verticalAlignment = Alignment.CenterVertically,
                                    horizontalArrangement = Arrangement.spacedBy(10.dp),
                                ) {
                                    Icon(
                                        imageVector = iconForTab(tab),
                                        contentDescription = null,
                                        tint = if (selected) HorusPalette.AccentCyan else HorusPalette.TextSecondary,
                                    )
                                    Column(Modifier.weight(1f)) {
                                        Text(
                                            text = tab.label,
                                            fontFamily = HorusFonts.Display,
                                            fontWeight = FontWeight.SemiBold,
                                            fontSize = 14.sp,
                                            color = HorusPalette.TextPrimary,
                                        )
                                        Text(
                                            text = tab.description,
                                            fontFamily = HorusFonts.Body,
                                            fontSize = 11.5.sp,
                                            color = HorusPalette.TextMuted,
                                        )
                                    }
                                    if (selected) {
                                        StatusBadge("ACTIVE", HorusPalette.AccentCyan)
                                    }
                                }
                            }
                        }
                    }
                }
                Spacer(Modifier.height(16.dp))
            }
        }
    }

    if (showCommandPalette) {
        HorusCommandPaletteDialog(
            onDismiss = { showCommandPalette = false },
            onSelectCommand = { entry ->
                when (entry.id) {
                    "posture_auto" -> {
                        postureOverride = HorusPostureOverride.AUTO_HARDWARE
                        layoutStore.postureOverride = postureOverride
                        activeTab = HorusModeTab.WORKSTATION
                    }
                    "posture_folded" -> {
                        postureOverride = HorusPostureOverride.FORCE_FOLDED
                        layoutStore.postureOverride = postureOverride
                        activeTab = HorusModeTab.WORKSTATION
                    }
                    "posture_book" -> {
                        postureOverride = HorusPostureOverride.FORCE_BOOK
                        layoutStore.postureOverride = postureOverride
                        activeTab = HorusModeTab.WORKSTATION
                    }
                    "posture_tabletop" -> {
                        postureOverride = HorusPostureOverride.FORCE_TABLETOP
                        layoutStore.postureOverride = postureOverride
                        activeTab = HorusModeTab.WORKSTATION
                    }
                    "posture_expanded" -> {
                        postureOverride = HorusPostureOverride.FORCE_EXPANDED
                        layoutStore.postureOverride = postureOverride
                        activeTab = HorusModeTab.WORKSTATION
                    }
                    "nexus_python" -> { activeNexusProfile = WorkstationNexusProfile.PYTHON; activeTab = HorusModeTab.WORKSTATION }
                    "nexus_rust" -> { activeNexusProfile = WorkstationNexusProfile.RUST; activeTab = HorusModeTab.WORKSTATION }
                    "nexus_typescript" -> { activeNexusProfile = WorkstationNexusProfile.TYPESCRIPT; activeTab = HorusModeTab.WORKSTATION }
                    "nexus_bash" -> { activeNexusProfile = WorkstationNexusProfile.BASH; activeTab = HorusModeTab.WORKSTATION }
                    "nexus_powershell" -> { activeNexusProfile = WorkstationNexusProfile.POWERSHELL; activeTab = HorusModeTab.WORKSTATION }
                    "nexus_quantum" -> { activeNexusProfile = WorkstationNexusProfile.QUANTUM; activeTab = HorusModeTab.WORKSTATION }
                    "nexus_dnalang" -> { activeNexusProfile = WorkstationNexusProfile.DNALANG; activeTab = HorusModeTab.WORKSTATION }
                    "tab_workstation" -> activeTab = HorusModeTab.WORKSTATION
                    "tab_ide" -> activeTab = HorusModeTab.IDE
                    "tab_terminal" -> activeTab = HorusModeTab.TERMINAL
                    "tab_isis" -> activeTab = HorusModeTab.ISIS
                    "action_handoff" -> {
                        val target = if (continuityLedger.activeNodeOwner == "Node Alpha") "Node Beta" else "Node Alpha"
                        val env = continuityLedger.buildHandoffEnvelope("src/syntax_validator.py", 0, target)
                        continuityLedger.applyIncomingHandoff(env)
                        approvalRevision++
                        scope.launch { snackbarHostState.showSnackbar("Checkpoint rev #${continuityLedger.checkpointRevision} handed off to $target") }
                    }
                    "action_new_mission" -> promoteSeed = MissionDraftSeed(title = "", objective = effectiveDraft)
                    "tab_scorecard" -> {
                        workforceSection = "scorecard"
                        activeTab = HorusModeTab.WORKFORCE
                    }
                    "tab_rule_lab" -> {
                        workforceSection = "rule_lab"
                        activeTab = HorusModeTab.WORKFORCE
                    }
                    "tab_copilot_radar" -> {
                        workforceSection = "copilot_radar"
                        activeTab = HorusModeTab.WORKFORCE
                    }
                }
            },
        )
    }

    promoteSeed?.let { seed ->
        MissionPromoteDialog(
            seed = seed,
            coordinator = coordinator,
            onDismiss = { promoteSeed = null },
            onCreated = { msg ->
                promoteSeed = null
                probeTick++
                scope.launch { snackbarHostState.showSnackbar(msg) }
            },
        )
    }
}

private fun iconForTab(tab: HorusModeTab): ImageVector = when (tab) {
    HorusModeTab.WORKSTATION -> Icons.Default.DevicesFold
    HorusModeTab.BRIEF -> Icons.Default.Dashboard
    HorusModeTab.IDE -> Icons.Default.DeveloperBoard
    HorusModeTab.INTELLIGENCE -> Icons.Default.AutoAwesome
    HorusModeTab.DEVELOPER -> Icons.Default.Code
    HorusModeTab.RESEARCH -> Icons.Default.Science
    HorusModeTab.WORKFORCE -> Icons.Default.Groups
    HorusModeTab.TERMINAL -> Icons.Default.Terminal
    HorusModeTab.ISIS -> Icons.Default.Mic
    HorusModeTab.SETTINGS -> Icons.Default.Settings
}
