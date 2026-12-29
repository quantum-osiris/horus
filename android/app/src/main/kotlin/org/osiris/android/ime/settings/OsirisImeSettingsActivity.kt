package org.osiris.android.ime.settings

import android.content.pm.PackageManager
import android.Manifest
import android.content.Context
import android.os.Bundle
import org.osiris.android.ime.playKeyboardHaptic
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.AutoAwesome
import androidx.compose.material.icons.filled.CheckCircle
import androidx.compose.material.icons.filled.Cloud
import androidx.compose.material.icons.filled.Computer
import androidx.compose.material.icons.filled.ContentPaste
import androidx.compose.material.icons.filled.Keyboard
import androidx.compose.material.icons.filled.Palette
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Security
import androidx.compose.material.icons.filled.Tune
import androidx.compose.material.icons.filled.Vibration
import androidx.compose.material.icons.filled.Warning
import androidx.compose.material3.AssistChip
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Slider
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import org.osiris.android.execution.BetaClientRequestSigner
import org.osiris.android.ime.ai.BrokerAiRuntime
import org.osiris.android.ime.bridge.betaRequestSigner
import org.osiris.android.ime.cloud.CloudProvider
import org.osiris.android.ime.cloud.SovereignApiKeyVault
import org.osiris.android.ime.context.ContextPickerActivity
import org.osiris.android.ime.context.TERMUX_RUN_PERMISSION
import org.osiris.android.ime.prefs.AiBackendMode
import org.osiris.android.ime.prefs.ImeConfig
import org.osiris.android.ime.prefs.ImeLayoutMode
import org.osiris.android.ime.prefs.ImePreferencesRepository
import org.osiris.android.ime.prefs.ImeThemePreset
import org.osiris.android.ime.prefs.KeyHeightScale
import org.osiris.android.ime.prefs.SplitLayoutMode
import org.osiris.android.ime.prefs.resolveImeThemePalette
import org.osiris.android.ime.privacy.HostVerificationSnapshot
import org.osiris.android.ime.privacy.SovereignHostVerifier
import org.osiris.android.ime.typing.TouchFitStore
import java.io.File
import kotlin.math.roundToInt

class OsirisImeSettingsActivity : ComponentActivity() {

    private var importStatusMessage by mutableStateOf<String?>(null)

    private val microphonePermission =
        registerForActivityResult(ActivityResultContracts.RequestPermission()) { finish() }

    private val importModelPicker =
        registerForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
            if (uri == null) return@registerForActivityResult
            importStatusMessage = try {
                val resolver = contentResolver
                val displayName = resolver.query(uri, null, null, null, null)?.use { cursor ->
                    val idx = cursor.getColumnIndex(android.provider.OpenableColumns.DISPLAY_NAME)
                    if (idx >= 0 && cursor.moveToFirst()) cursor.getString(idx) else "model.litertlm"
                } ?: "model.litertlm"
                val target = BrokerAiRuntime.importTarget(applicationContext, displayName)
                resolver.openInputStream(uri)?.use { input ->
                    target.outputStream().use { output -> input.copyTo(output) }
                } ?: error("unreadable document")
                "Imported ${target.name} (${target.length()} bytes) into ${File(target.parent).name}/"
            } catch (err: Throwable) {
                "Import failed: ${err.message ?: "unknown"}"
            }
        }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        // The keyboard can't ask for the microphone itself; it opens this screen to ask.
        if (savedInstanceState == null && intent.getBooleanExtra(EXTRA_REQUEST_MICROPHONE, false) &&
            checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED
        ) {
            microphonePermission.launch(Manifest.permission.RECORD_AUDIO)
        }
        enableEdgeToEdge()
        val repo = ImePreferencesRepository(applicationContext)
        val verifier = SovereignHostVerifier(applicationContext)
        val keyVault = SovereignApiKeyVault(applicationContext)

        setContent {
            MaterialTheme(
                colorScheme = darkColorScheme(
                    primary = Color(0xFF38BDF8),
                    secondary = Color(0xFF22D3EE),
                    background = Color(0xFF070B10),
                    surface = Color(0xFF101822),
                    surfaceVariant = Color(0xFF172231)
                )
            ) {
                OsirisImeSettingsScreen(
                    repository = repo,
                    hostVerifier = verifier,
                    keyVault = keyVault,
                    onImportLitertLmModel = { importModelPicker.launch(arrayOf("*/*")) },
                    importStatusMessage = importStatusMessage,
                    onRunAiSmokeTest = {
                        val engine = BrokerAiRuntime.getOrCreate(applicationContext)
                        runAiSmokeTestMessage = null
                        CoroutineScope(Dispatchers.Main).launch {
                            val status = engine.ensureLoaded()
                            runAiSmokeTestMessage = if (status.ready) {
                                "LiteRT-LM ready on ${status.accelerator} (${status.modelFilename})"
                            } else {
                                "No .litertlm staged: ${status.diagnostic}"
                            }
                        }
                    },
                    aiSmokeTestMessage = runAiSmokeTestMessage
                )
            }
        }
    }

    private var runAiSmokeTestMessage by mutableStateOf<String?>(null)

    companion object {
        const val EXTRA_REQUEST_MICROPHONE = "org.osiris.android.ime.REQUEST_MICROPHONE"
    }
}

