package org.horus.app

import android.app.Activity
import android.content.Context
import android.content.SharedPreferences
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.State
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.window.layout.FoldingFeature
import androidx.window.layout.WindowInfoTracker

/**
 * Four canonical foldable postures from the HORUS + NEXUS Foldable Engineering Workstation specification.
 */
enum class HorusFoldPostureMode(
    val id: String,
    val badgeNumber: String,
    val shortLabel: String,
    val title: String,
    val subtitle: String,
) {
    FOLDED_COMPACT(
        id = "folded",
        badgeNumber = "①",
        shortLabel = "Folded",
        title = "Folded Companion",
        subtitle = "One-handed mobile chat, voice, missions & compact NEXUS keyboard",
    ),
    BOOK_DUAL_PANE(
        id = "book",
        badgeNumber = "②",
        shortLabel = "Book",
        title = "Unfolded Book Workspace",
        subtitle = "Dual-pane navigator + code editor with split ergonomic NEXUS keyboard",
    ),
    TABLETOP_CONTROL_DECK(
        id = "tabletop",
        badgeNumber = "③",
        shortLabel = "Tabletop",
        title = "Tabletop Terminal + Control Deck",
        subtitle = "Upper terminal/output above hinge; tactile control deck & NEXUS below hinge",
    ),
    EXPANDED_WORKSTATION(
        id = "expanded",
        badgeNumber = "④",
        shortLabel = "Expanded",
        title = "Expanded 3-Pane Workstation",
        subtitle = "Project tree, multi-tab editor, verification checklist & F1–F12 programmable NEXUS",
    );

    companion object {
        fun fromId(raw: String?): HorusFoldPostureMode? =
            entries.firstOrNull { it.id.equals(raw?.trim(), ignoreCase = true) }
    }
}

enum class HorusPostureOverride(val id: String, val label: String) {
    AUTO_HARDWARE("auto", "Auto (WindowManager)"),
    FORCE_FOLDED("folded", "① Folded Companion"),
    FORCE_BOOK("book", "② Unfolded Book"),
    FORCE_TABLETOP("tabletop", "③ Tabletop Hinged"),
    FORCE_EXPANDED("expanded", "④ Expanded 3-Pane");

    fun forcedModeOrNull(): HorusFoldPostureMode? = when (this) {
        AUTO_HARDWARE -> null
        FORCE_FOLDED -> HorusFoldPostureMode.FOLDED_COMPACT
        FORCE_BOOK -> HorusFoldPostureMode.BOOK_DUAL_PANE
        FORCE_TABLETOP -> HorusFoldPostureMode.TABLETOP_CONTROL_DECK
        FORCE_EXPANDED -> HorusFoldPostureMode.EXPANDED_WORKSTATION
    }

    companion object {
        fun fromId(raw: String?): HorusPostureOverride =
            entries.firstOrNull { it.id.equals(raw?.trim(), ignoreCase = true) } ?: AUTO_HARDWARE
    }
}

enum class HorusUiDensity(val id: String, val label: String, val padScale: Float, val highContrastBorder: Boolean) {
    COMFORTABLE("comfortable", "Comfortable", 1.0f, false),
    COMPACT("compact", "Compact Pro", 0.84f, false),
    HIGH_CONTRAST("high_contrast", "High Contrast", 1.05f, true);

    companion object {
        fun fromId(raw: String?): HorusUiDensity =
            entries.firstOrNull { it.id.equals(raw?.trim(), ignoreCase = true) } ?: COMFORTABLE
    }
}

data class HardwareFoldFeatureSnapshot(
    val hasFoldingFeature: Boolean = false,
    val isHalfOpened: Boolean = false,
    val isHorizontalHinge: Boolean = false,
    val isVerticalHinge: Boolean = false,
    val isSeparating: Boolean = false,
    val hingeTopDp: Int = 0,
    val hingeBottomDp: Int = 0,
    val hingeLeftDp: Int = 0,
    val hingeRightDp: Int = 0,
)

data class ResolvedWorkstationPosture(
    val mode: HorusFoldPostureMode,
    val override: HorusPostureOverride,
    val hardwareFeature: HardwareFoldFeatureSnapshot,
    val windowWidthDp: Int,
    val windowHeightDp: Int,
) {
    val isSimulatedOverride: Boolean get() = override != HorusPostureOverride.AUTO_HARDWARE
}

