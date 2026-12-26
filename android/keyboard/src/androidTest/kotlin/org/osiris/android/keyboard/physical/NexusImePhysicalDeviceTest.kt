package org.osiris.android.keyboard.physical

import android.content.Context
import android.text.Selection
import android.text.SpannableStringBuilder
import android.view.View
import android.view.inputmethod.BaseInputConnection
import android.view.inputmethod.EditorInfo
import android.view.inputmethod.ExtractedText
import android.view.inputmethod.ExtractedTextRequest
import android.view.inputmethod.InputMethodManager
import androidx.test.core.app.ApplicationProvider
import androidx.test.ext.junit.runners.AndroidJUnit4
import kotlin.math.roundToInt
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.osiris.android.keyboard.R
import org.osiris.android.keyboard.context.AndroidEditorBufferPort
import org.osiris.android.keyboard.context.ContextScope
import org.osiris.android.keyboard.context.EditorContextResolver
import org.osiris.android.keyboard.context.SovereignTextGuard
import org.osiris.android.keyboard.decks.DeckId
import org.osiris.android.keyboard.decks.DeckKeySpec
import org.osiris.android.keyboard.ime.AndroidInputConnectionAdapter
import org.osiris.android.keyboard.ime.ImeCompositionSession
import org.osiris.android.keyboard.layout.FoldAdaptiveLayoutEngine
import org.osiris.android.keyboard.layout.FoldDisplayContext
import org.osiris.android.keyboard.privacy.EditorFieldMetadata
import org.osiris.android.keyboard.privacy.PrivacyInputFilter
import org.osiris.android.keyboard.window.CompositePostureSignal
import org.osiris.android.keyboard.window.ImeWindowMode
import org.osiris.android.keyboard.window.ImeWindowModeController
import org.xmlpull.v1.XmlPullParser

@RunWith(AndroidJUnit4::class)
class NexusImePhysicalDeviceTest {

    @Test
    fun legacyKeyboardKeepsItsSubtypeMetadataWithoutRegisteringADuplicateIme() {
        val context = ApplicationProvider.getApplicationContext<Context>()
        val imm = context.getSystemService(Context.INPUT_METHOD_SERVICE) as InputMethodManager
        // The live service and its settings are checked in :app by HorusKeyboardRegistrationTest.
        assertFalse(imm.inputMethodList.any { it.packageName == context.packageName })
        val android = "http://schemas.android.com/apk/res/android"
        val locales = mutableSetOf<String>()
        context.resources.getXml(R.xml.method).use { xml ->
            while (xml.next() != XmlPullParser.END_DOCUMENT) {
                if (xml.eventType != XmlPullParser.START_TAG) continue
                when (xml.name) {
                    "input-method" -> assertEquals(
                        "org.osiris.android.keyboard.ime.KeyboardSettingsBridgeActivity",
                        xml.getAttributeValue(android, "settingsActivity"),
                    )
                    "subtype" -> {
                        assertTrue(xml.getAttributeBooleanValue(android, "isAsciiCapable", false))
                        locales.add(requireNotNull(xml.getAttributeValue(android, "imeSubtypeLocale")))
                    }
                }
            }
        }
        assertTrue(locales.containsAll(listOf("en_US", "es_ES", "fr_FR", "de_DE")))
    }

    @Test
    fun realAndroidBaseInputConnectionPreservesLiteralsComposingAndPasswordIsolation() {
        val context = ApplicationProvider.getApplicationContext<Context>()
        val targetView = View(context)
        val editable = SpannableStringBuilder()
        Selection.setSelection(editable, 0)

        val realIc = object : BaseInputConnection(targetView, true) {
            override fun getEditable(): SpannableStringBuilder = editable
        }
        val adapter = AndroidInputConnectionAdapter { realIc }
        val session = ImeCompositionSession(hostConnection = adapter)

        // 1. Consumer composing -> accepted prediction on real Android Editable
        session.handleConsumerCharacterKey("q")
        session.handleConsumerCharacterKey("u")
        assertEquals("qu", editable.toString())
        val preds = session.currentPredictions()
        assertTrue(preds.contains("quantum"))
        session.acceptPrediction("quantum")
        assertEquals("quantum ", editable.toString())

        // 2. DNA-Lang literal identifier insertion with zero mutation on Android ART
        session.selectDeck(DeckId.DNALANG)
        session.handleDeckKey(DeckKeySpec.LiteralToken("dna::}{::lang"))
        session.commitLiteralToken(" \$OSIRIS_HOME |ψ⟩")
        assertEquals("quantum dna::}{::lang \$OSIRIS_HOME |ψ⟩", editable.toString())
        assertTrue(session.telemetryEvents.isEmpty())

        // 3. Password EditorInfo disables internal mirror capture and predictions
        val pwdMeta = EditorFieldMetadata(
            hostPackageName = "com.android.settings",
            inputTypeFlags = EditorInfo.TYPE_CLASS_TEXT or EditorInfo.TYPE_TEXT_VARIATION_PASSWORD,
            isPasswordOrPinVariation = true
        )
        val assessment = session.onStartInputField(pwdMeta)
        assertTrue(assessment.isRedactedSensitiveField)
        assertFalse(assessment.predictionsEnabled)
        session.commitLiteralToken("VaultPin99!")
        assertEquals("", session.getCurrentText())
        assertTrue(editable.toString().endsWith("VaultPin99!"))
    }

