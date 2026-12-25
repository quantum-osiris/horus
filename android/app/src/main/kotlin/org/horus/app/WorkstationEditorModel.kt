package org.horus.app

/**
 * The language of the file open in the workstation editor. It follows the file's extension and
 * labels the editor and the AI requests. Typing goes through the system keyboard (the HORUS Keyboard
 * or any other), so there are no per-language key rows here any more. Pure Kotlin, JVM-testable.
 */
enum class WorkstationNexusProfile(
    val id: String,
    val label: String,
    val extensions: Set<String>,
) {
    PYTHON("python", "Python", setOf("py", "pyi")),
    RUST("rust", "Rust", setOf("rs", "toml")),
    TYPESCRIPT("typescript", "TypeScript", setOf("ts", "tsx", "js", "jsx")),
    BASH("bash", "Bash", setOf("sh", "bash")),
    POWERSHELL("powershell", "PowerShell", setOf("ps1", "psm1")),
    QUANTUM("quantum", "Quantum QASM3", setOf("qasm", "qasm3")),
    DNALANG("dnalang", "dna::}{::lang", setOf("dna", "dnalang"));

    companion object {
        fun inferFromFileName(fileName: String?): WorkstationNexusProfile? {
            val ext = fileName?.substringAfterLast('.', "")?.trim()?.lowercase().orEmpty()
            if (ext.isEmpty()) return null
            return entries.firstOrNull { ext in it.extensions }
        }
    }
}
