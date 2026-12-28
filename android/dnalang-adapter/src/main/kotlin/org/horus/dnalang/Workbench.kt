// SPDX-License-Identifier: Apache-2.0
package org.horus.dnalang

import java.util.concurrent.CancellationException

enum class SourceLanguage(val label: String) { DNA("dna::}{::lang"), QASM3("OpenQASM 3") }

/** One message for the editor. [line] is 1-based, or null when it is about the whole program. */
data class Diagnostic(val error: Boolean, val line: Int?, val column: Int?, val message: String) {
    companion object {
        private val AT = Regex("""^([0-9]+):([0-9]+): (.*)$""", RegexOption.DOT_MATCHES_ALL)

        /** The compiler writes positions as "line:column: message". */
        fun of(text: String, error: Boolean = true): Diagnostic {
            val m = AT.find(text) ?: return Diagnostic(error, null, null, text)
            return Diagnostic(error, m.groupValues[1].toIntOrNull(), m.groupValues[2].toIntOrNull(), m.groupValues[3])
        }
    }
}

/** A program that compiled. [qasm] was read back and matches [circuit] operation for operation. */
class Compiled internal constructor(
    val source: String,
    val language: SourceLanguage,
    val circuit: Circuit,
    val qasm: String,
    /** The logical circuit id. OpenQASM input has none: the id is defined on the dna::}{::lang program. */
    val lcid: String?,
    val echoes: List<Identity.Echo>,
) {
    val name: String get() = circuit.name
}

/** [dynamic] is an OpenQASM program that reads correctly but is not a flat circuit, with the reason in [diagnostics]. */
class Compilation(val compiled: Compiled?, val diagnostics: List<Diagnostic>, val dynamic: QasmProgram? = null)

object Workbench {
    fun languageOf(source: String): SourceLanguage {
        val first = source.lineSequence().map { it.trim() }.firstOrNull { it.isNotEmpty() && !it.startsWith("//") }.orEmpty()
        return if (first.startsWith("OPENQASM")) SourceLanguage.QASM3 else SourceLanguage.DNA
    }

    /** Never throws for a bad program: what is wrong is in the diagnostics and [Compilation.compiled] is null. */
    fun compile(source: String): Compilation = try {
        if (unpairedSurrogate(source)) throw ParseError("the text holds a broken character (an unpaired surrogate)")
        when (languageOf(source)) {
            SourceLanguage.DNA -> dna(source)
            SourceLanguage.QASM3 -> qasm(source)
        }
    } catch (e: DnaError) {
        failed(e.message.orEmpty())
    } catch (_: StackOverflowError) {
        failed("the program is nested too deeply")
    }

    private fun failed(message: String) = Compilation(null, listOf(Diagnostic.of(message)))

    private fun dna(source: String): Compilation {
        val org = DnaLang.parse(source)
        val d = Sema.check(org)
        val notes = d.errors.map { Diagnostic.of(it) } + d.warnings.map { Diagnostic.of(it, error = false) }
        if (!d.ok) return Compilation(null, notes)
        val circuit = DnaLang.lower(org)
        val projection = Identity.projection(org)
        val echoes = Identity.echoes(projection)
        return Compilation(
            Compiled(source, SourceLanguage.DNA, circuit, checkedQasm(circuit), Json.digest(projection), echoes), notes,
        )
    }

    private fun qasm(source: String): Compilation {
        fun ready(c: Circuit, notes: List<String>) = Compilation(
            Compiled(source, SourceLanguage.QASM3, c, checkedQasm(c), null, emptyList()), notes.map { Diagnostic(false, null, null, it) },
        )
        // The flat form first: it is the only one that may hold delays.
        val flat = try { Qasm3.read(source) } catch (e: DnaError) { if (DELAY.containsMatchIn(source)) throw e else null }
        if (flat != null) return ready(flat, emptyList())
        val program = QasmProgram.read(source)
        val why = program.notFlat() ?: return program.toCircuit().let { (c, notes) -> ready(c, notes) }
        return Compilation(null, listOf(Diagnostic.of("$why, which DNA-Lang circuits and saved records cannot hold", error = false)), program)
    }
    private val DELAY = Regex("""(?m)^\s*delay\b""")

    private fun checkedQasm(circuit: Circuit): String {
        val text = circuit.toQasm3()
        val wrong = Qasm3.differences(text, circuit)
        if (wrong.isNotEmpty()) throw IrError("the OpenQASM output does not match the circuit: ${wrong.first()}")
        return text
    }

    private fun unpairedSurrogate(s: String): Boolean {
        var i = 0
        while (i < s.length) {
            val c = s[i++]
            if (c.isLowSurrogate()) return true
            if (c.isHighSurrogate() && (i >= s.length || !s[i++].isLowSurrogate())) return true
        }
        return false
    }

    /** Simulate and check the result before anyone sees it. [cancelled] is polled between steps of the run. */
    fun run(c: Compiled, settings: RunSettings, cancelled: () -> Boolean = { false }): SimulationResult {
        val r = Simulator.run(c.circuit, settings.shots, settings.seed, settings.engine, settings.noise) {
            if (cancelled()) throw CancellationException("cancelled")
        }
        ResultGuard.check(r, c.circuit.numCbits, settings.shots)
        return r
    }
}

data class RunSettings(val shots: Int, val seed: Long, val engine: Engine? = null, val noise: NoiseModel? = null)

/** A result or record that contradicts itself. */
class InvalidEvidence(message: String) : IllegalArgumentException(message)

/** Integrity checks on histograms and distributions. They do not say that a circuit means what its author intended. */
object ResultGuard {
    const val SUM_TOLERANCE = 1e-9

    fun check(r: SimulationResult, width: Int, shots: Int) {
        counts(r.counts, width, shots)
        r.probabilities?.let { p ->
            distribution(p, width)
            r.counts.keys.firstOrNull { (p[it] ?: 0.0) <= 0.0 }?.let { throw InvalidEvidence("outcome $it was sampled but has probability 0") }
        }
    }

    fun counts(counts: Map<*, *>, width: Int, shots: Int) {
        if (counts.isEmpty()) throw InvalidEvidence("empty histogram")
        var sum = 0L
        for ((bits, n) in counts) {
            outcome(bits, width)
            if (n !is Int && n !is Long) throw InvalidEvidence("counts must be whole numbers")
            val v = (n as Number).toLong()
            if (v !in 0..shots.toLong()) throw InvalidEvidence("count $v is outside 0 to $shots")
            sum += v
        }
        if (sum != shots.toLong()) throw InvalidEvidence("counts add up to $sum, not to $shots shots")
    }

    fun distribution(p: Map<String, Double>, width: Int) {
        if (p.isEmpty()) throw InvalidEvidence("empty distribution")
        for ((bits, v) in p) {
            outcome(bits, width)
            // The comparison is false for NaN too.
            if (!(v >= 0.0 && v <= 1.0 + SUM_TOLERANCE)) throw InvalidEvidence("probability $v of $bits is outside 0 to 1")
        }
        val sum = p.values.sum()
        if (!(kotlin.math.abs(sum - 1.0) <= SUM_TOLERANCE)) throw InvalidEvidence("probabilities add up to $sum, not to 1")
    }

    private fun outcome(bits: Any?, width: Int) {
        if (bits !is String || bits.length != width || bits.any { it != '0' && it != '1' }) {
            throw InvalidEvidence("outcome '$bits' is not exactly $width binary digits")
        }
    }
}
