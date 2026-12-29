package org.osiris.android.ime.prefs

import android.content.Context
import android.content.SharedPreferences
import android.os.Build
import androidx.compose.material3.dynamicDarkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import org.osiris.android.ime.cloud.CloudProvider
import org.osiris.android.ime.context.EnhanceSurface
import org.osiris.android.ime.context.EnhanceSurfaceClassifier

/**
 * Single canonical SharedPreferences file (MODE_PRIVATE) for the whole
 * `org.osiris.android` process: both [org.osiris.android.ime.settings.OsirisImeSettingsActivity]
 * and the live IME Compose surface read/write this exact file, and a strong
 * [SharedPreferences.OnSharedPreferenceChangeListener] reference pushes every
 * mutation into a [StateFlow] so Compose sees changes immediately (no IME restart).
 */
const val IME_PREFS_NAME = "osiris_nexus_ime_prefs_v2"

val Context.osirisImeSharedPrefs: SharedPreferences
    get() = getSharedPreferences(IME_PREFS_NAME, Context.MODE_PRIVATE)

enum class ImeLayoutMode(val label: String) {
    SPLIT("Samsung Split"),
    STANDARD("Standard Full"),
    FLOATING("Floating"),
    ONE_HANDED_LEFT("One-Handed Left"),
    ONE_HANDED_RIGHT("One-Handed Right");

    companion object {
        fun fromName(raw: String?, fallback: ImeLayoutMode): ImeLayoutMode =
            entries.firstOrNull { it.name == raw } ?: fallback
    }
}

/** Phase-1.2 split-layout policy resolved against device posture. */
enum class SplitLayoutMode(val label: String) {
    AUTO_POSTURE("Auto (posture)"),
    ALWAYS_SPLIT("Always Split"),
    ALWAYS_UNIFIED("Always Unified");

    companion object {
        fun fromName(raw: String?): SplitLayoutMode =
            entries.firstOrNull { it.name == raw } ?: AUTO_POSTURE
    }
}

/** Phase-1.2 discrete key-height scale. */
enum class KeyHeightScale(val label: String, val dp: Int) {
    COMPACT("Compact 40dp", 40),
    NORMAL("Normal 46dp", 46),
    TALL("Tall 52dp", 52),
    EXTRA_TALL("Extra tall 60dp", 60);

    companion object {
        fun fromName(raw: String?): KeyHeightScale =
            entries.firstOrNull { it.name == raw } ?: NORMAL
    }
}

/** Phase-1.2/4 AI backend routing target. Loopback URLs are strictly 127.0.0.1. */
enum class AiBackendMode(val label: String, val loopbackBaseUrl: String?) {
    LITERT_LM_ON_DEVICE("LiteRT-LM On-Device (NPU→GPU→CPU)", null),
    ALPHA_OLLAMA_11434("α Ollama :11434 (llama3.2:3b)", "http://127.0.0.1:11434"),
    ALPHA_HORUS_8775("α Horus :8775", "http://127.0.0.1:8775"),
    BETA_WORKER_8790("β Worker :8790 (SYS-021 NDJSON)", "http://127.0.0.1:8790"),
    CLOUD_FRONTIER_HTTPS("☁ Cloud HTTPS (BYOK vault)", null);

    companion object {
        fun fromName(raw: String?): AiBackendMode =
            entries.firstOrNull { it.name == raw } ?: LITERT_LM_ON_DEVICE
    }
}

enum class ImeThemePreset(val label: String, val subtitle: String) {
    AMOLED_PITCH_BLACK("AMOLED Pitch Black", "True #000000 background for zero OLED bleed"),
    SAMSUNG_HIGH_CONTRAST("Samsung High-Contrast", "Olive alpha keys + amber number row"),
    MATERIAL_YOU_DYNAMIC("Material You", "Follows Android dynamic system wallpaper accents"),
    OSIRIS_CYAN_SLATE("OSIRIS Sovereign", "Deep tactical slate with cyan action accents"),
    NEON_GREEN("Neon Green", "Neon green letters on OSIRIS Sovereign's dark keys");

    // Keep small green hints legible during a press, including on the number row.
    val pressedAlpha: Float get() = if (this == NEON_GREEN) 0.35f else 0.55f

    companion object {
        fun fromName(raw: String?): ImeThemePreset =
            entries.firstOrNull { it.name == raw } ?: OSIRIS_CYAN_SLATE
    }
}

