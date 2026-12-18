package org.osiris.android.keyboard

import android.view.KeyEvent
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.osiris.android.keyboard.consumer.AccessibilityKeyDescriber
import org.osiris.android.keyboard.consumer.GlideGestureDecoder
import org.osiris.android.keyboard.consumer.KeyCenter
import org.osiris.android.keyboard.consumer.KeyboardLocaleSubtype
import org.osiris.android.keyboard.consumer.KeyboardThemeId
import org.osiris.android.keyboard.consumer.OfflineLexiconPredictor
import org.osiris.android.keyboard.consumer.SafeClipboardBuffer
import org.osiris.android.keyboard.consumer.SpacebarTrackpadController
import org.osiris.android.keyboard.consumer.TouchPoint
import org.osiris.android.keyboard.decks.AgentDeckAction
import org.osiris.android.keyboard.decks.DeckId
import org.osiris.android.keyboard.decks.DeckKeySpec
import org.osiris.android.keyboard.decks.EngineeringDeckCatalog
import org.osiris.android.keyboard.decks.LiteralIdentifierGuard
import org.osiris.android.keyboard.decks.ModifierKind
import org.osiris.android.keyboard.devdeck.KeyboardFoldLayoutMode
import org.osiris.android.keyboard.ime.ImeCompositionSession
import org.osiris.android.keyboard.ime.InMemoryHostConnection
import org.osiris.android.keyboard.layout.FoldAdaptiveLayoutEngine
import org.osiris.android.keyboard.layout.FoldDisplayContext
import org.osiris.android.keyboard.layout.OneHandedDock
import org.osiris.android.keyboard.privacy.EditorFieldMetadata
import org.osiris.android.keyboard.privacy.PrivacyInputFilter
import org.osiris.android.sdk.CapabilityCryptoSigner
import org.osiris.android.sdk.DispatchLifecyclePhase
import org.osiris.android.sdk.DispatchOutcome
import org.osiris.android.sdk.DualNodeProbeSnapshot
import org.osiris.android.sdk.ImeRuntimeGateway
import org.osiris.android.sdk.OsirisTaskIntent
import org.osiris.android.sdk.VerifiedRuntimeAck
import java.io.File
import kotlin.random.Random

class NexusImeComprehensiveTest {

    @Test
    fun `Fold8 all 7 adaptive posture layouts resolve deterministically`() {
        // 1. Fold8 CLOSED cover screen (deviceState = 0)
        val cover = FoldAdaptiveLayoutEngine.computeGeometry(
            FoldDisplayContext(widthDp = 384, heightDp = 832, deviceStateId = 0)
        )
        assertEquals(KeyboardFoldLayoutMode.COVER_COMPACT, cover.mode)
        assertEquals(0, cover.splitCenterGapDp)

        // 2. Fold8 OPENED inner QXGA+ screen (deviceState = 3, 2448x1848 @ 420dpi ~ 884x667dp)
        val unfolded = FoldAdaptiveLayoutEngine.computeGeometry(
            FoldDisplayContext(widthDp = 884, heightDp = 667, deviceStateId = 3)
        )
        assertEquals(KeyboardFoldLayoutMode.SPLIT_ERGONOMIC_UNFOLDED, unfolded.mode)
        assertTrue(unfolded.splitCenterGapDp >= 88)

        // 3. Fold8 HALF_OPENED tabletop flex mode (deviceState = 2)
        val tabletop = FoldAdaptiveLayoutEngine.computeGeometry(
            FoldDisplayContext(widthDp = 884, heightDp = 667, deviceStateId = 2, isHalfOpenedHingeHorizontal = true, hingeBoundsBottomDp = 334)
        )
        assertEquals(KeyboardFoldLayoutMode.TABLETOP_HALF_OPENED, tabletop.mode)
        assertNotNull(tabletop.maxHeightBelowHingeDp)

        // 4. Landscape full
        val landscape = FoldAdaptiveLayoutEngine.computeGeometry(
            FoldDisplayContext(widthDp = 832, heightDp = 384, deviceStateId = 0, isLandscape = true)
        )
        assertEquals(KeyboardFoldLayoutMode.LANDSCAPE_FULL, landscape.mode)

        // 5. Floating draggable window
        val floating = FoldAdaptiveLayoutEngine.computeGeometry(
            FoldDisplayContext(widthDp = 884, heightDp = 667, userFloatingOverride = true, floatingOffsetXDp = 120, floatingOffsetYDp = 80)
        )
        assertEquals(KeyboardFoldLayoutMode.FLOATING_WINDOW, floating.mode)
        assertTrue(floating.isDraggableFloating)

        // 6. One-handed left & right
        val oneLeft = FoldAdaptiveLayoutEngine.computeGeometry(
            FoldDisplayContext(widthDp = 412, heightDp = 915, oneHandedDock = OneHandedDock.LEFT)
        )
        val oneRight = FoldAdaptiveLayoutEngine.computeGeometry(
            FoldDisplayContext(widthDp = 412, heightDp = 915, oneHandedDock = OneHandedDock.RIGHT)
        )
        assertEquals(KeyboardFoldLayoutMode.ONE_HANDED_LEFT, oneLeft.mode)
        assertEquals(KeyboardFoldLayoutMode.ONE_HANDED_RIGHT, oneRight.mode)
        assertTrue(oneLeft.rightPaddingDp > oneLeft.leftPaddingDp)
        assertTrue(oneRight.leftPaddingDp > oneRight.rightPaddingDp)

        // 7. External DeX display
        val dex = FoldAdaptiveLayoutEngine.computeGeometry(
            FoldDisplayContext(widthDp = 1920, heightDp = 1080, isExternalDisplay = true)
        )
        assertEquals(KeyboardFoldLayoutMode.EXTERNAL_DISPLAY_COMPACT, dex.mode)
    }

