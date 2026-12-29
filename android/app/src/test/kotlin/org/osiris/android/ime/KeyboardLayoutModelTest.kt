package org.osiris.android.ime

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.osiris.android.ime.ai.AiBackendRouter
import org.osiris.android.ime.ai.AospLexicon
import org.osiris.android.ime.ai.ActiveAccelerator
import org.osiris.android.ime.ai.ResolvedBackend
import org.osiris.android.ime.context.KeyboardContextClassifier
import org.osiris.android.ime.context.KeyboardContextKind
import org.osiris.android.ime.prefs.AiBackendMode
import org.osiris.android.ime.prefs.ImeConfig
import org.osiris.android.ime.prefs.ImeConfigCodec
import org.osiris.android.ime.prefs.KeyHeightScale
import org.osiris.android.ime.prefs.SplitLayoutMode
import org.osiris.android.ime.ui.EffectiveLayout
import org.osiris.android.ime.ui.KeyRole
import org.osiris.android.ime.ui.KeyboardLayoutModel

/**
 * Phase-2/3/4 pure-model tests: QWERTY row-weight invariants, floating/cover
 * guards, deduped long-press symbols, context classification, AOSP lexicon
 * completions, AI backend routing, and the SharedPreferences config codec.
 */
class KeyboardLayoutModelTest {

    private fun rowWeight(row: List<org.osiris.android.ime.ui.KeySpec>): Float =
        row.sumOf { it.weight.toDouble() }.toFloat()

    // ---------------------------------------------------------------
    // Phase-2.2 unified rows: every row totals exactly 10.0f
    // ---------------------------------------------------------------

    @Test
    fun unifiedRows_total10Units_withNumberRow() {
        val rows = KeyboardLayoutModel.unifiedRows(showNumberRow = true, terminalContext = false)
        assertEquals(5, rows.size)
        rows.forEach { row ->
            assertEquals(
                "row ${row.map { it.primary }} must total 10.0f",
                KeyboardLayoutModel.UNIFIED_ROW_UNITS,
                rowWeight(row),
                0.0001f
            )
        }
    }

    @Test
    fun unifiedRows_total10Units_withoutNumberRow() {
        val rows = KeyboardLayoutModel.unifiedRows(showNumberRow = false, terminalContext = false)
        assertEquals(4, rows.size)
        rows.forEach { row ->
            assertEquals(KeyboardLayoutModel.UNIFIED_ROW_UNITS, rowWeight(row), 0.0001f)
        }
    }

    @Test
    fun unifiedRows_exactStaggerWeights() {
        val rows = KeyboardLayoutModel.unifiedRows(showNumberRow = true, terminalContext = false)
        // row2: 0.5 spacer + 9 letters + 0.5 spacer
        assertEquals(KeyRole.SPACER, rows[2].first().role)
        assertEquals(0.5f, rows[2].first().weight, 0.0001f)
        assertEquals(KeyRole.SPACER, rows[2].last().role)
        // row3: shift 1.5 / backspace 1.5
        assertEquals(1.5f, rows[3].first().weight, 0.0001f)
        assertEquals(KeyRole.SHIFT, rows[3].first().role)
        assertEquals(1.5f, rows[3].last().weight, 0.0001f)
        assertEquals(KeyRole.BACKSPACE, rows[3].last().role)
        // row4: !#1 1.5, comma 1.0, space 5.0, dot 1.0, enter 1.5
        assertEquals(1.5f, rows[4][0].weight, 0.0001f)
        assertEquals(1.0f, rows[4][1].weight, 0.0001f)
        assertEquals(5.0f, rows[4][2].weight, 0.0001f)
        assertEquals(KeyRole.SPACE, rows[4][2].role)
        assertEquals(1.0f, rows[4][3].weight, 0.0001f)
        assertEquals(1.5f, rows[4][4].weight, 0.0001f)
        assertEquals(KeyRole.ENTER, rows[4][4].role)
    }

    @Test
    fun unifiedRows_terminalCommaBecomesSlash() {
        val prose = KeyboardLayoutModel.unifiedRows(true, terminalContext = false)
        val term = KeyboardLayoutModel.unifiedRows(true, terminalContext = true)
        val proseComma = prose.last().first { it.primary == "," }
        val termComma = term.last().first { it.primary == "," }
        assertEquals(null, proseComma.secondary)
        assertEquals("/", termComma.secondary)
    }

