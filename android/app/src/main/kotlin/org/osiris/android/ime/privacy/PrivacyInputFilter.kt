package org.osiris.android.ime.privacy

import android.content.Context
import android.content.pm.PackageManager
import android.os.Build
import android.text.InputType
import android.view.WindowManager
import android.view.inputmethod.EditorInfo
import java.security.MessageDigest

enum class SurfaceTrust {
    SOVEREIGN_LOCAL,
    SOVEREIGN_LOCAL_TERMINAL,
    STANDARD_APP,
    SENSITIVE_BYPASS
}

enum class BypassReason {
    NONE,
    MANUAL_OPERATOR_MASK,
    MISSING_EDITOR_INFO,
    UNTRUSTED_ZERO_INPUT_TYPE,
    TEXT_PASSWORD_VARIATION,
    NUMBER_PASSWORD_VARIATION,
    NO_PERSONALIZED_LEARNING_FLAG,
    SENSITIVE_AUTOFILL_HINT,
    SENSITIVE_FIELD_HINT,
    HOST_WINDOW_FLAG_SECURE
}

data class PrivacyDecision(
    val bypass: Boolean,
    val surfaceTrust: SurfaceTrust,
    val reason: BypassReason,
    val targetPackage: String,
    val disableComposingBuffer: Boolean,
    val aiAndLoopbackAllowed: Boolean,
    val settingsAndLayoutControlsAllowed: Boolean = true
)

data class HostVerificationSnapshot(
    val packageName: String,
    val installed: Boolean,
    val certSha256Hex: String?,
    val trustedSovereignHost: Boolean
)

class SovereignHostVerifier(
    private val context: Context,
    private val additionalPinnedCertDigests: Set<String> = emptySet()
) {
    /**
     * Certificate digests the operator pinned on this device in IME settings
     * (for example a self-built Termux). Updated from preferences.
     */
    @Volatile
    var operatorPinnedCertDigests: Set<String> = emptySet()

    companion object {
        const val OSIRIS_BRIDGE_CERT_SHA256 =
            "94b33f7cb98c709205b4ae5a86a7bf8d10e09f57377f528e40efadf1a8152f5a"
        const val TERMUX_FDROID_CERT_SHA256 =
            "228fb2cfe90831c149943adeaf61e6e138b8ac7a66a54f260f5b6b2b097c9f08"

        val SOVEREIGN_TERMINAL_PACKAGES = setOf(
            "com.termux",
            "org.osiris.android",
            "org.osiris.android.nexus",
            "com.osiris.edge.bridge"
        )

        /**
         * Accepts "ab12…" or apksigner/keytool style "AB:12:…" and returns 64
         * lowercase hex characters, or null when it is not a SHA-256 digest.
         */
        fun normalizeCertDigest(raw: String?): String? {
            val hex = raw?.replace(Regex("[\\s:]"), "")?.lowercase() ?: return null
            return if (hex.length == 64 && hex.all { it in '0'..'9' || it in 'a'..'f' }) hex else null
        }

        /**
         * Pure trust rule: the package must be a sovereign terminal package AND
         * its signing certificate must be one of [trustedCerts]. There is no
         * fallback for an unknown certificate, so a look-alike "com.termux"
         * signed by anyone else is a standard app.
         */
        fun isTrustedHost(packageName: String, certHex: String?, trustedCerts: Set<String>): Boolean {
            val cert = normalizeCertDigest(certHex) ?: return false
            return packageName in SOVEREIGN_TERMINAL_PACKAGES && cert in trustedCerts
        }
    }

    fun inspectHost(packageName: String): HostVerificationSnapshot {
        if (packageName.isBlank()) {
            return HostVerificationSnapshot(packageName, false, null, false)
        }
        val certHex = getPackageCertSha256(packageName)
            ?: return HostVerificationSnapshot(packageName, false, null, false)

        val selfCertHex = getPackageCertSha256(context.packageName)
        val trustedCerts = buildSet {
            add(OSIRIS_BRIDGE_CERT_SHA256)
            add(TERMUX_FDROID_CERT_SHA256)
            if (selfCertHex != null) add(selfCertHex)
            additionalPinnedCertDigests.mapNotNullTo(this) { normalizeCertDigest(it) }
            operatorPinnedCertDigests.mapNotNullTo(this) { normalizeCertDigest(it) }
        }

        val isTrusted = isTrustedHost(packageName, certHex, trustedCerts)

        return HostVerificationSnapshot(
            packageName = packageName,
            installed = true,
            certSha256Hex = certHex,
            trustedSovereignHost = isTrusted
        )
    }

    fun getPackageCertSha256(packageName: String): String? {
        return try {
            val pm = context.packageManager
            val pkgInfo = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                pm.getPackageInfo(
                    packageName,
                    PackageManager.PackageInfoFlags.of(
                        PackageManager.GET_SIGNING_CERTIFICATES.toLong()
                    )
                )
            } else {
                @Suppress("DEPRECATION")
                pm.getPackageInfo(packageName, PackageManager.GET_SIGNING_CERTIFICATES)
            }
            val signingInfo = pkgInfo.signingInfo ?: return null
            val signatures = if (signingInfo.hasMultipleSigners()) {
                signingInfo.apkContentsSigners
            } else {
                signingInfo.signingCertificateHistory
            }
            val firstCert = signatures?.firstOrNull()?.toByteArray() ?: return null
            MessageDigest.getInstance("SHA-256")
                .digest(firstCert)
                .joinToString("") { "%02x".format(it) }
        } catch (_: Exception) {
            null
        }
    }
}