data class ImeThemePalette(
    val keyboardBackground: Color,
    val ribbonBackground: Color,
    val alphaKeyContainer: Color,
    val numberKeyContainer: Color,
    val modifierKeyContainer: Color,
    val actionKeyContainer: Color,
    val keyBorder: Color,
    val keyLabelPrimary: Color,
    val keyLabelSecondary: Color,
    val actionKeyLabel: Color,
    val bypassBadgeTint: Color
)

/** Palettes that need no Android context, so their contrast can be unit tested. */
internal object ImeFixedPalettes {
    val OSIRIS_CYAN_SLATE = ImeThemePalette(
        keyboardBackground = Color(0xFF090E14),
        ribbonBackground = Color(0xFF0D151F),
        alphaKeyContainer = Color(0xFF15202D),
        numberKeyContainer = Color(0xFF111A25),
        modifierKeyContainer = Color(0xFF1A2838),
        actionKeyContainer = Color(0xFF0891B2),
        keyBorder = Color(0xFF24364B),
        keyLabelPrimary = Color(0xFFEBF4FA),
        keyLabelSecondary = Color(0xFF7D97B2),
        actionKeyLabel = Color(0xFFFFFFFF),
        bypassBadgeTint = Color(0xFFF59E0B)
    )

    /** Sovereign's keys and accents; only the letters and the small symbols change. */
    val NEON_GREEN = OSIRIS_CYAN_SLATE.copy(
        keyLabelPrimary = Color(0xFF39FF14),
        keyLabelSecondary = Color(0xFF5CB85C)
    )
}

@Composable
fun resolveImeThemePalette(preset: ImeThemePreset): ImeThemePalette {
    val context = LocalContext.current
    return when (preset) {
        ImeThemePreset.AMOLED_PITCH_BLACK -> ImeThemePalette(
            keyboardBackground = Color(0xFF000000),
            ribbonBackground = Color(0xFF0A0A0A),
            alphaKeyContainer = Color(0xFF141414),
            numberKeyContainer = Color(0xFF101010),
            modifierKeyContainer = Color(0xFF1C1C1C),
            actionKeyContainer = Color(0xFF008B9E),
            keyBorder = Color(0xFF2C2C2C),
            keyLabelPrimary = Color(0xFFF5F5F5),
            keyLabelSecondary = Color(0xFF8E8E93),
            actionKeyLabel = Color(0xFFFFFFFF),
            bypassBadgeTint = Color(0xFFFFB300)
        )

        ImeThemePreset.SAMSUNG_HIGH_CONTRAST -> ImeThemePalette(
            keyboardBackground = Color(0xFF000000),
            ribbonBackground = Color(0xFF0D0D0D),
            alphaKeyContainer = Color(0xFF33390C),
            numberKeyContainer = Color(0xFF7B4F08),
            modifierKeyContainer = Color(0xFF23272A),
            actionKeyContainer = Color(0xFF2C3237),
            keyBorder = Color(0xFF4F561B),
            keyLabelPrimary = Color(0xFFFFFFFF),
            keyLabelSecondary = Color(0xFFD6DCAA),
            actionKeyLabel = Color(0xFFFFFFFF),
            bypassBadgeTint = Color(0xFFFFCA28)
        )

        ImeThemePreset.MATERIAL_YOU_DYNAMIC -> {
            val scheme = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                dynamicDarkColorScheme(context)
            } else {
                null
            }
            ImeThemePalette(
                keyboardBackground = scheme?.surfaceContainerLowest ?: Color(0xFF1B1B1F),
                ribbonBackground = scheme?.surfaceContainerLow ?: Color(0xFF212126),
                alphaKeyContainer = scheme?.surfaceContainerHigh ?: Color(0xFF2F3036),
                numberKeyContainer = scheme?.surfaceContainer ?: Color(0xFF28292E),
                modifierKeyContainer = scheme?.secondaryContainer ?: Color(0xFF3B4254),
                actionKeyContainer = scheme?.primary ?: Color(0xFFA8C7FA),
                keyBorder = scheme?.outlineVariant ?: Color(0xFF44474E),
                keyLabelPrimary = scheme?.onSurface ?: Color(0xFFE3E2E6),
                keyLabelSecondary = scheme?.onSurfaceVariant ?: Color(0xFFC4C6D0),
                actionKeyLabel = scheme?.onPrimary ?: Color(0xFF062E6F),
                bypassBadgeTint = Color(0xFFFFB74D)
            )
        }

        ImeThemePreset.OSIRIS_CYAN_SLATE -> ImeFixedPalettes.OSIRIS_CYAN_SLATE
        ImeThemePreset.NEON_GREEN -> ImeFixedPalettes.NEON_GREEN
    }
}

