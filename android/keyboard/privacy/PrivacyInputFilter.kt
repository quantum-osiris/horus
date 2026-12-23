package org.osiris.android.keyboard.privacy

import kotlinx.serialization.Serializable
import org.osiris.android.sdk.OsirisContractException
import org.osiris.android.sdk.OsirisErrorCode

@Serializable
data class EditorFieldMetadata(
    val hostPackageName: String,
    val inputTypeFlags: Int,
    val isPasswordOrPinVariation: Boolean,
    val isNoPersonalizedLearning: Boolean = false,
    val imeOptionsFlags: Int = 0,
    val autofillHints: Set<String> = emptySet(),
    val windowFlags: Int = 0
)

@Serializable
data class PrivacyAssessment(
    val isRedactedSensitiveField: Boolean,
    val predictionsEnabled: Boolean,
    val telemetryLoggingEnabled: Boolean,
    val osirisIntentConversionAllowed: Boolean,
    val crossAppExfiltrationBlocked: Boolean,
    val bypassReason: String = "capture_allowed"
)

/**
 * Privacy Input Filter (AT-IME-02, AT-IME-03, Section 6.3).
 * Enforces zero keystroke logging and zero intent conversion on password/PIN fields,
 * and strictly blocks background exfiltration of non-OSIRIS host application text.
 */
object PrivacyInputFilter {

    // Android InputType password variation bitmasks (matching android.text.InputType)
    const val TYPE_MASK_CLASS = 0x0000000f
    const val TYPE_CLASS_TEXT = 0x00000001
    const val TYPE_CLASS_NUMBER = 0x00000002
    const val TYPE_MASK_VARIATION = 0x00000ff0
    const val TYPE_TEXT_VARIATION_PASSWORD = 0x00000080
    const val TYPE_TEXT_VARIATION_VISIBLE_PASSWORD = 0x00000090
    const val TYPE_TEXT_VARIATION_WEB_PASSWORD = 0x000000e0
    const val TYPE_NUMBER_VARIATION_PASSWORD = 0x00000010
    const val IME_FLAG_NO_PERSONALIZED_LEARNING = 0x01000000
    const val FLAG_SECURE = 0x00002000

    val SENSITIVE_AUTOFILL_HINTS: Set<String> = setOf(
        "password",
        "newPassword",
        "smsOTPCode",
        "emailOTPCode",
        "2faAppOTPCode",
        "creditCardNumber",
        "creditCardSecurityCode"
    )

    private val trustedOsirisPackages = setOf(
        "org.horus.app",
        "org.osiris.android",
        "org.osiris.android.app"
    )

    fun isSensitiveInputType(inputType: Int): Boolean {
        if (inputType == 0) return true
        val clazz = inputType and TYPE_MASK_CLASS
        val variation = inputType and TYPE_MASK_VARIATION
        if (clazz == TYPE_CLASS_TEXT) {
            if (variation == TYPE_TEXT_VARIATION_PASSWORD ||
                variation == TYPE_TEXT_VARIATION_VISIBLE_PASSWORD ||
                variation == TYPE_TEXT_VARIATION_WEB_PASSWORD
            ) {
                return true
            }
        }
        if (clazz == TYPE_CLASS_NUMBER && variation == TYPE_NUMBER_VARIATION_PASSWORD) {
            return true
        }
        return false
    }

    /**
     * Spec A.1 bypass predicate ported from `ime_privacy.py`: returns `(mustBypass, reason)`.
     */
    fun mustBypassCapture(metadata: EditorFieldMetadata?): Pair<Boolean, String> {
        if (metadata == null) return true to "no_editor_info"
        if (metadata.inputTypeFlags == 0) return true to "type_null_untyped_fail_closed"
        val clazz = metadata.inputTypeFlags and TYPE_MASK_CLASS
        val variation = metadata.inputTypeFlags and TYPE_MASK_VARIATION
        if (clazz == TYPE_CLASS_TEXT && (
                variation == TYPE_TEXT_VARIATION_PASSWORD ||
                    variation == TYPE_TEXT_VARIATION_VISIBLE_PASSWORD ||
                    variation == TYPE_TEXT_VARIATION_WEB_PASSWORD
                )
        ) {
            return true to "text_password_variation"
        }
        if (clazz == TYPE_CLASS_NUMBER && variation == TYPE_NUMBER_VARIATION_PASSWORD) {
            return true to "number_password_variation"
        }
        if (metadata.isPasswordOrPinVariation) {
            return true to "password_or_pin_flag"
        }
        if (metadata.isNoPersonalizedLearning || (metadata.imeOptionsFlags and IME_FLAG_NO_PERSONALIZED_LEARNING) != 0) {
            return true to "no_personalized_learning"
        }
        if (metadata.autofillHints.any { it in SENSITIVE_AUTOFILL_HINTS }) {
            return true to "sensitive_autofill_hint"
        }
        // NOTE: Android InputMethodService (EditorInfo) does NOT receive a foreign host window's
        // WindowManager.LayoutParams.FLAG_SECURE bit from the OS. `windowFlags` is only populated
        // when an in-process OSIRIS Activity explicitly passes its own Window.attributes.flags.
        if ((metadata.windowFlags and FLAG_SECURE) != 0) {
            return true to "in_process_window_flag_secure"
        }
        return false to "capture_allowed"
    }

    fun evaluateField(metadata: EditorFieldMetadata): PrivacyAssessment {
        val (bypass, reason) = mustBypassCapture(metadata)
        val isTrustedHost = metadata.hostPackageName in trustedOsirisPackages
        return if (bypass) {
            PrivacyAssessment(
                isRedactedSensitiveField = true,
                predictionsEnabled = false,
                telemetryLoggingEnabled = false,
                osirisIntentConversionAllowed = false,
                crossAppExfiltrationBlocked = true,
                bypassReason = reason
            )
        } else {
            PrivacyAssessment(
                isRedactedSensitiveField = false,
                predictionsEnabled = !metadata.isNoPersonalizedLearning,
                telemetryLoggingEnabled = false, // Never log raw keystrokes to disk
                osirisIntentConversionAllowed = true, // Only when user explicitly taps "Send to OSIRIS"
                crossAppExfiltrationBlocked = !isTrustedHost,
                bypassReason = reason
            )
        }
    }

    fun assertIntentConversionPermitted(
        metadata: EditorFieldMetadata,
        explicitUserActionTriggered: Boolean
    ) {
        val assessment = evaluateField(metadata)
        if (assessment.isRedactedSensitiveField || !assessment.osirisIntentConversionAllowed) {
            throw OsirisContractException(
                OsirisErrorCode.ERR_PRIVACY_REDACTED_FIELD,
                "Cannot convert or log text from password/PIN/sensitive input field"
            )
        }
        if (!explicitUserActionTriggered) {
            throw OsirisContractException(
                OsirisErrorCode.ERR_PRIVACY_REDACTED_FIELD,
                "Cross-app text capture blocked: explicit user tap on 'Convert to OSIRIS Intent' required (AT-IME-03)"
            )
        }
    }
}
