package org.osiris.android.execution.adapters

import kotlinx.serialization.Serializable
import org.osiris.android.governance.AstFirewallSys025
import org.osiris.android.governance.CapabilityGovernanceEngine
import org.osiris.android.sdk.ActionType
import org.osiris.android.sdk.CapabilityCryptoSigner
import org.osiris.android.sdk.CapabilityDecision
import org.osiris.android.sdk.OsirisContractException
import org.osiris.android.sdk.OsirisErrorCode
import java.io.BufferedReader
import java.io.InputStreamReader
import java.io.OutputStreamWriter
import java.net.HttpURLConnection
import java.net.URL
import java.nio.charset.StandardCharsets
import java.util.Base64

@Serializable
data class AdapterHttpResponse(
    val statusCode: Int,
    val body: String
)

fun interface ScopedHttpTransport {
    fun execute(
        method: String,
        url: String,
        headers: Map<String, String>,
        body: String?
    ): AdapterHttpResponse
}

object DefaultTlsHttpTransport : ScopedHttpTransport {
    override fun execute(
        method: String,
        url: String,
        headers: Map<String, String>,
        body: String?
    ): AdapterHttpResponse {
        if (!url.startsWith("https://")) {
            throw OsirisContractException(
                OsirisErrorCode.ERR_REMOTE_AUTH_FAILED,
                "External cloud adapters strictly require https:// TLS endpoints"
            )
        }
        val conn = (URL(url).openConnection() as HttpURLConnection).apply {
            requestMethod = method
            connectTimeout = 10_000
            readTimeout = 15_000
            for ((k, v) in headers) setRequestProperty(k, v)
            if (body != null) {
                doOutput = true
                OutputStreamWriter(outputStream, StandardCharsets.UTF_8).use { it.write(body) }
            }
        }
        val code = conn.responseCode
        val stream = if (code in 200..299) conn.inputStream else (conn.errorStream ?: conn.inputStream)
        val text = stream?.let { BufferedReader(InputStreamReader(it, StandardCharsets.UTF_8)).use { r -> r.readText() } } ?: ""
        return AdapterHttpResponse(statusCode = code, body = text)
    }
}

// ---------------------------------------------------------------------------
// 1. GitHub Least-Privilege Adapter (Read Status + Propose-Only Draft PRs)
// ---------------------------------------------------------------------------

