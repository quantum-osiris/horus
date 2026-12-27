// SPDX-License-Identifier: Apache-2.0
package org.horus.dnalang

import java.io.File
import java.io.FileOutputStream
import java.io.IOException
import java.math.BigDecimal
import java.math.RoundingMode
import java.nio.file.AtomicMoveNotSupportedException
import java.nio.file.FileAlreadyExistsException
import java.nio.file.Files
import java.nio.file.StandardCopyOption
import java.security.SecureRandom
import java.time.Instant
import java.time.ZoneOffset
import java.time.format.DateTimeFormatter

/** Where a run happened. These strings enter the record; they must not identify the person or the device. */
data class Host(val horusVersion: String, val platform: String)

/**
 * Experiment records in the format HORUS's Python side writes and reads (`horus.experiment.v1`,
 * src/horus/research/experiments.py and evidence.py). Only runs that finished are recorded here.
 * A record is a map as [Json] reads it, so what is checked is exactly what is stored.
 */
object Experiments {
    const val SCHEMA = "horus.experiment.v1"
    private const val REPLAY_SCHEMA = "horus.local-replay.v1"
    private val ID = Regex("""exp_[0-9]{14}_[0-9a-f]{6}""")
    private val SHA = Regex("""[0-9a-f]{64}""")
    private val REVISION = Regex("""[0-9a-f]{40}|[0-9a-f]{64}""")
    private val STAMP = DateTimeFormatter.ofPattern("yyyyMMddHHmmss").withZone(ZoneOffset.UTC)
    private val CREATED = DateTimeFormatter.ofPattern("yyyy-MM-dd'T'HH:mm:ss'+00:00'").withZone(ZoneOffset.UTC)

    fun isId(text: String) = ID.matches(text)

    fun newId(now: Instant): String {
        val b = ByteArray(3).also { SecureRandom().nextBytes(it) }
        return "exp_${STAMP.format(now)}_" + b.joinToString("") { "%02x".format(java.util.Locale.ROOT, it.toInt() and 255) }
    }

