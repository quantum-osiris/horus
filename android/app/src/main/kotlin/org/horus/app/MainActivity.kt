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
import androidx.compose.foundation.background
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.isImeVisible
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.AutoAwesome
import androidx.compose.material.icons.filled.Code
import androidx.compose.material.icons.filled.Dashboard
import androidx.compose.material.icons.filled.DeveloperBoard
import androidx.compose.material.icons.filled.DevicesFold
import androidx.compose.material.icons.filled.Groups
import androidx.compose.material.icons.filled.Mic
import androidx.compose.material.icons.filled.PhoneAndroid
import androidx.compose.material.icons.filled.Science
import androidx.compose.material.icons.filled.Search
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material.icons.filled.Terminal
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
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
import androidx.lifecycle.lifecycleScope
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
    private val incomingText = mutableStateOf<TabDraft?>(null)
    private val incomingCaptureBar = mutableStateOf(false)

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        if (savedInstanceState == null) consumeIntent(intent)
        setContent {
            HorusWorkstationTheme {
                Surface(Modifier.fillMaxSize(), color = HorusPalette.BgCanvas) {
                    // Edge-to-edge is on, so keep content clear of the status bar, the navigation bar or taskbar,
                    // display cutouts and the system keyboard in every posture, not only when the bottom bar shows.
                    Box(Modifier.fillMaxSize().windowInsetsPadding(WindowInsets.safeDrawing)) {
                        HorusWorkstationShell(
                            requestedTab = incomingTab.value,
                            onConsumedTab = { incomingTab.value = null },
                            handoff = incomingText.value,
                            showCaptureBanner = incomingCaptureBar.value,
                            onDismissCaptureBanner = { incomingCaptureBar.value = false },
                            onConsumeDraft = { incomingText.value = null },
                        )
                    }
                }
            }
        }
    }

    override fun onStart() {
        super.onStart()
        AndroidUpdates.restore(applicationContext)
        lifecycleScope.launch { AndroidUpdates.main.check() }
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
            incomingTab.value?.let { incomingText.value = TabDraft(it, text.toString()) }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class, ExperimentalLayoutApi::class)
