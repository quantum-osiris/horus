package org.osiris.android.governance

import kotlinx.serialization.Serializable
import org.osiris.android.sdk.CapabilityCryptoSigner
import org.osiris.android.sdk.CapabilityGrant
import org.osiris.android.sdk.OsirisContractException
import org.osiris.android.sdk.OsirisErrorCode

@Serializable
enum class ProvenanceClass {
    SIMULATED,
    DRY_RUN,
    LOCAL_MEASURED,
    HARDWARE_ATTESTED
}

@Serializable
data class FirewallVerdict(
    val firewallId: String,
    val passed: Boolean,
    val violations: List<String>
)

/**
 * SYS-024 Claims Firewall: blocks refuted historical constants/artifacts from being asserted
 * as verified physical constants or design thresholds, and prevents SIMULATED/DRY_RUN outputs
 * from claiming HARDWARE_ATTESTED provenance.
 */
object ClaimsFirewallSys024 {

    private val REFUTED_CLAIM_PATTERNS: List<Pair<Regex, String>> = listOf(
        Regex("""(?i)\btheta[_\s-]*lock\s*[:=]\s*51\.843""") to "Refuted artifact theta_lock=51.843 deg (SYS-024)",
        Regex("""\b51\.843\s*(?:deg|°)\b""") to "Refuted phase-lock angle 51.843 deg (SYS-024)",
        Regex("""(?i)\bf[_\s-]*max\s*[:=]\s*0\.97871\b""") to "Refuted fidelity ceiling F_max=0.97871 (SYS-024)",
        Regex("""(?i)(?:\bphi\b|Φ)\s*[:=]\s*0\.7734\b""") to "Refuted CCCE metric Phi=0.7734 (SYS-024)",
        Regex("""(?i)(?:\btau[_\s-]*0\b|τ₀)\s*(?:[:=≈~])\s*46\s*(?:us|μs|microseconds)\b""") to "Refuted coherence constant tau_0=46us (SYS-024)",
        Regex("""(?i)\bchi[_\s-]*pc\b""") to "Refuted phase-conjugate coupling chi_pc (SYS-024)",
        Regex("""(?i)\blambda[_\s-]*phi(?:[_\s-]*kg)?\s*[:=]\s*2\.176435e-8\b""") to "Unverified constant lambda_phi=2.176435e-8 (SYS-024)"
    )

    private val SIMULATED_BACKEND_MARKERS: List<String> = listOf(
        "h2-1sc",
        "quantinuumapioffline",
        "statevector",
        "qiskit-aer",
        "simulated",
        "dry_run"
    )

    fun evaluate(
        content: String,
        declaredProvenance: ProvenanceClass,
        backendIdentifier: String = "",
        claimsHardwareTrue: Boolean = false
    ): FirewallVerdict {
        val violations = mutableListOf<String>()

        for ((pattern, reason) in REFUTED_CLAIM_PATTERNS) {
            if (pattern.containsMatchIn(content)) {
                violations.add(reason)
            }
        }

        val backendLower = backendIdentifier.lowercase()
        val isSimulatedBackend = SIMULATED_BACKEND_MARKERS.any { backendLower.contains(it) }
        if (claimsHardwareTrue && (declaredProvenance != ProvenanceClass.HARDWARE_ATTESTED || isSimulatedBackend)) {
            violations.add(
                "Provenance substitution violation: hardware=true asserted for provenance=$declaredProvenance backend='$backendIdentifier' (SYS-024)"
            )
        }
        if (declaredProvenance == ProvenanceClass.HARDWARE_ATTESTED && isSimulatedBackend) {
            violations.add(
                "Simulator/syntax-checker backend '$backendIdentifier' cannot emit HARDWARE_ATTESTED (SYS-024)"
            )
        }

        return FirewallVerdict(
            firewallId = "SYS-024",
            passed = violations.isEmpty(),
            violations = violations
        )
    }

