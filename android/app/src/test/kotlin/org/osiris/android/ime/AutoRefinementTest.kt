package org.osiris.android.ime

import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.*
import org.junit.Test
import org.osiris.android.execution.FixedLengthLoopbackPoster
import org.osiris.android.execution.LoopbackHttpResult
import org.osiris.android.ime.ai.AiAction
import org.osiris.android.ime.ai.AutoRefinement
import org.osiris.android.ime.bridge.LoopbackSubstrateDispatcher
import org.osiris.android.ime.context.ContextItem
import org.osiris.android.ime.context.ContextSource
import org.osiris.android.ime.context.EnhanceContext
import org.osiris.android.ime.context.EnhanceSurface
import org.osiris.android.ime.governance.GovernancePolicyException
import org.osiris.android.ime.governance.Sys021EvidenceReceipt

class AutoRefinementTest {
    @Test fun advanceHasContextAndRequiresOneTestableNextStep() {
        assertTrue("Advance dropped approved context", AiAction.ADVANCE.usesContext)
        assertTrue(AiAction.ADVANCE.instruction.contains("Next check"))
        assertTrue(AiAction.ENHANCE_PROMPT.instruction.contains("Acceptance Criteria"))
    }

    // Synthetic receipt. This test checks request serialization and feedback, not the Android keystore.
    private fun receipt(n: Int) = Sys021EvidenceReceipt(
        prevHash = "00".repeat(32), eventHash = n.toString().repeat(64), timestampNs = "1",
        monotonicNonce = n.toString(), surfaceTrust = "STANDARD_APP", targetPackage = "test",
        cursorSelection = "0:0", mode = "advance", payloadSha256 = "00".repeat(32),
        signatureEd25519Hex = "cd".repeat(64), signerPubKeyHex = "ef".repeat(32),
        keyStorageTier = "software", hardwareBacked = false, canonicalJcsRecord = "{}"
    )

    @Test fun workstationReceivesTheInstructionAndOnlyApprovedContextOnEachPass() = runBlocking {
        val seed = "Improve this prompt: compare A and B, both 80 trials"
        val response = "Objective: Compare A and B Constraints: 80 trials each, B unknown " +
            "Acceptance Criteria: Show both rates or unknown Next check: Request B's success count"
        val approved = EnhanceContext(listOf(ContextItem("a", "Repo", "A reports 50% success", ContextSource.REPO)))
        val requests = mutableListOf<String>()
        val dispatcher = LoopbackSubstrateDispatcher(betaPoster = FixedLengthLoopbackPoster { url, body, _, _ ->
            assertTrue(url.endsWith("/v1/enhance"))
            requests += body.decodeToString()
            LoopbackHttpResult(200, """{"ok":true,"output_text":"$response","context_items_used":1}""")
        })
        val result = AutoRefinement.run(AiAction.ADVANCE, seed, EnhanceSurface.TERMINAL, { true }) { pass ->
            dispatcher.dispatchBeta8790Enhance(
                pass.draft, "AI_ADVANCE", receipt(pass.number), instruction = pass.instruction,
                context = approved, advanceIteration = pass.number
            ).also { assertEquals(1, it.contextItemsUsed) }.text
        }
        assertEquals(AutoRefinement.Stop.STABLE, result.stop)
        assertEquals(2, requests.size)
        requests.forEachIndexed { index, body ->
            val fields = Json.parseToJsonElement(body).jsonObject
            fun value(key: String) = fields.getValue(key).jsonPrimitive.content
            assertEquals("advance", value("mode"))
            assertEquals((index + 1).toString(), value("iteration"))
            assertEquals("3", value("max_iterations"))
            assertEquals(receipt(index + 1).eventHash, value("action_fingerprint"))
            assertTrue(value("instruction").contains("Next check"))
            assertTrue(value("draft").contains(seed))
            assertEquals(index == 1, value("draft").contains(response))
            val item = fields.getValue("context").jsonArray.single().jsonObject
            assertEquals(approved.items.single().text, item.getValue("text").jsonPrimitive.content)
            assertFalse(fields.containsKey("command"))
        }
    }

    @Test fun refusedPassNeverRetriesOrPublishesAnEarlierDraft() = runBlocking {
        var sent = 0
        val dispatcher = LoopbackSubstrateDispatcher(betaPoster = FixedLengthLoopbackPoster { _, _, _, _ ->
            sent++
            if (sent == 1) LoopbackHttpResult(200,
                """{"ok":true,"output_text":"Objective: Compare Constraints: Do not infer Acceptance Criteria: Show nulls"}""")
            else LoopbackHttpResult(403, """{"ok":false,"error":"CLIENT_KEY_UNPINNED"}""")
        })
        val failure = runCatching {
            AutoRefinement.run(AiAction.ENHANCE_PROMPT, "Compare A and B", EnhanceSurface.CHATBOT, { true }) {
                dispatcher.dispatchBeta8790Enhance(
                    it.draft, "AI_ENHANCE_PROMPT", receipt(it.number), instruction = it.instruction
                ).text
            }
        }.exceptionOrNull()
        assertTrue(failure is GovernancePolicyException)
        assertEquals(2, sent)
    }
}