    @Test
    fun liveHardwareDisplayMetricsAndProotProbeRunCleanlyOnPhysicalDevice() {
        val context = ApplicationProvider.getApplicationContext<Context>()
        val dm = context.resources.displayMetrics
        val wDp = (dm.widthPixels / dm.density).toInt()
        val hDp = (dm.heightPixels / dm.density).toInt()
        val geom = FoldAdaptiveLayoutEngine.computeGeometry(
            FoldDisplayContext(widthDp = wDp, heightDp = hDp, densityDpi = dm.densityDpi)
        )
        assertTrue(geom.containerWidthDp > 0)
        assertTrue(geom.keyRowHeightDp in 36..60)

        // The standalone keyboard package must not carry the app process-bridge surface.
        // Assembled at runtime so this test class never embeds the descriptor it forbids.
        val forbidden = listOf("org", "osiris", "android", "bridge", "proot")
            .joinToString(".") + "." + "ProotSandboxProbe"
        val leaked = try {
            Class.forName(forbidden)
            true
        } catch (e: ClassNotFoundException) {
            false
        }
        assertFalse("keyboard APK must not ship process-bridge classes", leaked)
    }

    @Test
    fun v3Fold8SettingsWindowingBottomNavClearanceAndSmartContextRunOnDevice() {
        val context = ApplicationProvider.getApplicationContext<Context>()
        // Verify One UI 9 52dp bottom system-bar spacer floor & unfolded / bubble posture modes on Fold 8 metrics
        val dm = context.resources.displayMetrics
        val minExpectedPx = (52f * dm.density).roundToInt()
        val dockedReservePx = ImeWindowModeController.computeBottomSystemBarReservePx(
            isFloatingMode = false,
            reportedSystemBottomInsetPx = 0,
            navigationMode = 2,
            oneUiKeyboardBarVisible = true,
            density = dm.density
        )
        assertTrue("Expected >= $minExpectedPx px One UI 9 bottom spacer, got $dockedReservePx", dockedReservePx >= minExpectedPx)
        assertEquals(
            0,
            ImeWindowModeController.computeBottomSystemBarReservePx(
                isFloatingMode = true,
                reportedSystemBottomInsetPx = dockedReservePx,
                navigationMode = 2,
                oneUiKeyboardBarVisible = true,
                density = dm.density
            )
        )

        val windowCtrl = ImeWindowModeController()
        windowCtrl.onPostureSignalChanged(
            CompositePostureSignal(smallestScreenWidthDp = 821, screenWidthDp = 968, screenHeightDp = 821)
        )
        assertEquals(ImeWindowMode.DOCKED_SPLIT, windowCtrl.state.value.activeMode)
        assertEquals(80, windowCtrl.state.value.splitGutterDp)

        // Android 17 App Bubble narrow pane (< 600dp) safely falls back to compact standard layout
        windowCtrl.onPostureSignalChanged(
            CompositePostureSignal(
                smallestScreenWidthDp = 821,
                screenWidthDp = 412,
                screenHeightDp = 520,
                isBubbleOrMultiWindow = true,
                hasWindowFocus = false
            )
        )
        assertEquals(ImeWindowMode.DOCKED_STANDARD, windowCtrl.state.value.activeMode)

        // Smart Context Resolver + Smart Boundary Padding + Zeroized Undo on real Android BaseInputConnection
        val targetView = View(context)
        val editable = SpannableStringBuilder()
        Selection.setSelection(editable, 0)
        val realIc = object : BaseInputConnection(targetView, true) {
            override fun getEditable(): SpannableStringBuilder = editable
            override fun getExtractedText(request: ExtractedTextRequest?, flags: Int): ExtractedText {
                return ExtractedText().apply {
                    text = editable.toString()
                    selectionStart = Selection.getSelectionStart(editable).coerceAtLeast(0)
                    selectionEnd = Selection.getSelectionEnd(editable).coerceAtLeast(0)
                }
            }
        }
        val editorInfo = EditorInfo().apply {
            packageName = context.packageName
            inputType = EditorInfo.TYPE_CLASS_TEXT or EditorInfo.TYPE_TEXT_FLAG_MULTI_LINE
        }
        val resolver = EditorContextResolver()

        // 1. Blank editor -> PROMPT_TO_DRAFT
        assertEquals(ContextScope.PROMPT_TO_DRAFT, resolver.resolve(realIc, editorInfo).activeScope)

        // 2. Single-word highlight ("You") inside multi-word draft -> FULL_FIELD default (prevents `/enhance You`)
        editable.replace(0, editable.length, "You are testing NEXUS v3 on Samsung Galaxy Z Fold 8")
        Selection.setSelection(editable, 0, 3)
        val singleWordCtx = resolver.resolve(realIc, editorInfo)
        assertEquals(ContextScope.FULL_FIELD, singleWordCtx.activeScope)
        assertTrue(singleWordCtx.canToggleSelectionVsFull)

        // 3. Smart boundary padding prevents "osiris-androidRun" concatenation & supports 1-tap Undo
        editable.replace(0, editable.length, "osiris-android")
        Selection.setSelection(editable, editable.length)
        assertTrue(
            resolver.commitReviewedPrompt(
                ic = realIc,
                editorInfo = editorInfo,
                reviewedText = "Run tests",
                appliedScope = ContextScope.PROMPT_TO_DRAFT,
                smartBoundaryPadding = true
            )
        )
        assertEquals("osiris-android Run tests", editable.toString())

        val port = AndroidEditorBufferPort(realIc)
        assertTrue(resolver.undo(port, SovereignTextGuard.evaluatePrivacy(editorInfo).bypass))
        assertEquals("osiris-android", editable.toString())
        resolver.zeroizeSession()
    }
}