    // ---------------------------------------------------------------
    // Phase-2.3 split panes: every pane row totals exactly 5.0f
    // ---------------------------------------------------------------

    @Test
    fun splitPanes_total5UnitsPerPane_withNumberRow() {
        val (left, right) = KeyboardLayoutModel.splitPanes(showNumberRow = true, terminalContext = false)
        assertEquals(5, left.size)
        assertEquals(5, right.size)
        (left + right).forEach { row ->
            assertEquals(
                "pane row ${row.map { it.primary }} must total 5.0f",
                KeyboardLayoutModel.SPLIT_PANE_UNITS,
                rowWeight(row),
                0.0001f
            )
        }
    }

    @Test
    fun splitPanes_total5UnitsPerPane_withoutNumberRow() {
        val (left, right) = KeyboardLayoutModel.splitPanes(showNumberRow = false, terminalContext = true)
        assertEquals(4, left.size)
        assertEquals(4, right.size)
        (left + right).forEach { row ->
            assertEquals(KeyboardLayoutModel.SPLIT_PANE_UNITS, rowWeight(row), 0.0001f)
        }
    }

    @Test
    fun splitPanes_exactGeometry() {
        val (left, right) = KeyboardLayoutModel.splitPanes(showNumberRow = true, terminalContext = true)
        // Left row 3: Shift 1.36 + z x c v at 0.91 (fixes zxcv shifting right a full column)
        assertEquals(1.36f, left[3][0].weight, 0.0001f)
        assertEquals(KeyRole.SHIFT, left[3][0].role)
        left[3].drop(1).forEach { assertEquals(0.91f, it.weight, 0.0001f) }
        assertEquals(listOf("z", "x", "c", "v"), left[3].drop(1).map { it.primary })
        // Right row 2: 0.15 spacer + hjkl + '-' key (terminal) at 0.85
        assertEquals(KeyRole.SPACER, right[2][0].role)
        assertEquals(0.15f, right[2][0].weight, 0.0001f)
        assertEquals(listOf("h", "j", "k", "l"), right[2].slice(1..4).map { it.primary })
        assertEquals("-", right[2].last().primary)
        assertEquals(0.85f, right[2].last().weight, 0.0001f)
        // Right row 3: b n m at 1.10 + backspace 1.70
        assertEquals(1.70f, right[3].last().weight, 0.0001f)
        assertEquals(KeyRole.BACKSPACE, right[3].last().role)
        // Right row 4: space 2.45 + dot 0.95 + enter 1.60
        assertEquals(2.45f, right[4][0].weight, 0.0001f)
        assertEquals(0.95f, right[4][1].weight, 0.0001f)
        assertEquals(1.60f, right[4][2].weight, 0.0001f)
        assertEquals(KeyRole.ENTER, right[4][2].role)
    }

    @Test
    fun splitPanes_proseRightRow2UsesSpacerNotMinus() {
        val (_, right) = KeyboardLayoutModel.splitPanes(showNumberRow = true, terminalContext = false)
        assertEquals(KeyRole.SPACER, right[2].last().role)
    }

    // ---------------------------------------------------------------
    // Phase-2.1 floating / narrow-screen unified guard
    // ---------------------------------------------------------------

    @Test
    fun effectiveLayout_floatingForcesUnified() {
        assertEquals(
            EffectiveLayout.UNIFIED,
            KeyboardLayoutModel.effectiveLayout(SplitLayoutMode.ALWAYS_SPLIT, true, true, 821)
        )
    }

    @Test
    fun effectiveLayout_narrowScreenForcesUnified() {
        assertEquals(
            EffectiveLayout.UNIFIED,
            KeyboardLayoutModel.effectiveLayout(SplitLayoutMode.ALWAYS_SPLIT, false, false, 475)
        )
        assertEquals(
            EffectiveLayout.UNIFIED,
            KeyboardLayoutModel.effectiveLayout(SplitLayoutMode.AUTO_POSTURE, true, false, 599)
        )
    }