@OptIn(ExperimentalMaterial3Api::class, ExperimentalLayoutApi::class)
@Composable
fun OsirisImeSettingsScreen(
    repository: ImePreferencesRepository,
    hostVerifier: SovereignHostVerifier,
    keyVault: SovereignApiKeyVault,
    onImportLitertLmModel: () -> Unit,
    importStatusMessage: String?,
    onRunAiSmokeTest: () -> Unit,
    aiSmokeTestMessage: String?
) {
    val config by repository.configFlow.collectAsState(initial = ImeConfig())
    val scope = rememberCoroutineScope()
    val context = LocalContext.current

    val termuxStatus = remember(config.pinnedTermuxCertSha256) {
        hostVerifier.operatorPinnedCertDigests =
            setOfNotNull(SovereignHostVerifier.normalizeCertDigest(config.pinnedTermuxCertSha256))
        hostVerifier.inspectHost("com.termux")
    }
    val bridgeStatus = remember(config.pinnedTermuxCertSha256) {
        hostVerifier.inspectHost("com.osiris.edge.bridge")
    }

    Scaffold(
        topBar = {
            TopAppBar(
                title = {
                    Column {
                        Text(
                            text = "OSIRIS NEXUS IME",
                            fontWeight = FontWeight.Bold,
                            fontSize = 18.sp
                        )
                        Text(
                            text = "Node Alpha Fold 8 • Ergonomics, Theme & Zero-Trust Rules",
                            fontSize = 12.sp,
                            color = Color(0xFF94A3B8)
                        )
                    }
                },
                actions = {
                    IconButton(
                        onClick = { scope.launch { repository.resetToFold8Defaults() } }
                    ) {
                        Icon(
                            imageVector = Icons.Default.Refresh,
                            contentDescription = "Reset Fold 8 Defaults"
                        )
                    }
                },
                colors = TopAppBarDefaults.topAppBarColors(
                    containerColor = Color(0xFF0A1018)
                )
            )
        },
        containerColor = Color(0xFF070B10)
    ) { innerPadding ->
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(innerPadding)
                .verticalScroll(rememberScrollState())
                .padding(horizontal = 16.dp, vertical = 12.dp),
            verticalArrangement = Arrangement.spacedBy(16.dp)
        ) {
            LiveSplitPreviewCard(config = config)

            SettingsSectionCard(
                title = "Fold 8 Posture Layout Modes",
                icon = Icons.Default.Keyboard
            ) {
                Text(
                    text = "Split Layout Mode (resolved against posture; floating & <600dp always force Unified)",
                    style = MaterialTheme.typography.labelLarge,
                    color = Color(0xFFCBD5E1)
                )
                FlowRow(
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    verticalArrangement = Arrangement.spacedBy(4.dp)
                ) {
                    SplitLayoutMode.entries.forEach { mode ->
                        FilterChip(
                            selected = config.splitLayoutMode == mode,
                            onClick = { scope.launch { repository.setSplitLayoutMode(mode) } },
                            label = { Text(mode.label) }
                        )
                    }
                }

                Spacer(Modifier.height(8.dp))
                Text(
                    text = "Unfolded Inner Display (WIDE_INNER_LAYOUT • sw821dp)",
                    style = MaterialTheme.typography.labelLarge,
                    color = Color(0xFFCBD5E1)
                )
                FlowRow(
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    verticalArrangement = Arrangement.spacedBy(4.dp)
                ) {
                    ImeLayoutMode.entries.forEach { mode ->
                        FilterChip(
                            selected = config.unfoldedLayoutMode == mode,
                            onClick = { scope.launch { repository.setUnfoldedLayoutMode(mode) } },
                            label = { Text(mode.label) }
                        )
                    }
                }

                Spacer(Modifier.height(8.dp))
                Text(
                    text = "Folded Cover Screen (COMPACT_COVER_LAYOUT • sw475dp)",
                    style = MaterialTheme.typography.labelLarge,
                    color = Color(0xFFCBD5E1)
                )
                FlowRow(
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    verticalArrangement = Arrangement.spacedBy(4.dp)
                ) {
                    ImeLayoutMode.entries.forEach { mode ->
                        FilterChip(
                            selected = config.foldedLayoutMode == mode,
                            onClick = { scope.launch { repository.setFoldedLayoutMode(mode) } },
                            label = { Text(mode.label) }
                        )
                    }
                }
            }

            SettingsSectionCard(
                title = "Samsung Split Geometry & Key Sizing",
                icon = Icons.Default.Tune
            ) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text(
                        text = "Split gap, unfolded inner screen: ${config.splitGutterWidthDp} dp",
                        fontWeight = FontWeight.Medium
                    )
                    AssistChip(
                        onClick = {
                            scope.launch {
                                repository.setSplitGutterWidthDp(
                                    ImeConfig.DEFAULT_SAMSUNG_SPLIT_GUTTER_DP
                                )
                            }
                        },
                        label = { Text("Samsung 156dp") }
                    )
                }
                Slider(
                    value = config.splitGutterWidthDp.toFloat(),
                    onValueChange = { value ->
                        scope.launch { repository.setSplitGutterWidthDp(value.roundToInt()) }
                    },
                    valueRange = ImeConfig.MIN_GUTTER_DP.toFloat()..ImeConfig.MAX_GUTTER_DP.toFloat()
                )

                PreferenceSwitchRow(
                    title = "Tools in the split gap",
                    subtitle = "AI actions, editing keys and HORUS hand-offs between the two halves",
                    checked = config.centerDeckEnabled,
                    onCheckedChange = { scope.launch { repository.setCenterDeckEnabled(it) } }
                )
                Text("Split gap, folded outer screen: ${config.foldedSplitGutterDp} dp", fontWeight = FontWeight.Medium)
                Slider(
                    value = config.foldedSplitGutterDp.toFloat(),
                    onValueChange = { v -> scope.launch { repository.setFoldedSplitGutterDp(v.roundToInt()) } },
                    valueRange = ImeConfig.MIN_GUTTER_DP.toFloat()..ImeConfig.MAX_GUTTER_DP.toFloat()
                )
                Text("Keyboard height: ${config.keyboardHeightPercent}%", fontWeight = FontWeight.Medium)
                Slider(
                    value = config.keyboardHeightPercent.toFloat(),
                    onValueChange = { v -> scope.launch { repository.setKeyboardHeightPercent(v.roundToInt()) } },
                    valueRange = ImeConfig.MIN_KEYBOARD_HEIGHT_PCT.toFloat()..ImeConfig.MAX_KEYBOARD_HEIGHT_PCT.toFloat()
                )
                val baseKey = if (config.customKeyHeightDp > 0) config.customKeyHeightDp else config.keyHeightScale.dp
                Text("Letter row height: $baseKey dp", fontWeight = FontWeight.Medium)
                Slider(
                    value = baseKey.toFloat(),
                    onValueChange = { v -> scope.launch { repository.setCustomKeyHeightDp(v.roundToInt()) } },
                    valueRange = ImeConfig.MIN_KEY_HEIGHT_DP.toFloat()..ImeConfig.MAX_KEY_HEIGHT_DP.toFloat()
                )
                Text("Number row height: ${config.numberRowHeightPercent}% of a letter row", fontWeight = FontWeight.Medium)
                Slider(
                    value = config.numberRowHeightPercent.toFloat(),
                    onValueChange = { v -> scope.launch { repository.setNumberRowHeightPercent(v.roundToInt()) } },
                    valueRange = 50f..120f
                )
                Text(
                    text = "Key height presets: ${config.keyHeightScale.label}",
                    fontWeight = FontWeight.Medium
                )
                FlowRow(
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    verticalArrangement = Arrangement.spacedBy(4.dp)
                ) {
                    KeyHeightScale.entries.forEach { scale ->
                        FilterChip(
                            selected = config.keyHeightScale == scale,
                            onClick = { scope.launch { repository.setKeyHeightScale(scale) } },
                            label = { Text(scale.label) }
                        )
                    }
                }

                HorizontalDivider(color = Color(0xFF1E293B))

                PreferenceSwitchRow(
                    title = "Autocorrect",
                    subtitle = "Fix clear typos as you type; backspace right after restores your word",
                    checked = config.autoCorrectEnabled,
                    onCheckedChange = { scope.launch { repository.setAutoCorrectEnabled(it) } }
                )
                PreferenceSwitchRow(
                    title = "Smart touch",
                    subtitle = "Types the key you were aiming for when a tap lands a little off, and learns where " +
                        "your taps land. It keeps averages on this phone, never what you type, and is off in " +
                        "password, address and terminal fields.",
                    checked = config.smartTouchEnabled,
                    onCheckedChange = { scope.launch { repository.setSmartTouchEnabled(it) } }
                )
                if (config.smartTouchEnabled) {
                    var forgotten by remember { mutableStateOf(false) }
                    TextButton(onClick = {
                        TouchFitStore.forget(context)
                        forgotten = true
                    }) {
                        Text(if (forgotten) "Learned taps cleared" else "Clear what it learned about my taps")
                    }
                }
                PreferenceSwitchRow(
                    title = "Auto-capitalize",
                    subtitle = "Capital letter at the start of a sentence",
                    checked = config.autoCapsEnabled,
                    onCheckedChange = { scope.launch { repository.setAutoCapsEnabled(it) } }
                )
                PreferenceSwitchRow(
                    title = "Double-space period",
                    subtitle = "Two spaces after a word type “. ”",
                    checked = config.doubleSpacePeriodEnabled,
                    onCheckedChange = { scope.launch { repository.setDoubleSpacePeriodEnabled(it) } }
                )
                PreferenceSwitchRow(
                    title = "Dedicated Number Row (1–0)",
                    subtitle = "Top split row [1-5] | [6-0] matching Samsung Fold layout; letters keep the deduped long-press map",
                    checked = config.showNumberRow,
                    onCheckedChange = { scope.launch { repository.setShowNumberRow(it) } }
                )
                PreferenceSwitchRow(
                    title = "Terminal Snippet Bar",
                    subtitle = "1-row scrollable shell snippets (pytest -q, git status, …) in com.termux, inserted without newline",
                    checked = config.showTerminalSnippetBar,
                    onCheckedChange = { scope.launch { repository.setShowTerminalSnippetBar(it) } }
                )
                PreferenceSwitchRow(
                    title = "Key Borders",
                    subtitle = "Crisp tactile key outlines for peripheral thumb accuracy",
                    checked = config.showKeyBorders,
                    onCheckedChange = { scope.launch { repository.setShowKeyBorders(it) } }
                )
                PreferenceSwitchRow(
                    title = "Secondary Symbol Hints",
                    subtitle = "Display long-press punctuation glyphs in key corners",
                    checked = config.showSecondaryHints,
                    onCheckedChange = { scope.launch { repository.setShowSecondaryHints(it) } }
                )
            }

            SettingsSectionCard(
                title = "Haptics & Gboard Micro-Gestures",
                icon = Icons.Default.Vibration
            ) {
                PreferenceSwitchRow(
                    title = "Haptic Keypress Feedback",
                    subtitle = "Crisp linear actuator pulse on key down & cursor ticks",
                    checked = config.hapticsEnabled,
                    onCheckedChange = { scope.launch { repository.setHapticsEnabled(it) } }
                )

                if (config.hapticsEnabled) {
                    Text(
                        text = "Vibration Strength: ${config.hapticDurationMs} ms",
                        fontWeight = FontWeight.Medium
                    )
                    Slider(
                        value = config.hapticDurationMs.toFloat(),
                        onValueChange = { value ->
                            scope.launch { repository.setHapticDurationMs(value.roundToInt()) }
                        },
                        onValueChangeFinished = {
                            playKeyboardHaptic(context, config.hapticDurationMs.coerceAtMost(40))
                        },
                        valueRange = ImeConfig.MIN_HAPTIC_MS.toFloat()..ImeConfig.MAX_HAPTIC_MS.toFloat()
                    )
                }

                Text(
                    text = "Long-Press Symbol Delay: ${config.longPressDelayMs} ms",
                    fontWeight = FontWeight.Medium
                )
                Slider(
                    value = config.longPressDelayMs.toFloat(),
                    onValueChange = { value ->
                        scope.launch { repository.setLongPressDelayMs(value.roundToInt()) }
                    },
                    valueRange = ImeConfig.MIN_LONG_PRESS_MS.toFloat()..ImeConfig.MAX_LONG_PRESS_MS.toFloat()
                )

                PreferenceSwitchRow(
                    title = "Keypress Sound",
                    subtitle = "Audible key click on tap (haptics remain the primary feedback)",
                    checked = config.keypressSoundEnabled,
                    onCheckedChange = { scope.launch { repository.setKeypressSoundEnabled(it) } }
                )

                HorizontalDivider(color = Color(0xFF1E293B))

                PreferenceSwitchRow(
                    title = "Spacebar Cursor Trackpad",
                    subtitle = "Slide horizontally across either split spacebar to move cursor",
                    checked = config.spacebarTrackpadEnabled,
                    onCheckedChange = { scope.launch { repository.setSpacebarTrackpadEnabled(it) } }
                )
                PreferenceSwitchRow(
                    title = "Backspace Swipe-Delete",
                    subtitle = "Slide left from Row 4 Backspace to select and delete whole words",
                    checked = config.backspaceSwipeDeleteEnabled,
                    onCheckedChange = {
                        scope.launch { repository.setBackspaceSwipeDeleteEnabled(it) }
                    }
                )
            }

            SettingsSectionCard(
                title = "Clipboard and Enhance",
                icon = Icons.Default.ContentPaste
            ) {
                PreferenceSwitchRow(
                    title = "Use recent clips in Enhance",
                    subtitle = "Up to 5 clips from the last 30 minutes help with prompts, posts and code. " +
                        "Before anything goes to your PC or a cloud model, the keyboard lists them.",
                    checked = config.enhanceUsesClips,
                    onCheckedChange = { scope.launch { repository.setEnhanceUsesClips(it) } }
                )
                PreferenceSwitchRow(
                    title = "Use a new screenshot in Enhance",
                    subtitle = "When you tap Enhance, the text of a screenshot from the last 10 minutes is read on " +
                        "this phone and offered. The picture isn't sent. Google's ML Kit does the reading; it sends " +
                        "Google usage figures about itself, not your pictures or their text.",
                    checked = config.enhanceUsesScreenshots,
                    onCheckedChange = { scope.launch { repository.setEnhanceUsesScreenshots(it) } }
                )
                PreferenceSwitchRow(
                    title = "Read the open repo in Termux",
                    subtitle = "In Termux, Enhance first reads the open repository and your recent HORUS requests. " +
                        "Analyze repo and the Repo & HORUS button also read its GitHub and HORUS memory.",
                    checked = config.enhanceUsesRepo,
                    onCheckedChange = { scope.launch { repository.setEnhanceUsesRepo(it) } }
                )
                ContextAccessRows()
                Text(
                    text = "Turning saved clips on or off, pausing, searching and deleting are in the keyboard's " +
                        "clipboard drawer.",
                    color = Color(0xFF94A3B8),
                    fontSize = 12.sp
                )
            }

            SettingsSectionCard(
                title = "Let this phone use your PC",
                icon = Icons.Default.Computer
            ) {
                PcApprovalRows(signer = remember { betaRequestSigner(context) })
            }

            SettingsSectionCard(
                title = "Theme Studio",
                icon = Icons.Default.Palette
            ) {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    ImeThemePreset.entries.forEach { preset ->
                        ThemePresetOptionRow(
                            preset = preset,
                            selected = config.themePreset == preset,
                            onSelect = { scope.launch { repository.setThemePreset(preset) } }
                        )
                    }
                }
            }

            SettingsSectionCard(
                title = "Zero-Trust Privacy & Termux Host Rules",
                icon = Icons.Default.Security
            ) {
                PreferenceSwitchRow(
                    title = "Unlock Verified Termux TYPE_NULL Console",
                    subtitle = "Classify verified com.termux raw PTY (inputType=0) as SOVEREIGN_LOCAL_TERMINAL instead of locking into password bypass",
                    checked = config.allowVerifiedTermuxRawInput,
                    onCheckedChange = {
                        scope.launch { repository.setAllowVerifiedTermuxRawInput(it) }
                    }
                )
                PreferenceSwitchRow(
                    title = "Permit Termux NO_PERSONALIZED_LEARNING Flag",
                    subtitle = "Keep local AI & HUD active when Termux sets incognito IME flags (real password/OTP fields still fail closed)",
                    checked = config.allowTermuxNoPersonalizedFlag,
                    onCheckedChange = {
                        scope.launch { repository.setAllowTermuxNoPersonalizedFlag(it) }
                    }
                )
                PreferenceSwitchRow(
                    title = "Auto-Show α⇄β Terminal HUD in Termux",
                    subtitle = "Display the substrate pill + Node Beta dispatch pills above the ribbon when focused in Termux",
                    checked = config.showTerminalHudInTermux,
                    onCheckedChange = {
                        scope.launch { repository.setShowTerminalHudInTermux(it) }
                    }
                )
                PreferenceSwitchRow(
                    title = "Force Manual Password Shield (Temporary)",
                    subtitle = "Override all host rules and force zero-telemetry bypass until toggled off",
                    checked = config.forceManualBypassMask,
                    onCheckedChange = {
                        scope.launch { repository.setForceManualBypassMask(it) }
                    }
                )

                HorizontalDivider(color = Color(0xFF1E293B))

                HostAttestationRow(label = "Termux Host", snapshot = termuxStatus)
                TermuxCertificatePinRow(
                    snapshot = termuxStatus,
                    pinnedDigest = SovereignHostVerifier.normalizeCertDigest(config.pinnedTermuxCertSha256),
                    onPin = { digest -> scope.launch { repository.setPinnedTermuxCertSha256(digest) } },
                    onClear = { scope.launch { repository.setPinnedTermuxCertSha256("") } }
                )
                HostAttestationRow(label = "OSIRIS Edge Bridge", snapshot = bridgeStatus)
            }

            SettingsSectionCard(
                title = "AI Backend (Broker-Hosted)",
                icon = Icons.Default.AutoAwesome
            ) {
                Text(
                    text = "✦ Enhance backend — LiteRT-LM engine is owned by OsirisBrokerService (NPU→GPU→CPU), never by the keyboard view tree",
                    fontSize = 11.sp,
                    color = Color(0xFF94A3B8)
                )
                FlowRow(
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    verticalArrangement = Arrangement.spacedBy(4.dp)
                ) {
                    AiBackendMode.entries.forEach { mode ->
                        FilterChip(
                            selected = config.aiBackendMode == mode,
                            onClick = { scope.launch { repository.setAiBackendMode(mode) } },
                            label = { Text(mode.label) }
                        )
                    }
                }

                PreferenceSwitchRow(
                    title = "Local Loopback Fallback",
                    subtitle = "When LiteRT-LM has no .litertlm staged, transparently fall back to verified 127.0.0.1 loopback (Ollama :11434 / Horus :8775 / β :8790)",
                    checked = config.allowLocalLoopbackFallback,
                    onCheckedChange = {
                        scope.launch { repository.setAllowLocalLoopbackFallback(it) }
                    }
                )

                HorizontalDivider(color = Color(0xFF1E293B))

                val staged = remember(importStatusMessage, aiSmokeTestMessage) {
                    BrokerAiRuntime.discoverLitertLmModels(context)
                }
                Text(
                    text = if (staged.isEmpty()) {
                        "No .litertlm model staged in files/models or external files/models"
                    } else {
                        "Staged models: ${staged.joinToString { it.name }}"
                    },
                    fontSize = 11.sp,
                    color = if (staged.isEmpty()) Color(0xFFF59E0B) else Color(0xFF10B981)
                )

                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Button(
                        onClick = onImportLitertLmModel,
                        colors = ButtonDefaults.buttonColors(containerColor = Color(0xFF0891B2))
                    ) {
                        Text("Import .litertlm Model", fontSize = 12.sp, fontWeight = FontWeight.SemiBold)
                    }
                    OutlinedButton(onClick = onRunAiSmokeTest) {
                        Text("Run AI Smoke Test", fontSize = 12.sp)
                    }
                }
                importStatusMessage?.let {
                    Text(it, fontSize = 11.sp, color = Color(0xFF38BDF8))
                }
                aiSmokeTestMessage?.let {
                    Text(it, fontSize = 11.sp, color = Color(0xFF34D399))
                }
            }

            var draftKey by remember { mutableStateOf("") }
            var keySealed by remember(config.activeCloudProvider) {
                mutableStateOf(keyVault.hasKey(config.activeCloudProvider))
            }
            SettingsSectionCard(
                title = "Cloud HTTPS Frontier (BYOK Encrypted Vault)",
                icon = Icons.Default.Cloud
            ) {
                Text(
                    text = "Active Cloud Provider",
                    style = MaterialTheme.typography.labelLarge,
                    color = Color(0xFFCBD5E1)
                )
                FlowRow(
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    verticalArrangement = Arrangement.spacedBy(4.dp)
                ) {
                    CloudProvider.entries.forEach { provider ->
                        FilterChip(
                            selected = config.activeCloudProvider == provider,
                            onClick = {
                                scope.launch { repository.setActiveCloudProvider(provider) }
                                keySealed = keyVault.hasKey(provider)
                            },
                            label = { Text(provider.label) }
                        )
                    }
                }

                Spacer(Modifier.height(4.dp))
                Text(
                    text = "Default model: ${config.activeCloudProvider.defaultModel} • " +
                        "requests open only on explicit ✨ Enhance taps, TLS-only off-device",
                    fontSize = 11.sp,
                    color = Color(0xFF94A3B8)
                )

                OutlinedTextField(
                    value = draftKey,
                    onValueChange = { draftKey = it },
                    label = { Text("API Key (${config.activeCloudProvider.label})") },
                    visualTransformation = PasswordVisualTransformation(),
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth()
                )

                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Button(
                        onClick = {
                            keyVault.saveApiKey(config.activeCloudProvider, draftKey)
                            draftKey = ""
                            keySealed = keyVault.hasKey(config.activeCloudProvider)
                        },
                        enabled = draftKey.isNotBlank(),
                        colors = ButtonDefaults.buttonColors(
                            containerColor = Color(0xFF0891B2)
                        )
                    ) {
                        Text("Save Key to Keystore", fontSize = 12.sp, fontWeight = FontWeight.SemiBold)
                    }
                    androidx.compose.material3.OutlinedButton(
                        onClick = {
                            keyVault.clearApiKey(config.activeCloudProvider)
                            keySealed = false
                        },
                        enabled = keySealed
                    ) {
                        Text("Clear Key", fontSize = 12.sp)
                    }
                }

                Row(verticalAlignment = Alignment.CenterVertically) {
                    Box(
                        modifier = Modifier
                            .size(9.dp)
                            .clip(CircleShape)
                            .background(if (keySealed) Color(0xFF10B981) else Color(0xFFF59E0B))
                    )
                    Spacer(Modifier.width(6.dp))
                    Text(
                        text = if (keySealed) {
                            "Key sealed for ${config.activeCloudProvider.name} (Android Keystore AES-256-GCM)"
                        } else {
                            "No key sealed for ${config.activeCloudProvider.name} — cloud substrate idle"
                        },
                        fontSize = 11.sp,
                        color = if (keySealed) Color(0xFF10B981) else Color(0xFFF59E0B)
                    )
                }
            }

            Spacer(Modifier.height(24.dp))
        }
    }
}