    fun create(
        c: Compiled, settings: RunSettings, result: SimulationResult, host: Host,
        circuitName: String = c.name, question: String = "", now: Instant = Instant.now(), id: String = newId(now),
        parent: Map<String, Any?>? = null,
    ): Map<String, Any?> {
        val measured = c.circuit.ops.mapNotNull { it.cbit }
        if (measured.size != c.circuit.numCbits || measured.toSet().size != measured.size) {
            throw InvalidEvidence("a record needs every classical bit to be measured exactly once")
        }
        ResultGuard.check(result, c.circuit.numCbits, settings.shots)
        val noise = result.noise
        val counts = result.counts.toSortedMap().mapValues { it.value.toLong() }
        val env = buildMap<String, Any?> {
            put("kind", "local_simulation"); put("hardware", false)
            put("simulator", result.engine.label); put("simulator_sha256", SourcePin.SHA256)
            put("python", "none (Kotlin)"); put("platform", host.platform); put("sandbox", "android-app")
            if (noise != null) put("noise", noise.toRecord())
        }
        val shots = settings.shots.toLong()
        val m = linkedMapOf<String, Any?>(
            "schema" to SCHEMA,
            "experiment_id" to id,
            "created_at" to CREATED.format(now),
            "status" to "completed",
            "execution_mode" to "CLASSICAL_SIMULATION",
            "execution_tier" to result.tier,
            "research_question" to question,
            "hypothesis" to "",
            "baseline" to null,
            "independent_variables" to mapOf("circuit" to circuitName, "shots" to shots, "seed" to settings.seed),
            "dependent_variables" to listOf("measurement outcome counts", "outcome probabilities"),
            "controls" to listOf(
                "circuit fixed by SHA-256", "fixed simulator seed",
                if (noise == null) "ideal simulator, no noise model" else "stated noise model, simulated exactly",
            ),
            "experimental_unit" to "one simulated execution of the circuit, repeated `shots` times",
            "randomization" to mapOf("seed" to settings.seed, "applies_to" to "simulator sampling (${result.engine.label})"),
            "shots" to shots,
            "seed" to settings.seed,
            "execution_environment" to env,
            "versions" to mapOf(
                "dnalang" to "${DnaLang.NAME} ${DnaLang.VERSION}", "dnalang_source" to SourcePin.ROOT,
                "dnalang_revision" to null, "dnalang_ported_from" to DnaLang.PORTED_FROM,
                "horus" to host.horusVersion, "qiskit" to null,
            ),
            "dataset_provenance" to mapOf(
                "circuit" to circuitName,
                "circuit_sha256" to sha256Hex(c.source),
                "openqasm3_sha256" to sha256Hex(c.qasm),
                "lcid" to c.lcid,
                "compiler_pin" to mapOf("git_head" to null, "working_tree_sha256" to SourcePin.SHA256),
                "circuit_profile" to profile(c.circuit),
            ),
            "acceptance_criteria" to null,
            "disconfirming_outcomes" to null,
            "results" to mapOf(
                "counts" to counts, "probabilities" to frequencies(counts, shots),
                "counts_sha256" to Json.digest(counts), "total_shots" to shots,
            ),
            "limitations" to limitations(noise),
            "artifacts" to mapOf(
                "source" to c.source, "source_language" to c.language.label, "openqasm3" to c.qasm,
                // The simulator runs in this process, so its reply is the counts object itself.
                "counts_output_sha256" to sha256Hex(Json.canonical(counts)),
            ),
            "error" to null,
            "reproduces" to parent?.get("experiment_id"),
            "reproduced" to null,
        )
        m["execution_identity_sha256"] = identity(m)
        if (parent != null) {
            val status = replayStatus(m, parent)
            m["parent_identity_sha256"] = parent["execution_identity_sha256"]
            m["parent_receipt_sha256"] = parent["receipt_sha256"]
            m["replay_status"] = status
            m["reproduced"] = status == "REPRODUCED"
        }
        m["receipt_sha256"] = receipt(m)
        validate(m)
        return m
    }

    private fun limitations(noise: NoiseModel?) = listOf(
        if (noise == null) "Local simulation on an ideal (noiseless) simulator: not a measurement on quantum hardware."
        else "Local simulation with the stated noise model: not a measurement on quantum hardware and not a model of a named device.",
        "Counts are sampled with the recorded seed; another seed gives different counts.",
        "Delays and barriers do nothing in this simulation.",
    )

    /** The observed frequencies, rounded as Python's `round(count / shots, 6)`. */
    private fun frequencies(counts: Map<String, Long>, shots: Long): Map<String, Double> =
        counts.mapValues { BigDecimal(it.value.toDouble() / shots).setScale(6, RoundingMode.HALF_EVEN).toDouble() }

    private fun profile(c: Circuit): Map<String, Any?> = mapOf(
        "ir" to mapOf("n_qubits" to c.numQubits.toLong(), "ops" to c.ops.size.toLong(), "sha256" to c.sha256()),
        "num_bits" to c.numCbits.toLong(),
        "measurement_map" to c.ops.filter { it.cbit != null }.map { listOf(it.qubits[0].toLong(), it.cbit!!.toLong()) },
        "schedule" to c.ops.withIndex().filter { it.value.name in Circuit.IDLE }.map { (i, o) ->
            listOf(i.toLong(), o.name, o.qubits.map { it.toLong() }, o.duration?.let(Timing::canonical))
        },
        "schedule_unit" to "seconds",
        "timing_model" to "ideal_idle",
    )

    /** Everything that must match for a rerun to count as the same experiment. */
    fun identity(m: Map<String, Any?>): String {
        val prov = m.obj("dataset_provenance")
        return Json.digest(mapOf(
            "schema" to REPLAY_SCHEMA,
            "source" to prov["circuit_sha256"], "qasm" to prov["openqasm3_sha256"],
            "profile" to prov["circuit_profile"], "compiler" to prov["compiler_pin"],
            "versions" to m["versions"], "execution_mode" to m["execution_mode"],
            "backend" to m["execution_environment"], "shots" to m["shots"], "seed" to m["seed"],
        ))
    }

