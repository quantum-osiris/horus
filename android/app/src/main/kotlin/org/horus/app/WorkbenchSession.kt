package org.horus.app

import java.io.IOException
import java.util.concurrent.CancellationException
import kotlin.coroutines.coroutineContext
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.horus.dnalang.Compilation
import org.horus.dnalang.Engine
import org.horus.dnalang.ExperimentStore
import org.horus.dnalang.Experiments
import org.horus.dnalang.Host
import org.horus.dnalang.NoiseModel
import org.horus.dnalang.RecordSummary
import org.horus.dnalang.ResultGuard
import org.horus.dnalang.RunSettings
import org.horus.dnalang.SimulationResult
import org.horus.dnalang.Workbench

/** The run settings as typed. Nothing is corrected silently: a field that cannot be read stops the run. */
data class WorkbenchForm(
    val shots: String = "1000",
    val seed: String = "7",
    /** null picks an engine that fits. */
    val engine: Engine? = null,
    val noisy: Boolean = false,
    val oneQubit: String = "0.001",
    val twoQubit: String = "0.01",
    val readout: String = "0.02",
    val question: String = "",
) {
    fun settings(): RunSettings {
        val n = shots.trim().toIntOrNull() ?: throw IllegalArgumentException("Shots must be a whole number.")
        val s = seed.trim().toLongOrNull() ?: throw IllegalArgumentException("Seed must be a whole number.")
        val noise = if (noisy) NoiseModel(oneQubit.trim(), twoQubit.trim(), readout.trim()) else null
        return RunSettings(n, s, if (noisy) null else engine, noise)
    }

    companion object {
        fun of(s: RunSettings, question: String) = WorkbenchForm(
            shots = s.shots.toString(), seed = s.seed.toString(), engine = if (s.noise == null) s.engine else null, noisy = s.noise != null,
            question = question,
        ).let { f -> s.noise?.let { f.copy(oneQubit = it.oneQubit, twoQubit = it.twoQubit, readout = it.readout) } ?: f }
    }
}

/** A finished run, exactly as computed. */
data class WorkbenchRun(
    val source: String,
    val name: String,
    /** [SimulationResult.IDEAL] or [SimulationResult.NOISY]. */
    val tier: String,
    val engine: String,
    val shots: Int,
    val seed: Long,
    val counts: Map<String, Int>,
    /** null when there are too many outcomes to list. */
    val probabilities: Map<String, Double>?,
    val order: String,
    val recordId: String? = null,
    val notSaved: String? = null,
    val replayStatus: String? = null,
)

/** [record] is the record whose button was pressed, so the answer can appear beside it. */
data class WorkbenchNotice(val text: String, val error: Boolean, val record: String? = null)

data class WorkbenchState(
    val source: String,
    val fileName: String,
    /** Changes when the program is replaced from outside the editor. */
    val loaded: Int = 0,
    val form: WorkbenchForm = WorkbenchForm(),
    /** The compiler's answer for [compiledSource], which can be a moment behind [source]. */
    val compilation: Compilation? = null,
    val compiledSource: String? = null,
    val busy: String? = null,
    val run: WorkbenchRun? = null,
    val notice: WorkbenchNotice? = null,
    val records: List<RecordSummary> = emptyList(),
) {
    val current: Compilation? get() = compilation?.takeIf { compiledSource == source }
}