    fun requireClean(
        content: String,
        declaredProvenance: ProvenanceClass = ProvenanceClass.SIMULATED,
        backendIdentifier: String = "",
        claimsHardwareTrue: Boolean = false
    ) {
        val verdict = evaluate(content, declaredProvenance, backendIdentifier, claimsHardwareTrue)
        if (!verdict.passed) {
            throw OsirisContractException(
                OsirisErrorCode.ERR_PROMOTION_BLOCKED,
                verdict.violations.joinToString("; ")
            )
        }
    }
}

/**
 * SYS-025 AST & Command Payload Firewall: rejects dynamic execution primitives, shell chaining
 * in structured dispatches, secret-path reads/writes, and stub/placeholder code bodies.
 */
object AstFirewallSys025 {

    private val FORBIDDEN_EXEC_REGEXES: List<Pair<Regex, String>> = listOf(
        Regex("""(?<![A-Za-z0-9_])exec\s*\(""") to "Dynamic exec() forbidden (SYS-025)",
        Regex("""(?<![A-Za-z0-9_])eval\s*\(""") to "Dynamic eval() forbidden (SYS-025)",
        Regex("""(?<![A-Za-z0-9_])compile\s*\(""") to "Dynamic compile() forbidden (SYS-025)",
        Regex("""__import__\s*\(""") to "Dynamic __import__() forbidden (SYS-025)",
        Regex("""\bos\.(?:system|popen)\s*\(""") to "Shell spawn os.system/popen forbidden (SYS-025)",
        Regex("""\bRuntime\.getRuntime\(\)\.exec\b""") to "Unconfined Runtime.exec forbidden (SYS-025)",
        Regex("""\bctypes\.(?:CDLL|WinDLL|pydll)\b""") to "Foreign library loader ctypes forbidden (SYS-025)"
    )

    private val SHELL_CHAIN_TOKENS: List<String> = listOf(
        "&&", "||", ";", "|", "`", "$(", "\n", "\r"
    )

    private val SECRET_PATH_REGEXES: List<Regex> = listOf(
        Regex("""(?:^|[/\\])\.env(?:\.[A-Za-z0-9_.-]+)?$""", RegexOption.IGNORE_CASE),
        Regex("""(?:^|[/\\])apikey[A-Za-z0-9_.-]*\.json$""", RegexOption.IGNORE_CASE),
        Regex("""\.(?:pem|key|jks|keystore|p12|pfx|age)$""", RegexOption.IGNORE_CASE),
        Regex("""(?:^|[/\\])id_(?:rsa|ed25519|ecdsa)[A-Za-z0-9_.-]*$""", RegexOption.IGNORE_CASE),
        Regex("""(?:^|[/\\])\.(?:netrc|git-credentials|bash_history|zsh_history)$""", RegexOption.IGNORE_CASE),
        Regex("""(?:^|[/\\])(?:vault|secrets|keyrings)(?:[/\\]|$)""", RegexOption.IGNORE_CASE)
    )

    private val STUB_BODY_REGEXES: List<Pair<Regex, String>> = listOf(
        Regex("""\bNotImplementedError\b""") to "NotImplementedError stub forbidden in verified code (SYS-025)",
        Regex("""\bTODO\s*\(""") to "Kotlin TODO() placeholder forbidden in verified code (SYS-025)",
        Regex("""(?m)^\s*def\s+\w+\s*\([^)]*\)\s*(?:->[^:]+)?:\s*\n\s+(?:pass|\.\.\.)\s*$""") to "Python pass/... stub function forbidden (SYS-025)"
    )

    fun evaluateCodePayload(sourceCode: String, enforceZeroStubs: Boolean = true): FirewallVerdict {
        val violations = mutableListOf<String>()
        for ((rx, msg) in FORBIDDEN_EXEC_REGEXES) {
            if (rx.containsMatchIn(sourceCode)) {
                violations.add(msg)
            }
        }
        if (enforceZeroStubs) {
            for ((rx, msg) in STUB_BODY_REGEXES) {
                if (rx.containsMatchIn(sourceCode)) {
                    violations.add(msg)
                }
            }
        }
        return FirewallVerdict(
            firewallId = "SYS-025",
            passed = violations.isEmpty(),
            violations = violations
        )
    }

