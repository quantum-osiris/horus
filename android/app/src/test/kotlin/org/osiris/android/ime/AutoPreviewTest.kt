package org.osiris.android.ime

import android.content.Context
import android.content.ContextWrapper
import android.view.inputmethod.ExtractedText
import android.view.inputmethod.InputConnection
import java.lang.reflect.Proxy
import kotlinx.coroutines.cancel
import kotlinx.coroutines.test.TestScope
import org.junit.After
import org.junit.Assert.*
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import org.osiris.android.execution.FixedLengthLoopbackPoster
import org.osiris.android.ime.ai.AiAction
import org.osiris.android.ime.ai.LiteRtAutoEnhanceEngine
import org.osiris.android.ime.bridge.LoopbackSubstrateDispatcher
import org.osiris.android.ime.clipboard.SavedClip
import org.osiris.android.ime.cloud.CloudFrontierClient
import org.osiris.android.ime.cloud.CloudProvider
import org.osiris.android.ime.cloud.SovereignApiKeyVault
import org.osiris.android.ime.context.EnhanceSurface
import org.osiris.android.ime.governance.SovereignEd25519Vault
import org.osiris.android.ime.governance.Sys021ReceiptLedger
import org.osiris.android.ime.hud.DualSubstrateHudController
import org.osiris.android.ime.prefs.AiBackendMode
import org.osiris.android.ime.privacy.BypassReason
import org.osiris.android.ime.privacy.PrivacyDecision
import org.osiris.android.ime.privacy.SurfaceTrust

/** Exercise the real controller up to dispatch. The scheduler holds jobs until a test releases them. */
class AutoPreviewTest {
    @get:Rule val folder = TemporaryFolder()
    private val scope = TestScope()
    private lateinit var engine: LiteRtAutoEnhanceEngine
    private lateinit var hud: DualSubstrateHudController
    private val allowed = PrivacyDecision(
        false, SurfaceTrust.SOVEREIGN_LOCAL_TERMINAL, BypassReason.NONE, "com.termux", false, true
    )
    private var privacy = allowed
    private var editorText = "draft A"
    private var start = 0
    private var end = 0
    private var editorReads = 0
    private var clipReads = 0
    private var clipsEnabled = true
    private var clips = listOf(SavedClip(1, "Reference for the draft", 0, 999L, 1, 0, 0, ""))
    private var sends = 0
    private var commits = 0
    private val editor = Proxy.newProxyInstance(
        InputConnection::class.java.classLoader, arrayOf(InputConnection::class.java)
    ) { _, method, _ ->
        when (method.name) {
            "getExtractedText" -> {
                editorReads++
                ExtractedText().apply {
                    text = editorText
                    selectionStart = start
                    selectionEnd = end
                }
            }
            "getSelectedText" -> editorText.substring(start, end)
            "commitText" -> {
                commits++
                true
            }
            else -> error("Unexpected editor call: ${method.name}")
        }
    } as InputConnection

    @Before fun setUp() {
        val context = object : ContextWrapper(null) {
            override fun getNoBackupFilesDir() = folder.root
            override fun getApplicationContext(): Context = this
        }
        engine = LiteRtAutoEnhanceEngine(context)
        val keys = SovereignApiKeyVault(context)
        val poster = FixedLengthLoopbackPoster { _, _, _, _ ->
            sends++
            error("Unexpected outbound request")
        }
        hud = DualSubstrateHudController(
            scope, engine, LoopbackSubstrateDispatcher(betaPoster = poster),
            Sys021ReceiptLedger(context, SovereignEd25519Vault(context)), CloudFrontierClient(keys), keys,
            activeProviderSupplier = { CloudProvider.GEMINI },
            backendModeSupplier = { AiBackendMode.LITERT_LM_ON_DEVICE },
            allowLocalFallbackSupplier = { false },
            surfaceSupplier = { EnhanceSurface.TERMINAL },
            clipsSupplier = {
                clipReads++
                clips
            },
            useClipsSupplier = { clipsEnabled },
            privacySupplier = { privacy },
            clock = { 1_000L }
        )
    }

    @After fun noSideEffects() {
        scope.testScheduler.advanceUntilIdle()
        scope.cancel()
        engine.shutdown()
        assertNull(hud.state.value.activeDiff)
        assertEquals(0, sends)
        assertEquals(0, commits)
    }

    private fun preview() = requireNotNull(hud.state.value.pendingSend)

