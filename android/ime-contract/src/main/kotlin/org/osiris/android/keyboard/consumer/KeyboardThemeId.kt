package org.osiris.android.keyboard.consumer

import kotlinx.serialization.Serializable

/**
 * Keyboard theme identifiers and their colour tokens.
 *
 * Lives in the network-free contract module because both `:app` (settings UI) and the
 * standalone `:keyboard` IME package resolve the persisted theme.
 */
@Serializable
enum class KeyboardThemeId(
    val backgroundHex: Int,
    val keySurfaceHex: Int,
    val accentKeyHex: Int,
    val primaryTextHex: Int,
    val secondaryTextHex: Int
) {
    OSIRIS_OBSIDIAN(
        0xFF05080E.toInt(),
        0xFF131D2E.toInt(),
        0xFF38BDF8.toInt(),
        0xFFEFF4FB.toInt(),
        0xFF94A3B8.toInt()
    ),
    OLED_PURE_BLACK(
        0xFF000000.toInt(),
        0xFF12161F.toInt(),
        0xFF00E5FF.toInt(),
        0xFFFFFFFF.toInt(),
        0xFFB0BEC5.toInt()
    ),
    DAYLIGHT_PAPER(
        0xFFE2E8F0.toInt(),
        0xFFFFFFFF.toInt(),
        0xFF0284C7.toInt(),
        0xFF0F172A.toInt(),
        0xFF475569.toInt()
    ),
    HIGH_CONTRAST_AMBER(
        0xFF000000.toInt(),
        0xFF1A1A00.toInt(),
        0xFFFFB300.toInt(),
        0xFFFFEA00.toInt(),
        0xFFFFD54F.toInt()
    );

    val keyShadowHex: Int
        get() = when (this) {
            OSIRIS_OBSIDIAN -> 0xFF020408.toInt()
            OLED_PURE_BLACK -> 0xFF05070B.toInt()
            DAYLIGHT_PAPER -> 0xFFCBD5E1.toInt()
            HIGH_CONTRAST_AMBER -> 0xFF0D0D00.toInt()
        }

    val keyHighlightHex: Int
        get() = when (this) {
            OSIRIS_OBSIDIAN -> 0xFF2B4366.toInt()
            OLED_PURE_BLACK -> 0xFF263244.toInt()
            DAYLIGHT_PAPER -> 0xFFF8FAFC.toInt()
            HIGH_CONTRAST_AMBER -> 0xFF665200.toInt()
        }
}