class GitHubLeastPrivilegeAdapter(
    private val governance: CapabilityGovernanceEngine,
    private val transport: ScopedHttpTransport = DefaultTlsHttpTransport
) {
    private val safeRepoSlug = Regex("""^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$""")

    fun readPullRequestStatus(
        repoSlug: String,
        prNumber: Int,
        bearerToken: String,
        decision: CapabilityDecision,
        nowEpochMs: Long = System.currentTimeMillis()
    ): AdapterHttpResponse {
        requireValidRepo(repoSlug)
        require(prNumber > 0) { "prNumber must be positive" }
        governance.assertCapabilityAuthorized(
            decision = decision,
            expectedAction = ActionType.READ_WORKSPACE,
            targetResource = "github:$repoSlug/pulls/$prNumber",
            nowEpochMs = nowEpochMs
        )
        return transport.execute(
            method = "GET",
            url = "https://api.github.com/repos/$repoSlug/pulls/$prNumber",
            headers = mapOf(
                "Accept" to "application/vnd.github+json",
                "Authorization" to "Bearer ${requireNonBlankToken(bearerToken)}",
                "X-GitHub-Api-Version" to "2022-11-28"
            ),
            body = null
        )
    }

    /**
     * Proposes a DRAFT pull request only when an explicit GIT_PUSH human-approved grant exists.
     * Force-push, branch deletion, and PR merge are unconditionally absent/denied.
     */
    fun createDraftPullRequestProposal(
        repoSlug: String,
        headBranch: String,
        baseBranch: String,
        title: String,
        bodyMarkdown: String,
        bearerToken: String,
        decision: CapabilityDecision,
        nowEpochMs: Long = System.currentTimeMillis()
    ): AdapterHttpResponse {
        requireValidRepo(repoSlug)
        if (headBranch == "main" || headBranch == "master") {
            throw OsirisContractException(
                OsirisErrorCode.ERR_CAPABILITY_DENIED,
                "Direct proposals from protected branch '$headBranch' are forbidden"
            )
        }
        governance.assertCapabilityAuthorized(
            decision = decision,
            expectedAction = ActionType.GIT_PUSH,
            targetResource = "github:$repoSlug/pulls:draft",
            nowEpochMs = nowEpochMs
        )
        val escapedTitle = jsonEscape(title)
        val escapedBody = jsonEscape(bodyMarkdown)
        val payload = """{"title":"$escapedTitle","head":"${jsonEscape(headBranch)}","base":"${jsonEscape(baseBranch)}","body":"$escapedBody","draft":true}"""
        return transport.execute(
            method = "POST",
            url = "https://api.github.com/repos/$repoSlug/pulls",
            headers = mapOf(
                "Accept" to "application/vnd.github+json",
                "Content-Type" to "application/json",
                "Authorization" to "Bearer ${requireNonBlankToken(bearerToken)}"
            ),
            body = payload
        )
    }

    fun forbidDestructiveGitOperation(operationName: String): Nothing {
        throw OsirisContractException(
            OsirisErrorCode.ERR_CAPABILITY_DENIED,
            "GitHub destructive operation '$operationName' (force-push / delete-branch / merge) is prohibited on IME plane"
        )
    }

    private fun requireValidRepo(slug: String) {
        if (!safeRepoSlug.matches(slug)) {
            throw OsirisContractException(OsirisErrorCode.ERR_MALFORMED_ARGUMENT, "Invalid GitHub repo slug '$slug'")
        }
    }
}

// ---------------------------------------------------------------------------
// 2. Vercel Least-Privilege Adapter (Inspect Deployments; Block Ungranted Prod)
// ---------------------------------------------------------------------------

class VercelLeastPrivilegeAdapter(
    private val governance: CapabilityGovernanceEngine,
    private val transport: ScopedHttpTransport = DefaultTlsHttpTransport
) {
    fun listPreviewDeployments(
        projectId: String,
        vercelToken: String,
        decision: CapabilityDecision,
        nowEpochMs: Long = System.currentTimeMillis()
    ): AdapterHttpResponse {
        requireSafeId(projectId, "projectId")
        governance.assertCapabilityAuthorized(
            decision = decision,
            expectedAction = ActionType.READ_WORKSPACE,
            targetResource = "vercel:project/$projectId/deployments",
            nowEpochMs = nowEpochMs
        )
        return transport.execute(
            method = "GET",
            url = "https://api.vercel.com/v6/deployments?projectId=$projectId&target=preview&limit=5",
            headers = mapOf("Authorization" to "Bearer ${requireNonBlankToken(vercelToken)}"),
            body = null
        )
    }

    fun triggerDeployment(
        projectId: String,
        gitRef: String,
        targetEnvironment: String,
        vercelToken: String,
        decision: CapabilityDecision,
        nowEpochMs: Long = System.currentTimeMillis()
    ): AdapterHttpResponse {
        requireSafeId(projectId, "projectId")
        val requiredAction = if (targetEnvironment.equals("production", ignoreCase = true)) {
            ActionType.RELEASE_PROMOTE
        } else {
            ActionType.WRITE_WORKSPACE
        }
        governance.assertCapabilityAuthorized(
            decision = decision,
            expectedAction = requiredAction,
            targetResource = "vercel:project/$projectId/deploy:$targetEnvironment",
            nowEpochMs = nowEpochMs
        )
        val payload = """{"name":"${jsonEscape(projectId)}","target":"${jsonEscape(targetEnvironment)}","gitSource":{"ref":"${jsonEscape(gitRef)}"}}"""
        return transport.execute(
            method = "POST",
            url = "https://api.vercel.com/v13/deployments",
            headers = mapOf(
                "Authorization" to "Bearer ${requireNonBlankToken(vercelToken)}",
                "Content-Type" to "application/json"
            ),
            body = payload
        )
    }
}

