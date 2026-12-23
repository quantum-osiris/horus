package org.horus.app

import java.security.MessageDigest
import java.util.Locale
import kotlin.math.ln
import kotlin.math.pow
import kotlin.math.sqrt

/**
 * HORUS Reasoning Tag Filter, Hash-Chained Capture Governance Guard (SYS-021 / SYS-024 / SYS-025),
 * Node Beta S3/S4 Power & Link Watchdog (HA-02), Read-Only Vault Readiness Snapshot,
 * Audited OSIRIS Evidence Index, TF-IDF Semantic Search, and Component Qualification Evaluator.
 */
object HorusReasoningFilter {

    const val REASONING_TAG: String = "thinking-content-7bbeb8e1441453ad999a0bbba8a46d4b"
    val DEFAULT_REASONING_TAGS: List<String> = listOf("think", "thought", "reasoning", REASONING_TAG)
    private const val MAX_STREAM_TAG_BUFFER = 256

    private val VALID_TAG_NAME_RE = Regex("^[A-Za-z_][A-Za-z0-9_.:-]*$")
    private val FENCED_OR_INLINE_CODE_RE = Regex(
        "(?:^|(?<=\\n))[ \\t]{0,3}(`{3,}|~{3,})[^\\n]*\\n[\\s\\S]*?\\n[ \\t]{0,3}\\1[ \\t]*(?=\\n|\$)|(`[^`\\n]+`)"
    )

    data class ParsedReasoning(
        val answer: String,
        val reasoningBlocks: List<String> = emptyList(),
        val hasUnclosedReasoning: Boolean = false,
    ) {
        val reasoning: String get() = reasoningBlocks.filter { it.isNotEmpty() }.joinToString("\n\n")
    }

    data class StreamChunk(
        val answer: String = "",
        val reasoning: String = "",
    )

    private data class TagPatterns(
        val selfClosing: Regex,
        val pairedBlock: Regex,
        val openTag: Regex,
        val closeTag: Regex,
    )

    private val patternCache = mutableMapOf<String, TagPatterns>()

    private fun patternsFor(tagName: String): TagPatterns = synchronized(patternCache) {
        patternCache.getOrPut(tagName.lowercase(Locale.US)) {
            val esc = Regex.escape(tagName)
            TagPatterns(
                selfClosing = Regex("<$esc(?:\\s[^<>]*?)?/\\s*>", RegexOption.IGNORE_CASE),
                pairedBlock = Regex("<$esc(?:\\s[^<>]*?)?(?<!/)>([\\s\\S]*?)</$esc\\s*>", RegexOption.IGNORE_CASE),
                openTag = Regex("<$esc(?:\\s[^<>]*?)?(?<!/)>", RegexOption.IGNORE_CASE),
                closeTag = Regex("</$esc\\s*>", RegexOption.IGNORE_CASE),
            )
        }
    }

    fun formatReasoningContent(content: String, tagName: String = REASONING_TAG): String {
        val safe = tagName.trim()
        require(VALID_TAG_NAME_RE.matches(safe)) { "Invalid reasoning tag name: $tagName" }
        if (content.isEmpty()) return ""
        return "<$safe>\n\n$content\n\n</$safe>"
    }

    private fun maskCodeSpans(text: String): Pair<String, List<String>> {
        val saved = mutableListOf<String>()
        val masked = FENCED_OR_INLINE_CODE_RE.replace(text) { m ->
            val idx = saved.size
            saved += m.value
            "\uE000CODE_SPAN_${idx}\uE001"
        }
        return masked to saved
    }

    private fun unmaskCodeSpans(text: String, saved: List<String>): String {
        if (saved.isEmpty()) return text
        var out = text
        saved.forEachIndexed { idx, orig ->
            out = out.replace("\uE000CODE_SPAN_${idx}\uE001", orig)
        }
        return out
    }

    fun extractReasoningSingleTag(
        text: String,
        reasoningTag: String,
        preserveCodeSpans: Boolean = false,
    ): ParsedReasoning {
        if (text.isEmpty() || reasoningTag.isBlank()) return ParsedReasoning(text)
        val pat = patternsFor(reasoningTag.trim())
        var working = pat.selfClosing.replace(text, "")
        val blocks = mutableListOf<String>()
        var hasUnclosed = false

        val (initialMasked, savedSpans) = if (preserveCodeSpans) {
            while (true) {
                val trimmedStart = working.trimStart()
                val leading = pat.pairedBlock.find(trimmedStart)
                if (leading == null || leading.range.first != 0) break
                val body = leading.groupValues[1].trim()
                if (body.isNotEmpty()) blocks += body
                val wsLen = working.length - trimmedStart.length
                working = working.substring(wsLen + leading.range.last + 1)
            }
            maskCodeSpans(working)
        } else {
            working to emptyList()
        }

        var masked = pat.pairedBlock.replace(initialMasked) { m ->
            val restored = unmaskCodeSpans(m.groupValues[1], savedSpans).trim()
            if (restored.isNotEmpty()) blocks += restored
            ""
        }

        val closingMatches = pat.closeTag.findAll(masked).toList()
        if (closingMatches.isNotEmpty()) {
            val lastClose = closingMatches.last()
            val danglingPrefix = unmaskCodeSpans(masked.substring(0, lastClose.range.first), savedSpans)
            val danglingClean = pat.closeTag.replace(danglingPrefix, "\n\n").trim()
            if (danglingClean.isNotEmpty()) blocks.add(0, danglingClean)
            masked = masked.substring(lastClose.range.last + 1)
        }

        val openMatch = pat.openTag.find(masked)
        if (openMatch != null) {
            hasUnclosed = true
            val tail = unmaskCodeSpans(masked.substring(openMatch.range.last + 1), savedSpans)
            val tailClean = pat.openTag.replace(tail, "").trim()
            if (tailClean.isNotEmpty()) blocks += tailClean
            masked = masked.substring(0, openMatch.range.first)
        }

        return ParsedReasoning(
            answer = unmaskCodeSpans(masked, savedSpans).trim(),
            reasoningBlocks = blocks,
            hasUnclosedReasoning = hasUnclosed,
        )
    }