    /** Detects a changed record. It is a checksum, not a signature: it does not prove who made the record. */
    fun receipt(m: Map<String, Any?>): String {
        val body = m.filterKeys { it != "path" && it != "receipt_sha256" }.toMutableMap()
        (body["results"] as? Map<*, *>)?.let { r -> body["results"] = r.filterKeys { it != "probabilities" } }
        return Json.digest(body)
    }

    fun replayStatus(child: Map<String, Any?>, parent: Map<String, Any?>): String = when {
        parent["status"] != "completed" -> "PARENT_UNVERIFIED"
        parent["execution_identity_sha256"] != child["execution_identity_sha256"] -> "NEW_COMPARISON"
        parent.obj("results")["counts"] != child.obj("results")["counts"] -> "COUNTS_DIFFER"
        else -> "REPRODUCED"
    }

    /** Check a completed record against itself. Throws [InvalidEvidence] naming the first thing that is wrong. */
    fun validate(m: Map<String, Any?>) {
        fun check(ok: Boolean, why: String) { if (!ok) throw InvalidEvidence(why) }
        check(m["schema"] == SCHEMA && (m["experiment_id"] as? String)?.let(::isId) == true, "wrong ID or schema")
        check(m["receipt_sha256"] == receipt(m), "the receipt does not match the record: it was changed after it was saved")
        check(m["status"] == "completed" && m["error"] == null, "the run is not marked completed")
        val prov = m.obj("dataset_provenance")
        val pin = prov.obj("compiler_pin")
        val art = m.obj("artifacts")
        for (d in listOf(prov["circuit_sha256"], pin["working_tree_sha256"], art["counts_output_sha256"])) {
            check(d is String && SHA.matches(d), "invalid evidence digest")
        }
        check(pin["git_head"].let { it == null || it is String && REVISION.matches(it) }, "invalid compiler revision")

        val env = m.obj("execution_environment")
        check(m["execution_mode"] == "CLASSICAL_SIMULATION" && env["hardware"] == false && env["kind"] == "local_simulation" &&
            !(env["simulator"] as? String).isNullOrEmpty(), "the record does not describe a local simulation")
        // Records made before noise models existed have no tier and are ideal.
        val noisy = env["noise"] != null
        val tier = if ("execution_tier" in m) m["execution_tier"] else SimulationResult.IDEAL
        check(tier == if (noisy) SimulationResult.NOISY else SimulationResult.IDEAL, "the simulation label does not match the noise model")
        if (noisy) {
            val n = env.obj("noise")
            check(n == noiseOf(n)?.toRecord(), "invalid noise model")
        }

        val qasm = art["openqasm3"] as? String ?: throw InvalidEvidence("the record holds no OpenQASM")
        check(sha256Hex(qasm) == prov["openqasm3_sha256"], "stored OpenQASM digest mismatch")
        val circuit = try { Qasm3.read(qasm) } catch (e: DnaError) { throw InvalidEvidence("stored OpenQASM is not readable: ${e.message}") }
        check(circuit.ops.count { it.cbit != null } == circuit.numCbits, "incomplete measurement map")
        check(profile(circuit) == prov["circuit_profile"], "stored circuit profile mismatch")
        (art["source"] as? String)?.let { check(sha256Hex(it) == prov["circuit_sha256"], "stored source digest mismatch") }
        check(m["execution_identity_sha256"] == identity(m), "stored execution identity mismatch")

        val inputs = m.obj("independent_variables")
        val shots = m["shots"]
        val seed = m["seed"]
        check(shots is Long && shots in 1..Simulator.MAX_SHOTS && seed is Long && seed in 0 until (1L shl 53) &&
            inputs["shots"] == shots && inputs["seed"] == seed && m.obj("randomization")["seed"] == seed &&
            inputs["circuit"] == prov["circuit"], "inconsistent run settings")

        val results = m.obj("results")
        val counts = results.obj("counts")
        ResultGuard.counts(counts, circuit.numCbits, (shots as Long).toInt())
        check(results["total_shots"] == shots && results["counts_sha256"] == Json.digest(counts), "stored count digest or shot total mismatch")
        check(results["probabilities"] == frequencies(counts.mapValues { it.value as Long }, shots), "stored probability mismatch")
        if (m["reproduces"] == null) check(m["reproduced"] == null && "replay_status" !in m, "unexpected replay claim")
    }