    fun evaluateCommandArgv(executable: String, argv: List<String>): FirewallVerdict {
        val violations = mutableListOf<String>()
        if (executable.isBlank() || SHELL_CHAIN_TOKENS.any { executable.contains(it) }) {
            violations.add("Invalid or shell-chained executable '$executable' (SYS-025)")
        }
        for (arg in argv) {
            for (tok in SHELL_CHAIN_TOKENS) {
                if (arg.contains(tok)) {
                    violations.add("Shell chaining/metacharacter '$tok' forbidden in argv token '$arg' (SYS-025)")
                }
            }
            if (isForbiddenSecretPath(arg)) {
                violations.add("Secret/credential path '$arg' denied by SafePathGuard (SYS-025)")
            }
        }
        return FirewallVerdict(
            firewallId = "SYS-025",
            passed = violations.isEmpty(),
            violations = violations
        )
    }

    fun isForbiddenSecretPath(pathCandidate: String): Boolean {
        val trimmed = pathCandidate.trim()
        if (trimmed.isEmpty()) return false
        return SECRET_PATH_REGEXES.any { it.containsMatchIn(trimmed) }
    }

    fun requireSafeCodePayload(sourceCode: String, enforceZeroStubs: Boolean = true) {
        val verdict = evaluateCodePayload(sourceCode, enforceZeroStubs)
        if (!verdict.passed) {
            throw OsirisContractException(
                OsirisErrorCode.ERR_UNSAFE_DNA_AST,
                verdict.violations.joinToString("; ")
            )
        }
    }
}

@Serializable
enum class GovernanceLayer {
    L0_SYNTAX_AND_SCHEMA,
    L1_PRIVACY_FIELD_ISOLATION,
    L2_LITERAL_IDENTIFIER_INTEGRITY,
    L3_CLAIMS_FIREWALL_SYS024,
    L4_AST_FIREWALL_SYS025,
    L5_INDEPENDENT_CRITIC,
    L6_CAPABILITY_GRANT,
    L7_SANDBOX_CONFINEMENT,
    L8_EVIDENCE_RECEIPT
}

@Serializable
data class GovernanceGateInput(
    val taskId: String,
    val rawPayload: String,
    val committedLiteralPreview: String,
    val isSensitiveField: Boolean,
    val explicitUserInitiated: Boolean,
    val proposedByModel: Boolean,
    val independentCriticApproved: Boolean,
    val sandboxReady: Boolean,
    val grant: CapabilityGrant?,
    val targetContext: ActionTargetContext,
    val provenanceClass: ProvenanceClass = ProvenanceClass.SIMULATED,
    val nowEpochMs: Long = System.currentTimeMillis()
)

@Serializable
data class GovernanceLadderResult(
    val authorized: Boolean,
    val passedLayers: List<GovernanceLayer>,
    val blockedAtLayer: GovernanceLayer?,
    val reason: String,
    val evaluationDigestSha256: String
)

/**
 * Deterministic L0-L8 Governance Pipeline.
 * Invariant: Model proposals NEVER self-authorize execution; deterministic code evaluates L0-L8.
 */