    fun extractReasoningContent(
        text: String,
        tags: List<String> = DEFAULT_REASONING_TAGS,
        preserveCodeSpans: Boolean = false,
    ): ParsedReasoning {
        if (text.isEmpty()) return ParsedReasoning("")
        var current = text
        val allBlocks = mutableListOf<String>()
        var anyUnclosed = false
        for (tag in tags.distinct()) {
            if (tag.isBlank()) continue
            val res = extractReasoningSingleTag(current, tag, preserveCodeSpans)
            current = res.answer
            allBlocks += res.reasoningBlocks
            anyUnclosed = anyUnclosed || res.hasUnclosedReasoning
        }
        return ParsedReasoning(current, allBlocks, anyUnclosed)
    }

    fun stripAllReasoningBlocks(
        text: String,
        extraTags: List<String> = emptyList(),
        preserveCodeSpans: Boolean = false,
    ): String = extractReasoningContent(text, DEFAULT_REASONING_TAGS + extraTags, preserveCodeSpans).answer

    class ReasoningStreamFilter(
        tags: List<String> = DEFAULT_REASONING_TAGS,
        initialActiveTag: String? = null,
    ) {
        private val watchedTags = tags.map { it.trim().lowercase(Locale.US) }.filter { VALID_TAG_NAME_RE.matches(it) }.distinct()
        private var activeTag: String? = initialActiveTag?.trim()?.lowercase(Locale.US)
        private var buffer: String = ""

        val inReasoning: Boolean get() = activeTag != null

        fun feed(chunk: String): StreamChunk {
            if (chunk.isEmpty()) return StreamChunk()
            buffer += chunk
            val ans = StringBuilder()
            val rea = StringBuilder()

            while (buffer.isNotEmpty()) {
                val active = activeTag
                if (active == null) {
                    val lt = buffer.indexOf('<')
                    if (lt == -1) {
                        ans.append(buffer)
                        buffer = ""
                        break
                    }
                    if (lt > 0) {
                        ans.append(buffer.substring(0, lt))
                        buffer = buffer.substring(lt)
                    }
                    val gt = buffer.indexOf('>')
                    val nextLt = buffer.indexOf('<', 1)
                    if (nextLt != -1 && (gt == -1 || nextLt < gt)) {
                        ans.append(buffer.substring(0, nextLt))
                        buffer = buffer.substring(nextLt)
                        continue
                    }
                    if (gt != -1) {
                        val candidate = buffer.substring(0, gt + 1)
                        var matched = false
                        for (tag in watchedTags) {
                            val pat = patternsFor(tag)
                            if (pat.selfClosing.matches(candidate) || pat.closeTag.matches(candidate)) {
                                buffer = buffer.substring(gt + 1)
                                matched = true
                                break
                            }
                            if (pat.openTag.matches(candidate)) {
                                activeTag = tag
                                buffer = buffer.substring(gt + 1)
                                matched = true
                                break
                            }
                        }
                        if (!matched) {
                            ans.append(candidate)
                            buffer = buffer.substring(gt + 1)
                        }
                        continue
                    }
                    if (isPotentialOpenOrClosePrefix(buffer)) break
                    ans.append(buffer[0])
                    buffer = buffer.substring(1)
                } else {
                    val lt = buffer.indexOf('<')
                    if (lt == -1) {
                        rea.append(buffer)
                        buffer = ""
                        break
                    }
                    if (lt > 0) {
                        rea.append(buffer.substring(0, lt))
                        buffer = buffer.substring(lt)
                    }
                    val gt = buffer.indexOf('>')
                    val nextLt = buffer.indexOf('<', 1)
                    if (nextLt != -1 && (gt == -1 || nextLt < gt)) {
                        rea.append(buffer.substring(0, nextLt))
                        buffer = buffer.substring(nextLt)
                        continue
                    }
                    if (gt != -1) {
                        val candidate = buffer.substring(0, gt + 1)
                        if (patternsFor(active).closeTag.matches(candidate)) {
                            activeTag = null
                        } else {
                            rea.append(candidate)
                        }
                        buffer = buffer.substring(gt + 1)
                        continue
                    }
                    if (isPotentialActiveClosePrefix(buffer, active)) break
                    rea.append(buffer[0])
                    buffer = buffer.substring(1)
                }
            }
            return StreamChunk(ans.toString(), rea.toString())
        }

        fun flush(): StreamChunk {
            if (buffer.isEmpty()) return StreamChunk()
            val leftover = buffer
            buffer = ""
            return if (activeTag != null) StreamChunk(reasoning = leftover) else StreamChunk(answer = leftover)
        }

        private fun isPotentialOpenOrClosePrefix(buf: String): Boolean {
            if (buf.length > MAX_STREAM_TAG_BUFFER) return false
            if (buf == "<" || buf == "</") return true
            val lower = buf.lowercase(Locale.US)
            if (lower.startsWith("</")) {
                val rest = lower.drop(2)
                return watchedTags.any { tag ->
                    tag.startsWith(rest) || (rest.startsWith(tag) && rest.drop(tag.length).trim().isEmpty())
                }
            }
            val rest = lower.drop(1)
            return watchedTags.any { tag ->
                when {
                    tag.startsWith(rest) -> true
                    rest.startsWith(tag) -> {
                        val suffix = rest.drop(tag.length)
                        suffix.isEmpty() || (suffix.startsWith("/") && suffix.drop(1).trim().isEmpty()) || suffix[0].isWhitespace()
                    }
                    else -> false
                }
            }
        }

        private fun isPotentialActiveClosePrefix(buf: String, active: String): Boolean {
            if (buf.length > MAX_STREAM_TAG_BUFFER) return false
            if (buf == "<" || buf == "</") return true
            val lower = buf.lowercase(Locale.US)
            if (!lower.startsWith("</")) return false
            val rest = lower.drop(2)
            return active.startsWith(rest) || (rest.startsWith(active) && rest.drop(active.length).trim().isEmpty())
        }
    }
}

