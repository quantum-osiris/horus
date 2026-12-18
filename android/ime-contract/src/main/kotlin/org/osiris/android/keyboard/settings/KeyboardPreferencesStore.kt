package org.osiris.android.keyboard.settings

import android.content.Context
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import org.osiris.android.keyboard.consumer.KeyboardThemeId
import org.osiris.android.keyboard.window.ImeWindowMode
import org.osiris.android.keyboard.window.PostureBucket

enum class OperatingMode(val displayTitle: String, val subtitle: String) {
    PROSE_GROUNDED_AI(
        displayTitle = "Prose + Grounded AI",
        subtitle = "Single-ribbon Gboard ergonomics with SYS-024 claims check on Auto Enhance"
    ),
    DEVELOPER_TERMINAL(
        displayTitle = "Developer / Terminal",
        subtitle = "Literal ASCII quotes, ESC/CTRL/TAB sub-row, and SYS-025 AST preflight badges"
    ),
    AIR_GAPPED_STRICT(
        displayTitle = "Air-Gapped Strict",
        subtitle = "100% offline deterministic typing & trie predictions; loopback AI disabled"
    )
}

enum class SubstrateRouteMode(val badge: String) {
    AUTO_FAILOVER("@β•α Auto"),
    ALPHA_LOCAL("@α Local"),
    BETA_5070TI("@β 5070Ti"),
    AIR_GAPPED("Air-Gap");

    fun next(): SubstrateRouteMode = when (this) {
        AUTO_FAILOVER -> BETA_5070TI
        BETA_5070TI -> ALPHA_LOCAL
        ALPHA_LOCAL -> AIR_GAPPED
        AIR_GAPPED -> AUTO_FAILOVER
    }
}

data class KeyboardPreferencesSnapshot(
    val operatingMode: OperatingMode = OperatingMode.PROSE_GROUNDED_AI,
    val substrateRouteMode: SubstrateRouteMode = SubstrateRouteMode.AUTO_FAILOVER,
    val theme: KeyboardThemeId = KeyboardThemeId.OSIRIS_OBSIDIAN,
    val heightScale: Float = 1.0f,
    val splitGutterDp: Int = 80,
    val dualSpacebars: Boolean = true,
    val showNumberRow: Boolean = true,
    val smartBoundaryPadding: Boolean = true,
    val doubleSpacePeriod: Boolean = true,
    val repeatSplitCenterKeys: Boolean = true,
    val explicitClipTrainingEnabled: Boolean = false,
    val betaPinnedPubkeyEd25519B64: String = "",
    val allowUnpinnedBetaPerRequest: Boolean = false,
    val allowQalCloudPerRequest: Boolean = false,
    val coverDefaultMode: ImeWindowMode = ImeWindowMode.DOCKED_STANDARD,
    val unfoldedDefaultMode: ImeWindowMode = ImeWindowMode.DOCKED_SPLIT,
    val tabletopDefaultMode: ImeWindowMode = ImeWindowMode.TABLETOP_HALF_OPENED
) {
    fun preferredModeFor(bucket: PostureBucket): ImeWindowMode = when (bucket) {
        PostureBucket.COVER_COMPACT -> coverDefaultMode
        PostureBucket.INNER_UNFOLDED -> unfoldedDefaultMode
        PostureBucket.TABLETOP -> tabletopDefaultMode
        PostureBucket.EXTERNAL_DEX -> ImeWindowMode.DEX_EXTERNAL_BAR
    }
}

object KeyboardPreferencesStore {
    private const val PREFS_NAME = "osiris_nexus_keyboard_v3_prefs"

    private val _state = MutableStateFlow(KeyboardPreferencesSnapshot())
    val state: StateFlow<KeyboardPreferencesSnapshot> = _state.asStateFlow()

    @Volatile
    private var loadedFromDisk = false