object PrivacyInputFilter {

    private const val IME_FLAG_NO_PERSONALIZED_LEARNING = 0x01000000

    private val TEXT_PASSWORD_VARIATIONS = setOf(
        InputType.TYPE_TEXT_VARIATION_PASSWORD,
        InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD,
        InputType.TYPE_TEXT_VARIATION_WEB_PASSWORD
    )

    private val SENSITIVE_AUTOFILL_HINTS = setOf(
        "password",
        "newpassword",
        "currentpassword",
        "smsotpcode",
        "emailotpcode",
        "2faappotpcode",
        "onetimecode",
        "creditcardnumber",
        "creditcardsecuritycode",
        "creditcardexpirationdate"
    )

    /**
     * Field labels that mark a secret even when the app did not use a password
     * input type (common for OTP, PIN and card fields). Matched against the
     * editor's hint text, field name and label after splitting snake_case,
     * kebab-case and camelCase into words.
     */
    private val SENSITIVE_FIELD_HINT = Regex(
        "\\b(pass ?word|passcode|passphrase|pin|otp|one ?time|verification code|security code|" +
            "auth(entication)? code|2fa|mfa|cvv|cvc|card number|ssn|social security)\\b"
    )

    /** Splits identifiers like "otpInput" / "et_pin" into words and lowercases them. */
    internal fun normalizeFieldHint(raw: String): String =
        raw.replace(Regex("([a-z])([A-Z])"), "$1 $2")
            .replace(Regex("[_\\-.:/]+"), " ")
            .replace(Regex("\\s+"), " ")
            .trim()
            .lowercase()

    fun isSensitiveFieldHint(raw: String?): Boolean =
        !raw.isNullOrBlank() && SENSITIVE_FIELD_HINT.containsMatchIn(normalizeFieldHint(raw))

    data class PolicyOptions(
        val allowVerifiedTermuxRawInput: Boolean = true,
        val allowTermuxNoPersonalizedFlag: Boolean = true,
        val forceManualBypassMask: Boolean = false
    )