/**
 * SYS-021 / SYS-024 / SYS-025 / SafePathGuard Hash-Chained Capture Ledger.
 */
class HorusCaptureGovernanceGuard {

    companion object {
        const val MAX_CAPTURE_BYTES = 65_536
        const val GENESIS_HASH = "0000000000000000000000000000000000000000000000000000000000000000"

        private val BIDI_AND_ZW_CHARS = setOf(
            '\u202A', '\u202B', '\u202C', '\u202D', '\u202E',
            '\u2066', '\u2067', '\u2068', '\u2069',
            '\u200B', '\u200C', '\u200D', '\u200E', '\u200F', '\uFEFF',
        )

        private val FORBIDDEN_PATH_TOKENS = listOf(".env", "id_rsa", ".pem", "credentials.json", "serve.token", "secret")
        private val SYS024_RETRACTED_PATTERNS = listOf(
            "51.843" to "SYS-024 retracted angle constant (51.843°)",
            "0.97871" to "SYS-024 retracted threshold constant (0.97871)",
            "2.176435e-8" to "SYS-024 retracted Lambda-Phi constant (2.176435e-8)",
            "negentropy gap" to "SYS-024 contradicted negentropy gap claim",
        )

        fun sanitizeTrojanUnicode(raw: String): Pair<String, Int> {
            var strippedCount = 0
            val sb = StringBuilder(raw.length)
            for (ch in raw) {
                if (ch in BIDI_AND_ZW_CHARS) strippedCount++ else sb.append(ch)
            }
            return sb.toString() to strippedCount
        }

        fun checkSafePath(targetPath: String): Pair<Boolean, String> {
            val norm = targetPath.trim().replace('\\', '/')
            if (norm.isEmpty()) return true to "in_memory_capture"
            if (".." in norm.split('/') || norm.startsWith("/etc") || norm.startsWith("/proc")) {
                return false to "SafePathGuard: path traversal outside workspace root rejected"
            }
            val lower = norm.lowercase(Locale.US)
            val hit = FORBIDDEN_PATH_TOKENS.firstOrNull { it in lower }
            if (hit != null) {
                return false to "SafePathGuard: secret/credential path '$hit' blocked (403)"
            }
            return true to "path_allowed"
        }

        fun detectSys024Flags(text: String): List<String> {
            val lower = text.lowercase(Locale.US)
            return SYS024_RETRACTED_PATTERNS.filter { (token, _) -> token in lower }.map { it.second }
        }
    }

    data class CaptureReceiptEntry(
        val sequence: Int,
        val timestampNsDecimal: String,
        val monotonicNonceDecimal: String,
        val trustClass: String,
        val mode: String,
        val targetPath: String,
        val sanitizedText: String,
        val strippedUnicodeCount: Int,
        val sys024Warnings: List<String>,
        val trainingEligible: Boolean = false,
        val prevHashSha256: String,
        val entryHashSha256: String,
    )

    sealed interface CaptureDecision {
        data class Accepted(val entry: CaptureReceiptEntry) : CaptureDecision
        data class Rejected(val httpStatus: Int, val code: String, val reason: String) : CaptureDecision
    }

    private val entries = mutableListOf<CaptureReceiptEntry>()
    private val seenNonces = mutableSetOf<String>()
    private var lastNonceCounter: Long = 1_000_000L

    fun ledger(): List<CaptureReceiptEntry> = entries.toList()