@Composable
private fun LiveSplitPreviewCard(config: ImeConfig) {
    val palette = resolveImeThemePalette(config.themePreset)
    val gutterFraction = (config.splitGutterWidthDp.toFloat() / 821f).coerceIn(0f, 0.45f)
    val halfFraction = (1f - gutterFraction) / 2f
    val previewKeyHeight = (config.keyHeightDp * 0.58f).dp

    Card(
        colors = CardDefaults.cardColors(containerColor = palette.keyboardBackground),
        border = BorderStroke(1.dp, Color(0xFF1E293B)),
        shape = RoundedCornerShape(14.dp),
        modifier = Modifier.fillMaxWidth()
    ) {
        Column(modifier = Modifier.padding(10.dp)) {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .clip(RoundedCornerShape(8.dp))
                    .background(palette.ribbonBackground)
                    .padding(horizontal = 10.dp, vertical = 6.dp),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Text(
                    "☷   📋   ⌨ ${config.unfoldedLayoutMode.label}   ✨ Enhance   ⚡ α⇄β",
                    color = palette.keyLabelPrimary,
                    fontSize = 11.sp
                )
                Text("⚙   🎙", color = palette.keyLabelPrimary, fontSize = 11.sp)
            }

            Spacer(Modifier.height(8.dp))

            if (config.showNumberRow) {
                SplitPreviewRow(
                    leftKeys = listOf("1", "2", "3", "4", "5"),
                    rightKeys = listOf("6", "7", "8", "9", "0"),
                    halfFraction = halfFraction,
                    gutterFraction = gutterFraction,
                    keyHeight = previewKeyHeight,
                    containerColor = palette.numberKeyContainer,
                    borderColor = if (config.showKeyBorders) palette.keyBorder else Color.Transparent,
                    labelColor = palette.keyLabelPrimary,
                    showHints = config.showSecondaryHints
                )
                Spacer(Modifier.height(4.dp))
            }

            SplitPreviewRow(
                leftKeys = listOf("a", "s", "d", "f", "g"),
                rightKeys = listOf("h", "j", "k", "l"),
                halfFraction = halfFraction,
                gutterFraction = gutterFraction,
                keyHeight = previewKeyHeight,
                containerColor = palette.alphaKeyContainer,
                borderColor = if (config.showKeyBorders) palette.keyBorder else Color.Transparent,
                labelColor = palette.keyLabelPrimary,
                leftInsetFraction = 0.07f,
                rightTrailingPadFraction = 0.12f,
                showHints = config.showSecondaryHints
            )
            Spacer(Modifier.height(4.dp))

            SplitPreviewRow(
                leftKeys = listOf("⇧", "z", "x", "c", "v"),
                rightKeys = listOf("b", "n", "m", "⌫"),
                halfFraction = halfFraction,
                gutterFraction = gutterFraction,
                keyHeight = previewKeyHeight,
                containerColor = palette.alphaKeyContainer,
                modifierColor = palette.modifierKeyContainer,
                borderColor = if (config.showKeyBorders) palette.keyBorder else Color.Transparent,
                labelColor = palette.keyLabelPrimary,
                showHints = false
            )
        }
    }
}