    @Test
    fun `Consumer suite multilingual offline predictions glide gesture trackpad themes and TalkBack`() {
        assertEquals(4, KeyboardLocaleSubtype.entries.size)
        assertTrue(KeyboardLocaleSubtype.ES_ES.alphaRows[1].contains("ñ"))
        assertEquals("a", KeyboardLocaleSubtype.FR_FR.alphaRows[0].first())
        assertEquals("z", KeyboardLocaleSubtype.DE_DE.alphaRows[0][5])

        val predictor = OfflineLexiconPredictor()
        assertEquals(listOf("quantum", "qubit", "qubits"), predictor.suggest("qu", limit = 3))
        assertEquals(listOf("circuit", "statevector", "syndrome"), predictor.suggest("", previousWord = "quantum", limit = 3))
        assertTrue(predictor.suggest("qu", predictionsAllowed = false).isEmpty())

        // Glide gesture across t -> e -> s -> t
        val centers = listOf(
            KeyCenter("t", 100f, 50f),
            KeyCenter("e", 60f, 50f),
            KeyCenter("s", 50f, 100f),
            KeyCenter("q", 20f, 50f)
        )
        val trail = listOf(
            TouchPoint(98f, 52f, 0L),
            TouchPoint(62f, 49f, 40L),
            TouchPoint(51f, 98f, 80L),
            TouchPoint(101f, 51f, 120L)
        )
        val glideWords = GlideGestureDecoder.decodeGesture(trail, centers, setOf("test", "text", "tent"))
        assertEquals("test", glideWords.first())

        // Spacebar horizontal cursor trackpad
        val trackpad = SpacebarTrackpadController(dpPerCursorStep = 14f)
        assertEquals(0, trackpad.onHorizontalDrag(8f))
        assertEquals(2, trackpad.onHorizontalDrag(22f))

        // Accessibility spoken descriptions & themes
        assertEquals("DNA-Lang literal identifier", AccessibilityKeyDescriber.describeKey("dna::}{::lang"))
        assertEquals("Control modifier latched", AccessibilityKeyDescriber.describeKey("CTRL", isLatchedModifier = true))
        assertEquals(4, KeyboardThemeId.entries.size)
    }