data class ImeConfig(
    val unfoldedLayoutMode: ImeLayoutMode = ImeLayoutMode.SPLIT,
    val foldedLayoutMode: ImeLayoutMode = ImeLayoutMode.STANDARD,
    val splitLayoutMode: SplitLayoutMode = SplitLayoutMode.AUTO_POSTURE,
    val splitGutterWidthDp: Int = DEFAULT_SAMSUNG_SPLIT_GUTTER_DP,
    val keyHeightScale: KeyHeightScale = KeyHeightScale.NORMAL,
    /** Free letter-row key height in dp; 0 means "use [keyHeightScale]". */
    val customKeyHeightDp: Int = 0,
    /** Whole-keyboard height multiplier in percent (applies to every row). */
    val keyboardHeightPercent: Int = 100,
    /** Number-row height as a percent of a letter row. */
    val numberRowHeightPercent: Int = 88,
    /** Center gap used when the split layout is shown on the folded (outer) screen. */
    val foldedSplitGutterDp: Int = 0,
    /** Fill the split gap with AI actions, editing tools and HORUS hand-offs. */
    val centerDeckEnabled: Boolean = true,
    val showNumberRow: Boolean = true,
    val showKeyBorders: Boolean = true,
    val showSecondaryHints: Boolean = true,
    val showTerminalSnippetBar: Boolean = true,
    val customSnippets: List<String> = emptyList(),
    val hapticsEnabled: Boolean = true,
    val hapticDurationMs: Int = 12,
    val keypressSoundEnabled: Boolean = false,
    val longPressDelayMs: Int = 240,
    val spacebarTrackpadEnabled: Boolean = true,
    val backspaceSwipeDeleteEnabled: Boolean = true,
    /** Fix clear typos when a word is finished (never in secret, address or terminal fields). */
    val autoCorrectEnabled: Boolean = true,
    /** Work out which key a slightly-off tap was meant for, and learn where this person's taps land. */
    val smartTouchEnabled: Boolean = true,
    /** Capitalize the first letter of a sentence when the field asks for it. */
    val autoCapsEnabled: Boolean = true,
    /** Two spaces after a word type a period. */
    val doubleSpacePeriodEnabled: Boolean = true,
    val themePreset: ImeThemePreset = ImeThemePreset.NEON_GREEN,
    val allowVerifiedTermuxRawInput: Boolean = true,
    val allowTermuxNoPersonalizedFlag: Boolean = true,
    val showTerminalHudInTermux: Boolean = true,
    val forceManualBypassMask: Boolean = false,
    /** SHA-256 of the Termux signing certificate the operator pinned in settings ("" = none). */
    val pinnedTermuxCertSha256: String = "",
    val activeCloudProvider: CloudProvider = CloudProvider.GEMINI,
    val aiBackendMode: AiBackendMode = AiBackendMode.LITERT_LM_ON_DEVICE,
    val allowLocalLoopbackFallback: Boolean = true,
    /** Offer recent clips to Enhance as reference (listed before anything leaves the phone). */
    val enhanceUsesClips: Boolean = true,
    /** Read the text of a screenshot from the last ten minutes, once photo access is allowed. */
    val enhanceUsesScreenshots: Boolean = true,
    /** In Termux, read the open repository first, once running Termux commands is allowed. */
    val enhanceUsesRepo: Boolean = true,
    /** Apps the operator labelled by hand, by package name. */
    val surfaceChoices: Map<String, EnhanceSurface> = emptyMap()
) {
    /** Effective row key height in dp, derived from [keyHeightScale]. */
    val keyHeightDp: Int get() =
        ((if (customKeyHeightDp > 0) customKeyHeightDp else keyHeightScale.dp) * keyboardHeightPercent / 100)
            .coerceIn(MIN_KEY_HEIGHT_DP / 2, MAX_KEY_HEIGHT_DP * 2)

    /** Split gap for the current posture: inner unfolded screen vs outer folded screen. */
    fun gutterDpFor(unfolded: Boolean): Int = if (unfolded) splitGutterWidthDp else foldedSplitGutterDp

    companion object {
        const val MIN_GUTTER_DP = 0
        const val MAX_GUTTER_DP = 360
        const val MIN_KEY_HEIGHT_DP = 32
        const val MAX_KEY_HEIGHT_DP = 84
        const val MIN_KEYBOARD_HEIGHT_PCT = 60
        const val MAX_KEYBOARD_HEIGHT_PCT = 160
        const val DEFAULT_SAMSUNG_SPLIT_GUTTER_DP = 156

        const val MIN_HAPTIC_MS = 1
        const val MAX_HAPTIC_MS = 40

        const val MIN_LONG_PRESS_MS = 150
        const val MAX_LONG_PRESS_MS = 600
        const val DEFAULT_LONG_PRESS_MS = 200

        const val SNIPPET_SEPARATOR = "\u0001"
    }
}