@Composable
private fun SplitPreviewRow(
    leftKeys: List<String>,
    rightKeys: List<String>,
    halfFraction: Float,
    gutterFraction: Float,
    keyHeight: Dp,
    containerColor: Color,
    modifierColor: Color = containerColor,
    borderColor: Color,
    labelColor: Color,
    leftInsetFraction: Float = 0f,
    rightTrailingPadFraction: Float = 0f,
    showHints: Boolean
) {
    Row(modifier = Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Row(
            modifier = Modifier.weight(halfFraction),
            horizontalArrangement = Arrangement.spacedBy(3.dp)
        ) {
            if (leftInsetFraction > 0f) {
                Spacer(Modifier.weight(leftInsetFraction))
            }
            leftKeys.forEach { k ->
                val isMod = k == "⇧" || k == "⌫"
                Box(
                    modifier = Modifier
                        .weight(if (isMod) 1.25f else 1f)
                        .height(keyHeight)
                        .clip(RoundedCornerShape(5.dp))
                        .background(if (isMod) modifierColor else containerColor)
                        .border(1.dp, borderColor, RoundedCornerShape(5.dp)),
                    contentAlignment = Alignment.Center
                ) {
                    Text(k, color = labelColor, fontSize = 11.sp, fontWeight = FontWeight.SemiBold)
                    if (showHints && k.length == 1 && k[0].isLetter()) {
                        Text(
                            text = "•",
                            color = labelColor.copy(alpha = 0.45f),
                            fontSize = 8.sp,
                            modifier = Modifier
                                .align(Alignment.TopEnd)
                                .padding(end = 3.dp)
                        )
                    }
                }
            }
        }

        Spacer(Modifier.weight(gutterFraction))

        Row(
            modifier = Modifier.weight(halfFraction),
            horizontalArrangement = Arrangement.spacedBy(3.dp)
        ) {
            rightKeys.forEach { k ->
                val isMod = k == "⇧" || k == "⌫"
                Box(
                    modifier = Modifier
                        .weight(if (isMod) 1.25f else 1f)
                        .height(keyHeight)
                        .clip(RoundedCornerShape(5.dp))
                        .background(if (isMod) modifierColor else containerColor)
                        .border(1.dp, borderColor, RoundedCornerShape(5.dp)),
                    contentAlignment = Alignment.Center
                ) {
                    Text(k, color = labelColor, fontSize = 11.sp, fontWeight = FontWeight.SemiBold)
                }
            }
            if (rightTrailingPadFraction > 0f) {
                Spacer(Modifier.weight(rightTrailingPadFraction))
            }
        }
    }
}

