package org.horus.app

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.CheckCircle
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.PauseCircle
import androidx.compose.material.icons.filled.Search
import androidx.compose.material.icons.filled.VerifiedUser
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.minimumInteractiveComponentSize
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

/**
 * NEXUS-IME-001 & HORUS Workstation semantic action boundary:
 * Insert (direct buffer write), Suggest (AI preview), Execute (governed runtime run), Approve (human sign-off).
 */
enum class WorkstationActionKind(val badge: String, val accent: Color) {
    INSERT("INSERT", HorusPalette.AccentCyan),
    SUGGEST("SUGGEST", HorusPalette.ResearchViolet),
    EXECUTE("EXECUTE", HorusPalette.WarningAmber),
    APPROVE("APPROVE", HorusPalette.VerifiedGreen),
}

enum class GovernedApprovalStatus(val label: String, val color: Color) {
    PENDING_APPROVAL("AWAITING APPROVAL", HorusPalette.WarningAmber),
    APPROVED("APPROVED & VERIFIED", HorusPalette.VerifiedGreen),
    PAUSED("PAUSED", HorusPalette.AccentCyan),
    REJECTED("REJECTED", HorusPalette.ErrorRose),
}

data class VerificationEvidenceCheck(
    val id: String,
    val label: String,
    val detail: String,
    val passed: Boolean,
)

data class GovernedMissionApprovalItem(
    val actionId: String,
    val missionId: String,
    val title: String,
    val agentName: String,
    val actionKind: WorkstationActionKind,
    val status: GovernedApprovalStatus,
    val targetNode: String,
    val diffOrCommandSummary: String,
    val receiptHashShort: String,
    val checks: List<VerificationEvidenceCheck>,
)

/**
 * Pure deterministic ledger for consequential action approvals & verification evidence.
 * Prevents unapproved execution and integrates with [HorusContinuitySessionLedger] for idempotency.
 */
class HorusApprovalGateController(
    private val continuityLedger: HorusContinuitySessionLedger = HorusContinuitySessionLedger(),
    /**
     * The two sample items describe test runs and receipts that never happened. The app passes false
     * so the gate starts empty and the header counts only what the user staged; tests keep the samples.
     */
    seedDemoItems: Boolean = true,
) {
    private val items = LinkedHashMap<String, GovernedMissionApprovalItem>()

    init {
        if (seedDemoItems) defaultSeedItems().forEach { items[it.actionId] = it }
    }

    fun allItems(): List<GovernedMissionApprovalItem> = items.values.toList()

    fun pendingCount(): Int = items.values.count { it.status == GovernedApprovalStatus.PENDING_APPROVAL }

    fun stageActionForApproval(item: GovernedMissionApprovalItem): Boolean {
        if (!continuityLedger.canExecuteActionIdempotently(item.actionId)) return false
        items[item.actionId] = item
        return true
    }

    fun approve(actionId: String): GovernedMissionApprovalItem? {
        val existing = items[actionId] ?: return null
        if (existing.status == GovernedApprovalStatus.APPROVED) return existing
        if (!continuityLedger.recordActionCompleted(actionId)) {
            val synced = existing.copy(status = GovernedApprovalStatus.APPROVED)
            items[actionId] = synced
            return synced
        }
        val updated = existing.copy(status = GovernedApprovalStatus.APPROVED)
        items[actionId] = updated
        return updated
    }

    fun pause(actionId: String): GovernedMissionApprovalItem? {
        val existing = items[actionId] ?: return null
        val updated = existing.copy(status = GovernedApprovalStatus.PAUSED)
        items[actionId] = updated
        return updated
    }

    fun reject(actionId: String): GovernedMissionApprovalItem? {
        val existing = items[actionId] ?: return null
        val updated = existing.copy(status = GovernedApprovalStatus.REJECTED)
        items[actionId] = updated
        return updated
    }

    companion object {
        fun defaultSeedItems(): List<GovernedMissionApprovalItem> = listOf(
            GovernedMissionApprovalItem(
                actionId = "act-msn408-validator",
                missionId = "MSN-408",
                title = "Apply syntax_validator.py strict AST token guard",
                agentName = "HORUS + Verifier",
                actionKind = WorkstationActionKind.APPROVE,
                status = GovernedApprovalStatus.PENDING_APPROVAL,
                targetNode = "Node Alpha -> Node Beta",
                diffOrCommandSummary = "pytest -q tests/test_validator.py (18 passed, 0 failed) • RFC 8785 JCS verified",
                receiptHashShort = "abe1465c9f02",
                checks = listOf(
                    VerificationEvidenceCheck("build", "Build", ":app & :keyboard compiled cleanly", true),
                    VerificationEvidenceCheck("tests", "Tests", "18/18 validator & regression assertions passed", true),
                    VerificationEvidenceCheck("validation", "Validation", "Zero trailing auto-submit newlines or stubs", true),
                    VerificationEvidenceCheck("artifacts", "Artifacts", "JCS SHA-256 receipt abe1465c9f02 signed", true),
                ),
            ),
            GovernedMissionApprovalItem(
                actionId = "act-msn409-qec",
                missionId = "MSN-409",
                title = "Dry-run AdaptiveQEC 5Q syndrome circuit on ibm_fez topology",
                agentName = "HORUS Quantum Lab",
                actionKind = WorkstationActionKind.EXECUTE,
                status = GovernedApprovalStatus.PENDING_APPROVAL,
                targetNode = "Node Beta (Qiskit-Aer bwrap)",
                diffOrCommandSummary = "Depth 23 • 5Q / 8 2Q • CLASSICAL_SIMULATION (no network in bwrap)",
                receiptHashShort = "c66d4076e41b",
                checks = listOf(
                    VerificationEvidenceCheck("build", "Circuit Compile", "AdaptiveQEC -> OpenQASM 3.0 deterministic", true),
                    VerificationEvidenceCheck("tests", "Parity Check", "Syndrome 11 & edge Toffoli recovery verified", true),
                    VerificationEvidenceCheck("validation", "Claims Firewall", "CLASSICAL_SIMULATOR provenance tagged", true),
                    VerificationEvidenceCheck("artifacts", "Receipt", "c66d4076e41b ready for sign-off", true),
                ),
            ),
        )
    }
}