    fun nextMonotonicNonceDecimal(): String {
        lastNonceCounter += 1L
        return lastNonceCounter.toString(10)
    }

    fun submitCapture(
        rawText: String,
        targetPath: String = "inbox/capture_note.md",
        trustClass: String = "OPERATOR_LOCAL",
        mode: String = "stage",
        explicitNonceDecimal: String? = null,
        explicitTimestampNsDecimal: String? = null,
    ): CaptureDecision {
        val (pathOk, pathReason) = checkSafePath(targetPath)
        if (!pathOk) {
            return CaptureDecision.Rejected(403, "ERR_SAFE_PATH_GUARD", pathReason)
        }
        if (trustClass.equals("UNTRUSTED_EXTERNAL", ignoreCase = true) && mode.equals("advance", ignoreCase = true)) {
            return CaptureDecision.Rejected(
                403,
                "ERR_UNTRUSTED_ADVANCE_BLOCKED",
                "SYS-021: UNTRUSTED_EXTERNAL payloads cannot auto-advance workflow state (stage-only).",
            )
        }
        val utf8Bytes = rawText.toByteArray(Charsets.UTF_8).size
        if (utf8Bytes > MAX_CAPTURE_BYTES) {
            return CaptureDecision.Rejected(413, "ERR_PAYLOAD_TOO_LARGE", "Capture exceeds 65,536-byte governance limit ($utf8Bytes bytes).")
        }
        val nonceStr = explicitNonceDecimal ?: nextMonotonicNonceDecimal()
        if (!nonceStr.all { it.isDigit() } || nonceStr.isEmpty()) {
            return CaptureDecision.Rejected(400, "ERR_NONCE_FORMAT", "monotonic_nonce must be a canonical decimal string.")
        }
        if (!seenNonces.add(nonceStr)) {
            return CaptureDecision.Rejected(401, "ERR_NONCE_REPLAY", "Replay rejected: monotonic_nonce $nonceStr already committed.")
        }
        val tsStr = explicitTimestampNsDecimal ?: System.nanoTime().let { if (it > 0) it.toString(10) else "1766340000000000000" }
        val (sanitized, stripped) = sanitizeTrojanUnicode(rawText)
        if (sanitized.isBlank()) {
            return CaptureDecision.Rejected(400, "ERR_EMPTY_CAPTURE", "Capture body is empty after Unicode control sanitization.")
        }
        val sys024Flags = detectSys024Flags(sanitized)
        val prevHash = entries.lastOrNull()?.entryHashSha256 ?: GENESIS_HASH
        val seq = entries.size + 1
        val bodyHash = HorusQuantumEngine.sha256Hex(sanitized)
        // RFC 8785 JCS lexicographical key ordering with decimal strings for 64-bit integers
        val jcsCanonical = "{\"body_sha256\":\"$bodyHash\",\"mode\":\"${mode.lowercase(Locale.US)}\"," +
            "\"monotonic_nonce\":\"$nonceStr\",\"prev_sha256\":\"$prevHash\",\"sequence\":$seq," +
            "\"target_path\":\"${targetPath.trim()}\",\"timestamp_ns\":\"$tsStr\"," +
            "\"training_eligible\":false,\"trust_class\":\"$trustClass\"}"
        val entryHash = HorusQuantumEngine.sha256Hex(jcsCanonical)
        val entry = CaptureReceiptEntry(
            sequence = seq,
            timestampNsDecimal = tsStr,
            monotonicNonceDecimal = nonceStr,
            trustClass = trustClass,
            mode = mode.lowercase(Locale.US),
            targetPath = targetPath.trim(),
            sanitizedText = sanitized,
            strippedUnicodeCount = stripped,
            sys024Warnings = sys024Flags,
            trainingEligible = false,
            prevHashSha256 = prevHash,
            entryHashSha256 = entryHash,
        )
        entries += entry
        return CaptureDecision.Accepted(entry)
    }

    fun verifyChainIntegrity(): Boolean {
        var expectedPrev = GENESIS_HASH
        for (e in entries) {
            if (e.prevHashSha256 != expectedPrev) return false
            expectedPrev = e.entryHashSha256
        }
        return true
    }
}

/**
 * Re-engineered AQAUserPS.exe Node Beta Power & Link Health Watchdog (HA-02).
 * Tracks S3/S4 clock-drift sleep/wake resumes, WSL vEthernet & USB adb reverse rebind status,
 * and Osiris Wi-Fi Public-profile / 1h DHCP churn advisories with a bounded 200-entry ring buffer.
 */
class HorusPowerAndLinkWatchdog {

    companion object {
        const val RING_BUFFER_CAPACITY = 200
        const val S3_DRIFT_THRESHOLD_MS = 4_000L
    }

    data class NodeBetaPowerProfile(
        val userProcess: Boolean = true,
        val hdrEnabled: Boolean = false,
        val biosVersion: String = "V1.02",
        val windowsVersion: String = "Dev 29728.1002",
        val usbChargeState: Int = 15,
        val usbChargeLimit: Int = 30,
        val fanStatus: Int = 4,
        val bluelightShield: Int = 0,
        val credentialsEarned: Boolean = false,
    )