class GovernanceLadderL0ToL8(
    private val governanceEngine: CapabilityGovernanceEngine
) {
    fun evaluateAll(input: GovernanceGateInput): GovernanceLadderResult {
        val passed = mutableListOf<GovernanceLayer>()

        fun block(layer: GovernanceLayer, reason: String): GovernanceLadderResult {
            val digest = CapabilityCryptoSigner.sha256Hex("${input.taskId}|BLOCKED|$layer|$reason|${input.nowEpochMs}")
            return GovernanceLadderResult(
                authorized = false,
                passedLayers = passed.toList(),
                blockedAtLayer = layer,
                reason = reason,
                evaluationDigestSha256 = digest
            )
        }

        // L0: Non-empty taskId & payload schema
        if (input.taskId.isBlank() || input.rawPayload.isBlank()) {
            return block(GovernanceLayer.L0_SYNTAX_AND_SCHEMA, "Empty taskId or payload")
        }
        passed.add(GovernanceLayer.L0_SYNTAX_AND_SCHEMA)

        // L1: Privacy & explicit user action
        if (input.isSensitiveField || !input.explicitUserInitiated) {
            return block(
                GovernanceLayer.L1_PRIVACY_FIELD_ISOLATION,
                "Blocked sensitive field or non-user-initiated capture"
            )
        }
        passed.add(GovernanceLayer.L1_PRIVACY_FIELD_ISOLATION)

        // L2: Literal identifier integrity (exact byte match, zero silent interpolation/normalization)
        if (input.rawPayload != input.committedLiteralPreview) {
            return block(
                GovernanceLayer.L2_LITERAL_IDENTIFIER_INTEGRITY,
                "Payload mutated during preview/escaping (literal preservation invariant violated)"
            )
        }
        passed.add(GovernanceLayer.L2_LITERAL_IDENTIFIER_INTEGRITY)

        // L3: SYS-024 Claims Firewall
        val claimsVerdict = ClaimsFirewallSys024.evaluate(
            content = input.rawPayload,
            declaredProvenance = input.provenanceClass
        )
        if (!claimsVerdict.passed) {
            return block(GovernanceLayer.L3_CLAIMS_FIREWALL_SYS024, claimsVerdict.violations.joinToString("; "))
        }
        passed.add(GovernanceLayer.L3_CLAIMS_FIREWALL_SYS024)

        // L4: SYS-025 AST Firewall
        val astVerdict = AstFirewallSys025.evaluateCodePayload(input.rawPayload, enforceZeroStubs = false)
        if (!astVerdict.passed) {
            return block(GovernanceLayer.L4_AST_FIREWALL_SYS025, astVerdict.violations.joinToString("; "))
        }
        passed.add(GovernanceLayer.L4_AST_FIREWALL_SYS025)

        // L5: Model proposals require independent critic pass (models never self-authorize)
        if (input.proposedByModel && !input.independentCriticApproved) {
            return block(
                GovernanceLayer.L5_INDEPENDENT_CRITIC,
                "Model-proposed payload requires independent L5 critic verification"
            )
        }
        passed.add(GovernanceLayer.L5_INDEPENDENT_CRITIC)

        // L6: Cryptographic CapabilityGrant verification
        try {
            governanceEngine.authorizeAndConsumeGrant(
                grant = input.grant,
                context = input.targetContext,
                nowEpochMs = input.nowEpochMs
            )
        } catch (e: OsirisContractException) {
            return block(GovernanceLayer.L6_CAPABILITY_GRANT, "${e.errorCode}: ${e.message}")
        }
        passed.add(GovernanceLayer.L6_CAPABILITY_GRANT)

        // L7: Sandbox confinement readiness (never substitute unrestricted execution for failed sandbox)
        if (!input.sandboxReady) {
            return block(
                GovernanceLayer.L7_SANDBOX_CONFINEMENT,
                "Sandbox probe failed; refusing unrestricted execution fallback"
            )
        }
        passed.add(GovernanceLayer.L7_SANDBOX_CONFINEMENT)

        // L8: Deterministic authorization receipt digest
        passed.add(GovernanceLayer.L8_EVIDENCE_RECEIPT)
        val okDigest = CapabilityCryptoSigner.sha256Hex(
            "${input.taskId}|AUTHORIZED|${input.grant?.grantId}|${CapabilityCryptoSigner.sha256Hex(input.rawPayload)}|${input.nowEpochMs}"
        )
        return GovernanceLadderResult(
            authorized = true,
            passedLayers = passed.toList(),
            blockedAtLayer = NoneLayerPlaceholder.NONE,
            reason = "L0-L8 deterministic gates satisfied",
            evaluationDigestSha256 = okDigest
        )
    }

    private object NoneLayerPlaceholder {
        val NONE: GovernanceLayer? = null
    }
}