data class CommandPaletteEntry(
    val id: String,
    val category: String,
    val title: String,
    val subtitle: String,
    val shortcutHint: String = "",
    val keywords: List<String> = emptyList(),
)

object HorusCommandPaletteCatalog {
    fun buildDefaultEntries(): List<CommandPaletteEntry> = listOf(
        CommandPaletteEntry("posture_auto", "Foldable Posture", "Switch Posture: Auto Hardware (WindowManager)", "Follow physical Samsung Z Fold hinge & screen bounds", "⌘0", listOf("fold", "hinge", "auto")),
        CommandPaletteEntry("posture_folded", "Foldable Posture", "Switch Posture: ① Folded Companion", "Compact one-handed phone layout with bottom thumb bar", "⌘1", listOf("phone", "cover", "compact")),
        CommandPaletteEntry("posture_book", "Foldable Posture", "Switch Posture: ② Unfolded Book Dual-Pane", "Project explorer + multi-tab editor + split NEXUS keyboard", "⌘2", listOf("dual", "split", "book")),
        CommandPaletteEntry("posture_tabletop", "Foldable Posture", "Switch Posture: ③ Tabletop Terminal + Control Deck", "Hinged upper terminal & lower tactile mission control deck", "⌘3", listOf("hinge", "half", "laptop", "terminal")),
        CommandPaletteEntry("posture_expanded", "Foldable Posture", "Switch Posture: ④ Expanded 3-Pane Workstation", "Navigator + Editor + Verification & Evidence + F1–F12 NEXUS", "⌘4", listOf("desktop", "landscape", "wide")),
        CommandPaletteEntry("nexus_python", "NEXUS Profile", "NEXUS Profile: Python", "4-space indent, def, self, ->, async/await, pytest tokens", "Alt+P", listOf("py", "keyboard")),
        CommandPaletteEntry("nexus_rust", "NEXUS Profile", "NEXUS Profile: Rust", "fn, &mut, impl, match, Result<T,E>, ::, lifetimes", "Alt+R", listOf("rs", "cargo", "keyboard")),
        CommandPaletteEntry("nexus_typescript", "NEXUS Profile", "NEXUS Profile: TypeScript", "const, async =>, interface, ===, ?., template literals", "Alt+T", listOf("ts", "tsx", "js")),
        CommandPaletteEntry("nexus_bash", "NEXUS Profile", "NEXUS Profile: Bash / POSIX", "Pipes, &&, 2>&1, set -euo pipefail, Ctrl+C, tmux", "Alt+B", listOf("shell", "sh", "termux")),
        CommandPaletteEntry("nexus_powershell", "NEXUS Profile", "NEXUS Profile: PowerShell", "\$_, Where-Object, @{}, -ErrorAction Stop", "Alt+W", listOf("ps1", "windows", "wsl")),
        CommandPaletteEntry("nexus_quantum", "NEXUS Profile", "NEXUS Profile: Quantum / OpenQASM 3.0", "qubit[n], h, cx, ccx, rz(θ), measure, Dirac kets |ψ⟩", "Alt+Q", listOf("qasm", "qpu", "bell")),
        CommandPaletteEntry("nexus_dnalang", "NEXUS Profile", "NEXUS Profile: dna::}{::lang", "dna::}{::lang, ::}{::, organism, gene, helix, bond, toffoli", "Alt+D", listOf("dna", "qec", "osiris")),
        CommandPaletteEntry("tab_workstation", "Navigation", "Open Foldable Workstation", "Unified HORUS + NEXUS adaptive 4-mode engineering workspace", "⌘W", listOf("fold", "workspace")),
        CommandPaletteEntry("tab_ide", "Navigation", "Open Quantum Agent Lab (Antigravity IDE)", "3D quantum histograms, Heavy-Hex/QCCD topology & pass lab", "⌘I", listOf("quantum", "circuit", "3d")),
        CommandPaletteEntry("tab_terminal", "Navigation", "Open HORUS Live Terminal", "Interactive Node Alpha / Node Beta session terminal", "⌘J", listOf("cli", "shell")),
        CommandPaletteEntry("tab_isis", "Navigation", "Activate ISIS Voice Command", "Push-to-talk hands-free voice prompt & mission capture", "⌘M", listOf("mic", "speech", "voice")),
        CommandPaletteEntry("action_handoff", "Continuity", "Sync Session Checkpoint (Node Alpha ↔ Node Beta)", "Idempotent cross-device mission & cursor handoff", "⌘S", listOf("sync", "beta", "alpha", "resume")),
        CommandPaletteEntry("action_new_mission", "Governance", "Promote Draft to Governed HORUS Mission", "Create engineering or read-only research mission with EQD", "⌘N", listOf("mission", "promote", "task")),
        CommandPaletteEntry("tab_scorecard", "EQD Governance", "Open Configurable Release Scorecard (v1.1)", "Weighted rubric profiles, SHA-256 weight lock & 10 mandatory gates", "⌘E", listOf("scorecard", "weights", "rubric", "release", "eqd")),
        CommandPaletteEntry("tab_rule_lab", "Workforce DNA", "Open 128-State employee.dna Scoped Repair Lab", "7-bit compiled dna::}{::lang rule evaluator & single-nonce mission card", "⌘D", listOf("128", "dna", "rule", "employee", "thoth")),
        CommandPaletteEntry("tab_copilot_radar", "Copilot 2.0", "Open Auto-Enhance & Zenodo/arXiv Research Radar", "AC-001 JCS verifier, AC-002 Claims Firewall & AC-004 live literature scan", "⌘R", listOf("radar", "zenodo", "arxiv", "enhance", "advance", "bell")),
    )