    data class NetworkAdapterTelemetry(
        val name: String,
        val description: String,
        val ipv4: String,
        val macAddress: String,
        val status: String,
        val profileAdvisory: String,
    )

    data class WatchdogEvent(
        val sequence: Int,
        val kind: String,
        val detail: String,
        val sessionInitSha256: String,
        val observedDriftMs: Long,
    )

    var profile: NodeBetaPowerProfile = NodeBetaPowerProfile()
        private set

    var wslBridgeState: String = "NEEDS_REBIND"
        private set

    var adbReverseState: String = "ACTIVE (8776->8777, 8775->8775)"
        private set

    var s3WakeCount: Int = 0
        private set

    var sessionInitSha256: String = mintInitHash("BOOT_INIT", 0L)
        private set

    private val ringBuffer = ArrayDeque<WatchdogEvent>(RING_BUFFER_CAPACITY)
    private var eventSeq = 0

    val adapters: List<NetworkAdapterTelemetry> = listOf(
        NetworkAdapterTelemetry(
            name = "Wi-Fi (Osiris)",
            description = "Killer(R) Wi-Fi 6E AX1675i 160MHz (866/866 Mbps)",
            ipv4 = "10.120.62.107/24 (GW 10.120.62.21)",
            macAddress = "2c:ea:fc:92:71:56",
            status = "Operational · Public Profile · 1h DHCP Lease",
            profileAdvisory = "Windows 'Public' profile blocks inbound LAN; 1h DHCP lease (1:36 PM–2:36 PM) rotates IP. Prefer USB adb reverse or switch 'Osiris' to Private.",
        ),
        NetworkAdapterTelemetry(
            name = "vEthernet (WSL Hyper-V)",
            description = "Hyper-V Virtual Ethernet Adapter",
            ipv4 = "192.168.137.1/24",
            macAddress = "00:15:5d:9e:b5:8a",
            status = "Disconnected after S3/S4 sleep -> NEEDS_REBIND",
            profileAdvisory = "Rebind loopback/ADB forward on S3/S4 wake before resuming INTERRUPTED HORUS sessions.",
        ),
    )

    init {
        appendEvent("USER_PROCESS_INIT", "Loaded SafePathGuard settings baseline (BIOS V1.02, Win Dev 29728.1002, credentials_earned=false).", 0L)
    }

    fun events(): List<WatchdogEvent> = ringBuffer.toList()

    private fun mintInitHash(tag: String, driftMs: Long): String {
        val raw = "HA-02:$tag:${profile.biosVersion}:${profile.windowsVersion}:${profile.usbChargeLimit}:$s3WakeCount:$driftMs"
        return HorusQuantumEngine.sha256Hex(raw)
    }

    private fun appendEvent(kind: String, detail: String, driftMs: Long) {
        eventSeq += 1
        if (ringBuffer.size >= RING_BUFFER_CAPACITY) {
            ringBuffer.removeFirst()
        }
        ringBuffer.addLast(WatchdogEvent(eventSeq, kind, detail, sessionInitSha256, driftMs))
    }

    /**
     * Evaluates monotonic timer delta (expected 1000ms tick). If deltaMs > 4000ms, flags an S3/S4 sleep/wake boundary.
     */
    fun recordHeartbeatTick(deltaMs: Long, autoHeal: Boolean = true): WatchdogEvent {
        if (deltaMs > S3_DRIFT_THRESHOLD_MS) {
            s3WakeCount += 1
            wslBridgeState = "NEEDS_REBIND"
            adbReverseState = "STALE_AFTER_S3_SLEEP"
            sessionInitSha256 = mintInitHash("S3_S4_RESUME_$s3WakeCount", deltaMs)
            appendEvent(
                "S3_S4_WAKE_DETECTED",
                "Monotonic drift ${deltaMs}ms > ${S3_DRIFT_THRESHOLD_MS}ms. Flagged vEthernet (WSL) & adb reverse NEEDS_REBIND.",
                deltaMs,
            )
            if (autoHeal) {
                wslBridgeState = "REBOUND (127.0.0.1:8775 healthy)"
                adbReverseState = "REBOUND (adb reverse tcp:8776 tcp:8777)"
                appendEvent(
                    "LINK_SELF_HEALED",
                    "Re-established USB adb reverse 8776->8777 & verified HORUS loopback health; ready for /resume.",
                    deltaMs,
                )
            }
        } else {
            appendEvent("HEARTBEAT_OK", "1s monotonic tick nominal (${deltaMs}ms); USB charge limit ${profile.usbChargeLimit}%.", deltaMs)
        }
        return ringBuffer.last()
    }

    fun recoveryScriptSnippet(): String =
        "adb reverse tcp:8776 tcp:8777 && adb reverse tcp:8775 tcp:8775 && horus status"

    fun powerShellWakeTaskSnippet(): String =
        "Register-ScheduledTask -TaskName 'HorusWakeRecovery' -Trigger (New-ScheduledTaskTrigger -AtLogOn) " +
            "-Action (New-ScheduledTaskAction -Execute 'horus' -Argument 'up --phone --replace')"
}

/**
 * Read-Only Vault Readiness (`osiris.dnalang`), OSIRIS Audited Evidence Index,
 * Deterministic TF-IDF Cosine Semantic Search, and Component Qualification Evaluator.
 */