@Composable
private fun ThemePresetOptionRow(
    preset: ImeThemePreset,
    selected: Boolean,
    onSelect: () -> Unit
) {
    val swatchPalette = resolveImeThemePalette(preset)
    Surface(
        shape = RoundedCornerShape(10.dp),
        color = if (selected) Color(0xFF172536) else Color(0xFF0D141E),
        border = BorderStroke(
            width = if (selected) 1.5.dp else 1.dp,
            color = if (selected) Color(0xFF38BDF8) else Color(0xFF1E293B)
        ),
        modifier = Modifier
            .fillMaxWidth()
            .clickable(onClick = onSelect)
    ) {
        Row(
            modifier = Modifier.padding(12.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween
        ) {
            Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.weight(1f)) {
                Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                    SwatchDot(swatchPalette.keyboardBackground)
                    SwatchDot(swatchPalette.alphaKeyContainer)
                    SwatchDot(swatchPalette.numberKeyContainer)
                    SwatchDot(swatchPalette.actionKeyContainer)
                    SwatchDot(swatchPalette.keyLabelPrimary)
                }
                Spacer(Modifier.width(12.dp))
                Column {
                    Text(preset.label, fontWeight = FontWeight.SemiBold, fontSize = 14.sp)
                    Text(preset.subtitle, fontSize = 11.sp, color = Color(0xFF94A3B8))
                }
            }
            if (selected) {
                Icon(
                    imageVector = Icons.Default.CheckCircle,
                    contentDescription = "Selected",
                    tint = Color(0xFF38BDF8)
                )
            }
        }
    }
}

