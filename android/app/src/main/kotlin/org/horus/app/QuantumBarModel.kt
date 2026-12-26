package org.horus.app

/**
 * What the Quantum screen's single top bar offers. Pure Kotlin, JVM unit-testable.
 *
 * The bar replaces the stack of chip rows the screen used to open with (panes, starter circuits,
 * execution tiers and backend targets). Each choice is one chip that opens a short menu, so the
 * editor starts near the top of the screen.
 */
enum class IdeWorkspacePane(val label: String) {
    WORKBENCH("Quantum IDE"),
    CAPTURE("Capture & Voice"),
    POWER_VAULT("Power & Vault"),
    EVIDENCE("Evidence & EQD"),
}

enum class QuantumExecutionTier(val badge: String, val subtitle: String) {
    TIER_1_SIM("1 · Sim (Free)", "Deterministic in-app statevector & projective branch engine (hardware=false)"),
    TIER_2_DRY_RUN("2 · Dry Run", "Target ISA transpilation & coupling layout check (0 QPU credits)"),
    TIER_3_CAPSULE("3 · QPU Capsule", "Unsigned RFC 8785 Execution Capsule staged for local Ed25519 countersigning"),
}

/** [shortTitle] is what the bar's chip shows; the menu lists the full [title]. */
enum class QuantumBackendTarget(val title: String, val shortTitle: String, val isaSummary: String) {
    IBM_FEZ("ibm_fez (156Q Heron r2 · Heavy-Hex)", "ibm_fez", "{cz, id, rx, rz, rzz, sx, x} · Heavy-Hex degree-2/3"),
    IONQ_ARIA("ionq_aria (QCCD · All-to-All)", "ionq_aria", "{gpi, gpi2, ms, zz} · All-to-All trapped-ion ring"),
    BLUEQUBIT_CPU("BlueQubit CPU / MPS (34Q+)", "BlueQubit CPU", "OpenQASM 2.0/3.0 · Matrix Product State tensor contraction"),
}

enum class QuantumBarPicker { PANE, CIRCUIT, TIER, TARGET }

object QuantumBarModel {
    /** The pane chip is always there; the circuit, tier and target chips belong to the IDE pane. */
    fun pickersFor(pane: IdeWorkspacePane): List<QuantumBarPicker> =
        if (pane == IdeWorkspacePane.WORKBENCH) QuantumBarPicker.entries.toList()
        else listOf(QuantumBarPicker.PANE)

    /** Clamps a saved index so a shorter list after an update never crashes the screen. */
    fun <T> pick(entries: List<T>, savedIndex: Int): T = entries[savedIndex.coerceIn(0, entries.lastIndex)]
}