    @Test
    fun effectiveLayout_autoPostureWideSplitsCoverUnified() {
        assertEquals(
            EffectiveLayout.SPLIT,
            KeyboardLayoutModel.effectiveLayout(SplitLayoutMode.AUTO_POSTURE, true, false, 821)
        )
        assertEquals(
            EffectiveLayout.UNIFIED,
            KeyboardLayoutModel.effectiveLayout(SplitLayoutMode.AUTO_POSTURE, false, false, 475)
        )
        assertEquals(
            EffectiveLayout.UNIFIED,
            KeyboardLayoutModel.effectiveLayout(SplitLayoutMode.ALWAYS_UNIFIED, true, false, 821)
        )
        assertEquals(
            EffectiveLayout.SPLIT,
            KeyboardLayoutModel.effectiveLayout(SplitLayoutMode.ALWAYS_SPLIT, true, false, 840)
        )
    }

    // ---------------------------------------------------------------
    // Phase-2.4 deduplicated long-press secondary symbols
    // ---------------------------------------------------------------

    @Test
    fun letterSecondaryMap_matchesSpecExactly() {
        val expected = mapOf(
            "q" to "`", "w" to "~", "e" to "\\", "r" to "|", "t" to "[",
            "y" to "]", "u" to "{", "i" to "}", "o" to "<", "p" to ">",
            "a" to "@", "s" to "/", "d" to "_", "f" to "-", "g" to "=",
            "h" to "+", "j" to ";", "k" to ":", "l" to "'",
            "z" to "*", "x" to "\"", "c" to "^", "v" to "&", "b" to "%",
            "n" to "!", "m" to "?"
        )
        assertEquals(expected, KeyboardLayoutModel.LETTER_SECONDARIES)
        // every letter key in both layouts carries exactly the spec secondary
        val rows = KeyboardLayoutModel.unifiedRows(true, false) +
            KeyboardLayoutModel.splitPanes(true, false).let { it.first + it.second }
        rows.flatten()
            .filter { it.role == KeyRole.ALPHA }
            .forEach { key ->
                assertEquals(KeyboardLayoutModel.LETTER_SECONDARIES[key.primary], key.secondary)
            }
    }

    @Test
    fun numberRowSecondariesNeverDuplicatedOntoLetters() {
        val letterSecondaries = KeyboardLayoutModel.LETTER_SECONDARIES.values.toSet()
        KeyboardLayoutModel.DUPLICATE_FORBIDDEN_ON_LETTERS.forEach { glyph ->
            assertFalse(
                "letter keys must not duplicate number-row glyph $glyph",
                glyph in letterSecondaries
            )
        }
        // number row carries all ten glyphs 1..0
        assertEquals(
            listOf("!", "@", "#", "$", "%", "^", "&", "*", "(", ")"),
            KeyboardLayoutModel.NUMBER_SECONDARIES
        )
        val numberRow = KeyboardLayoutModel.unifiedRows(true, false).first()
        assertEquals(10, numberRow.size)
        numberRow.forEachIndexed { i, key ->
            assertEquals(KeyRole.NUMBER, key.role)
            assertEquals(KeyboardLayoutModel.NUMBER_SECONDARIES[i], key.secondary)
        }
    }

    // ---------------------------------------------------------------
    // Phase-3 context classification & terminal snippet strip
    // ---------------------------------------------------------------

    @Test
    fun contextClassification_termuxIsTerminalOthersProse() {
        assertEquals(
            KeyboardContextKind.TERMINAL,
            KeyboardContextClassifier.classify("com.termux")
        )
        assertEquals(
            KeyboardContextKind.TERMINAL,
            KeyboardContextClassifier.classify("com.example.app", devDeckToggle = true)
        )
        assertEquals(
            KeyboardContextKind.PROSE,
            KeyboardContextClassifier.classify("com.example.chat")
        )
        assertEquals(
            KeyboardContextKind.PROSE,
            KeyboardContextClassifier.classify(null)
        )
    }

    @Test
    fun terminalSnippets_exactListAndNoTrailingNewline() {
        assertEquals(
            listOf(
                "pytest -q", "git status", "git diff", "horus ", ".venv/bin/python -m ",
                "cd ", "| grep ", "--help", "127.0.0.1:"
            ),
            KeyboardContextClassifier.TERMINAL_SNIPPETS
        )
        KeyboardContextClassifier.TERMINAL_SNIPPETS.forEach { snippet ->
            assertFalse("snippet must commit without trailing newline: $snippet", snippet.endsWith("\n"))
        }
    }

    // ---------------------------------------------------------------
    // Phase-3.2 AOSP lexicon completions
    // ---------------------------------------------------------------