@Composable
private fun SwatchDot(color: Color) {
    Box(
        modifier = Modifier
            .size(16.dp)
            .clip(CircleShape)
            .background(color)
            .border(1.dp, Color(0xFF475569), CircleShape)
    )
}

@Composable
private fun SettingsSectionCard(
    title: String,
    icon: ImageVector,
    content: @Composable () -> Unit
) {
    Card(
        colors = CardDefaults.cardColors(containerColor = Color(0xFF101822)),
        border = BorderStroke(1.dp, Color(0xFF1E293B)),
        shape = RoundedCornerShape(14.dp),
        modifier = Modifier.fillMaxWidth()
    ) {
        Column(
            modifier = Modifier.padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp)
        ) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(icon, contentDescription = null, tint = Color(0xFF38BDF8))
                Spacer(Modifier.width(8.dp))
                Text(title, fontWeight = FontWeight.Bold, fontSize = 15.sp)
            }
            content()
        }
    }
}

/** What Android and Termux still have to allow before screenshots and the repo can be read. */
@Composable
private fun ContextAccessRows() {
    val context = LocalContext.current
    fun allowed(p: String) = context.checkSelfPermission(p) == PackageManager.PERMISSION_GRANTED
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        AssistChip(
            onClick = { ContextPickerActivity.open(context, ContextPickerActivity.SCREENSHOTS) },
            label = {
                Text(if (allowed(Manifest.permission.READ_MEDIA_IMAGES)) "Screenshots: allowed" else "Allow screenshots")
            }
        )
        AssistChip(
            onClick = { ContextPickerActivity.open(context, ContextPickerActivity.TERMUX) },
            label = { Text(if (allowed(TERMUX_RUN_PERMISSION)) "Termux: allowed" else "Allow Termux") }
        )
    }
    Text(
        text = "For screenshots, choose to allow all photos. Termux also needs this once, typed or pasted there: " +
            TERMUX_ALLOW_COMMAND,
        color = Color(0xFF94A3B8),
        fontSize = 12.sp
    )
    AssistChip(
        onClick = {
            (context.getSystemService(Context.CLIPBOARD_SERVICE) as? android.content.ClipboardManager)
                ?.setPrimaryClip(android.content.ClipData.newPlainText("HORUS", TERMUX_ALLOW_COMMAND))
        },
        label = { Text("Copy the Termux command") }
    )
}