    fun evaluateRaw(
        hasEditorInfo: Boolean,
        packageName: String?,
        inputType: Int,
        imeOptions: Int,
        autofillHints: Array<String>? = null,
        hostWindowFlags: Int = 0,
        isVerifiedSovereignTerminalHost: Boolean = false,
        policy: PolicyOptions = PolicyOptions(),
        fieldHints: List<String?> = emptyList()
    ): PrivacyDecision {
        val pkg = packageName?.trim().orEmpty()

        if (policy.forceManualBypassMask) {
            return bypassDecision(pkg, BypassReason.MANUAL_OPERATOR_MASK)
        }
        if (!hasEditorInfo) {
            return bypassDecision(pkg, BypassReason.MISSING_EDITOR_INFO)
        }
        if ((hostWindowFlags and WindowManager.LayoutParams.FLAG_SECURE) != 0) {
            return bypassDecision(pkg, BypassReason.HOST_WINDOW_FLAG_SECURE)
        }
        if (autofillHints != null && autofillHints.any { hint ->
                hint.trim().lowercase() in SENSITIVE_AUTOFILL_HINTS
            }
        ) {
            return bypassDecision(pkg, BypassReason.SENSITIVE_AUTOFILL_HINT)
        }
        if (fieldHints.any { isSensitiveFieldHint(it) }) {
            return bypassDecision(pkg, BypassReason.SENSITIVE_FIELD_HINT)
        }

        val cls = inputType and InputType.TYPE_MASK_CLASS
        val variation = inputType and InputType.TYPE_MASK_VARIATION

        if (cls == InputType.TYPE_CLASS_TEXT && variation in TEXT_PASSWORD_VARIATIONS) {
            return bypassDecision(pkg, BypassReason.TEXT_PASSWORD_VARIATION)
        }
        if (cls == InputType.TYPE_CLASS_NUMBER &&
            variation == InputType.TYPE_NUMBER_VARIATION_PASSWORD
        ) {
            return bypassDecision(pkg, BypassReason.NUMBER_PASSWORD_VARIATION)
        }

        val isAllowedTermuxRaw = isVerifiedSovereignTerminalHost &&
            policy.allowVerifiedTermuxRawInput

        val hasNoPersonalizedFlag = (imeOptions and IME_FLAG_NO_PERSONALIZED_LEARNING) != 0
        if (hasNoPersonalizedFlag && !(isAllowedTermuxRaw && policy.allowTermuxNoPersonalizedFlag)) {
            return bypassDecision(pkg, BypassReason.NO_PERSONALIZED_LEARNING_FLAG)
        }

        if (inputType == InputType.TYPE_NULL) {
            return if (isAllowedTermuxRaw) {
                PrivacyDecision(
                    bypass = false,
                    surfaceTrust = SurfaceTrust.SOVEREIGN_LOCAL_TERMINAL,
                    reason = BypassReason.NONE,
                    targetPackage = pkg,
                    disableComposingBuffer = true,
                    aiAndLoopbackAllowed = true,
                    settingsAndLayoutControlsAllowed = true
                )
            } else {
                bypassDecision(pkg, BypassReason.UNTRUSTED_ZERO_INPUT_TYPE)
            }
        }

        val trust = if (isVerifiedSovereignTerminalHost) {
            SurfaceTrust.SOVEREIGN_LOCAL
        } else {
            SurfaceTrust.STANDARD_APP
        }
        return PrivacyDecision(
            bypass = false,
            surfaceTrust = trust,
            reason = BypassReason.NONE,
            targetPackage = pkg,
            disableComposingBuffer = false,
            aiAndLoopbackAllowed = true,
            settingsAndLayoutControlsAllowed = true
        )
    }

    fun evaluateEditorInfo(
        editorInfo: EditorInfo?,
        hostVerifier: SovereignHostVerifier,
        policy: PolicyOptions,
        hostWindowFlags: Int = 0,
        autofillHints: Array<String>? = null
    ): PrivacyDecision {
        if (editorInfo == null) {
            return bypassDecision("", BypassReason.MISSING_EDITOR_INFO)
        }
        val pkg = editorInfo.packageName.orEmpty()
        val hostSnapshot = hostVerifier.inspectHost(pkg)
        return evaluateRaw(
            hasEditorInfo = true,
            packageName = pkg,
            inputType = editorInfo.inputType,
            imeOptions = editorInfo.imeOptions,
            autofillHints = autofillHints,
            hostWindowFlags = hostWindowFlags,
            isVerifiedSovereignTerminalHost = hostSnapshot.trustedSovereignHost,
            policy = policy,
            fieldHints = listOf(
                editorInfo.hintText?.toString(),
                editorInfo.fieldName,
                editorInfo.label?.toString()
            )
        )
    }

    /**
     * The keyboard's own window is made FLAG_SECURE whenever input is in
     * sensitive bypass (password, OTP, PIN, card, manual shield, unknown
     * editor), so the keys typed there do not appear in screen captures.
     */
    fun keyboardWindowShouldBeSecure(decision: PrivacyDecision): Boolean = decision.bypass

    private fun bypassDecision(pkg: String, reason: BypassReason) = PrivacyDecision(
        bypass = true,
        surfaceTrust = SurfaceTrust.SENSITIVE_BYPASS,
        reason = reason,
        targetPackage = pkg,
        disableComposingBuffer = true,
        aiAndLoopbackAllowed = false,
        settingsAndLayoutControlsAllowed = true
    )
}