    @Test fun sameLengthEditRequiresFreshApprovalEvenWithoutReferences() {
        clipsEnabled = false
        hud.submitAiAction(editor, allowed, AiAction.ENHANCE_PROMPT)
        val before = preview()
        assertEquals("Auto Enhance", before.autoLabel)
        assertEquals(3, before.passLimit)
        assertTrue(before.context.items.isEmpty())
        editorText = "draft B"
        hud.confirmPendingSend(editor, allowed)
        assertNotEquals(before.digest, preview().digest)
        assertEquals(0, clipReads)
    }

    @Test fun movingBetweenIdenticalSelectionsChangesTerminalAdvanceApproval() {
        editorText = "same same"
        end = 4
        hud.submitSelectedTextForProcessing(editor, allowed, "advance")
        val before = preview()
        assertEquals("Auto Advance", before.autoLabel)
        assertEquals("your PC", before.destination)
        assertEquals(4, before.textChars)
        start = 5
        end = 9
        hud.confirmPendingSend(editor, allowed)
        assertNotEquals(before.digest, preview().digest)
    }

    @Test fun nextEditorCannotConfirmAnOldDraft() {
        hud.submitAiAction(editor, allowed, AiAction.ADVANCE)
        assertNotNull(hud.state.value.pendingSend)
        hud.invalidateSession()
        val reads = editorReads
        hud.confirmPendingSend(editor, allowed)
        assertEquals(reads, editorReads)
        assertNull(hud.state.value.pendingSend)
        assertNull(hud.state.value.pendingOffHandsetConfirm)
    }

    @Test fun revokedPrivacyBlocksConfirmationBeforeAnyFurtherReads() {
        hud.submitAiAction(editor, allowed, AiAction.ENHANCE_PROMPT)
        assertNotNull(hud.state.value.pendingSend)
        val reads = editorReads to clipReads
        privacy = allowed.copy(bypass = true, aiAndLoopbackAllowed = false)
        hud.confirmPendingSend(editor, allowed)
        assertEquals(reads, editorReads to clipReads)
        assertNull(hud.state.value.pendingSend)
        assertNotNull(hud.state.value.errorBanner)
    }

    @Test fun disabledClipsCannotSupplyAnEmptyTerminalDraft() {
        editorText = ""
        clipsEnabled = false
        hud.submitSelectedTextForProcessing(editor, allowed, "advance")
        assertEquals(0, clipReads)
        assertNull(hud.state.value.pendingSend)
        assertNotNull(hud.state.value.errorBanner)
    }

    @Test fun removingAnOfferedSourceBeforeConfirmationShowsTheNewList() {
        hud.submitAiAction(editor, allowed, AiAction.ADVANCE)
        assertEquals(1, preview().context.items.size)
        clips = emptyList()
        hud.confirmPendingSend(editor, allowed)
        assertTrue(preview().context.items.isEmpty())
        assertNull(hud.state.value.activeDiff)
    }

    @Test fun deselectedReferenceStaysOutAndCancelStopsTheQueuedJob() {
        hud.submitAiAction(editor, allowed, AiAction.ENHANCE_PROMPT)
        hud.togglePendingItem(preview().context.items.single().id)
        assertTrue(preview().context.items.isEmpty())
        hud.confirmPendingSend(editor, allowed)
        assertNull(hud.state.value.pendingSend)
        assertEquals("", requireNotNull(hud.state.value.activeDiff).contextNote)
        hud.discardProposal()
        assertNull(hud.state.value.activeDiff)
        assertNull(hud.state.value.pendingOffHandsetConfirm)
    }

    @Test fun blankSelectionCannotExposeTheWholeFieldOrFallBackToClips() {
        editorText = "private  field"
        start = 7
        end = 9
        hud.submitAiAction(editor, privacy, AiAction.ENHANCE_PROMPT)
        assertNull(hud.state.value.pendingSend)
        assertNotNull(hud.state.value.errorBanner)
        assertEquals(0, clipReads)
    }

    @Test fun secondAdvanceTapUsesTheReviewedResult() {
        hud.submitAiAction(editor, allowed, AiAction.ENHANCE_PROMPT)
        hud.confirmPendingSend(editor, allowed)
        val first = requireNotNull(hud.state.value.activeDiff).copy(
            proposedText = "Review this draft before changing it.", isStreaming = false
        )
        hud.submitAiAction(editor, allowed, AiAction.ADVANCE, reviewed = first)
        assertEquals(first.proposedText.length, preview().textChars)
        hud.submitAiAction(editor, allowed, AiAction.ADVANCE)
        assertNull(hud.state.value.pendingSend)
        assertEquals(first.proposedText, requireNotNull(hud.state.value.activeDiff).originalText)
        hud.discardProposal()
    }
}
