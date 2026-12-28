package org.osiris.android.ime

import android.content.Context
import android.content.ContextWrapper
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.StateFlow
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.osiris.android.ime.ai.AiAction
import org.osiris.android.ime.ai.LiteRtAutoEnhanceEngine
import org.osiris.android.ime.bridge.LoopbackSubstrateDispatcher
import org.osiris.android.ime.clipboard.SavedClip
import org.osiris.android.ime.cloud.CloudFrontierClient
import org.osiris.android.ime.cloud.CloudProvider
import org.osiris.android.ime.cloud.SovereignApiKeyVault
import org.osiris.android.ime.context.ContextItem
import org.osiris.android.ime.context.ContextShelf
import org.osiris.android.ime.context.ContextSource
import org.osiris.android.ime.context.ContextSources
import org.osiris.android.ime.context.ContextText
import org.osiris.android.ime.context.EnhanceContext
import org.osiris.android.ime.context.EnhanceSurface
import org.osiris.android.ime.context.PendingSend
import org.osiris.android.ime.context.RefreshRule
import org.osiris.android.ime.context.ShelfSlot
import org.osiris.android.ime.context.ShelfState
import org.osiris.android.ime.context.TermuxContext
import org.osiris.android.ime.context.TermuxReport
import org.osiris.android.ime.governance.SovereignEd25519Vault
import org.osiris.android.ime.governance.Sys021ReceiptLedger
import org.osiris.android.ime.hud.DualSubstrateHudController
import org.osiris.android.ime.hud.NO_REPO_NOTE
import org.osiris.android.ime.hud.SendPreviewText
import org.osiris.android.ime.prefs.AiBackendMode
import org.osiris.android.ime.prefs.ImeConfig
import org.osiris.android.ime.prefs.ImeConfigCodec
import org.osiris.android.ime.privacy.BypassReason
import org.osiris.android.ime.privacy.PrivacyDecision
import org.osiris.android.ime.privacy.SurfaceTrust
import java.io.File

/** Screenshots, files, the open repository and HORUS memory: read on request, listed, then sent. */
class ContextSourcesTest {

    private var now = 100 * 60_000L
    private fun item(source: ContextSource, text: String) = ContextItem(source.name, source.one, text, source)
    private val repo = item(ContextSource.REPO, "Repository demo, open in Termux. Branch main.")
    private val shot = item(ContextSource.SCREENSHOT, "Build failed: missing symbol in Deck.kt")

    // ---- text from outside

    @Test
    fun linesThatLookSecretOrWouldBeRefusedAreDropped() {
        val text = ContextText.clean(
            """
            The deploy step fails on main
            EXAMPLE_API_KEY=q8w7e6r5t4y3
            Your code is
            493 201
            x = eval(user_input)
            Retry it after the merge
            """.trimIndent()
        )
        assertEquals("The deploy step fails on main\nYour code is\nRetry it after the merge", text)
        assertNull(ContextText.clean("EXAMPLE_API_KEY=q8w7e6r5t4y3"))
        assertNull(ContextText.clean("   \n"))
    }

    @Test
    fun aScreenshotLosesItsStatusBarSpecks() {
        assertEquals("Build failed in Deck.kt", ContextText.cleanScreenshot("7:31\n5G\n82%\nBuild failed in Deck.kt\n<"))
        assertNull(ContextText.cleanScreenshot("7:31\n82%"))
    }

    @Test
    fun termuxsAnswerIsFoundAfterLoginMessagesAndChecked() {
        val report = TermuxReport.parse(
            "Welcome to Termux!\n" + """{"v": 1, "items": [""" +
                """{"kind": "repo", "label": "Repo demo (main)", "text": "Repository demo.\nBranch main."},""" +
                """{"kind": "shell", "label": "x", "text": "a kind this keyboard doesn't know"},""" +
                """{"kind": "memory", "label": "HORUS memory", "text": "EXAMPLE_SECRET=q8w7e6r5t4y3"}],""" +
                """ "notes": ["Git isn't installed"], "at": 1}""" + "\n"
        )!!
        assertEquals(listOf(ContextSource.REPO), report.items.map { it.source })
        assertEquals("Repository demo.\nBranch main.", report.items.single().text)
        assertEquals(listOf("Git isn't installed"), report.notes)
        assertNull(TermuxReport.parse("bash: python3: not found"))
        assertNull(TermuxReport.parse("""{"v": 1, broken"""))
    }

    @Test
    fun termuxsRefusalsSayWhatToDo() {
        fun message(code: Int, error: String = "") =
            (TermuxContext.explain("", code, error) as TermuxContext.Answer.Problem).message
        assertTrue(message(127).contains("pkg install python"))
        assertTrue(message(0, "RunCommandService requires allow-external-apps property").contains("allow-external-apps=true"))
        assertTrue(message(3).contains("code 3"))
        // The script travels as one argument, never as shell text.
        val args = TermuxContext.command("print('\$HOME; rm')", listOf("repo"))
        assertEquals("-lc", args[0])
        assertFalse(args[1].contains("rm"))
        assertEquals(listOf("print('\$HOME; rm')", "repo"), args.drop(2))
    }

