package org.osiris.android.ime

import android.view.KeyEvent
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.osiris.android.ime.ai.AiAction
import org.osiris.android.ime.ui.NexusDeckCatalog
import org.osiris.android.ime.ui.NexusDeckTab

class NexusEngineeringDecksTest {

    @Test
    fun `all seven engineering deck tabs are exposed in stable order`() {
        val labels = NexusDeckTab.entries.map { it.label }
        assertEquals(listOf("Suggest", "Term", "Code", "Math", "DNA", "Macros", "Context"), labels)
    }

    @Test
    fun `dna deck preserves literal dna lang token and strict 0_5 header`() {
        assertTrue(NexusDeckCatalog.DNA_TOKENS.contains("dna::}{::lang"))
        assertTrue(NexusDeckCatalog.DNA_TOKENS.any { it.startsWith("lang dna 0.5;") })
        assertTrue(NexusDeckCatalog.DNA_TOKENS.contains("cleave "))
    }

    @Test
    fun `sticky ctrl maps ascii letters to KeyEvent codes and rejects symbols`() {
        assertEquals(KeyEvent.KEYCODE_C, NexusDeckCatalog.asciiLetterToKeyCode('c'))
        assertEquals(KeyEvent.KEYCODE_Z, NexusDeckCatalog.asciiLetterToKeyCode('Z'))
        assertNull(NexusDeckCatalog.asciiLetterToKeyCode('1'))
        assertNull(NexusDeckCatalog.asciiLetterToKeyCode('/'))
    }

    @Test
    fun `ai actions keep Fix grammar first and include Advance and Research`() {
        assertEquals(AiAction.FIX, AiAction.entries.first())
        assertEquals("Fix grammar", AiAction.FIX.label)
        assertNotNull(AiAction.entries.find { it == AiAction.ADVANCE })
        assertNotNull(AiAction.entries.find { it == AiAction.RESEARCH })
        assertTrue(AiAction.ADVANCE.systemPrompt.contains("Acceptance Criteria"))
    }
}