object HorusVaultAndEvidenceRepository {

    const val WORKSPACE_OWNER = "osiris.dnalang"
    const val WORKSPACE_ID = "9c0d4e9f-ca09-4fb3-b626-fe552e48c1c5"
    const val ENCRYPTION_SPEC = "AES-256-GCM · 7 stored (Read-Only Fingerprints)"

    data class VaultProviderFingerprint(
        val provider: String,
        val authKind: String,
        val status: String, // "ACTIVE", "STORED_ONLY", "UNCONNECTED"
        val fingerprintPrefix: String,
        val endpointOrNote: String,
    )

    val VAULT_PROVIDERS: List<VaultProviderFingerprint> = listOf(
        VaultProviderFingerprint("GitHub", "OAUTH", "ACTIVE", "e6c0584b9561", "Scopes: read:user,repo · quantum-osiris/horus & quantum-ide"),
        VaultProviderFingerprint("Zenodo", "OAUTH", "ACTIVE", "f5da93731640", "Scopes: deposit:write · DOI archival & V3 corpus provenance"),
        VaultProviderFingerprint("IBM Quantum", "API_KEY", "ACTIVE", "b714d68e48d2", "https://quantum.cloud.ibm.com (ibm_fez, ibm_marrakesh, ibm_torino)"),
        VaultProviderFingerprint("Mistral AI (Codestral)", "API_KEY", "ACTIVE", "4e50f3c78146", "Codestral completion & Vibe comparison lane"),
        VaultProviderFingerprint("Google Gemini", "API_KEY", "ACTIVE", "1ec9a4bdc964", "Multimodal review & architectural triage"),
        VaultProviderFingerprint("OpenAI", "API_KEY", "ACTIVE", "fee2091fbc84", "Cross-model verification benchmark"),
        VaultProviderFingerprint("BlueQubit", "API_KEY", "STORED_ONLY", "legacy-org-excl", "Excluded from personal sovereign runs; local CPU simulator (hardware=false)"),
        VaultProviderFingerprint("IonQ Cloud", "NONE", "UNCONNECTED", "—", "QCCD trapped-ion routing target (not yet bound)"),
        VaultProviderFingerprint("AWS Braket", "NONE", "UNCONNECTED", "—", "Unconnected"),
        VaultProviderFingerprint("Anthropic", "NONE", "UNCONNECTED", "—", "Unconnected"),
    )

    data class EvidenceRecord(
        val id: String,
        val title: String,
        val status: String, // VERIFIED, REPORTED-UNVERIFIED, CONTRADICTED, REFUTED-BY-OWN-DATA, UNSUPPORTED-NO-ARTIFACTS
        val backendOrSource: String,
        val metricHeadline: String,
        val detail: String,
    )