    // ---- the shelf

    @Test
    fun theShelfExpiresMergesAndForgets() {
        val shelf = ContextShelf { now }
        shelf.loading(ShelfSlot.WORK)
        shelf.put(ShelfSlot.WORK, listOf(repo, item(ContextSource.GITHUB, "GitHub demo, 2 open pull requests")))
        // A quick read brings no GitHub, so the earlier one stays.
        shelf.put(ShelfSlot.WORK, listOf(repo.copy(text = "Repository demo, branch fix.")), merge = true)
        assertEquals(listOf("Repository demo, branch fix.", "GitHub demo, 2 open pull requests"), shelf.items().map { it.text })
        now += ContextShelf.KEEP_MS + 1
        assertTrue(shelf.items().isEmpty())
        shelf.put(ShelfSlot.FILE, listOf(item(ContextSource.FILE, "Notes for the post")))
        shelf.clear()
        assertEquals(ShelfState(), shelf.state.value)
    }

    @Test
    fun whatIsTakenOffWhileLoadingDoesNotComeBack() {
        val shelf = ContextShelf { now }
        shelf.loading(ShelfSlot.SCREENSHOT)
        shelf.takeOff(ShelfSlot.SCREENSHOT)
        shelf.put(ShelfSlot.SCREENSHOT, listOf(shot))
        assertTrue(shelf.items().isEmpty())
        shelf.loading(ShelfSlot.SCREENSHOT) // Added again by hand.
        shelf.put(ShelfSlot.SCREENSHOT, listOf(shot))
        assertEquals(listOf(shot), shelf.items())
    }

    @Test
    fun sourcesAreReadOnlyWhenAllowedWantedAndNotJustRead() {
        val rule = RefreshRule { now }
        fun due(s: EnhanceSurface, repoAsked: Boolean = false, shots: Boolean = true, repo: Boolean = true, st: ShelfState = ShelfState()) =
            rule.slotsDue(s, repoAsked, shots, repo, st)
        assertEquals(listOf(ShelfSlot.SCREENSHOT), due(EnhanceSurface.LINKEDIN))
        assertEquals(listOf(ShelfSlot.SCREENSHOT, ShelfSlot.WORK), due(EnhanceSurface.TERMINAL))
        assertEquals("not allowed", emptyList<ShelfSlot>(), due(EnhanceSurface.TERMINAL, shots = false, repo = false))
        assertEquals("only the repo", listOf(ShelfSlot.WORK), due(EnhanceSurface.TERMINAL, repoAsked = true))
        val off = ShelfState(off = ShelfSlot.entries.toSet())
        assertEquals("taken off", emptyList<ShelfSlot>(), due(EnhanceSurface.TERMINAL, st = off))
        rule.tried(ShelfSlot.WORK)
        assertEquals("tried a moment ago", listOf(ShelfSlot.SCREENSHOT), due(EnhanceSurface.TERMINAL))
        now += RefreshRule.REPO_EVERY_MS
        assertTrue(ShelfSlot.WORK in due(EnhanceSurface.TERMINAL))
    }

    // ---- the budget and the words

    private fun clip(id: Long, text: String) = SavedClip(id, text, 0, now - 60_000, 1, 0, 0, "")

    @Test
    fun everySourceGetsAShareOfTheBudget() {
        val long = listOf(ContextSource.REPO, ContextSource.GITHUB, ContextSource.SCREENSHOT).map { item(it, "word ".repeat(900)) }
        val c = EnhanceContext.offer(long, listOf(clip(1, "clip ".repeat(900))), "draft", 6_000, now)
        assertEquals(4, c.items.size)
        assertTrue(c.items.all { it.text.length >= 1_000 })
        assertTrue(c.items.sumOf { it.text.length } <= 6_000)
        val phone = EnhanceContext.offer(long, emptyList(), "draft", 1_500, now)
        assertTrue(phone.items.sumOf { it.text.length } <= 1_500)
        assertEquals(3, phone.items.size)
        assertEquals(EnhanceContext.fromClips(listOf(clip(1, "one useful clip")), "d", 99, now), EnhanceContext.offer(emptyList(), listOf(clip(1, "one useful clip")), "d", 99, now))
    }

    @Test
    fun thePreviewNamesEverySource() {
        val offered = EnhanceContext.offer(listOf(repo, shot), listOf(clip(1, "one useful clip"), clip(2, "another useful clip")), "d", 6_000, now)
        assertEquals("2 recent clips, the text of 1 screenshot and your open repo", offered.summary)
        val send = PendingSend("ai:LINKEDIN", "your PC", 40, null, offered)
        assertEquals(
            "Send your text (40 characters), 2 recent clips, the text of 1 screenshot and your open repo to your PC?",
            SendPreviewText.title(send)
        )
        assertEquals(
            "Send a request to look over your repo and your open repo to your PC?",
            SendPreviewText.title(send.copy(mode = "ai:ANALYZE_REPO", offered = EnhanceContext(listOf(repo))))
        )
        assertTrue(SendPreviewText.isCut("two\nlines"))
        assertFalse(SendPreviewText.isCut("short"))
    }