// ---------------------------------------------------------------------------
// 3. Google Drive Scoped `drive.file` Artifact Adapter (SHA-256 + Secret Scan)
// ---------------------------------------------------------------------------

class GoogleDriveScopedArtifactAdapter(
    private val governance: CapabilityGovernanceEngine,
    private val transport: ScopedHttpTransport = DefaultTlsHttpTransport
) {
    companion object {
        const val REQUIRED_OAUTH_SCOPE = "https://www.googleapis.com/auth/drive.file"
    }

    fun exportVerifiedArtifact(
        artifactFileName: String,
        artifactContentUtf8: String,
        expectedSha256Hex: String,
        grantedOAuthScope: String,
        oauthAccessToken: String,
        decision: CapabilityDecision,
        nowEpochMs: Long = System.currentTimeMillis()
    ): AdapterHttpResponse {
        if (grantedOAuthScope != REQUIRED_OAUTH_SCOPE) {
            throw OsirisContractException(
                OsirisErrorCode.ERR_CAPABILITY_SCOPE_VIOLATION,
                "Google Drive adapter enforces least-privilege '$REQUIRED_OAUTH_SCOPE'; rejected '$grantedOAuthScope'"
            )
        }
        if (AstFirewallSys025.isForbiddenSecretPath(artifactFileName)) {
            throw OsirisContractException(
                OsirisErrorCode.ERR_PRIVACY_REDACTED_FIELD,
                "Refusing to export secret/key file '$artifactFileName' to Google Drive"
            )
        }
        val computedSha = CapabilityCryptoSigner.sha256Hex(artifactContentUtf8)
        if (!CapabilityCryptoSigner.constantTimeEquals(computedSha, expectedSha256Hex)) {
            throw OsirisContractException(
                OsirisErrorCode.ERR_EVIDENCE_TAMPERED,
                "Artifact SHA-256 mismatch before Drive upload: expected=$expectedSha256Hex, computed=$computedSha"
            )
        }
        governance.assertCapabilityAuthorized(
            decision = decision,
            expectedAction = ActionType.WRITE_WORKSPACE,
            targetResource = "gdrive:drive.file/$artifactFileName",
            nowEpochMs = nowEpochMs
        )
        return transport.execute(
            method = "POST",
            url = "https://www.googleapis.com/upload/drive/v3/files?uploadType=media",
            headers = mapOf(
                "Authorization" to "Bearer ${requireNonBlankToken(oauthAccessToken)}",
                "Content-Type" to "application/json; charset=utf-8",
                "X-Osiris-Artifact-Sha256" to computedSha
            ),
            body = artifactContentUtf8
        )
    }
}

// ---------------------------------------------------------------------------
// 4. Supabase RLS-Enforced Receipt Adapter (Rejects service_role Keys on Alpha)
// ---------------------------------------------------------------------------