object HorusFoldPostureResolver {
    /**
     * Pure deterministic posture resolver combining Jetpack WindowManager [HardwareFoldFeatureSnapshot],
     * responsive container dimensions, and user simulator/override presets.
     */
    fun resolve(
        windowWidthDp: Int,
        windowHeightDp: Int,
        hardware: HardwareFoldFeatureSnapshot = HardwareFoldFeatureSnapshot(),
        override: HorusPostureOverride = HorusPostureOverride.AUTO_HARDWARE,
    ): ResolvedWorkstationPosture {
        val forced = override.forcedModeOrNull()
        val resolvedMode = when {
            forced != null -> forced
            hardware.hasFoldingFeature && hardware.isHalfOpened && hardware.isHorizontalHinge ->
                HorusFoldPostureMode.TABLETOP_CONTROL_DECK
            windowWidthDp < 600 ->
                HorusFoldPostureMode.FOLDED_COMPACT
            windowWidthDp >= 900 || (windowWidthDp >= 780 && windowWidthDp > windowHeightDp && !hardware.isVerticalHinge) ->
                HorusFoldPostureMode.EXPANDED_WORKSTATION
            else ->
                HorusFoldPostureMode.BOOK_DUAL_PANE
        }
        return ResolvedWorkstationPosture(
            mode = resolvedMode,
            override = override,
            hardwareFeature = hardware,
            windowWidthDp = windowWidthDp,
            windowHeightDp = windowHeightDp,
        )
    }

    fun clampSplitRatio(ratio: Float, min: Float = 0.28f, max: Float = 0.72f): Float =
        ratio.coerceIn(min, max)
}

/**
 * Observes real Jetpack WindowManager [WindowInfoTracker] folding features on Samsung Galaxy Z Fold / Android 17+.
 */
@Composable
fun rememberHardwareFoldFeatureSnapshot(): State<HardwareFoldFeatureSnapshot> {
    val context = LocalContext.current
    val density = LocalDensity.current.density.coerceAtLeast(1f)
    val state = remember { mutableStateOf(HardwareFoldFeatureSnapshot()) }
    val activity = context as? Activity

    LaunchedEffect(activity, density) {
        if (activity == null) return@LaunchedEffect
        runCatching {
            WindowInfoTracker.getOrCreate(activity)
                .windowLayoutInfo(activity)
                .collect { layoutInfo ->
                    val fold = layoutInfo.displayFeatures.filterIsInstance<FoldingFeature>().firstOrNull()
                    state.value = if (fold == null) {
                        HardwareFoldFeatureSnapshot()
                    } else {
                        val bounds = fold.bounds
                        HardwareFoldFeatureSnapshot(
                            hasFoldingFeature = true,
                            isHalfOpened = fold.state == FoldingFeature.State.HALF_OPENED,
                            isHorizontalHinge = fold.orientation == FoldingFeature.Orientation.HORIZONTAL,
                            isVerticalHinge = fold.orientation == FoldingFeature.Orientation.VERTICAL,
                            isSeparating = fold.isSeparating,
                            hingeTopDp = (bounds.top / density).toInt(),
                            hingeBottomDp = (bounds.bottom / density).toInt(),
                            hingeLeftDp = (bounds.left / density).toInt(),
                            hingeRightDp = (bounds.right / density).toInt(),
                        )
                    }
                }
        }
    }
    return state
}

data class SavedWorkspacePreset(
    val name: String,
    val override: HorusPostureOverride,
    val dualPaneSplitRatio: Float,
    val tabletopUpperRatio: Float,
    val density: HorusUiDensity,
    val showKeyboardDock: Boolean,
)

class HorusWorkspaceLayoutStore(private val prefs: SharedPreferences) {

    constructor(context: Context) : this(
        context.applicationContext.getSharedPreferences(HorusPreferences.PREFS_NAME, Context.MODE_PRIVATE)
    )

    var postureOverride: HorusPostureOverride
        get() = HorusPostureOverride.fromId(prefs.getString("fold_posture_override", "auto"))
        set(value) = prefs.edit().putString("fold_posture_override", value.id).apply()

    var uiDensity: HorusUiDensity
        get() = HorusUiDensity.fromId(prefs.getString("fold_ui_density", "comfortable"))
        set(value) = prefs.edit().putString("fold_ui_density", value.id).apply()

    var dualPaneSplitRatio: Float
        get() = HorusFoldPostureResolver.clampSplitRatio(prefs.getFloat("fold_dual_split_ratio", 0.34f), 0.24f, 0.60f)
        set(value) = prefs.edit().putFloat("fold_dual_split_ratio", HorusFoldPostureResolver.clampSplitRatio(value, 0.24f, 0.60f)).apply()

    var tabletopUpperRatio: Float
        get() = HorusFoldPostureResolver.clampSplitRatio(prefs.getFloat("fold_tabletop_upper_ratio", 0.48f), 0.34f, 0.66f)
        set(value) = prefs.edit().putFloat("fold_tabletop_upper_ratio", HorusFoldPostureResolver.clampSplitRatio(value, 0.34f, 0.66f)).apply()

    var showNexusKeyboardDock: Boolean
        get() = prefs.getBoolean("fold_show_nexus_dock", true)
        set(value) = prefs.edit().putBoolean("fold_show_nexus_dock", value).apply()

    var explicitAiContextConsent: Boolean
        get() = prefs.getBoolean("nexus_explicit_ai_consent", true)
        set(value) = prefs.edit().putBoolean("nexus_explicit_ai_consent", value).apply()