    @Test
    fun lexicon_unigramPrefixCompletionsRankedByWeight() {
        val lex = AospLexicon.load(
            "# word\tweight\nthe\t1000\nto\t999\nprose\t500\nprocess\t400\nof\t900\n",
            "# prev\tnext1,next2\nthe\tto,of,and\n"
        )
        assertEquals(listOf("prose", "process"), lex.completions("pro", 3))
        assertEquals(listOf("the", "to"), lex.completions("t", 2))
        assertTrue(lex.completions("").isEmpty())
        assertTrue(lex.completions("zzz").isEmpty())
    }

    @Test
    fun lexicon_bigramNextWordSuggestions() {
        val lex = AospLexicon.load("a\t1\n", "# prev\tnexts\nthe\tto,of,and\n")
        assertEquals(listOf("to", "of", "and"), lex.nextWordSuggestions("the", 3))
        assertEquals(listOf("to"), lex.nextWordSuggestions("THE", 1))
        assertTrue(lex.nextWordSuggestions("unknown").isEmpty())
    }

    @Test
    fun lexicon_bundledAssetsParse() {
        // The real bundled AOSP TSVs ship under app/src/main/assets/lexicon (unit
        // tests run with the module dir as CWD).
        val uni = java.io.File("src/main/assets/lexicon/en_us_aosp_unigrams.tsv").readText()
        val bi = java.io.File("src/main/assets/lexicon/en_us_aosp_bigrams.tsv").readText()
        val lex = AospLexicon.load(uni, bi)
        assertTrue(lex.unigramCount > 5000)
        assertTrue(lex.bigramCount > 100)
        val top = lex.completions("th", 3)
        assertTrue("expected 'the' among top completions, got $top", top.contains("the"))
    }

    // ---------------------------------------------------------------
    // Phase-4 AI backend routing + provenance badges
    // ---------------------------------------------------------------

    @Test
    fun router_litertlmDelegateCascadeBadges() {
        val npu = AiBackendRouter.route(
            AiBackendMode.LITERT_LM_ON_DEVICE, true, ActiveAccelerator.NPU_QNN,
            allowLocalLoopbackFallback = true, loopbackReachable = true, cloudKeySealed = false
        )
        assertEquals(ResolvedBackend.LITERT_NPU, npu.backend)
        assertEquals("🟢 α LiteRT • NPU", npu.provenanceBadge)

        val gpu = AiBackendRouter.route(
            AiBackendMode.LITERT_LM_ON_DEVICE, true, ActiveAccelerator.GPU_OPENCL,
            true, true, false
        )
        assertEquals("🟢 α LiteRT • GPU", gpu.provenanceBadge)

        val cpu = AiBackendRouter.route(
            AiBackendMode.LITERT_LM_ON_DEVICE, true, ActiveAccelerator.CPU_XNNPACK,
            true, true, false
        )
        assertEquals("🟢 α LiteRT • CPU", cpu.provenanceBadge)
    }

    @Test
    fun router_missingLitertlm_fallsBackToLoopbackOnlyWhenAllowed() {
        val fb = AiBackendRouter.route(
            AiBackendMode.LITERT_LM_ON_DEVICE, false, ActiveAccelerator.UNAVAILABLE,
            allowLocalLoopbackFallback = true, loopbackReachable = true, cloudKeySealed = false
        )
        assertEquals(ResolvedBackend.OLLAMA_11434, fb.backend)
        assertEquals(AiBackendRouter.OLLAMA_NO_MODEL_BADGE, fb.provenanceBadge)

        val none = AiBackendRouter.route(
            AiBackendMode.LITERT_LM_ON_DEVICE, false, ActiveAccelerator.UNAVAILABLE,
            allowLocalLoopbackFallback = false, loopbackReachable = true, cloudKeySealed = false
        )
        assertEquals(ResolvedBackend.NONE, none.backend)
        assertEquals(AiBackendRouter.CONFIGURE_BADGE, none.provenanceBadge)
    }