class SupabaseRlsReceiptAdapter(
    private val projectHttpsUrl: String,
    private val governance: CapabilityGovernanceEngine,
    private val transport: ScopedHttpTransport = DefaultTlsHttpTransport
) {
    init {
        if (!projectHttpsUrl.startsWith("https://")) {
            throw OsirisContractException(OsirisErrorCode.ERR_REMOTE_AUTH_FAILED, "Supabase URL must use https://")
        }
    }

    /**
     * Rejects `sb_secret_*` and JWTs carrying `"role":"service_role"` so Node Alpha never
     * bypasses Row-Level Security (RLS).
     */
    fun assertRlsClientKeyOnly(apiKey: String, userJwt: String?) {
        val trimmedKey = requireNonBlankToken(apiKey)
        if (trimmedKey.startsWith("sb_secret_", ignoreCase = true)) {
            throw OsirisContractException(
                OsirisErrorCode.ERR_CAPABILITY_DENIED,
                "Supabase secret/service key ('sb_secret_*') is forbidden on IME/edge plane; use RLS publishable key"
            )
        }
        for (candidate in listOfNotNull(trimmedKey, userJwt)) {
            val parts = candidate.split(".")
            if (parts.size == 3) {
                val payloadJson = runCatching {
                    String(Base64.getUrlDecoder().decode(parts[1]), StandardCharsets.UTF_8)
                }.getOrDefault("")
                if (payloadJson.contains("\"service_role\"")) {
                    throw OsirisContractException(
                        OsirisErrorCode.ERR_CAPABILITY_DENIED,
                        "Supabase service_role JWT is forbidden on Node Alpha; RLS-scoped token required"
                    )
                }
            }
        }
    }

    fun queryReceiptBySha256(
        receiptSha256Hex: String,
        publishableApiKey: String,
        userRlsJwt: String,
        decision: CapabilityDecision,
        nowEpochMs: Long = System.currentTimeMillis()
    ): AdapterHttpResponse {
        if (!Regex("^[0-9a-f]{64}$").matches(receiptSha256Hex)) {
            throw OsirisContractException(OsirisErrorCode.ERR_MALFORMED_ARGUMENT, "Invalid 64-hex receipt digest")
        }
        assertRlsClientKeyOnly(publishableApiKey, userRlsJwt)
        governance.assertCapabilityAuthorized(
            decision = decision,
            expectedAction = ActionType.READ_WORKSPACE,
            targetResource = "supabase:evidence_receipts/$receiptSha256Hex",
            nowEpochMs = nowEpochMs
        )
        return transport.execute(
            method = "GET",
            url = "${projectHttpsUrl.trimEnd('/')}/rest/v1/evidence_receipts?receipt_sha256=eq.$receiptSha256Hex&select=receipt_id,receipt_sha256,evidence_class",
            headers = mapOf(
                "apikey" to publishableApiKey,
                "Authorization" to "Bearer ${requireNonBlankToken(userRlsJwt)}",
                "Accept" to "application/json"
            ),
            body = null
        )
    }

    fun insertVerifiedReceipt(
        canonicalReceiptJson: String,
        receiptSha256Hex: String,
        publishableApiKey: String,
        userRlsJwt: String,
        decision: CapabilityDecision,
        nowEpochMs: Long = System.currentTimeMillis()
    ): AdapterHttpResponse {
        assertRlsClientKeyOnly(publishableApiKey, userRlsJwt)
        governance.assertCapabilityAuthorized(
            decision = decision,
            expectedAction = ActionType.WRITE_WORKSPACE,
            targetResource = "supabase:evidence_receipts/insert:$receiptSha256Hex",
            nowEpochMs = nowEpochMs
        )
        return transport.execute(
            method = "POST",
            url = "${projectHttpsUrl.trimEnd('/')}/rest/v1/evidence_receipts",
            headers = mapOf(
                "apikey" to publishableApiKey,
                "Authorization" to "Bearer ${requireNonBlankToken(userRlsJwt)}",
                "Content-Type" to "application/json",
                "Prefer" to "return=minimal"
            ),
            body = canonicalReceiptJson
        )
    }
}

private fun requireNonBlankToken(token: String): String {
    val t = token.trim()
    if (t.isEmpty()) {
        throw OsirisContractException(OsirisErrorCode.ERR_REMOTE_AUTH_FAILED, "Authentication token must be non-empty")
    }
    return t
}

private fun requireSafeId(value: String, field: String) {
    if (!Regex("^[A-Za-z0-9_.-]{1,128}$").matches(value)) {
        throw OsirisContractException(OsirisErrorCode.ERR_MALFORMED_ARGUMENT, "Invalid $field '$value'")
    }
}

private fun jsonEscape(raw: String): String = buildString(raw.length + 8) {
    for (ch in raw) {
        when (ch) {
            '\\' -> append("\\\\")
            '"' -> append("\\\"")
            '\n' -> append("\\n")
            '\r' -> append("\\r")
            '\t' -> append("\\t")
            else -> append(ch)
        }
    }
}
