package org.osiris.android.keyboard

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.osiris.android.keyboard.ime.ImeCompositionSession
import org.osiris.android.keyboard.privacy.EditorFieldMetadata
import org.osiris.android.keyboard.privacy.PrivacyInputFilter

class Ha10PrivacyHardeningTest {

    @Test
    fun `HA-10 null EditorFieldMetadata and TYPE_NULL inputTypeFlags 0 fail closed`() {
        val (nullBypass, nullReason) = PrivacyInputFilter.mustBypassCapture(null)
        assertTrue(nullBypass)
        assertEquals("no_editor_info", nullReason)

        assertTrue(PrivacyInputFilter.isSensitiveInputType(0))

        val typeNullMeta = EditorFieldMetadata(
            hostPackageName = "com.unknown.rawterminal",
            inputTypeFlags = 0,
            isPasswordOrPinVariation = false,
        )
        val (zeroBypass, zeroReason) = PrivacyInputFilter.mustBypassCapture(typeNullMeta)
        assertTrue(zeroBypass)
        assertEquals("type_null_untyped_fail_closed", zeroReason)

        val session = ImeCompositionSession()
        val assessment = session.onStartInputField(typeNullMeta)
        assertTrue(assessment.isRedactedSensitiveField)
        assertFalse(assessment.predictionsEnabled)
        assertFalse(assessment.telemetryLoggingEnabled)
        assertFalse(assessment.osirisIntentConversionAllowed)
        assertTrue(assessment.crossAppExfiltrationBlocked)
    }

    @Test
    fun `HA-10 org_horus_app is recognized as a trusted workstation host while third-party hosts stay isolated`() {
        val horusMeta = EditorFieldMetadata(
            hostPackageName = "org.horus.app",
            inputTypeFlags = PrivacyInputFilter.TYPE_CLASS_TEXT,
            isPasswordOrPinVariation = false,
        )
        val horusAssessment = PrivacyInputFilter.evaluateField(horusMeta)
        assertFalse(horusAssessment.isRedactedSensitiveField)
        assertFalse(horusAssessment.crossAppExfiltrationBlocked)

        val foreignMeta = EditorFieldMetadata(
            hostPackageName = "com.external.messaging",
            inputTypeFlags = PrivacyInputFilter.TYPE_CLASS_TEXT,
            isPasswordOrPinVariation = false,
        )
        val foreignAssessment = PrivacyInputFilter.evaluateField(foreignMeta)
        assertFalse(foreignAssessment.isRedactedSensitiveField)
        assertTrue(foreignAssessment.crossAppExfiltrationBlocked)
    }
}