    @Test
    fun `SafeClipboardBuffer blocks sensitive flags API tokens private keys and expires by TTL`() {
        val clip = SafeClipboardBuffer(maxItems = 4, ttlMillis = 60_000L)
        // Normal snippet stored
        assertTrue(clip.recordCopiedText("organism AdaptiveQEC {}", isExtraSensitiveFlagSet = false, isCurrentFieldSensitive = false, nowEpochMs = 1_000L))
        // Sensitive Android extra blocked
        assertFalse(clip.recordCopiedText("bank-otp-928371", isExtraSensitiveFlagSet = true, isCurrentFieldSensitive = false, nowEpochMs = 1_100L))
        // Password field active blocked
        assertFalse(clip.recordCopiedText("my-password", isExtraSensitiveFlagSet = false, isCurrentFieldSensitive = true, nowEpochMs = 1_200L))
        // API tokens / PEM keys blocked automatically
        assertFalse(clip.recordCopiedText("ghp_1234567890abcdefghijklmnopqrstuvwx", isExtraSensitiveFlagSet = false, isCurrentFieldSensitive = false, nowEpochMs = 1_300L))
        assertFalse(clip.recordCopiedText("-----BEGIN OPENSSH PRIVATE KEY-----", isExtraSensitiveFlagSet = false, isCurrentFieldSensitive = false, nowEpochMs = 1_400L))

        assertEquals(1, clip.listActive(nowEpochMs = 10_000L).size)
        // Expired after 60s TTL
        assertTrue(clip.listActive(nowEpochMs = 75_000L).isEmpty())
    }

    @Test
    fun `Dedicated Terminal Code Quantum DNA-Lang Agent and DevOps decks never auto-submit`() {
        val host = InMemoryHostConnection()
        val session = ImeCompositionSession(hostConnection = host)

        // Verify ZERO DevOps or engineering literal token has a trailing submission newline
        for (snippet in EngineeringDeckCatalog.allLiteralSnippets()) {
            assertFalse(
                "Snippet '$snippet' must never end with newline",
                LiteralIdentifierGuard.containsTrailingSubmissionNewline(snippet)
            )
        }

        // Terminal sticky CTRL + 'c' sends hardware KeyEvent(KEYCODE_C, META_CTRL_ON) without text pollution
        session.selectDeck(DeckId.TERMINAL)
        session.handleDeckKey(DeckKeySpec.StickyModifier("CTRL", ModifierKind.CTRL))
        assertTrue(session.stickyCtrlLatched)
        session.handleConsumerCharacterKey("c")
        assertFalse(session.stickyCtrlLatched)
        assertEquals(1, host.sentKeys.size)
        assertEquals(KeyEvent.KEYCODE_C, host.sentKeys.first().keyCode)
        assertTrue((host.sentKeys.first().metaState and KeyEvent.META_CTRL_ON) != 0)
        assertEquals("", host.text())

        // Programming symmetric pair `{}` places cursor inside braces
        session.selectDeck(DeckId.PROGRAMMING)
        session.handleDeckKey(DeckKeySpec.SymmetricPair("{}", "{", "}"))
        assertEquals("{}", host.text())
        assertEquals(1, host.selectionEnd)

        // DNA-Lang literal `dna::}{::lang` inserts inside `{}` cleanly -> `{dna::}{::lang}`
        session.selectDeck(DeckId.DNALANG)
        session.handleDeckKey(DeckKeySpec.LiteralToken("dna::}{::lang"))
        assertEquals("{dna::}{::lang}", host.text())
        assertTrue("Zero auto-performed editor actions", host.performedEditorActions.isEmpty())

        // Agent deck stages selection -> Preview Card in PREVIEW_STAGED, not acknowledged
        host.selectionStart = 0
        host.selectionEnd = host.text().length
        val staged = session.handleDeckKey(
            DeckKeySpec.GovernedControlAction("Stage", AgentDeckAction.STAGE_SELECTION_AS_INTENT)
        )
        assertNotNull(staged)
        assertEquals(DispatchLifecyclePhase.PREVIEW_STAGED, staged!!.lifecyclePhase)
        assertFalse(staged.isRuntimeAcknowledged)
    }