/**
 * Pure (Android-free) codec between [ImeConfig] and a string-keyed preference
 * map, so the mapping is unit-testable on the JVM without Robolectric.
 */
object ImeConfigCodec {
    object Keys {
        const val UNFOLDED_MODE = "unfolded_layout_mode"
        const val FOLDED_MODE = "folded_layout_mode"
        const val SPLIT_LAYOUT_MODE = "split_layout_mode"
        const val SPLIT_GUTTER_DP = "split_gutter_width_dp"
        const val KEY_HEIGHT_SCALE = "key_height_scale"
        const val CUSTOM_KEY_HEIGHT_DP = "custom_key_height_dp"
        const val KEYBOARD_HEIGHT_PCT = "keyboard_height_percent"
        const val NUMBER_ROW_HEIGHT_PCT = "number_row_height_percent"
        const val FOLDED_SPLIT_GUTTER_DP = "folded_split_gutter_dp"
        const val CENTER_DECK_ENABLED = "center_deck_enabled"
        const val SHOW_NUMBER_ROW = "show_number_row"
        const val SHOW_KEY_BORDERS = "show_key_borders"
        const val SHOW_SECONDARY_HINTS = "show_secondary_hints"
        const val SHOW_TERMINAL_SNIPPET_BAR = "show_terminal_snippet_bar"
        const val CUSTOM_SNIPPETS = "custom_snippets"
        const val HAPTICS_ENABLED = "haptics_enabled"
        const val HAPTIC_DURATION_MS = "haptic_duration_ms"
        const val KEYPRESS_SOUND_ENABLED = "keypress_sound_enabled"
        const val LONG_PRESS_DELAY_MS = "long_press_delay_ms"
        const val SPACEBAR_TRACKPAD = "spacebar_trackpad_enabled"
        const val BACKSPACE_SWIPE_DELETE = "backspace_swipe_delete_enabled"
        const val AUTO_CORRECT = "auto_correct_enabled"
        const val SMART_TOUCH = "smart_touch_enabled"
        const val AUTO_CAPS = "auto_caps_enabled"
        const val DOUBLE_SPACE_PERIOD = "double_space_period_enabled"
        const val THEME_PRESET = "theme_preset"
        const val ALLOW_TERMUX_RAW = "allow_verified_termux_raw_input"
        const val ALLOW_TERMUX_NO_PERSONALIZED = "allow_termux_no_personalized"
        const val SHOW_TERMINAL_HUD = "show_terminal_hud_in_termux"
        const val FORCE_MANUAL_BYPASS = "force_manual_bypass_mask"
        const val PINNED_TERMUX_CERT = "pinned_termux_cert_sha256"
        const val ACTIVE_CLOUD_PROVIDER = "active_cloud_provider"
        const val AI_BACKEND_MODE = "ai_backend_mode"
        const val ALLOW_LOCAL_LOOPBACK_FALLBACK = "allow_local_loopback_fallback"
        const val ENHANCE_USES_CLIPS = "enhance_uses_clips"
        const val ENHANCE_USES_SCREENSHOTS = "enhance_uses_screenshots"
        const val ENHANCE_USES_REPO = "enhance_uses_repo"
        const val SURFACE_CHOICES = "enhance_surface_choices"
    }