    /** Check a rerun's claim against the parent it names. */
    fun validateReplay(child: Map<String, Any?>, parent: Map<String, Any?>) {
        val expected = replayStatus(child, parent)
        if (child["reproduces"] != parent["experiment_id"] ||
            child["parent_receipt_sha256"] != parent["receipt_sha256"] ||
            child["parent_identity_sha256"] != parent["execution_identity_sha256"] ||
            child["replay_status"] != expected || child["reproduced"] != (expected == "REPRODUCED")
        ) throw InvalidEvidence("the rerun result it claims is not what the two records show")
    }

    private fun noiseOf(n: Map<String, Any?>): NoiseModel? = try {
        NoiseModel(n["one_qubit"] as String, n["two_qubit"] as String, n["readout_flip"] as String)
    } catch (_: RuntimeException) { null }

    /** The settings that made this record, to run it again. */
    fun settings(m: Map<String, Any?>): RunSettings {
        val env = m.obj("execution_environment")
        val engine = Engine.entries.firstOrNull { it.label == env["simulator"] }
            ?: throw InvalidEvidence("this app does not have the simulator '${env["simulator"]}'")
        return RunSettings((m["shots"] as Long).toInt(), m["seed"] as Long, engine, if (env["noise"] == null) null else noiseOf(env.obj("noise")))
    }

    /**
     * Run the program stored in [parent] again with the same settings and compare. The result is a new record,
     * also when it differs.
     */
    fun rerun(parent: Map<String, Any?>, host: Host, now: Instant = Instant.now(), cancelled: () -> Boolean = { false }): Map<String, Any?> {
        validate(parent)
        val source = parent.obj("artifacts")["source"] as? String
            ?: throw InvalidEvidence("this record does not hold its source, so it cannot be run again here")
        val compilation = Workbench.compile(source)
        val c = compilation.compiled ?: throw InvalidEvidence("the stored program no longer compiles: ${compilation.diagnostics.first().message}")
        val settings = settings(parent)
        return create(
            c, settings, Workbench.run(c, settings, cancelled), host,
            circuitName = parent.obj("dataset_provenance")["circuit"] as String,
            question = parent["research_question"] as? String ?: "", now = now, parent = parent,
        )
    }

    @Suppress("UNCHECKED_CAST")
    internal fun Map<String, Any?>.obj(key: String): Map<String, Any?> =
        this[key] as? Map<String, Any?> ?: throw InvalidEvidence("missing or malformed '$key'")
}

/** What a list needs to show about one file. [problem] is set when the record failed its checks; then no results are given. */
data class RecordSummary(
    val id: String, val problem: String?, val createdAt: String = "", val circuit: String = "", val tier: String = "",
    val engine: String = "", val shots: Long = 0, val seed: Long = 0, val top: String = "", val reproduces: String? = null,
    val replayStatus: String? = null,
)

/** One JSON file per record. A saved record is never replaced. */
class ExperimentStore(private val dir: File) {
    private companion object { const val MAX_BYTES = 64L * 1024 * 1024 }