/** Adds the line only when it is missing, and keeps the rest of the file. */
private const val TERMUX_ALLOW_COMMAND =
    "mkdir -p ~/.termux && { grep -qs '^allow-external-apps *= *true' ~/.termux/termux.properties || " +
        "printf '\\nallow-external-apps=true\\n' >> ~/.termux/termux.properties; } && termux-reload-settings"

/** What to compare and run on the PC so its worker (β:8790) accepts this phone. */
@Composable
private fun PcApprovalRows(signer: BetaClientRequestSigner) {
    val context = LocalContext.current
    val copy = { text: String ->
        (context.getSystemService(android.content.Context.CLIPBOARD_SERVICE) as? android.content.ClipboardManager)
            ?.setPrimaryClip(android.content.ClipData.newPlainText("HORUS", text))
        Unit
    }
    val command = "horus worker allow ${signer.shortCode.replace(" ", "")}"
    Text("This phone's code: ${signer.shortCode}", fontWeight = FontWeight.Bold, fontSize = 16.sp)
    Text(
        text = "1. Tap Enhance once with β:8790 selected.\n" +
            "2. On the PC, run horus worker clients and check that it lists this code.\n" +
            "3. On the PC, run $command.",
        color = Color(0xFFCBD5E1),
        fontSize = 13.sp
    )
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        AssistChip(onClick = { copy(command) }, label = { Text("Copy the command") })
        AssistChip(
            onClick = { copy("$command --pubkey ${signer.publicKeyB64}") },
            label = { Text("Copy with public key") }
        )
    }
    Text(
        text = "The second one works without step 1. The public key is not a secret; the private key never leaves the phone.",
        color = Color(0xFF94A3B8),
        fontSize = 12.sp
    )
}

