package org.horus.app

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.*
import org.junit.Test

@OptIn(ExperimentalCoroutinesApi::class)
class NeonGatewayTest {
    private val free = NeonModel("kimi-k3-1-pro-fast", "Kimi", "0", "0", true, "price")
    private val ok = GatewayReport(provider = "neon", hosted = true, is_fixture = false,
        model = free.id, text = "<think>internal</think>Text")

    @Test fun onlyCurrentMessageIsSerializedAndLocalHistoryCannotCross() {
        val message = "quote \"; touch fake\n\$HOME"
        val decoded = Json.parseToJsonElement(gatewayPayload(message, null, free)).jsonObject
        assertEquals(setOf("op", "message", "quote", "model"), decoded.keys)
        assertEquals(message, decoded["message"]?.jsonPrimitive?.content)
        assertThrows(ChatUnavailable::class.java) { gatewayPayload(message, "alpha/ollama", free) }
        assertThrows(ChatUnavailable::class.java) { gatewayPayload(message, "beta/key", free) }
    }

    @Test fun replyRequiresMatchingHostedSource() {
        assertEquals("Text", gatewayReply(ok, free).answer)
        assertEquals(NEON_ROUTE, gatewayReply(ok, free).route)
        for (bad in listOf(ok.copy(is_fixture = true), ok.copy(provider = "ollama"), ok.copy(hosted = false),
            ok.copy(model = "different"), ok.copy(text = ""))) {
            assertThrows(ChatUnavailable::class.java) { gatewayReply(bad, free) }
        }
    }

    @Test fun termuxResultChecksExitStatusAndNeverDisplaysRawErrors() {
        val payload = """{"connected":true,"day":"2026-12-28","calls":3,"used":520,"pending":1,"cap":2000000,
            "models":[{"id":"kimi-k3-1-pro-fast","name":"Kimi","free":true,"input":"0","output":"0","quote":"price"}]}"""
        val status = readGatewayResult(payload, -1, 0)
        assertEquals(free, status.models.single())
        assertTrue(status.summary.contains("0.000520"))
        assertTrue(status.summary.contains("1 pending"))
        assertThrows(ChatUnavailable::class.java) { readGatewayResult(payload, 0, 0) }
        assertThrows(ChatUnavailable::class.java) { readGatewayResult(payload, -1, 1) }
        val failure = assertThrows(ChatUnavailable::class.java) { readGatewayResult("raw private output", -1, 1) }
        assertFalse(failure.message.orEmpty().contains("private output"))
        val denied = assertThrows(ChatUnavailable::class.java) { readGatewayResult("""{"error":"locked"}""", -1, 2) }
        assertEquals("locked", denied.userMessage)
    }

    @Test fun followUpAndNewThreadNeverInheritCloudContext() = runTest {
        val dispatcher = StandardTestDispatcher(testScheduler)
        Dispatchers.setMain(dispatcher)
        try {
            val model = HorusChatModel()
            val thread = model.active
            thread.neonModel = free
            thread.turns = listOf(ChatTurn("prior question", "prior answer", "label"))
            thread.route = NEON_ROUTE
            thread.draft = "this message"
            model.send(dispatcher) { text, previous ->
                assertEquals("this message", text)
                assertEquals(NEON_ROUTE, previous)
                gatewayReply(ok, free)
            }
            advanceUntilIdle()
            assertEquals(2, thread.turns.size)
            model.newChat()
            assertNull(model.active.neonModel)
            assertNull(model.active.route)
        } finally { Dispatchers.resetMain() }
    }
}