    fun save(m: Map<String, Any?>): File {
        Experiments.validate(m)
        if (!dir.isDirectory && !dir.mkdirs() && !dir.isDirectory) throw IOException("cannot create the records folder")
        val target = File(dir, "${m["experiment_id"]}.json")
        val tmp = File.createTempFile("record", ".tmp", dir)
        try {
            FileOutputStream(tmp).use { out ->
                out.write(Json.pretty(m).toByteArray(Charsets.UTF_8))
                out.fd.sync()
            }
            publish(tmp, target)
        } finally {
            tmp.delete()
        }
        return target
    }

    /** Rename is atomic but would replace an existing file, so the name is claimed first. */
    private fun publish(tmp: File, target: File) {
        val claim = File(dir, target.name + ".claim")
        try { Files.createFile(claim.toPath()) } catch (e: FileAlreadyExistsException) { throw IOException("a record with this ID is being written", e) }
        try {
            if (target.exists()) throw IOException("a record with this ID already exists; the original is kept")
            try { Files.move(tmp.toPath(), target.toPath(), StandardCopyOption.ATOMIC_MOVE) }
            catch (_: AtomicMoveNotSupportedException) { Files.move(tmp.toPath(), target.toPath()) }
        } finally {
            claim.delete()
        }
    }

    fun text(id: String): String {
        if (!Experiments.isId(id)) throw InvalidEvidence("not a record ID")
        val f = File(dir, "$id.json")
        if (!f.isFile) throw InvalidEvidence("no record $id on this phone")
        if (f.length() > MAX_BYTES) throw InvalidEvidence("the record file is too large")
        val bytes = f.readBytes()
        val text = String(bytes, Charsets.UTF_8)
        if (!text.toByteArray(Charsets.UTF_8).contentEquals(bytes)) throw InvalidEvidence("the record is not valid UTF-8")
        return text
    }

    private fun one(id: String): Map<String, Any?> {
        @Suppress("UNCHECKED_CAST")
        val m = try { Json.parse(text(id)) as? Map<String, Any?> } catch (e: Json.Invalid) { throw InvalidEvidence("not readable: ${e.message}") }
            ?: throw InvalidEvidence("not a JSON object")
        if (m["experiment_id"] != id) throw InvalidEvidence("the record's ID does not match its file name")
        try { Experiments.validate(m) } catch (e: ClassCastException) { throw InvalidEvidence("a field has the wrong type") }
        return m
    }

    /** Read a record and check it, and every record it claims to reproduce. */
    fun load(id: String): Map<String, Any?> {
        val first = one(id)
        var child = first
        val seen = hashSetOf(id)
        while (true) {
            val parentId = child["reproduces"] ?: return first
            if (parentId !is String || !seen.add(parentId)) throw InvalidEvidence("the chain of reruns is broken")
            val parent = try { one(parentId) } catch (e: InvalidEvidence) { throw InvalidEvidence("the record it reruns ($parentId) fails its check: ${e.message}") }
            Experiments.validateReplay(child, parent)
            child = parent
        }
    }

    /** Newest first, at most [limit]. */
    fun list(limit: Int = Int.MAX_VALUE): List<RecordSummary> =
        dir.listFiles().orEmpty().map { it.name.removeSuffix(".json") to it.name }
            .filter { (id, name) -> name.endsWith(".json") && Experiments.isId(id) }
            .map { it.first }.sortedDescending().take(limit).map(::summary)

    fun summary(id: String): RecordSummary = try {
        with(Experiments) {
            val m = load(id)
            val counts = m.obj("results").obj("counts")
            RecordSummary(
                id, null, m["created_at"].toString(), m.obj("dataset_provenance")["circuit"].toString(),
                (m["execution_tier"] ?: SimulationResult.IDEAL).toString(), m.obj("execution_environment")["simulator"].toString(),
                m["shots"] as Long, m["seed"] as Long, counts.entries.maxBy { it.value as Long }.key,
                m["reproduces"] as String?, m["replay_status"] as String?,
            )
        }
    } catch (e: InvalidEvidence) {
        RecordSummary(id, e.message ?: "invalid")
    } catch (e: IOException) {
        RecordSummary(id, "cannot be read: ${e.message}")
    }
}