    fun decode(get: (String) -> Any?): ImeConfig {
        fun str(key: String): String? = get(key) as? String
        fun bool(key: String, def: Boolean): Boolean = (get(key) as? Boolean) ?: def
        fun int(key: String, def: Int): Int =
            (get(key) as? Int) ?: (get(key) as? Long)?.toInt() ?: def

        return ImeConfig(
            unfoldedLayoutMode = ImeLayoutMode.fromName(str(Keys.UNFOLDED_MODE), ImeLayoutMode.SPLIT),
            foldedLayoutMode = ImeLayoutMode.fromName(str(Keys.FOLDED_MODE), ImeLayoutMode.STANDARD),
            splitLayoutMode = SplitLayoutMode.fromName(str(Keys.SPLIT_LAYOUT_MODE)),
            splitGutterWidthDp = int(Keys.SPLIT_GUTTER_DP, ImeConfig.DEFAULT_SAMSUNG_SPLIT_GUTTER_DP)
                .coerceIn(ImeConfig.MIN_GUTTER_DP, ImeConfig.MAX_GUTTER_DP),
            keyHeightScale = KeyHeightScale.fromName(str(Keys.KEY_HEIGHT_SCALE)),
            customKeyHeightDp = int(Keys.CUSTOM_KEY_HEIGHT_DP, 0)
                .let { if (it == 0) 0 else it.coerceIn(ImeConfig.MIN_KEY_HEIGHT_DP, ImeConfig.MAX_KEY_HEIGHT_DP) },
            keyboardHeightPercent = int(Keys.KEYBOARD_HEIGHT_PCT, 100)
                .coerceIn(ImeConfig.MIN_KEYBOARD_HEIGHT_PCT, ImeConfig.MAX_KEYBOARD_HEIGHT_PCT),
            numberRowHeightPercent = int(Keys.NUMBER_ROW_HEIGHT_PCT, 88).coerceIn(50, 120),
            foldedSplitGutterDp = int(Keys.FOLDED_SPLIT_GUTTER_DP, 0)
                .coerceIn(ImeConfig.MIN_GUTTER_DP, ImeConfig.MAX_GUTTER_DP),
            centerDeckEnabled = bool(Keys.CENTER_DECK_ENABLED, true),
            showNumberRow = bool(Keys.SHOW_NUMBER_ROW, true),
            showKeyBorders = bool(Keys.SHOW_KEY_BORDERS, true),
            showSecondaryHints = bool(Keys.SHOW_SECONDARY_HINTS, true),
            showTerminalSnippetBar = bool(Keys.SHOW_TERMINAL_SNIPPET_BAR, true),
            customSnippets = str(Keys.CUSTOM_SNIPPETS)
                ?.split(ImeConfig.SNIPPET_SEPARATOR)
                ?.filter { it.isNotBlank() }
                ?: emptyList(),
            hapticsEnabled = bool(Keys.HAPTICS_ENABLED, true),
            hapticDurationMs = int(Keys.HAPTIC_DURATION_MS, 12)
                .coerceIn(ImeConfig.MIN_HAPTIC_MS, ImeConfig.MAX_HAPTIC_MS),
            keypressSoundEnabled = bool(Keys.KEYPRESS_SOUND_ENABLED, false),
            longPressDelayMs = int(Keys.LONG_PRESS_DELAY_MS, ImeConfig.DEFAULT_LONG_PRESS_MS)
                .coerceIn(ImeConfig.MIN_LONG_PRESS_MS, ImeConfig.MAX_LONG_PRESS_MS),
            spacebarTrackpadEnabled = bool(Keys.SPACEBAR_TRACKPAD, true),
            backspaceSwipeDeleteEnabled = bool(Keys.BACKSPACE_SWIPE_DELETE, true),
            autoCorrectEnabled = bool(Keys.AUTO_CORRECT, true),
            smartTouchEnabled = bool(Keys.SMART_TOUCH, true),
            autoCapsEnabled = bool(Keys.AUTO_CAPS, true),
            doubleSpacePeriodEnabled = bool(Keys.DOUBLE_SPACE_PERIOD, true),
            // Only an unset preference gets the new default. Preserve explicit choices and legacy fallback.
            themePreset = str(Keys.THEME_PRESET)?.let { ImeThemePreset.fromName(it) }
                ?: ImeThemePreset.NEON_GREEN,
            allowVerifiedTermuxRawInput = bool(Keys.ALLOW_TERMUX_RAW, true),
            allowTermuxNoPersonalizedFlag = bool(Keys.ALLOW_TERMUX_NO_PERSONALIZED, true),
            showTerminalHudInTermux = bool(Keys.SHOW_TERMINAL_HUD, true),
            forceManualBypassMask = bool(Keys.FORCE_MANUAL_BYPASS, false),
            pinnedTermuxCertSha256 = str(Keys.PINNED_TERMUX_CERT).orEmpty(),
            activeCloudProvider = CloudProvider.fromName(str(Keys.ACTIVE_CLOUD_PROVIDER)),
            aiBackendMode = AiBackendMode.fromName(str(Keys.AI_BACKEND_MODE)),
            allowLocalLoopbackFallback = bool(Keys.ALLOW_LOCAL_LOOPBACK_FALLBACK, true),
            enhanceUsesClips = bool(Keys.ENHANCE_USES_CLIPS, true),
            enhanceUsesScreenshots = bool(Keys.ENHANCE_USES_SCREENSHOTS, true),
            enhanceUsesRepo = bool(Keys.ENHANCE_USES_REPO, true),
            surfaceChoices = EnhanceSurfaceClassifier.decodeChoices(str(Keys.SURFACE_CHOICES))
        )
    }