    fun savePreset(preset: SavedWorkspacePreset) {
        val cleanName = preset.name.trim().replace("|", "").replace("\n", "").take(28).ifBlank { "Custom" }
        val encoded = listOf(
            cleanName,
            preset.override.id,
            preset.dualPaneSplitRatio.toString(),
            preset.tabletopUpperRatio.toString(),
            preset.density.id,
            preset.showKeyboardDock.toString(),
        ).joinToString("|")
        val existing = loadPresets().filterNot { it.name.equals(cleanName, ignoreCase = true) }
        val serialized = (listOf(encoded) + existing.map {
            listOf(it.name, it.override.id, it.dualPaneSplitRatio, it.tabletopUpperRatio, it.density.id, it.showKeyboardDock).joinToString("|")
        }).take(8).joinToString("\n")
        prefs.edit().putString("fold_saved_presets", serialized).apply()
    }

    fun loadPresets(): List<SavedWorkspacePreset> {
        val raw = prefs.getString("fold_saved_presets", "").orEmpty()
        if (raw.isBlank()) return defaultPresets()
        val parsed = raw.lines().mapNotNull { line ->
            val parts = line.split("|")
            if (parts.size < 6) return@mapNotNull null
            SavedWorkspacePreset(
                name = parts[0],
                override = HorusPostureOverride.fromId(parts[1]),
                dualPaneSplitRatio = parts[2].toFloatOrNull() ?: 0.34f,
                tabletopUpperRatio = parts[3].toFloatOrNull() ?: 0.48f,
                density = HorusUiDensity.fromId(parts[4]),
                showKeyboardDock = parts[5].toBooleanStrictOrNull() ?: true,
            )
        }
        return if (parsed.isEmpty()) defaultPresets() else parsed
    }

    companion object {
        fun defaultPresets(): List<SavedWorkspacePreset> = listOf(
            SavedWorkspacePreset("Z Fold Auto", HorusPostureOverride.AUTO_HARDWARE, 0.34f, 0.48f, HorusUiDensity.COMFORTABLE, true),
            SavedWorkspacePreset("Field Tabletop", HorusPostureOverride.FORCE_TABLETOP, 0.34f, 0.50f, HorusUiDensity.HIGH_CONTRAST, true),
            SavedWorkspacePreset("3-Pane Audit", HorusPostureOverride.FORCE_EXPANDED, 0.28f, 0.48f, HorusUiDensity.COMPACT, true),
        )
    }
}

/**
 * Cross-device continuity & idempotent mission handoff ledger between Node Alpha (Fold) and Node Beta (Workstation).
 * Never stores or syncs private typing history (`NK-011`); tracks only session/mission checkpoints and completed action IDs.
 */
data class ContinuityHandoffEnvelope(
    val sessionId: String,
    val missionId: String,
    val activeFilePath: String,
    val cursorOffset: Int,
    val originNode: String,
    val targetNode: String,
    val checkpointRevision: Int,
    val completedActionIds: Set<String>,
)

class HorusContinuitySessionLedger(
    initialSessionId: String = "sess-alpha-01",
    initialMissionId: String = "MSN-408",
) {
    var sessionId: String = initialSessionId
        private set
    var missionId: String = initialMissionId
        private set
    var activeNodeOwner: String = "Node Alpha"
        private set
    var checkpointRevision: Int = 1
        private set
    private val completedActions = LinkedHashSet<String>()

    fun completedActionIds(): Set<String> = completedActions.toSet()

    fun canExecuteActionIdempotently(actionId: String): Boolean =
        actionId.isNotBlank() && actionId !in completedActions

    /**
     * Marks an action completed once; returns `false` if already completed so reconnects or
     * cross-device Node Alpha <-> Node Beta handoffs never duplicate side effects.
     */
    fun recordActionCompleted(actionId: String): Boolean {
        if (actionId.isBlank() || actionId in completedActions) return false
        completedActions.add(actionId)
        checkpointRevision++
        return true
    }

    fun buildHandoffEnvelope(
        activeFilePath: String,
        cursorOffset: Int,
        targetNode: String,
    ): ContinuityHandoffEnvelope {
        return ContinuityHandoffEnvelope(
            sessionId = sessionId,
            missionId = missionId,
            activeFilePath = activeFilePath,
            cursorOffset = cursorOffset.coerceAtLeast(0),
            originNode = activeNodeOwner,
            targetNode = targetNode,
            checkpointRevision = checkpointRevision,
            completedActionIds = completedActions.toSet(),
        )
    }

    fun applyIncomingHandoff(envelope: ContinuityHandoffEnvelope): Boolean {
        if (envelope.checkpointRevision < checkpointRevision && envelope.sessionId == sessionId) {
            return false
        }
        sessionId = envelope.sessionId
        missionId = envelope.missionId
        activeNodeOwner = envelope.targetNode
        completedActions.addAll(envelope.completedActionIds)
        checkpointRevision = maxOf(checkpointRevision, envelope.checkpointRevision) + 1
        return true
    }
}