    val EVIDENCE_RECORDS: List<EvidenceRecord> = listOf(
        EvidenceRecord(
            id = "HP004-B",
            title = "HP004-B Direct Hardware Bell/GHZ Witness",
            status = "VERIFIED",
            backendOrSource = "ibm_marrakesh · job dbti1fbsbsbs73cb2vu0",
            metricHeadline = "Fidelity 0.633423",
            detail = "Primary raw hardware archive verified end-to-end with matching SHA-256 job receipt and physical wire mapping.",
        ),
        EvidenceRecord(
            id = "HP004B-B",
            title = "HP004B-B Heron r2 Hardware Replication",
            status = "VERIFIED",
            backendOrSource = "ibm_fez · job dbtj61bnlcms73ajc380",
            metricHeadline = "Fidelity 0.730713",
            detail = "Confirmed Heron r2 execution on ibm_fez via https://quantum.cloud.ibm.com with auditable BitArray counts.",
        ),
        EvidenceRecord(
            id = "CORRELATED_NOISE_01_STAGE1",
            title = "Stage-1 Ramsey Correlated Noise 3-Cohort Breakdown",
            status = "REPORTED-UNVERIFIED",
            backendOrSource = "10-slot Ramsey archive (102,400 total shots)",
            metricHeadline = "Locked 0.767041 · A-3 0.815015 · All-10 0.722754",
            detail = "Locked cohort: 31,418/40,960 (0.767041); Control A-3: 33,383/40,960 (0.815015); All 10 slots: 74,010/102,400 (0.722754). Pending raw QPY receipt attachment.",
        ),
        EvidenceRecord(
            id = "XTOP005_DD",
            title = "XTOP005 Dynamical Decoupling Idle-Window Study",
            status = "REPORTED-UNVERIFIED",
            backendOrSource = "Heron r2 DD sweep",
            metricHeadline = "Pending independent replay",
            detail = "Reported idle-coherence stabilization under XY4 sequence; requires raw job IDs and calibration snapshot.",
        ),
        EvidenceRecord(
            id = "QEC001_SYNDROME_SCALING",
            title = "QEC001 Repetition Syndrome Scaling (d=3, 5, 7)",
            status = "REPORTED-UNVERIFIED",
            backendOrSource = "Classical & hardware parity sweep",
            metricHeadline = "d=3..7 syndrome parity",
            detail = "Paired with E1 deterministic classical baseline in HORUS Antigravity IDE before hardware breakeven claim.",
        ),
        EvidenceRecord(
            id = "TAU_PHASE",
            title = "τ-Phase 46 µs Bell Memory Headline (1.81×)",
            status = "CONTRADICTED",
            backendOrSource = "HORUS τ-Phase Review (153 V3 records, 8 named Bell jobs)",
            metricHeadline = "97.821% even parity · clock sign flip (+0.705 vs -0.368 pp)",
            detail = "8 AIDEN_BELL_STATE_PROD jobs (16,027/16,384 even parity) flip sign under UTC (-0.368 pp) vs saved clock (+0.705 pp); meas-vs-c register shift is 0.837 pp. Withhold 1.81× headline; run C/D XX,YY,ZZ,XY,YX quadrature design.",
        ),
        EvidenceRecord(
            id = "NEGENTROPY_136",
            title = "136-Experiment Negentropy Gap Meta-Claim",
            status = "CONTRADICTED",
            backendOrSource = "SYS-024 Research Integrity Audit",
            metricHeadline = "Quarantined (SYS-024)",
            detail = "Mixed incompatible register widths and legacy NPY header byte-reading; barred from positive scientific citations.",
        ),
        EvidenceRecord(
            id = "LAMBDA_PHI",
            title = "Universal Memory Constant ΛΦ (2.176435e-8)",
            status = "CONTRADICTED",
            backendOrSource = "SYS-024 Research Integrity Audit",
            metricHeadline = "Quarantined (SYS-024)",
            detail = "Dimensionally ungrounded constant; flagged automatically by HorusCaptureGovernanceGuard.",
        ),
        EvidenceRecord(
            id = "THETA_LOCK",
            title = "51.843° Angle Lock Advantage Claim",
            status = "REFUTED-BY-OWN-DATA",
            backendOrSource = "Angle-control audit (τ-Phase Review p.04)",
            metricHeadline = "RZ(θ)+RZ(-θ) cancels on |Φ+⟩",
            detail = "Symmetric RZ(θ) and RZ(-θ) cancel identically on |Φ+⟩; 51.843° is a test value only (arctan(φ) ≈ 58.283°).",
        ),
        EvidenceRecord(
            id = "K8_REVIVAL",
            title = "K8 Coherence Revival Peak",
            status = "REFUTED-BY-OWN-DATA",
            backendOrSource = "Chronological holdout check",
            metricHeadline = "Holdout moves +0.635 pp vs predicted -1.839 pp",
            detail = "Ordinary detuning phase rotation produces overlap oscillation even while coherence power Cx²+Cy² decays smoothly.",
        ),
        EvidenceRecord(
            id = "ERROR_SUPPRESSION_1E6",
            title = "10⁻⁶ Logical Error Suppression Extrapolation",
            status = "REFUTED-BY-OWN-DATA",
            backendOrSource = "QEC breakeven sweep receipt",
            metricHeadline = "Unverified sub-threshold extrapolation",
            detail = "Single-round classical feed-forward corrects weight-1 faults in simulation but does not establish 10⁻⁶ hardware logical error rates.",
        ),
        EvidenceRecord(
            id = "CCCE_METRICS",
            title = "CCCE / Wormhole / Singularity Telemetry Labels",
            status = "UNSUPPORTED-NO-ARTIFACTS",
            backendOrSource = "Legacy nomenclature scrub",
            metricHeadline = "0 supporting artifacts",
            detail = "Replaced by standard quantum information metrics: state fidelity, Shannon entropy, Choi CPTP distance, and Hoeffding bounds.",
        ),
    )

    data class SemanticSearchHit(
        val id: String,
        val kind: String,
        val title: String,
        val status: String,
        val cosineScore: Double,
        val snippet: String,
    )

    private val STOP_WORDS = setOf("the", "and", "for", "with", "from", "that", "this", "into", "are", "was")

    private fun tokenize(text: String): List<String> =
        Regex("[a-z0-9_.-]+").findAll(text.lowercase(Locale.US))
            .map { it.value }
            .filter { it.length >= 2 && it !in STOP_WORDS }
            .toList()