    fun encode(config: ImeConfig, put: (String, Any) -> Unit) {
        put(Keys.UNFOLDED_MODE, config.unfoldedLayoutMode.name)
        put(Keys.FOLDED_MODE, config.foldedLayoutMode.name)
        put(Keys.SPLIT_LAYOUT_MODE, config.splitLayoutMode.name)
        put(Keys.SPLIT_GUTTER_DP, config.splitGutterWidthDp)
        put(Keys.KEY_HEIGHT_SCALE, config.keyHeightScale.name)
        put(Keys.CUSTOM_KEY_HEIGHT_DP, config.customKeyHeightDp)
        put(Keys.KEYBOARD_HEIGHT_PCT, config.keyboardHeightPercent)
        put(Keys.NUMBER_ROW_HEIGHT_PCT, config.numberRowHeightPercent)
        put(Keys.FOLDED_SPLIT_GUTTER_DP, config.foldedSplitGutterDp)
        put(Keys.CENTER_DECK_ENABLED, config.centerDeckEnabled)
        put(Keys.SHOW_NUMBER_ROW, config.showNumberRow)
        put(Keys.SHOW_KEY_BORDERS, config.showKeyBorders)
        put(Keys.SHOW_SECONDARY_HINTS, config.showSecondaryHints)
        put(Keys.SHOW_TERMINAL_SNIPPET_BAR, config.showTerminalSnippetBar)
        put(Keys.CUSTOM_SNIPPETS, config.customSnippets.joinToString(ImeConfig.SNIPPET_SEPARATOR))
        put(Keys.HAPTICS_ENABLED, config.hapticsEnabled)
        put(Keys.HAPTIC_DURATION_MS, config.hapticDurationMs)
        put(Keys.KEYPRESS_SOUND_ENABLED, config.keypressSoundEnabled)
        put(Keys.LONG_PRESS_DELAY_MS, config.longPressDelayMs)
        put(Keys.SPACEBAR_TRACKPAD, config.spacebarTrackpadEnabled)
        put(Keys.BACKSPACE_SWIPE_DELETE, config.backspaceSwipeDeleteEnabled)
        put(Keys.AUTO_CORRECT, config.autoCorrectEnabled)
        put(Keys.SMART_TOUCH, config.smartTouchEnabled)
        put(Keys.AUTO_CAPS, config.autoCapsEnabled)
        put(Keys.DOUBLE_SPACE_PERIOD, config.doubleSpacePeriodEnabled)
        put(Keys.THEME_PRESET, config.themePreset.name)
        put(Keys.ALLOW_TERMUX_RAW, config.allowVerifiedTermuxRawInput)
        put(Keys.ALLOW_TERMUX_NO_PERSONALIZED, config.allowTermuxNoPersonalizedFlag)
        put(Keys.SHOW_TERMINAL_HUD, config.showTerminalHudInTermux)
        put(Keys.FORCE_MANUAL_BYPASS, config.forceManualBypassMask)
        put(Keys.PINNED_TERMUX_CERT, config.pinnedTermuxCertSha256)
        put(Keys.ACTIVE_CLOUD_PROVIDER, config.activeCloudProvider.name)
        put(Keys.AI_BACKEND_MODE, config.aiBackendMode.name)
        put(Keys.ALLOW_LOCAL_LOOPBACK_FALLBACK, config.allowLocalLoopbackFallback)
        put(Keys.ENHANCE_USES_CLIPS, config.enhanceUsesClips)
        put(Keys.ENHANCE_USES_SCREENSHOTS, config.enhanceUsesScreenshots)
        put(Keys.ENHANCE_USES_REPO, config.enhanceUsesRepo)
        put(Keys.SURFACE_CHOICES, EnhanceSurfaceClassifier.encodeChoices(config.surfaceChoices))
    }
}

/**
 * Single reactive preferences store over [IME_PREFS_NAME]. A strong field reference
 * to the [SharedPreferences.OnSharedPreferenceChangeListener] is held for the
 * repository lifetime (guarding against WeakHashMap-style GC drops), and every
 * mutation re-emits [ImeConfig] on [configFlow].
 */
class ImePreferencesRepository(context: Context) {

    private val appContext = context.applicationContext ?: context
    private val prefs: SharedPreferences = appContext.osirisImeSharedPrefs

    private val _config = MutableStateFlow(ImeConfigCodec.decode { key -> prefs.all[key] })
    val configFlow: StateFlow<ImeConfig> = _config.asStateFlow()

    private val listener = SharedPreferences.OnSharedPreferenceChangeListener { _, _ ->
        _config.value = ImeConfigCodec.decode { key -> prefs.all[key] }
    }