    fun ensureLoaded(context: Context): KeyboardPreferencesSnapshot {
        if (!loadedFromDisk) {
            synchronized(this) {
                if (!loadedFromDisk) {
                    val sp = runCatching {
                        val deviceCtx = context.createDeviceProtectedStorageContext() ?: context
                        deviceCtx.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
                    }.getOrNull()
                    if (sp != null) {
                        val loaded = KeyboardPreferencesSnapshot(
                            operatingMode = runCatching {
                                OperatingMode.valueOf(sp.getString("operating_mode", OperatingMode.PROSE_GROUNDED_AI.name)!!)
                            }.getOrDefault(OperatingMode.PROSE_GROUNDED_AI),
                            substrateRouteMode = runCatching {
                                SubstrateRouteMode.valueOf(sp.getString("substrate_route", SubstrateRouteMode.AUTO_FAILOVER.name)!!)
                            }.getOrDefault(SubstrateRouteMode.AUTO_FAILOVER),
                            theme = runCatching {
                                KeyboardThemeId.valueOf(sp.getString("theme_id", KeyboardThemeId.OSIRIS_OBSIDIAN.name)!!)
                            }.getOrDefault(KeyboardThemeId.OSIRIS_OBSIDIAN),
                            heightScale = sp.getFloat("height_scale", 1.0f).coerceIn(0.85f, 1.20f),
                            splitGutterDp = sp.getInt("split_gutter_dp", 80).coerceIn(48, 112),
                            dualSpacebars = sp.getBoolean("dual_spacebars", true),
                            showNumberRow = sp.getBoolean("show_number_row", true),
                            smartBoundaryPadding = sp.getBoolean("smart_boundary_padding", true),
                            doubleSpacePeriod = sp.getBoolean("double_space_period", true),
                            repeatSplitCenterKeys = sp.getBoolean("repeat_split_center_keys", true),
                            explicitClipTrainingEnabled = sp.getBoolean("explicit_clip_training", false),
                            betaPinnedPubkeyEd25519B64 = sp.getString("beta_pinned_pubkey_ed25519_b64", "") ?: "",
                            allowUnpinnedBetaPerRequest = false,
                            allowQalCloudPerRequest = false,
                            coverDefaultMode = runCatching {
                                ImeWindowMode.valueOf(sp.getString("cover_mode", ImeWindowMode.DOCKED_STANDARD.name)!!)
                            }.getOrDefault(ImeWindowMode.DOCKED_STANDARD),
                            unfoldedDefaultMode = runCatching {
                                ImeWindowMode.valueOf(sp.getString("unfolded_mode", ImeWindowMode.DOCKED_SPLIT.name)!!)
                            }.getOrDefault(ImeWindowMode.DOCKED_SPLIT),
                            tabletopDefaultMode = runCatching {
                                ImeWindowMode.valueOf(sp.getString("tabletop_mode", ImeWindowMode.TABLETOP_HALF_OPENED.name)!!)
                            }.getOrDefault(ImeWindowMode.TABLETOP_HALF_OPENED)
                        )
                        _state.value = loaded
                    }
                    loadedFromDisk = true
                }
            }
        }
        return _state.value
    }

    fun update(context: Context? = null, transform: (KeyboardPreferencesSnapshot) -> KeyboardPreferencesSnapshot): KeyboardPreferencesSnapshot {
        var updated = _state.value
        _state.update { current ->
            val raw = transform(current)
            val normalizedRoute = if (raw.operatingMode == OperatingMode.AIR_GAPPED_STRICT) {
                SubstrateRouteMode.AIR_GAPPED
            } else if (current.operatingMode == OperatingMode.AIR_GAPPED_STRICT && raw.substrateRouteMode == SubstrateRouteMode.AIR_GAPPED) {
                SubstrateRouteMode.AUTO_FAILOVER
            } else {
                raw.substrateRouteMode
            }
            updated = raw.copy(
                substrateRouteMode = normalizedRoute,
                heightScale = raw.heightScale.coerceIn(0.85f, 1.20f),
                splitGutterDp = raw.splitGutterDp.coerceIn(48, 112)
            )
            updated
        }
        if (context != null) {
            persist(context, updated)
        }
        return updated
    }

    private fun persist(context: Context, snap: KeyboardPreferencesSnapshot) {
        runCatching {
            val deviceCtx = context.createDeviceProtectedStorageContext() ?: context
            val sp = deviceCtx.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            sp.edit()
                .putString("operating_mode", snap.operatingMode.name)
                .putString("substrate_route", snap.substrateRouteMode.name)
                .putString("theme_id", snap.theme.name)
                .putFloat("height_scale", snap.heightScale)
                .putInt("split_gutter_dp", snap.splitGutterDp)
                .putBoolean("dual_spacebars", snap.dualSpacebars)
                .putBoolean("show_number_row", snap.showNumberRow)
                .putBoolean("smart_boundary_padding", snap.smartBoundaryPadding)
                .putBoolean("double_space_period", snap.doubleSpacePeriod)
                .putBoolean("repeat_split_center_keys", snap.repeatSplitCenterKeys)
                .putBoolean("explicit_clip_training", snap.explicitClipTrainingEnabled)
                .putString("beta_pinned_pubkey_ed25519_b64", snap.betaPinnedPubkeyEd25519B64)
                .putString("cover_mode", snap.coverDefaultMode.name)
                .putString("unfolded_mode", snap.unfoldedDefaultMode.name)
                .putString("tabletop_mode", snap.tabletopDefaultMode.name)
                .apply()
        }
    }
}