    @Test
    fun router_explicitModesRequireReachabilityOrKey() {
        val beta = AiBackendRouter.route(
            AiBackendMode.BETA_WORKER_8790, false, ActiveAccelerator.UNAVAILABLE,
            true, loopbackReachable = true, cloudKeySealed = false
        )
        assertEquals(ResolvedBackend.BETA_8790, beta.backend)

        val cloudNoKey = AiBackendRouter.route(
            AiBackendMode.CLOUD_FRONTIER_HTTPS, false, ActiveAccelerator.UNAVAILABLE,
            true, loopbackReachable = true, cloudKeySealed = false
        )
        assertEquals(ResolvedBackend.NONE, cloudNoKey.backend)

        val cloudKeyed = AiBackendRouter.route(
            AiBackendMode.CLOUD_FRONTIER_HTTPS, false, ActiveAccelerator.UNAVAILABLE,
            true, loopbackReachable = false, cloudKeySealed = true
        )
        assertEquals(ResolvedBackend.CLOUD_HTTPS, cloudKeyed.backend)
        assertEquals("☁ Cloud HTTPS", cloudKeyed.provenanceBadge)

        assertTrue(AiBackendMode.ALPHA_OLLAMA_11434.loopbackBaseUrl!!.startsWith("http://127.0.0.1:"))
        assertTrue(AiBackendMode.ALPHA_HORUS_8775.loopbackBaseUrl!!.startsWith("http://127.0.0.1:"))
        assertTrue(AiBackendMode.BETA_WORKER_8790.loopbackBaseUrl!!.startsWith("http://127.0.0.1:"))
    }

    // ---------------------------------------------------------------
    // Phase-1.2 SharedPreferences codec round-trip (pure map-backed)
    // ---------------------------------------------------------------

    @Test
    fun imeConfigCodec_roundTripsThroughMap() {
        val store = HashMap<String, Any>()
        val original = ImeConfig(
            splitLayoutMode = SplitLayoutMode.ALWAYS_SPLIT,
            keyHeightScale = KeyHeightScale.TALL,
            showNumberRow = false,
            showTerminalSnippetBar = false,
            customSnippets = listOf("ls -la", "make test"),
            keypressSoundEnabled = true,
            longPressDelayMs = 350,
            aiBackendMode = AiBackendMode.BETA_WORKER_8790,
            allowLocalLoopbackFallback = false,
            smartTouchEnabled = false
        )
        ImeConfigCodec.encode(original) { k, v -> store[k] = v }
        val decoded = ImeConfigCodec.decode { k -> store[k] }
        assertEquals(original, decoded)
        assertEquals(52, decoded.keyHeightDp)
    }

    @Test
    fun imeConfigCodec_defaultsAndClamping() {
        val empty = ImeConfigCodec.decode { null }
        assertEquals(SplitLayoutMode.AUTO_POSTURE, empty.splitLayoutMode)
        assertEquals(KeyHeightScale.NORMAL, empty.keyHeightScale)
        assertEquals(46, empty.keyHeightDp)
        assertEquals(AiBackendMode.LITERT_LM_ON_DEVICE, empty.aiBackendMode)
        assertTrue(empty.allowLocalLoopbackFallback)
        assertTrue(empty.smartTouchEnabled)
        assertTrue(empty.showNumberRow)
        assertTrue(empty.showTerminalSnippetBar)
        assertEquals(200, empty.longPressDelayMs)

        val clamped = ImeConfigCodec.decode { k ->
            when (k) {
                ImeConfigCodec.Keys.LONG_PRESS_DELAY_MS -> 9999
                ImeConfigCodec.Keys.HAPTIC_DURATION_MS -> -5
                else -> null
            }
        }
        assertEquals(ImeConfig.MAX_LONG_PRESS_MS, clamped.longPressDelayMs)
        assertEquals(ImeConfig.MIN_HAPTIC_MS, clamped.hapticDurationMs)
    }

    @Test
    fun enumFromNameFallbacks() {
        assertEquals(SplitLayoutMode.ALWAYS_UNIFIED, SplitLayoutMode.fromName("ALWAYS_UNIFIED"))
        assertEquals(SplitLayoutMode.AUTO_POSTURE, SplitLayoutMode.fromName("bogus"))
        assertEquals(KeyHeightScale.COMPACT, KeyHeightScale.fromName("COMPACT"))
        assertEquals(KeyHeightScale.NORMAL, KeyHeightScale.fromName(null))
        assertEquals(KeyHeightScale.COMPACT.dp, 40)
        assertEquals(KeyHeightScale.NORMAL.dp, 46)
        assertEquals(KeyHeightScale.TALL.dp, 52)
        assertEquals(AiBackendMode.CLOUD_FRONTIER_HTTPS, AiBackendMode.fromName("CLOUD_FRONTIER_HTTPS"))
        assertEquals(AiBackendMode.LITERT_LM_ON_DEVICE, AiBackendMode.fromName(null))
    }
}
