package org.horus.app

import android.content.Intent
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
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
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.AutoAwesome
import androidx.compose.material.icons.filled.Code
import androidx.compose.material.icons.filled.Dashboard
import androidx.compose.material.icons.filled.Groups
import androidx.compose.material.icons.filled.Mic
import androidx.compose.material.icons.filled.Science
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material.icons.filled.Terminal
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.NavigationRail
import androidx.compose.material3.NavigationRailItem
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
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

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
                    Box(Modifier.safeDrawingPadding()) {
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
            incomingTab.value = if (looksQuantum) HorusModeTab.RESEARCH else HorusModeTab.INTELLIGENCE
            incomingCaptureBar.value = isExternalShareOrSelect || tabRaw.isNullOrBlank()
        }
        if (!text.isNullOrBlank()) {
            incomingText.value = text.toString()
        }
    }
}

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

    val initialTab = remember {
        val hasEndpoint = coordinator.prefs.loadBetaEndpoint() != null || coordinator.prefs.loadAlphaEndpoint() != null
        val hasCachedBrief = coordinator.prefs.loadCachedBrief().first != null
        if (hasEndpoint || hasCachedBrief) HorusModeTab.BRIEF else HorusModeTab.SETTINGS
    }
    var activeTab by rememberSaveable { mutableStateOf(initialTab) }
    var activeSessionId by rememberSaveable { mutableStateOf<String?>(null) }
    var internalDraft by rememberSaveable { mutableStateOf("") }
    var lastCapturedText by rememberSaveable { mutableStateOf("") }
    var connectivity by remember { mutableStateOf<NodeConnectivitySnapshot?>(null) }
    var probeTick by remember { mutableIntStateOf(0) }
    var promoteSeed by remember { mutableStateOf<MissionDraftSeed?>(null) }
    val snackbarHostState = remember { SnackbarHostState() }
    val scope = rememberCoroutineScope()
    val effectiveDraft = incomingDraft.ifBlank { internalDraft }
    val consumeEffectiveDraft: () -> Unit = {
        onConsumeDraft()
        internalDraft = ""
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
        val unfoldedWide = maxWidth >= 600.dp

        Row(Modifier.fillMaxSize()) {
            if (unfoldedWide) {
                NavigationRail(containerColor = HorusPalette.BgCard) {
                    for (tab in HorusModeTab.entries) {
                        NavigationRailItem(
                            selected = activeTab == tab,
                            onClick = { activeTab = tab },
                            icon = { Icon(iconForTab(tab), contentDescription = tab.label) },
                            label = { Text(tab.shortLabel, fontSize = 10.5.sp) },
                        )
                    }
                }
                VerticalDivider(color = HorusPalette.BorderSubtle)
            }

            Column(Modifier.weight(1f).fillMaxHeight()) {
                // Shared top workstation status bar
                Surface(color = HorusPalette.BgCard) {
                    Row(
                        modifier = Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 8.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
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
                                fontFamily = FontFamily.Monospace,
                                fontSize = 14.sp,
                                color = HorusPalette.TextPrimary,
                            )
                            val activeModelLabel = coordinator.prefs.primaryModel.ifBlank { "auto-12gb" }
                            Text(
                                text = "Local model: $activeModelLabel",
                                fontSize = 10.5.sp,
                                fontFamily = FontFamily.Monospace,
                                color = HorusPalette.TextMuted,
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
                        if ((connectivity?.offlineQueueCount ?: 0) > 0) {
                            StatusBadge("${connectivity?.offlineQueueCount}Q", HorusPalette.WarningAmber)
                        }
                        androidx.compose.material3.FilledTonalButton(
                            onClick = {
                                promoteSeed = MissionDraftSeed(title = "", objective = incomingDraft)
                            },
                        ) {
                            Text("+ Mission", fontSize = 12.sp)
                        }
                    }
                }
                HorizontalDivider(color = HorusPalette.BorderSubtle)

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
                            androidx.compose.material3.FilledTonalButton(onClick = {
                                internalDraft = "__COMPILE_DNA__:$lastCapturedText"
                                activeTab = HorusModeTab.RESEARCH
                                onDismissCaptureBanner()
                            }) {
                                Text("🧬 Compile DNA", fontSize = 11.5.sp)
                            }
                            TextButton(onClick = {
                                promoteSeed = MissionDraftSeed(
                                    title = lastCapturedText.lineSequence().firstOrNull().orEmpty().take(56),
                                    objective = lastCapturedText,
                                )
                                onDismissCaptureBanner()
                            }) {
                                Text("🚀 + Mission", fontSize = 11.5.sp)
                            }
                            TextButton(onClick = {
                                internalDraft = lastCapturedText
                                activeTab = HorusModeTab.INTELLIGENCE
                                onDismissCaptureBanner()
                            }) {
                                Text("✨ Dual Intel", fontSize = 11.5.sp)
                            }
                            TextButton(onClick = onDismissCaptureBanner) {
                                Text("✕", fontSize = 12.sp, color = HorusPalette.TextMuted)
                            }
                        }
                    }
                    HorizontalDivider(color = HorusPalette.BorderSubtle)
                }

                Box(Modifier.weight(1f).fillMaxWidth()) {
                    when (activeTab) {
                        HorusModeTab.BRIEF -> DailyBriefScreen(
                            coordinator = coordinator,
                            isis = isis,
                            onNavigate = { activeTab = it },
                            onPromoteSeed = { promoteSeed = it },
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
                        HorusModeTab.WORKFORCE -> WorkforceScreen(coordinator = coordinator)
                        HorusModeTab.TERMINAL -> TerminalScreen(
                            coordinator = coordinator,
                            activeSessionId = activeSessionId,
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
                    SnackbarHost(
                        hostState = snackbarHostState,
                        modifier = Modifier.align(Alignment.BottomCenter),
                    )
                }

                // Folded cover screen (<600dp): one-handed thumb navigation bar at bottom
                if (!unfoldedWide) {
                    HorizontalDivider(color = HorusPalette.BorderSubtle)
                    Surface(color = HorusPalette.BgCard) {
                        Row(
                            modifier = Modifier
                                .fillMaxWidth()
                                .horizontalScroll(rememberScrollState())
                                .padding(horizontal = 8.dp, vertical = 6.dp),
                            horizontalArrangement = Arrangement.spacedBy(6.dp),
                        ) {
                            for (tab in HorusModeTab.entries) {
                                FilterChip(
                                    selected = activeTab == tab,
                                    onClick = { activeTab = tab },
                                    leadingIcon = { Icon(iconForTab(tab), contentDescription = null) },
                                    label = { Text(tab.shortLabel, fontSize = 11.5.sp) },
                                )
                            }
                        }
                    }
                }
            }
        }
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
    HorusModeTab.BRIEF -> Icons.Default.Dashboard
    HorusModeTab.INTELLIGENCE -> Icons.Default.AutoAwesome
    HorusModeTab.DEVELOPER -> Icons.Default.Code
    HorusModeTab.RESEARCH -> Icons.Default.Science
    HorusModeTab.WORKFORCE -> Icons.Default.Groups
    HorusModeTab.TERMINAL -> Icons.Default.Terminal
    HorusModeTab.ISIS -> Icons.Default.Mic
    HorusModeTab.SETTINGS -> Icons.Default.Settings
}