    @Test
    fun theSwitchesAreRemembered() {
        val saved = mutableMapOf<String, Any>()
        ImeConfigCodec.encode(ImeConfig(enhanceUsesScreenshots = false, enhanceUsesRepo = false)) { k, v -> saved[k] = v }
        val back = ImeConfigCodec.decode { saved[it] }
        assertFalse(back.enhanceUsesScreenshots)
        assertFalse(back.enhanceUsesRepo)
        assertTrue(ImeConfigCodec.decode { null }.enhanceUsesRepo)
    }

    // ---- the tap

    private inner class FakeSources(private val brings: List<ContextItem>, private val problem: String? = null) : ContextSources {
        val store = ContextShelf { now }
        val gate = CompletableDeferred<Unit>()
        var reads = 0
        override val shelf: StateFlow<ShelfState> get() = store.state
        override fun items() = store.items()
        override fun due(surface: EnhanceSurface, repoAsked: Boolean) = reads == 0
        override suspend fun refresh(surface: EnhanceSurface, repoAsked: Boolean) {
            reads++
            gate.await()
            if (problem != null) store.failed(ShelfSlot.WORK, problem) else store.put(ShelfSlot.WORK, brings)
        }
        override fun toggle(slot: ShelfSlot) = Unit
    }

    private val inTermux = PrivacyDecision(
        bypass = false, surfaceTrust = SurfaceTrust.SOVEREIGN_LOCAL_TERMINAL, reason = BypassReason.NONE,
        targetPackage = "com.termux", disableComposingBuffer = false, aiAndLoopbackAllowed = true
    )

    private fun controller(sources: ContextSources): DualSubstrateHudController {
        val dir = File.createTempFile("ime", "").apply { delete(); mkdirs(); deleteOnExit() }
        val context: Context = object : ContextWrapper(null) {
            override fun getNoBackupFilesDir() = dir
            override fun getApplicationContext(): Context = this
        }
        val keys = SovereignApiKeyVault(context)
        return DualSubstrateHudController(
            scope = CoroutineScope(Dispatchers.Unconfined),
            liteRtEngine = LiteRtAutoEnhanceEngine(context),
            dispatcher = LoopbackSubstrateDispatcher(),
            receiptLedger = Sys021ReceiptLedger(context, SovereignEd25519Vault(context)),
            cloudClient = CloudFrontierClient(keys),
            apiKeyVault = keys,
            activeProviderSupplier = { CloudProvider.GEMINI },
            backendModeSupplier = { AiBackendMode.LITERT_LM_ON_DEVICE },
            allowLocalFallbackSupplier = { true },
            surfaceSupplier = { EnhanceSurface.TERMINAL },
            clipsSupplier = { listOf(clip(1, "a clip that has nothing to do with the repo")) },
            sources = sources,
            clock = { now }
        )
    }

    @Test
    fun analyzeRepoReadsFirstThenListsWithoutSending() {
        val sources = FakeSources(listOf(repo))
        val c = controller(sources)
        c.submitAiAction(null, inTermux, AiAction.ANALYZE_REPO)
        assertEquals("Reading your repo in Termux…", c.state.value.notice)
        assertNull(c.state.value.pendingSend)
        sources.gate.complete(Unit)
        val waiting = c.state.value
        assertNull(waiting.notice)
        assertNull("nothing was sent", waiting.activeDiff)
        assertEquals(listOf(repo), waiting.pendingSend!!.offered.items)
        assertEquals("ai:ANALYZE_REPO", waiting.pendingOffHandsetConfirm)
        assertEquals(1, sources.reads)
    }

    @Test
    fun withoutARepoItSaysWhyAndOffersNothing() {
        listOf(FakeSources(emptyList(), "Open Termux once, then try again."), FakeSources(emptyList())).forEach { sources ->
            val c = controller(sources)
            sources.gate.complete(Unit)
            c.submitAiAction(null, inTermux, AiAction.ANALYZE_REPO)
            assertNull(c.state.value.pendingSend)
            assertEquals(sources.shelf.value.message ?: NO_REPO_NOTE, c.state.value.errorBanner)
        }
    }

    @Test
    fun leavingTheFieldStopsTheTap() {
        val sources = FakeSources(listOf(repo))
        val c = controller(sources)
        c.submitAiAction(null, inTermux, AiAction.ANALYZE_REPO)
        c.invalidateSession()
        sources.gate.complete(Unit)
        assertNull(c.state.value.pendingSend)
        assertNull(c.state.value.notice)
    }

    @Test
    fun aPrivateFieldReadsNothing() {
        val sources = FakeSources(listOf(repo))
        controller(sources).submitAiAction(null, inTermux.copy(bypass = true), AiAction.ANALYZE_REPO)
        assertEquals(0, sources.reads)
    }
}