    fun search(query: String, entries: List<CommandPaletteEntry> = buildDefaultEntries()): List<CommandPaletteEntry> {
        val q = query.trim().lowercase()
        if (q.isEmpty()) return entries
        val tokens = q.split(Regex("\\s+")).filter { it.isNotBlank() }
        return entries
            .mapNotNull { entry ->
                val haystack = "${entry.title} ${entry.category} ${entry.subtitle} ${entry.keywords.joinToString(" ")}".lowercase()
                if (!tokens.all { it in haystack }) return@mapNotNull null
                val score = (if (entry.title.lowercase().startsWith(q)) 100 else 0) +
                    (if (q in entry.title.lowercase()) 40 else 0) +
                    (if (entry.keywords.any { it == q }) 30 else 0) +
                    10
                entry to score
            }
            .sortedByDescending { it.second }
            .map { it.first }
    }
}

@Composable
fun HorusCommandPaletteDialog(
    onDismiss: () -> Unit,
    onSelectCommand: (CommandPaletteEntry) -> Unit,
) {
    var query by rememberSaveable { mutableStateOf("") }
    val results = remember(query) { HorusCommandPaletteCatalog.search(query) }

    AlertDialog(
        onDismissRequest = onDismiss,
        containerColor = HorusPalette.BgCard,
        title = {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Icon(Icons.Default.Search, contentDescription = null, tint = HorusPalette.AccentCyan)
                Column(Modifier.weight(1f)) {
                    Text("HORUS Command Palette", fontWeight = FontWeight.Bold, fontSize = 16.sp, color = HorusPalette.TextPrimary)
                    Text("Search postures, NEXUS profiles, missions & tools", fontSize = 11.sp, color = HorusPalette.TextMuted)
                }
                StatusBadge("⌘K", HorusPalette.AccentCyan)
            }
        },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedTextField(
                    value = query,
                    onValueChange = { query = it },
                    placeholder = { Text("Type a command, language, or posture…", fontSize = 13.sp) },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth().testTag("command_palette_search_input"),
                )
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .heightIn(max = 320.dp)
                        .verticalScroll(rememberScrollState()),
                    verticalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    if (results.isEmpty()) {
                        Text(
                            "No matching commands for \"$query\".",
                            fontSize = 12.5.sp,
                            color = HorusPalette.TextMuted,
                            modifier = Modifier.padding(vertical = 12.dp),
                        )
                    }
                    for (item in results) {
                        Surface(
                            shape = RoundedCornerShape(10.dp),
                            color = HorusPalette.BgElevated,
                            border = BorderStroke(1.dp, HorusPalette.BorderSubtle),
                            modifier = Modifier
                                .fillMaxWidth()
                                .minimumInteractiveComponentSize()
                                .clickable {
                                    onSelectCommand(item)
                                    onDismiss()
                                }
                                .testTag("cmd_entry_${item.id}"),
                        ) {
                            Row(
                                modifier = Modifier.padding(horizontal = 12.dp, vertical = 10.dp),
                                verticalAlignment = Alignment.CenterVertically,
                                horizontalArrangement = Arrangement.spacedBy(8.dp),
                            ) {
                                Column(Modifier.weight(1f)) {
                                    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                                        StatusBadge(item.category, HorusPalette.ResearchViolet)
                                        Text(
                                            item.title,
                                            fontWeight = FontWeight.SemiBold,
                                            fontSize = 13.sp,
                                            color = HorusPalette.TextPrimary,
                                            maxLines = 1,
                                            overflow = TextOverflow.Ellipsis,
                                        )
                                    }
                                    Spacer(Modifier.height(2.dp))
                                    Text(
                                        item.subtitle,
                                        fontSize = 11.sp,
                                        color = HorusPalette.TextMuted,
                                        maxLines = 1,
                                        overflow = TextOverflow.Ellipsis,
                                    )
                                }
                                if (item.shortcutHint.isNotBlank()) {
                                    Text(
                                        item.shortcutHint,
                                        fontSize = 11.sp,
                                        fontFamily = FontFamily.Monospace,
                                        color = HorusPalette.AccentCyan,
                                    )
                                }
                            }
                        }
                    }
                }
            }
        },
        confirmButton = {
            TextButton(onClick = onDismiss, modifier = Modifier.testTag("command_palette_close_button")) {
                Text("Close")
            }
        },
    )
}