@Composable
private fun HorusWorkstationShell(
    requestedTab: HorusModeTab?,
    onConsumedTab: () -> Unit,
    handoff: TabDraft?,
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
    val hardwareFold by rememberHardwareFoldFeatureSnapshot()

    val initialTab = remember {
        val hasEndpoint = coordinator.prefs.loadBetaEndpoint() != null || coordinator.prefs.loadAlphaEndpoint() != null
        val hasCachedBrief = coordinator.prefs.loadCachedBrief().first != null
        // Paired with HORUS on the PC: open on Missions, where the work is driven. Not paired yet: the
        // phone-only editor still works offline.
        if (hasEndpoint) HorusModeTab.DEVELOPER else if (hasCachedBrief) HorusModeTab.BRIEF else HorusModeTab.WORKSTATION
    }
    var activeTab by rememberSaveable { mutableStateOf(initialTab) }
    val updateLauncher = rememberAndroidUpdateLauncher()
    var postureOverride by rememberSaveable { mutableStateOf(layoutStore.postureOverride) }
    var activeNexusProfile by rememberSaveable { mutableStateOf(WorkstationNexusProfile.PYTHON) }
    var showCommandPalette by rememberSaveable { mutableStateOf(false) }
    val lastTabPerDestination = remember { mutableStateMapOf<HorusDestination, HorusModeTab>() }
    var approvalRevision by remember { mutableIntStateOf(0) }
    var activeSessionId by rememberSaveable { mutableStateOf<String?>(null) }
    var internalDraft by rememberSaveable { mutableStateOf<TabDraft?>(null) }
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
    val incomingDraft = handoff?.text.orEmpty()
    val pendingDraft = handoff ?: internalDraft
    val consumeEffectiveDraft: () -> Unit = {
        onConsumeDraft()
        internalDraft = null
    }
    val routeDraftToTab: (HorusModeTab, String) -> Unit = { target, text ->
        onConsumeDraft()
        internalDraft = TabDraft(target, text)
        activeTab = target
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

    BackHandler(enabled = activeTab != initialTab) {
        activeTab = initialTab
    }

    LaunchedEffect(activeTab) {
        lastTabPerDestination[HorusDestination.of(activeTab)] = activeTab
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

        val activeDestination = HorusDestination.of(activeTab)
        val openDestination: (HorusDestination) -> Unit = { dest ->
            activeTab = dest.tabToOpen(lastTabPerDestination[dest])
        }

        Row(Modifier.fillMaxSize()) {
            // Five places instead of ten screens; places with more than one screen get a switch under the header.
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
                    for (dest in HorusDestination.NAVIGATION) {
                        NavigationRailItem(
                            selected = activeDestination == dest,
                            onClick = { openDestination(dest) },
                            icon = { Icon(iconForDestination(dest), contentDescription = dest.label) },
                            label = { Text(dest.label, fontFamily = HorusFonts.Body, fontSize = 11.sp) },
                            colors = railColors,
                            modifier = Modifier.testTag("nav_rail_${dest.id}"),
                        )
                    }
                }
                VerticalDivider(color = HorusPalette.BorderSubtle)
            }

            Column(Modifier.weight(1f).fillMaxHeight()) {
                Surface(color = HorusPalette.BgCard) {
                    Column {
                        Row(
                            modifier = Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 6.dp),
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
                                    text = "${resolvedPosture.mode.badgeNumber} ${resolvedPosture.mode.shortLabel} • $activeModelLabel",
                                    fontSize = 10.sp,
                                    fontFamily = HorusFonts.Mono,
                                    color = HorusPalette.TextMuted,
                                    maxLines = 1,
                                    overflow = TextOverflow.Ellipsis,
                                )
                            }
                            val betaUp = connectivity?.betaOnline == true
                            val alphaUp = connectivity?.alphaOllamaOnline == true || connectivity?.alphaHorusOnline == true
                            TextButton(onClick = { probeTick++ }) {
                                StatusBadge(
                                    text = when {
                                        betaUp && alphaUp -> "β•α ONLINE"
                                        betaUp -> "β PC LINK"
                                        alphaUp -> "α LOCAL"
                                        else -> "OFFLINE"
                                    },
                                    color = if (betaUp || alphaUp) HorusPalette.VerifiedGreen else HorusPalette.WarningAmber,
                                    showDot = true,
                                )
                            }
                            val queued = connectivity?.offlineQueueCount ?: 0
                            if (queued > 0) {
                                StatusBadge("$queued queued", HorusPalette.WarningAmber)
                            }
                            IconButton(
                                onClick = { showCommandPalette = true },
                                modifier = Modifier.testTag("global_command_palette_button"),
                            ) {
                                Icon(
                                    imageVector = Icons.Default.Search,
                                    contentDescription = "Search commands and screens",
                                    tint = HorusPalette.AccentCyan,
                                )
                            }
                            IconButton(
                                onClick = { activeTab = HorusModeTab.SETTINGS },
                                modifier = Modifier.testTag("header_setup_button"),
                            ) {
                                Icon(
                                    imageVector = Icons.Default.Settings,
                                    contentDescription = "Workstation setup",
                                    tint = if (activeTab == HorusModeTab.SETTINGS) HorusPalette.AccentCyan else HorusPalette.TextMuted,
                                )
                            }
                            if (unfoldedWide) {
                                FilledTonalButton(
                                    onClick = { promoteSeed = MissionDraftSeed(title = "", objective = incomingDraft) },
                                ) {
                                    Text("+ Mission", fontSize = 12.sp)
                                }
                            } else {
                                IconButton(
                                    onClick = { promoteSeed = MissionDraftSeed(title = "", objective = incomingDraft) },
                                ) {
                                    Icon(Icons.Default.Add, contentDescription = "New mission", tint = HorusPalette.AccentCyan)
                                }
                            }
                        }
                        if (activeDestination.hasSwitch) {
                            Row(
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .horizontalScroll(rememberScrollState())
                                    .padding(start = 12.dp, end = 12.dp, bottom = 6.dp)
                                    .testTag("destination_switch_${activeDestination.id}"),
                                horizontalArrangement = Arrangement.spacedBy(6.dp),
                            ) {
                                for (tab in activeDestination.tabs) {
                                    FilterChip(
                                        selected = activeTab == tab,
                                        onClick = { activeTab = tab },
                                        label = { Text(tab.switchLabel, fontSize = 12.sp) },
                                        leadingIcon = {
                                            Icon(iconForTab(tab), contentDescription = null, modifier = Modifier.size(16.dp))
                                        },
                                        modifier = Modifier.testTag("switch_${tab.id}"),
                                    )
                                }
                            }
                        }
                        Box(
                            modifier = Modifier
                                .fillMaxWidth()
                                .height(1.dp)
                                .background(
                                    Brush.horizontalGradient(
                                        listOf(
                                            HorusPalette.AccentCyan.copy(alpha = 0.6f),
                                            HorusPalette.VerifiedGreen.copy(alpha = 0.35f),
                                            HorusPalette.BorderSubtle,
                                        )
                                    )
                                ),
                        )
                    }
                }

                AndroidUpdateBanner(
                    visible = activeTab != HorusModeTab.SETTINGS && !WindowInsets.isImeVisible,
                    onDetails = { activeTab = HorusModeTab.SETTINGS },
                    onUpdate = {
                        activeTab = HorusModeTab.SETTINGS
                        updateLauncher.start()
                    },
                )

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
                                routeDraftToTab(HorusModeTab.IDE, "__COMPILE_DNA__:$lastCapturedText")
                                onDismissCaptureBanner()
                            }) {
                                Text("Open in IDE", fontSize = 11.5.sp)
                            }
                            TextButton(onClick = {
                                routeDraftToTab(HorusModeTab.RESEARCH, "__COMPILE_DNA__:$lastCapturedText")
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
                                routeDraftToTab(HorusModeTab.INTELLIGENCE, lastCapturedText)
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
                        val effectiveDraft = pendingDraft?.textFor(targetTab).orEmpty()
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
                            HorusModeTab.PHONE -> HorusChatScreen(
                                coordinator = coordinator,
                                onOpenSettings = { activeTab = HorusModeTab.SETTINGS },
                                onOpenPalette = { showCommandPalette = true },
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
                                onPromoteSeed = { promoteSeed = it },
                            )
                            HorusModeTab.ISIS -> IsisScreen(
                                coordinator = coordinator,
                                isis = isis,
                                incomingDraft = effectiveDraft,
                                onConsumeIncomingDraft = consumeEffectiveDraft,
                                onRouteDraftToTab = routeDraftToTab,
                                onPromoteSeed = { promoteSeed = it },
                            )
                            HorusModeTab.SETTINGS -> SettingsScreen(
                                updateLauncher = updateLauncher,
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

                // Folded: the same places as the rail, with no extra drawer. Hidden while the system keyboard
                // is open so the editor and chat boxes keep the space.
                if (!unfoldedWide && !WindowInsets.isImeVisible) {
                    HorizontalDivider(color = HorusPalette.BorderSubtle)
                    val navColors = NavigationBarItemDefaults.colors(
                        selectedIconColor = HorusPalette.AccentCyan,
                        selectedTextColor = HorusPalette.AccentCyan,
                        indicatorColor = HorusPalette.AccentCyan.copy(alpha = 0.16f),
                        unselectedIconColor = HorusPalette.TextMuted,
                        unselectedTextColor = HorusPalette.TextMuted,
                    )
                    NavigationBar(
                        containerColor = HorusPalette.BgCard,
                        // The root already pads for the navigation bar; padding here again would double it.
                        windowInsets = WindowInsets(0, 0, 0, 0),
                        modifier = Modifier.testTag("horus_compact_bottom_nav"),
                    ) {
                        for (dest in HorusDestination.NAVIGATION) {
                            NavigationBarItem(
                                selected = activeDestination == dest,
                                onClick = { openDestination(dest) },
                                icon = { Icon(iconForDestination(dest), contentDescription = dest.label) },
                                label = { Text(dest.label, fontFamily = HorusFonts.Body, fontSize = 11.sp) },
                                colors = navColors,
                                modifier = Modifier.testTag("compact_nav_${dest.id}"),
                            )
                        }
                    }
                }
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
                    // DEVELOPER is the "HORUS Chat" screen and the first screen of Missions.
                    "tab_chat" -> activeTab = HorusModeTab.DEVELOPER
                    "tab_phone" -> activeTab = HorusModeTab.PHONE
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
                    "action_new_mission" -> promoteSeed = MissionDraftSeed(title = "", objective = pendingDraft?.text.orEmpty())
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

private fun iconForDestination(dest: HorusDestination): ImageVector = when (dest) {
    HorusDestination.MISSIONS -> Icons.Default.AutoAwesome
    HorusDestination.CODE -> Icons.Default.DevicesFold
    HorusDestination.QUANTUM -> Icons.Default.Science
    HorusDestination.EQD -> Icons.Default.Groups
    HorusDestination.BRIEF -> Icons.Default.Dashboard
    HorusDestination.SETUP -> Icons.Default.Settings
}

private fun iconForTab(tab: HorusModeTab): ImageVector = when (tab) {
    HorusModeTab.WORKSTATION -> Icons.Default.DevicesFold
    HorusModeTab.BRIEF -> Icons.Default.Dashboard
    HorusModeTab.IDE -> Icons.Default.DeveloperBoard
    HorusModeTab.INTELLIGENCE -> Icons.Default.AutoAwesome
    HorusModeTab.PHONE -> Icons.Default.PhoneAndroid
    HorusModeTab.DEVELOPER -> Icons.Default.Code
    HorusModeTab.RESEARCH -> Icons.Default.Science
    HorusModeTab.WORKFORCE -> Icons.Default.Groups
    HorusModeTab.TERMINAL -> Icons.Default.Terminal
    HorusModeTab.ISIS -> Icons.Default.Mic
    HorusModeTab.SETTINGS -> Icons.Default.Settings
}