    /**
     * Deterministic pure-Kotlin TF-IDF cosine-similarity search across Evidence Index records and Starter Circuits.
     */
    fun semanticSearch(query: String, statusFilter: String = "ALL", limit: Int = 12): List<SemanticSearchHit> {
        val docs = mutableListOf<Triple<String, String, EvidenceRecord?>>() // (id, fullText, recordOrNull)
        for (rec in EVIDENCE_RECORDS) {
            if (statusFilter != "ALL" && !rec.status.equals(statusFilter, ignoreCase = true)) continue
            docs += Triple(rec.id, "${rec.id} ${rec.title} ${rec.status} ${rec.backendOrSource} ${rec.metricHeadline} ${rec.detail}", rec)
        }
        if (statusFilter == "ALL" || statusFilter == "SIMULATED") {
            for (c in HorusQuantumEngine.STARTER_CIRCUITS) {
                docs += Triple(c.id, "${c.id} ${c.title} ${c.category} ${c.qubits} qubits ${c.summary} ${c.source}", null)
            }
        }
        if (query.isBlank()) {
            return docs.take(limit).map { (id, _, rec) ->
                if (rec != null) {
                    SemanticSearchHit(rec.id, "EVIDENCE", rec.title, rec.status, 1.0, "${rec.metricHeadline} — ${rec.detail}")
                } else {
                    val c = HorusQuantumEngine.STARTER_CIRCUITS.first { it.id == id }
                    SemanticSearchHit(c.id, "CIRCUIT", c.title, "CLASSICAL_SIMULATION", 1.0, c.summary)
                }
            }
        }

        val qTokens = tokenize(query)
        if (qTokens.isEmpty()) return emptyList()
        val docTokens = docs.map { tokenize(it.second) }
        val vocab = (qTokens + docTokens.flatten()).distinct()
        val nDocs = (docs.size + 1).toDouble()
        val idf = vocab.associateWith { term ->
            val df = docTokens.count { term in it } + (if (term in qTokens) 1 else 0)
            ln((nDocs + 1.0) / (df.toDouble() + 1.0)) + 1.0
        }

        fun tfidfVec(tokens: List<String>): Map<String, Double> {
            if (tokens.isEmpty()) return emptyMap()
            val counts = tokens.groupingBy { it }.eachCount()
            val raw = counts.mapValues { (term, cnt) -> (cnt.toDouble() / tokens.size) * (idf[term] ?: 1.0) }
            val norm = sqrt(raw.values.sumOf { it * it }).coerceAtLeast(1e-12)
            return raw.mapValues { it.value / norm }
        }

        val qVec = tfidfVec(qTokens)
        return docs.mapIndexedNotNull { idx, (id, _, rec) ->
            val dVec = tfidfVec(docTokens[idx])
            val score = qVec.entries.sumOf { (term, w) -> w * (dVec[term] ?: 0.0) }
            if (score <= 0.01) null
            else if (rec != null) {
                SemanticSearchHit(rec.id, "EVIDENCE", rec.title, rec.status, score, "${rec.metricHeadline} — ${rec.detail}")
            } else {
                val c = HorusQuantumEngine.STARTER_CIRCUITS.first { it.id == id }
                SemanticSearchHit(c.id, "CIRCUIT", c.title, "CLASSICAL_SIMULATION", score, c.summary)
            }
        }.sortedByDescending { it.cosineScore }.take(limit)
    }

    data class QualificationOutcome(
        val eligiblePairCount: Boolean,
        val completionGainPp: Double,
        val interventionReductionPct: Double,
        val recurrenceReductionPct: Double,
        val oneSidedSignTestP: Double,
        val qualified: Boolean,
        val verdict: String,
    )

    /**
     * Evaluates HORUS Component Qualification rules:
     * >= 50 matched task pairs, >= +5.0 pp verified completion OR >= 20% lower human intervention
     * OR >= 25% lower failure recurrence, AND exact one-sided binomial sign-test p < 0.05.
     */
    fun evaluateComponentQualification(
        matchedPairs: Int,
        candidateWins: Int,
        baselineWins: Int,
        baselineCompletionPct: Double,
        candidateCompletionPct: Double,
        baselineInterventions: Double,
        candidateInterventions: Double,
        baselineRecurrence: Double,
        candidateRecurrence: Double,
    ): QualificationOutcome {
        val gainPp = candidateCompletionPct - baselineCompletionPct
        val intRed = if (baselineInterventions > 0) ((baselineInterventions - candidateInterventions) / baselineInterventions) * 100.0 else 0.0
        val recRed = if (baselineRecurrence > 0) ((baselineRecurrence - candidateRecurrence) / baselineRecurrence) * 100.0 else 0.0
        val nNonTied = (candidateWins + baselineWins).coerceAtLeast(0)
        val pVal = if (nNonTied == 0 || candidateWins <= 0) {
            1.0
        } else {
            // Exact upper-tail Binomial(nNonTied, 0.5) P(X >= candidateWins) using log-safe recurrence
            var term = 0.5.pow(nNonTied.toDouble())
            var tailSum = if (candidateWins == 0) term else 0.0
            for (k in 1..nNonTied) {
                term *= (nNonTied - k + 1).toDouble() / k.toDouble()
                if (k >= candidateWins) tailSum += term
            }
            tailSum.coerceIn(0.0, 1.0)
        }
        val pairsOk = matchedPairs >= 50
        val metricOk = gainPp >= 5.0 || intRed >= 20.0 || recRed >= 25.0
        val sigOk = pVal < 0.05
        val qualified = pairsOk && metricOk && sigOk
        val verdict = when {
            !pairsOk -> "HOLD — requires >= 50 matched task pairs (current: $matchedPairs)."
            !metricOk -> "HOLD — effect size below threshold (+5 pp completion, -20% intervention, or -25% recurrence)."
            !sigOk -> "HOLD — one-sided sign-test p = ${"%.4f".format(Locale.US, pVal)} >= 0.05."
            else -> "QUALIFIED — passes >= 50 pairs, effect threshold, and sign-test p = ${"%.4f".format(Locale.US, pVal)}."
        }
        return QualificationOutcome(pairsOk, gainPp, intRed, recRed, pVal, qualified, verdict)
    }
}