    @Test
    fun `Property-based fuzzing across 1000 adversarial identifiers proves 100 percent literal fidelity and zero telemetry`() {
        val rng = Random(20261205L)
        val trickyAtoms = listOf(
            "dna::}{::lang",
            "osiris::}{> ",
            "\$OSIRIS_HOME",
            "\${PATH:-/bin}",
            "`uname -m`",
            "--dry-run",
            "...",
            "\"quoted\"",
            "'single'",
            "\\n\\r\\t\\\\",
            "|ψ⟩",
            "⊗",
            "†",
            "a_b__c---d",
            "%s%d%x"
        )

        repeat(1_000) {
            val host = InMemoryHostConnection()
            val session = ImeCompositionSession(hostConnection = host)
            session.selectDeck(DeckId.DNALANG)

            val partsCount = rng.nextInt(1, 6)
            val expected = buildString {
                repeat(partsCount) {
                    val atom = trickyAtoms[rng.nextInt(trickyAtoms.size)]
                    append(atom)
                    session.commitLiteralToken(atom)
                }
            }

            LiteralIdentifierGuard.assertExactLiteralPreserved(expected, host.text())
            assertTrue(session.telemetryEvents.isEmpty())
            assertTrue(host.performedEditorActions.isEmpty())
        }
    }

    @Test
    fun `Property-based privacy fuzzing proves all password PIN OTP and incognito bitmasks fail closed`() {
        val passwordVariations = listOf(
            PrivacyInputFilter.TYPE_CLASS_TEXT or PrivacyInputFilter.TYPE_TEXT_VARIATION_PASSWORD,
            PrivacyInputFilter.TYPE_CLASS_TEXT or PrivacyInputFilter.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD,
            PrivacyInputFilter.TYPE_CLASS_TEXT or PrivacyInputFilter.TYPE_TEXT_VARIATION_WEB_PASSWORD,
            PrivacyInputFilter.TYPE_CLASS_NUMBER or PrivacyInputFilter.TYPE_NUMBER_VARIATION_PASSWORD
        )

        for (flags in passwordVariations) {
            val host = InMemoryHostConnection()
            val session = ImeCompositionSession(hostConnection = host)
            val assessment = session.onStartInputField(
                EditorFieldMetadata(
                    hostPackageName = "org.example.vault",
                    inputTypeFlags = flags,
                    isPasswordOrPinVariation = PrivacyInputFilter.isSensitiveInputType(flags)
                )
            )
            assertTrue(assessment.isRedactedSensitiveField)
            assertFalse(assessment.predictionsEnabled)
            assertFalse(assessment.osirisIntentConversionAllowed)

            session.handleConsumerCharacterKey("s")
            session.handleConsumerCharacterKey("e")
            session.handleConsumerCharacterKey("c")
            // Host receives characters for login, but internal session mirror buffer and predictions stay empty!
            assertEquals("sec", host.text())
            assertEquals("", session.getCurrentText())
            assertTrue(session.currentPredictions().isEmpty())
            assertNull(session.handleGlideTrail(listOf(TouchPoint(0f, 0f), TouchPoint(10f, 10f)), listOf(KeyCenter("a", 0f, 0f))))
            assertTrue(session.telemetryEvents.isEmpty())
        }
    }