@Composable
fun VerificationAndEvidenceChecklistCard(
    items: List<GovernedMissionApprovalItem>,
    onApprove: (String) -> Unit,
    onPause: (String) -> Unit,
    onReject: (String) -> Unit,
    modifier: Modifier = Modifier,
) {
    var inspectedItem by remember { mutableStateOf<GovernedMissionApprovalItem?>(null) }
    val pending = items.count { it.status == GovernedApprovalStatus.PENDING_APPROVAL }

    SectionCard(
        title = "Verification & Evidence",
        subtitle = "Human-in-the-loop governance & EQD receipts",
        badge = if (pending > 0) "$pending PENDING" else "ALL VERIFIED",
        badgeColor = if (pending > 0) HorusPalette.WarningAmber else HorusPalette.VerifiedGreen,
        accentBorder = if (pending > 0) HorusPalette.WarningAmber.copy(alpha = 0.55f) else HorusPalette.BorderSubtle,
        modifier = modifier.testTag("verification_evidence_card"),
    ) {
        for (item in items) {
            Surface(
                shape = RoundedCornerShape(12.dp),
                color = HorusPalette.BgElevated,
                border = BorderStroke(1.dp, item.status.color.copy(alpha = 0.4f)),
                modifier = Modifier.fillMaxWidth(),
            ) {
                Column(Modifier.padding(11.dp), verticalArrangement = Arrangement.spacedBy(7.dp)) {
                    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        StatusBadge(item.missionId, HorusPalette.AccentCyan)
                        StatusBadge(item.actionKind.badge, item.actionKind.accent)
                        Spacer(Modifier.weight(1f))
                        StatusBadge(item.status.label, item.status.color)
                    }
                    Text(item.title, fontWeight = FontWeight.SemiBold, fontSize = 13.sp, color = HorusPalette.TextPrimary)
                    Text(
                        "${item.agentName} • ${item.targetNode} • sha256:${item.receiptHashShort}",
                        fontSize = 11.sp,
                        fontFamily = FontFamily.Monospace,
                        color = HorusPalette.TextMuted,
                    )
                    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                        for (chk in item.checks) {
                            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                                Icon(
                                    imageVector = if (chk.passed) Icons.Default.CheckCircle else Icons.Default.PauseCircle,
                                    contentDescription = chk.label,
                                    tint = if (chk.passed) HorusPalette.VerifiedGreen else HorusPalette.WarningAmber,
                                )
                                Text(chk.label, fontWeight = FontWeight.SemiBold, fontSize = 12.sp, color = HorusPalette.TextPrimary)
                                Text("— ${chk.detail}", fontSize = 11.5.sp, color = HorusPalette.TextSecondary, maxLines = 1, overflow = TextOverflow.Ellipsis)
                            }
                        }
                    }
                    HorizontalDivider(color = HorusPalette.BorderSubtle)
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(6.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        OutlinedButton(
                            onClick = { inspectedItem = item },
                            modifier = Modifier.testTag("inspect_evidence_${item.actionId}"),
                        ) {
                            Text("Evidence", fontSize = 11.5.sp)
                        }
                        if (item.status == GovernedApprovalStatus.PENDING_APPROVAL || item.status == GovernedApprovalStatus.PAUSED) {
                            Button(
                                onClick = { onApprove(item.actionId) },
                                colors = ButtonDefaults.buttonColors(containerColor = HorusPalette.VerifiedGreen, contentColor = Color(0xFF04131D)),
                                modifier = Modifier.testTag("approve_action_${item.actionId}"),
                            ) {
                                Icon(Icons.Default.VerifiedUser, contentDescription = null)
                                Spacer(Modifier.width(4.dp))
                                Text("Approve", fontSize = 11.5.sp, fontWeight = FontWeight.Bold)
                            }
                            FilledTonalButton(
                                onClick = { onPause(item.actionId) },
                                modifier = Modifier.testTag("pause_action_${item.actionId}"),
                            ) {
                                Text("Pause", fontSize = 11.5.sp)
                            }
                            TextButton(
                                onClick = { onReject(item.actionId) },
                                modifier = Modifier.testTag("reject_action_${item.actionId}"),
                            ) {
                                Icon(Icons.Default.Close, contentDescription = "Reject action", tint = HorusPalette.ErrorRose)
                            }
                        }
                    }
                }
            }
        }
    }

    inspectedItem?.let { ev ->
        AlertDialog(
            onDismissRequest = { inspectedItem = null },
            containerColor = HorusPalette.BgCard,
            title = { Text("Evidence Receipt • ${ev.missionId}", fontWeight = FontWeight.Bold) },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text(ev.title, fontWeight = FontWeight.SemiBold, color = HorusPalette.TextPrimary)
                    Surface(
                        shape = RoundedCornerShape(8.dp),
                        color = HorusPalette.BgCode,
                        border = BorderStroke(1.dp, HorusPalette.BorderSubtle),
                        modifier = Modifier.fillMaxWidth(),
                    ) {
                        Text(
                            text = "Agent: ${ev.agentName}\nSubstrate: ${ev.targetNode}\nJCS SHA-256: ${ev.receiptHashShort}\nSummary: ${ev.diffOrCommandSummary}",
                            fontFamily = FontFamily.Monospace,
                            fontSize = 11.5.sp,
                            color = HorusPalette.VerifiedGreen,
                            modifier = Modifier.padding(10.dp),
                        )
                    }
                }
            },
            confirmButton = {
                TextButton(onClick = { inspectedItem = null }) { Text("Done") }
            },
        )
    }
}