@Composable
private fun PreferenceSwitchRow(
    title: String,
    subtitle: String,
    checked: Boolean,
    onCheckedChange: (Boolean) -> Unit
) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .clickable { onCheckedChange(!checked) }
            .padding(vertical = 2.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.SpaceBetween
    ) {
        Column(modifier = Modifier.weight(1f).padding(end = 12.dp)) {
            Text(title, fontWeight = FontWeight.Medium, fontSize = 14.sp)
            Text(subtitle, fontSize = 12.sp, color = Color(0xFF94A3B8))
        }
        Switch(checked = checked, onCheckedChange = onCheckedChange)
    }
}

@Composable
private fun HostAttestationRow(label: String, snapshot: HostVerificationSnapshot) {
    val shortHash = snapshot.certSha256Hex?.let { "${it.take(8)}…${it.takeLast(8)}" } ?: "not installed"
    Row(
        modifier = Modifier.fillMaxWidth(),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.SpaceBetween
    ) {
        Column(modifier = Modifier.weight(1f)) {
            Text("$label (${snapshot.packageName})", fontSize = 13.sp, fontWeight = FontWeight.Medium)
            Text(
                text = "SHA-256: $shortHash",
                fontSize = 11.sp,
                fontFamily = FontFamily.Monospace,
                color = Color(0xFF94A3B8)
            )
        }
        Icon(
            imageVector = if (snapshot.trustedSovereignHost) {
                Icons.Default.CheckCircle
            } else {
                Icons.Default.Warning
            },
            contentDescription = null,
            tint = if (snapshot.trustedSovereignHost) Color(0xFF10B981) else Color(0xFFF59E0B)
        )
    }
}

/**
 * Lets the operator pin the certificate their installed Termux is signed with
 * (for example a self-built fork). The full digest is shown so it can be
 * compared with `apksigner verify --print-certs` output before pinning.
 */
@Composable
private fun TermuxCertificatePinRow(
    snapshot: HostVerificationSnapshot,
    pinnedDigest: String?,
    onPin: (String) -> Unit,
    onClear: () -> Unit
) {
    val installedDigest = SovereignHostVerifier.normalizeCertDigest(snapshot.certSha256Hex)
    Column(modifier = Modifier.fillMaxWidth()) {
        Text(
            text = when {
                installedDigest == null -> "Termux is not installed."
                pinnedDigest == installedDigest -> "Pinned: Termux is trusted only while it keeps this certificate."
                pinnedDigest != null -> "A different certificate is pinned. Installed Termux is not trusted."
                snapshot.trustedSovereignHost -> "Trusted by a built-in certificate."
                else -> "Not trusted: this Termux certificate is unknown. Check it, then pin it."
            },
            fontSize = 12.sp,
            color = Color(0xFF94A3B8)
        )
        if (installedDigest != null && !snapshot.trustedSovereignHost) {
            Text(
                text = installedDigest.chunked(16).joinToString(" "),
                fontSize = 11.sp,
                fontFamily = FontFamily.Monospace,
                color = Color(0xFFE2E8F0)
            )
        }
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            if (installedDigest != null && pinnedDigest != installedDigest) {
                OutlinedButton(onClick = { onPin(installedDigest) }) {
                    Text("Pin this certificate")
                }
            }
            if (pinnedDigest != null) {
                OutlinedButton(onClick = onClear) { Text("Clear pin") }
            }
        }
    }
}