/** The Circuits workbench without its screen: compile while typing, run off the main thread, keep records. */
class WorkbenchSession(
    private val scope: CoroutineScope,
    private val store: ExperimentStore,
    private val host: Host,
    private val compute: CoroutineDispatcher,
    source: String,
    fileName: String,
) {
    private val mutable = MutableStateFlow(WorkbenchState(source, fileName))
    val state: StateFlow<WorkbenchState> = mutable.asStateFlow()
    private var compiling: Job? = null
    private var working: Job? = null

    init {
        compile(0)
        refreshRecords()
    }

    fun edit(source: String) {
        if (source == state.value.source) return
        mutable.update { it.copy(source = source) }
        compile(TYPING_PAUSE_MS)
    }

    fun load(source: String, fileName: String) {
        mutable.update { it.copy(source = source, fileName = fileName, loaded = it.loaded + 1, notice = null) }
        compile(0)
    }

    fun setForm(form: WorkbenchForm) = mutable.update { it.copy(form = form) }
    fun say(text: String, error: Boolean = false, record: String? = null) = mutable.update { it.copy(notice = WorkbenchNotice(text, error, record)) }

    private fun compile(pause: Long) {
        compiling?.cancel()
        compiling = scope.launch {
            delay(pause)
            val source = state.value.source
            val result = withContext(compute) { Workbench.compile(source) }
            mutable.update { it.copy(compilation = result, compiledSource = source) }
        }
    }

    fun run() {
        val s = state.value
        val settings = try { s.form.settings() } catch (e: IllegalArgumentException) { say(sentence(e.message), error = true); return }
        work("Running") { cancelled ->
            val done = execute(s, settings, cancelled)
            mutable.update { it.copy(run = done, notice = null) }
            loadRecords()
        }
    }

    /** Stops at the next step of the simulation. */
    fun stop() {
        working?.cancel()
        working = null
        mutable.update { if (it.busy == null) it else it.copy(busy = null, notice = WorkbenchNotice("Stopped. Nothing was saved.", false)) }
    }

    private fun execute(s: WorkbenchState, settings: RunSettings, cancelled: () -> Boolean): WorkbenchRun {
        val compilation = Workbench.compile(s.source)
        compilation.compiled?.let { c ->
            val r = Workbench.run(c, settings, cancelled)
            val run = WorkbenchRun(
                s.source, c.name, r.tier, r.engine.label, settings.shots, settings.seed, r.counts, r.probabilities,
                "Each outcome lists the classical bits, c[0] on the right.",
            )
            return try {
                val m = Experiments.create(c, settings, r, host, s.fileName, s.form.question.trim())
                if (cancelled()) throw CancellationException("stopped")
                store.save(m)
                run.copy(recordId = m["experiment_id"] as String)
            } catch (e: IllegalArgumentException) {
                run.copy(notSaved = sentence(e.message))
            } catch (e: IOException) {
                run.copy(notSaved = sentence(e.message))
            }
        }
        val dynamic = compilation.dynamic
            ?: throw IllegalArgumentException(compilation.diagnostics.first { it.error }.let { d -> (d.line?.let { "Line $it: " } ?: "") + d.message })
        require(settings.noise == null) { "The noise model runs only circuits whose gates do not depend on measured bits." }
        require(settings.engine == null || settings.engine == Engine.STATEVECTOR) { "The stabilizer engine does not run circuits with reset, ccx or conditions." }
        require(settings.seed <= Int.MAX_VALUE) { "For this kind of circuit the seed can be at most ${Int.MAX_VALUE}." }
        require(dynamic.numQubits <= HorusQuantumEngine.MAX_LOCAL_QUBITS) { "Circuits with reset, ccx or conditions run up to ${HorusQuantumEngine.MAX_LOCAL_QUBITS} qubits here." }
        val r = HorusQuantumEngine.simulate(s.source, settings.shots, settings.seed.toInt(), s.fileName)
        ResultGuard.counts(r.counts, dynamic.numQubits, settings.shots)
        return WorkbenchRun(
            s.source, r.circuit.name, SimulationResult.IDEAL, "horus-kotlin-branching-statevector", settings.shots, settings.seed, r.counts, r.probabilities,
            "Each outcome lists the final state of every qubit, q[0] on the right.",
            notSaved = "Records cannot hold circuits with reset, ccx or conditions.",
        )
    }

    fun check(id: String) = work("Checking", id) {
        val m = store.load(id)
        val source = (m["artifacts"] as Map<*, *>)["source"] as? String
        val now = source?.let { Workbench.compile(it).compiled }
        val same = now != null && now.qasm == (m["artifacts"] as Map<*, *>)["openqasm3"]
        say(
            "The record is unchanged and agrees with itself" +
                (if (m["reproduces"] != null) ", and so does the run it repeats. " else ". ") +
                if (same) "Its program still compiles to the stored circuit." else "Its program no longer compiles to the stored circuit.",
            error = !same, record = id,
        )
    }

    fun rerun(id: String) = work("Running again", id) { cancelled ->
        val parent = store.load(id)
        val m = Experiments.rerun(parent, host, cancelled = cancelled)
        if (cancelled()) throw CancellationException("stopped")
        store.save(m)
        say(replayText(m["replay_status"] as String), error = m["replay_status"] == "COUNTS_DIFFER", record = id)
        loadRecords()
    }

    fun openRecord(id: String) = work("Opening", id) {
        val m = store.load(id)
        val source = (m["artifacts"] as Map<*, *>)["source"] as? String ?: throw IllegalArgumentException("This record does not hold its program.")
        val name = (m["dataset_provenance"] as Map<*, *>)["circuit"] as String
        val settings = Experiments.settings(m)
        mutable.update {
            it.copy(source = source, fileName = name, loaded = it.loaded + 1, form = WorkbenchForm.of(settings, m["research_question"] as? String ?: ""),
                notice = WorkbenchNotice("Its program and settings are in the editor now.", false, id))
        }
        compile(0)
    }

    /** The record's file, byte for byte. A record that fails its check is still the user's to export. */
    suspend fun recordText(id: String): String = withContext(compute) { store.text(id) }

    fun refreshRecords() { scope.launch { loadRecords() } }

    private suspend fun loadRecords() {
        val list = withContext(compute) { store.list(MAX_LISTED) }
        mutable.update { it.copy(records = list) }
    }

    private fun work(label: String, record: String? = null, block: suspend (cancelled: () -> Boolean) -> Unit) {
        if (state.value.busy != null) return
        mutable.update { it.copy(busy = label, notice = null) }
        working = scope.launch {
            val problem = try {
                withContext(compute) {
                    val context = coroutineContext
                    block { !context.isActive }
                }
                null
            } catch (e: CancellationException) {
                throw e
            } catch (e: IllegalArgumentException) {
                sentence(e.message)
            } catch (e: IOException) {
                sentence(e.message)
            } catch (_: OutOfMemoryError) {
                "This circuit needs more memory than the phone gives the app."
            }
            mutable.update { it.copy(busy = null, notice = if (problem == null) it.notice else WorkbenchNotice(problem, true, record)) }
        }
    }

    companion object {
        const val TYPING_PAUSE_MS = 250L
        const val MAX_LISTED = 100

        fun sentence(text: String?): String {
            val t = text?.trim().orEmpty().ifEmpty { "Something went wrong" }
            return t.replaceFirstChar { it.uppercase() } + if (t.last() in ".!?") "" else "."
        }

        fun replayText(status: String): String = when (status) {
            "REPRODUCED" -> "Reproduced: the same circuit, settings and app version gave exactly the same counts."
            "COUNTS_DIFFER" -> "The counts differ although nothing about the run changed. Treat both records with care."
            "NEW_COMPARISON" -> "Saved as a new comparison: the app version or Android version changed since the first run, so it is not an exact repeat."
            else -> "The earlier run could not be verified."
        }
    }
}
