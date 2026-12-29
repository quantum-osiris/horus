package org.osiris.android.ime.ai

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.TimeoutCancellationException
import kotlinx.coroutines.delay
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.osiris.android.ime.ai.AutoRefinement.Stop
import org.osiris.android.ime.context.EnhanceSurface
import org.osiris.android.ime.governance.GovernancePolicyException
import org.osiris.android.ime.hud.MAX_AI_SOURCE_CHARS

class RefinementLoopTest {
    private val seed = "Compare trials A and B"
    private val prompt = "Objective: Compare A and B\nConstraints: Do not infer B\nAcceptance Criteria: Show 2 rows"
    private val advance = "$prompt\nNext check: Request B"

    private suspend fun refine(
        action: AiAction = AiAction.ENHANCE_PROMPT,
        input: String = seed,
        current: () -> Boolean = { true },
        generate: suspend (AutoRefinement.Pass) -> String
    ) = AutoRefinement.run(action, input, EnhanceSurface.CHATBOT, current, generate)

    @Test fun normalizedFieldsStopAtTwoAndEachPassRetainsTheOriginal() = runTest {
        val requests = mutableListOf<AutoRefinement.Pass>()
        val joined = prompt.replace("\n", "  ").replace("Objective:", "OBJECTIVE:")
        val result = refine {
            requests += it
            if (it.number == 1) prompt else joined
        }
        assertEquals(AutoRefinement.Result(joined, 2, Stop.STABLE), result)
        assertEquals(listOf(1, 2), requests.map { it.number })
        assertEquals(seed, requests.first().draft)
        assertTrue(requests.last().draft.contains(seed))
        assertTrue(requests.last().draft.contains(prompt))
        assertTrue(requests.all { it.instruction.contains(EnhanceSurface.CHATBOT.label) })
    }

    @Test fun anyChangedFieldIncludingNextCheckRequiresAnotherPass() = runTest {
        for (changed in listOf(
            advance.replace("Compare A", "Compare a"),
            advance.replace("Do not infer", "Do infer"),
            advance.replace("2 rows", "3 rows"),
            advance.replace("Request B", "Verify B")
        )) {
            val result = refine(AiAction.ADVANCE) { if (it.number == 1) advance else changed }
            assertEquals(AutoRefinement.Result(changed, 3, Stop.STABLE), result)
        }
    }

    @Test fun oscillationIsDistinctFromStability() = runTest {
        val result = refine { if (it.number == 2) "$prompt with units" else prompt }
        assertEquals(AutoRefinement.Result(prompt, 3, Stop.CYCLE), result)
    }

    @Test fun changingDraftsStopAtThreeWithOnlyTheLatestDraftForFeedback() = runTest {
        var calls = 0
        val result = refine {
            calls++
            if (calls == 3) {
                assertTrue(it.draft.contains("$prompt v2"))
                assertTrue(!it.draft.contains("$prompt v1"))
            }
            "$prompt v$calls"
        }
        assertEquals(3, calls)
        assertEquals(AutoRefinement.Result("$prompt v3", 3, Stop.LIMIT_REACHED), result)
    }

    @Test fun timeoutIsSharedAcrossPasses() = runTest {
        var calls = 0
        val failure = runCatching {
            refine {
                calls++
                delay(65_000L)
                prompt
            }
        }.exceptionOrNull()
        assertTrue(failure is TimeoutCancellationException)
        assertEquals(2, calls)
    }

    @Test fun cancellationPropagatesWithoutRetry() = runTest {
        var calls = 0
        val failure = runCatching {
            refine {
                calls++
                throw CancellationException("dismissed")
            }
        }.exceptionOrNull()
        assertTrue(failure is CancellationException)
        assertEquals(1, calls)
    }

    @Test fun staleEditorBeforeDispatchOrOnFinalReplyInvalidatesTheRun() = runTest {
        for (staleAfter in listOf(0, 1, 2)) {
            var calls = 0
            val failure = runCatching {
                refine(current = { calls < staleAfter }) {
                    calls++
                    prompt
                }
            }.exceptionOrNull()
            assertTrue(failure is IllegalStateException)
            assertEquals(staleAfter, calls)
        }
    }

    @Test fun malformedOrMissingFieldsNeverBecomeASecondRequest() = runTest {
        for (draft in listOf("", prompt, "Done. $advance", "$advance Next check: Again", "$prompt Next check:", "$prompt Next check: ...")) {
            var calls = 0
            val failure = runCatching {
                refine(AiAction.ADVANCE) {
                    calls++
                    draft
                }
            }.exceptionOrNull()
            assertTrue(failure is IllegalArgumentException)
            assertEquals(1, calls)
        }
    }

    @Test fun forbiddenInputOrGeneratedOutputIsStoppedBeforeAnyFurtherDispatch() = runTest {
        var calls = 0
        val forbidden = "eval(example)"
        val blocked = runCatching {
            refine(input = forbidden) {
                calls++
                prompt
            }
        }.exceptionOrNull()
        assertTrue(blocked is GovernancePolicyException)
        assertEquals(0, calls)
        val generated = runCatching {
            refine {
                calls++
                "$prompt $forbidden"
            }
        }.exceptionOrNull()
        assertTrue(generated is GovernancePolicyException)
        assertEquals(1, calls)
    }

    @Test fun rejectOversizedSeedAndNeverTruncateApprovedInputToFitAnotherPass() = runTest {
        val full = "x".repeat(MAX_AI_SOURCE_CHARS)
        var calls = 0
        val failure = runCatching {
            refine(input = full + "x") {
                calls++
                prompt
            }
        }.exceptionOrNull()
        assertTrue(failure is IllegalArgumentException)
        assertEquals(0, calls)
        val result = refine(input = full) {
            calls++
            assertEquals(full, it.draft)
            prompt
        }
        assertEquals(1, calls)
        assertEquals(AutoRefinement.Result(prompt, 1, Stop.SIZE_LIMIT), result)
    }

    @Test fun oversizedGeneratedDraftIsRejectedBeforeReuseOrReview() = runTest {
        var calls = 0
        val failure = runCatching {
            refine {
                calls++
                prompt + "x".repeat(MAX_AI_SOURCE_CHARS)
            }
        }.exceptionOrNull()
        assertTrue(failure is IllegalArgumentException)
        assertEquals(1, calls)
    }

    @Test fun aSensitiveOrApprovalGatedResultNeverBecomesInputToAnotherPass() = runTest {
        for (value in listOf("password=sample-placeholder-only", "adb uninstall example.package")) {
            var calls = 0
            val failure = runCatching {
                refine {
                    calls++
                    "$prompt $value"
                }
            }.exceptionOrNull()
            assertTrue(failure is IllegalArgumentException)
            assertEquals(1, calls)
        }
    }
}