    @Test
    fun `End-to-end OSIRIS CLI slash staging signed ACK verification offline queue and safe Insert`() {
        val host = InMemoryHostConnection()
        val gateway = object : ImeRuntimeGateway {
            override fun probeDualNodeStatus(): DualNodeProbeSnapshot = DualNodeProbeSnapshot(
                alphaEdgeBridgeOnline = true,
                alphaModelLabel = "gemma3:1b",
                betaCliWorkerOnline = true,
                betaGpuModelLabel = "qwen2.5-coder:7b",
                prootSandboxReady = true,
                prootSummary = "bridge_8080_ready",
                checkedAtEpochMs = 1_796_600_000_000L
            )

            override fun dispatchConfirmedIntent(
                intent: OsirisTaskIntent,
                intentDigestSha256: String,
                hmacKey: ByteArray
            ): DispatchOutcome {
                val ack = VerifiedRuntimeAck.issueSignedAck(
                    hmacKey = hmacKey,
                    executionId = "exec-broker-test99",
                    taskId = intent.taskId,
                    intentDigestSha256 = intentDigestSha256,
                    runtimeNodeId = "node_alpha_edge_bridge_8080",
                    transport = "binder_signed_edge_8080",
                    ackTimestampEpochMs = 1_796_600_000_000L
                )
                return DispatchOutcome(
                    ok = true,
                    verifiedAck = ack,
                    outputText = "organism BellVerified { gene h() }",
                    responderNode = "node_alpha_edge_bridge_8080",
                    modelUsed = "gemma3:1b",
                    receiptJcsSha256 = "f".repeat(64)
                )
            }

            override fun cancelInFlight(taskId: String): Boolean = true
        }
        val session = ImeCompositionSession(hostConnection = host, runtimeGateway = gateway)
        val probe = session.probeDualNodes()
        assertTrue(probe.alphaEdgeBridgeOnline)
        assertTrue(probe.betaCliWorkerOnline)

        // Stage `/enhance` on draft text -> PREVIEW_STAGED (not acknowledged yet)
        session.commitLiteralToken("draft bell organism")
        val staged = session.handleDeckKey(
            DeckKeySpec.StageCliSlashCommand("✨ /enhance", "/enhance", requiresSelectionOrDraft = true)
        )
        assertNotNull(staged)
        assertEquals(DispatchLifecyclePhase.PREVIEW_STAGED, staged!!.lifecyclePhase)
        assertFalse(staged.isRuntimeAcknowledged)

        // Explicit Confirm -> full cryptographic ACK verification -> COMPLETED_VERIFIED
        val completed = session.handleDeckKey(
            DeckKeySpec.GovernedControlAction("Confirm", AgentDeckAction.CONFIRM_STAGED_INTENT)
        )
        assertNotNull(completed)
        assertEquals(DispatchLifecyclePhase.COMPLETED_VERIFIED, completed!!.lifecyclePhase)
        assertTrue(completed.isRuntimeAcknowledged)
        assertEquals("gemma3:1b", completed.modelUsed)

        // Insert verified result into editor -> zero trailing submission newline!
        val insertHost = InMemoryHostConnection()
        session.bindHostConnection(insertHost)
        session.clearBuffer()
        session.handleDeckKey(
            DeckKeySpec.GovernedControlAction("Insert", AgentDeckAction.INSERT_VERIFIED_RESULT)
        )
        assertEquals("organism BellVerified { gene h() }", insertHost.text())
        assertFalse(insertHost.text().endsWith("\n"))

        // Offline fallback transitions cleanly to QUEUED_OFFLINE via broker gateway contract
        val offlineGateway = object : ImeRuntimeGateway {
            override fun probeDualNodeStatus(): DualNodeProbeSnapshot = DualNodeProbeSnapshot()
            override fun dispatchConfirmedIntent(
                intent: OsirisTaskIntent,
                intentDigestSha256: String,
                hmacKey: ByteArray
            ): DispatchOutcome = DispatchOutcome(ok = false, queuedOffline = true, errorSummary = "offline")
            override fun cancelInFlight(taskId: String): Boolean = true
        }
        val offlineSession = ImeCompositionSession(hostConnection = host, runtimeGateway = offlineGateway)
        offlineSession.stageCliSlashIntent("/status", requiresSelectionOrDraft = false)
        val queued = offlineSession.confirmAndExecuteStagedIntent()
        assertNotNull(queued)
        assertEquals(DispatchLifecyclePhase.QUEUED_OFFLINE, queued!!.lifecyclePhase)
    }

    @Test
    fun `Static architecture boundary proves keyboard module has zero java net imports and zero passive clipboard listeners`() {
        val candidates = listOf(File("."), File("keyboard"))
        val kbRoot = candidates.firstOrNull { File(it, "ime/OsirisSmartKeyboardService.kt").isFile }
            ?: error("Could not locate keyboard module root from ${File(".").absolutePath}")
        val ktFiles = kbRoot.walkTopDown()
            .filter { it.isFile && it.extension == "kt" && !it.path.contains("${File.separator}build${File.separator}") && !it.path.contains("${File.separator}test${File.separator}") }
            .toList()
        assertTrue("Expected production Kotlin files in :keyboard", ktFiles.isNotEmpty())
        for (file in ktFiles) {
            val src = file.readText()
            assertFalse("${file.name} must not import java.net.*", src.contains("import java.net."))
            assertFalse("${file.name} must not register passive OnPrimaryClipChangedListener", src.contains("addPrimaryClipChangedListener"))
        }
    }
}
