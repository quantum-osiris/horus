package org.horus.app

import java.io.File
import org.junit.Assert.*
import org.junit.Test
import org.osiris.android.ime.ai.ActiveAccelerator
import org.osiris.android.ime.ai.BrokerAiRuntime
import org.osiris.android.ime.ai.LiteRtAutoEnhanceEngine.Companion.peekStatus
import org.osiris.android.ime.ai.LocalModelStatus

class PhoneModelsTest {
    @Test fun historyKeepsTheNewestWholePairsThatFit() {
        val turns = (1..5).map { ChatTurn("q$it", "a$it", "phone") } // four characters a pair
        assertEquals(listOf("q4" to "a4", "q5" to "a5"), phoneHistory(turns, "now", 11))
        assertEquals(5, phoneHistory(turns, "now").size)
        assertEquals(emptyList<Pair<String, String>>(), phoneHistory(turns, "now", 3))
        assertThrows(ChatUnavailable::class.java) { phoneHistory(turns, "now", 2) }
    }

    @Test fun chosenModelLoadsFirstAndAnotherCanStillTakeOver() {
        val npu = File("Gemma3-1B-IT_q4_npu.litertlm")
        val gemma = File("gemma-4-E2B-it.litertlm")
        val qwen = File("qwen.litertlm")
        val all = listOf(npu, gemma, qwen)
        assertEquals(listOf(npu, gemma), BrokerAiRuntime.loadOrder(all, null))
        assertEquals(listOf(qwen, npu, gemma), BrokerAiRuntime.loadOrder(all, "qwen.litertlm"))
        assertEquals(listOf(npu, gemma), BrokerAiRuntime.loadOrder(all, "removed.litertlm"))
        assertEquals(emptyList<File>(), BrokerAiRuntime.loadOrder(emptyList(), "qwen.litertlm"))
    }

    @Test fun installedModelIsUsableBeforeLoadingAndAFailedOneIsNot() {
        val waiting = peekStatus(LocalModelStatus(), "gemma.litertlm")
        assertTrue(waiting.ready)
        assertEquals(ActiveAccelerator.UNINITIALIZED, waiting.accelerator)
        val failed = LocalModelStatus(ActiveAccelerator.UNAVAILABLE, "gemma.litertlm", diagnostic = "no memory")
        assertSame(failed, peekStatus(failed, "gemma.litertlm"))
        assertTrue(peekStatus(failed, "other.litertlm").ready)
    }

    @Test fun catalogDownloadsArePinnedAndChecked() {
        phoneCatalog.forEach {
            assertTrue(it.url.startsWith("https://huggingface.co/"))
            assertTrue(it.commit.matches(Regex("[0-9a-f]{40}")))
            assertTrue(it.sha256.matches(Regex("[0-9a-f]{64}")))
            assertTrue(it.file.endsWith(".litertlm"))
        }
        assertEquals("Gemma 4 E2B", phoneModelName("gemma-4-E2B-it.litertlm"))
        assertEquals("mine", phoneModelName("mine.litertlm"))
    }
}