    init {
        prefs.registerOnSharedPreferenceChangeListener(listener)
    }

    fun close() {
        prefs.unregisterOnSharedPreferenceChangeListener(listener)
    }

    private fun write(apply: SharedPreferences.Editor.() -> Unit) {
        prefs.edit().apply(apply).apply()
        _config.value = ImeConfigCodec.decode { key -> prefs.all[key] }
    }

    fun setUnfoldedLayoutMode(mode: ImeLayoutMode) =
        write { putString(ImeConfigCodec.Keys.UNFOLDED_MODE, mode.name) }

    fun setFoldedLayoutMode(mode: ImeLayoutMode) =
        write { putString(ImeConfigCodec.Keys.FOLDED_MODE, mode.name) }

    fun setEnhanceUsesClips(enabled: Boolean) =
        write { putBoolean(ImeConfigCodec.Keys.ENHANCE_USES_CLIPS, enabled) }

    fun setEnhanceUsesScreenshots(enabled: Boolean) =
        write { putBoolean(ImeConfigCodec.Keys.ENHANCE_USES_SCREENSHOTS, enabled) }

    fun setEnhanceUsesRepo(enabled: Boolean) =
        write { putBoolean(ImeConfigCodec.Keys.ENHANCE_USES_REPO, enabled) }

    /** Null goes back to working it out automatically. */
    fun setSurfaceChoice(packageName: String, surface: EnhanceSurface?) {
        if (packageName.isBlank()) return
        val now = _config.value.surfaceChoices
        val next = if (surface == null) now - packageName else now + (packageName to surface)
        write { putString(ImeConfigCodec.Keys.SURFACE_CHOICES, EnhanceSurfaceClassifier.encodeChoices(next)) }
    }

    fun setSplitLayoutMode(mode: SplitLayoutMode) =
        write { putString(ImeConfigCodec.Keys.SPLIT_LAYOUT_MODE, mode.name) }

    fun setSplitGutterWidthDp(dp: Int) = write {
        putInt(
            ImeConfigCodec.Keys.SPLIT_GUTTER_DP,
            dp.coerceIn(ImeConfig.MIN_GUTTER_DP, ImeConfig.MAX_GUTTER_DP)
        )
    }

    fun setKeyHeightScale(scale: KeyHeightScale) = write {
        putString(ImeConfigCodec.Keys.KEY_HEIGHT_SCALE, scale.name)
        putInt(ImeConfigCodec.Keys.CUSTOM_KEY_HEIGHT_DP, 0)
    }

    fun setCustomKeyHeightDp(dp: Int) = write {
        putInt(ImeConfigCodec.Keys.CUSTOM_KEY_HEIGHT_DP, dp.coerceIn(ImeConfig.MIN_KEY_HEIGHT_DP, ImeConfig.MAX_KEY_HEIGHT_DP))
    }

    fun setKeyboardHeightPercent(pct: Int) = write {
        putInt(ImeConfigCodec.Keys.KEYBOARD_HEIGHT_PCT, pct.coerceIn(ImeConfig.MIN_KEYBOARD_HEIGHT_PCT, ImeConfig.MAX_KEYBOARD_HEIGHT_PCT))
    }

    fun setNumberRowHeightPercent(pct: Int) = write {
        putInt(ImeConfigCodec.Keys.NUMBER_ROW_HEIGHT_PCT, pct.coerceIn(50, 120))
    }

    fun setFoldedSplitGutterDp(dp: Int) = write {
        putInt(ImeConfigCodec.Keys.FOLDED_SPLIT_GUTTER_DP, dp.coerceIn(ImeConfig.MIN_GUTTER_DP, ImeConfig.MAX_GUTTER_DP))
    }

    fun setKeyHeightDp(dp: Int) = setKeyHeightScale(
        when {
            dp <= KeyHeightScale.COMPACT.dp -> KeyHeightScale.COMPACT
            dp >= KeyHeightScale.EXTRA_TALL.dp -> KeyHeightScale.EXTRA_TALL
            dp >= KeyHeightScale.TALL.dp -> KeyHeightScale.TALL
            else -> KeyHeightScale.NORMAL
        }
    )

    fun setShowNumberRow(enabled: Boolean) =
        write { putBoolean(ImeConfigCodec.Keys.SHOW_NUMBER_ROW, enabled) }

    fun setShowKeyBorders(enabled: Boolean) =
        write { putBoolean(ImeConfigCodec.Keys.SHOW_KEY_BORDERS, enabled) }

    fun setShowSecondaryHints(enabled: Boolean) =
        write { putBoolean(ImeConfigCodec.Keys.SHOW_SECONDARY_HINTS, enabled) }

