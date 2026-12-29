package org.osiris.android.ime

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.osiris.android.ime.prefs.ImeConfig
import org.osiris.android.ime.prefs.ImeConfigCodec
import org.osiris.android.ime.prefs.ImeThemePreset
import org.osiris.android.ime.ui.KeyboardLayoutModel

class NeonFoldTest {
    @Test
    fun newKeyboardsUseNeonAndSavedThemesSurviveUpdates() {
        assertEquals(ImeThemePreset.NEON_GREEN, ImeConfig().themePreset)
        assertEquals(ImeThemePreset.NEON_GREEN, ImeConfigCodec.decode { null }.themePreset)
        ImeThemePreset.entries.forEach { preset ->
            val saved = mutableMapOf<String, Any>()
            ImeConfigCodec.encode(ImeConfig(themePreset = preset)) { key, value -> saved[key] = value }
            assertEquals(preset, ImeConfigCodec.decode { saved[it] }.themePreset)
        }
    }

    @Test
    fun gapShrinksOnNarrowWindowsAndRestoresOnExpansion() {
        val config = ImeConfig(splitGutterWidthDp = 300)
        val widths = listOf(821, 600, 700, 821)
        assertEquals(listOf(300, 112, 212, 300), widths.map {
            KeyboardLayoutModel.splitGapDp(it, config.gutterDpFor(true))
        })
    }

    @Test
    fun preservesRequestedGapUntilTheQwertyColumnsReach48Dp() {
        for (width in 600..1200) {
            for (request in 0..ImeConfig.MAX_GUTTER_DP) {
                val gap = KeyboardLayoutModel.splitGapDp(width, request)
                val keys = width - 8 - gap
                assertTrue(gap in 0..request)
                assertTrue(keys >= 480)
                assertTrue(gap == request || keys == 480)
            }
        }
    }
}
