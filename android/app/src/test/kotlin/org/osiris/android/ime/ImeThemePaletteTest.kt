package org.osiris.android.ime

import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.compositeOver
import androidx.compose.ui.graphics.luminance
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.osiris.android.ime.prefs.ImeFixedPalettes
import org.osiris.android.ime.prefs.ImeThemePreset

/** The Neon Green theme: the default theme's keys, with letters that stay readable on every key. */
class ImeThemePaletteTest {

    private val neon = ImeFixedPalettes.NEON_GREEN
    private val slate = ImeFixedPalettes.OSIRIS_CYAN_SLATE

    /** WCAG 2 contrast ratio between two opaque colors. */
    private fun contrast(a: Color, b: Color): Float {
        val (dark, light) = listOf(a.luminance(), b.luminance()).sorted()
        return (light + 0.05f) / (dark + 0.05f)
    }

    private fun assertContrast(what: String, label: Color, background: Color, minimum: Float) {
        val ratio = contrast(label, background)
        assertTrue("$what: contrast is $ratio, needs $minimum", ratio >= minimum)
    }

    @Test
    fun neonGreenChangesOnlyTheLabels() {
        assertEquals(Color(0xFF39FF14), neon.keyLabelPrimary)
        assertEquals(
            slate,
            neon.copy(keyLabelPrimary = slate.keyLabelPrimary, keyLabelSecondary = slate.keyLabelSecondary)
        )
    }

    @Test
    fun neonLabelsAreReadableOnEverySurface() {
        val surfaces = mapOf(
            "letter key" to neon.alphaKeyContainer,
            "number key" to neon.numberKeyContainer,
            "modifier key" to neon.modifierKeyContainer,
            "ribbon" to neon.ribbonBackground,
            "drawer" to neon.keyboardBackground
        )
        surfaces.forEach { (name, background) ->
            assertContrast("letters on the $name", neon.keyLabelPrimary, background, 7f)
            assertContrast("small symbols on the $name", neon.keyLabelSecondary, background, 4.5f)
        }
    }

    @Test
    fun neonLettersStayVisibleOnPressedAndShiftedKeys() {
        // The same alphas as StandardTactileKey in NexusKeyboardSurface.
        val pressed = neon.actionKeyContainer.copy(alpha = ImeThemePreset.NEON_GREEN.pressedAlpha).compositeOver(neon.keyboardBackground)
        val shifted = neon.actionKeyContainer.copy(alpha = 0.78f).compositeOver(neon.keyboardBackground)
        assertContrast("letters on a pressed key", neon.keyLabelPrimary, pressed, 7f)
        assertContrast("pressed hints", neon.keyLabelSecondary, pressed, 4.5f)
        assertContrast("the arrow on an active shift key", neon.keyLabelPrimary, shifted, 3f)
    }

    @Test
    fun savedThemeNamesStillLoad() {
        ImeThemePreset.entries.forEach { assertEquals(it, ImeThemePreset.fromName(it.name)) }
        assertEquals(ImeThemePreset.OSIRIS_CYAN_SLATE, ImeThemePreset.fromName(null))
        assertEquals(ImeThemePreset.OSIRIS_CYAN_SLATE, ImeThemePreset.fromName("REMOVED_THEME"))
    }
}