    fun setShowTerminalSnippetBar(enabled: Boolean) =
        write { putBoolean(ImeConfigCodec.Keys.SHOW_TERMINAL_SNIPPET_BAR, enabled) }

    fun setCustomSnippets(snippets: List<String>) = write {
        putString(
            ImeConfigCodec.Keys.CUSTOM_SNIPPETS,
            snippets.filter { it.isNotBlank() }.joinToString(ImeConfig.SNIPPET_SEPARATOR)
        )
    }

    fun setHapticsEnabled(enabled: Boolean) =
        write { putBoolean(ImeConfigCodec.Keys.HAPTICS_ENABLED, enabled) }

    fun setHapticDurationMs(ms: Int) = write {
        putInt(
            ImeConfigCodec.Keys.HAPTIC_DURATION_MS,
            ms.coerceIn(ImeConfig.MIN_HAPTIC_MS, ImeConfig.MAX_HAPTIC_MS)
        )
    }

    fun setKeypressSoundEnabled(enabled: Boolean) =
        write { putBoolean(ImeConfigCodec.Keys.KEYPRESS_SOUND_ENABLED, enabled) }

    fun setLongPressDelayMs(ms: Int) = write {
        putInt(
            ImeConfigCodec.Keys.LONG_PRESS_DELAY_MS,
            ms.coerceIn(ImeConfig.MIN_LONG_PRESS_MS, ImeConfig.MAX_LONG_PRESS_MS)
        )
    }

    fun setSpacebarTrackpadEnabled(enabled: Boolean) =
        write { putBoolean(ImeConfigCodec.Keys.SPACEBAR_TRACKPAD, enabled) }

    fun setBackspaceSwipeDeleteEnabled(enabled: Boolean) =
        write { putBoolean(ImeConfigCodec.Keys.BACKSPACE_SWIPE_DELETE, enabled) }

    fun setSmartTouchEnabled(enabled: Boolean) =
        write { putBoolean(ImeConfigCodec.Keys.SMART_TOUCH, enabled) }

    fun setAutoCorrectEnabled(enabled: Boolean) =
        write { putBoolean(ImeConfigCodec.Keys.AUTO_CORRECT, enabled) }

    fun setCenterDeckEnabled(enabled: Boolean) =
        write { putBoolean(ImeConfigCodec.Keys.CENTER_DECK_ENABLED, enabled) }

    fun setAutoCapsEnabled(enabled: Boolean) =
        write { putBoolean(ImeConfigCodec.Keys.AUTO_CAPS, enabled) }

    fun setDoubleSpacePeriodEnabled(enabled: Boolean) =
        write { putBoolean(ImeConfigCodec.Keys.DOUBLE_SPACE_PERIOD, enabled) }

    fun setThemePreset(preset: ImeThemePreset) =
        write { putString(ImeConfigCodec.Keys.THEME_PRESET, preset.name) }

    fun setAllowVerifiedTermuxRawInput(enabled: Boolean) =
        write { putBoolean(ImeConfigCodec.Keys.ALLOW_TERMUX_RAW, enabled) }

    fun setAllowTermuxNoPersonalizedFlag(enabled: Boolean) =
        write { putBoolean(ImeConfigCodec.Keys.ALLOW_TERMUX_NO_PERSONALIZED, enabled) }

    fun setShowTerminalHudInTermux(enabled: Boolean) =
        write { putBoolean(ImeConfigCodec.Keys.SHOW_TERMINAL_HUD, enabled) }

    fun setForceManualBypassMask(enabled: Boolean) =
        write { putBoolean(ImeConfigCodec.Keys.FORCE_MANUAL_BYPASS, enabled) }

    /** Stores a pinned Termux certificate digest; pass "" to clear the pin. */
    fun setPinnedTermuxCertSha256(hex: String) =
        write { putString(ImeConfigCodec.Keys.PINNED_TERMUX_CERT, hex.lowercase()) }

    fun setActiveCloudProvider(provider: CloudProvider) =
        write { putString(ImeConfigCodec.Keys.ACTIVE_CLOUD_PROVIDER, provider.name) }

    fun setAiBackendMode(mode: AiBackendMode) =
        write { putString(ImeConfigCodec.Keys.AI_BACKEND_MODE, mode.name) }

    fun setAllowLocalLoopbackFallback(enabled: Boolean) =
        write { putBoolean(ImeConfigCodec.Keys.ALLOW_LOCAL_LOOPBACK_FALLBACK, enabled) }

    fun resetToFold8Defaults() = write { clear() }
}
