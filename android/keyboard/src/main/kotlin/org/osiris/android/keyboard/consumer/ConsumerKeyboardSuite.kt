package org.osiris.android.keyboard.consumer

import kotlinx.serialization.Serializable
import org.osiris.android.keyboard.layers.SecretClipFingerprint
import org.osiris.android.keyboard.layers.SecretFingerprintFormatter
import java.io.BufferedReader
import java.io.InputStreamReader
import java.nio.charset.StandardCharsets
import kotlin.math.hypot
import kotlin.math.roundToInt

// ---------------------------------------------------------------------------
// 1. Multilingual Subtypes & Character Layouts (Requirement 3)
// ---------------------------------------------------------------------------

@Serializable
enum class KeyboardLocaleSubtype(
    val localeTag: String,
    val displayLabel: String,
    val alphaRows: List<List<String>>,
    val longPressAlternates: Map<String, List<String>>
) {
    EN_US(
        localeTag = "en_US",
        displayLabel = "EN",
        alphaRows = listOf(
            listOf("q", "w", "e", "r", "t", "y", "u", "i", "o", "p"),
            listOf("a", "s", "d", "f", "g", "h", "j", "k", "l"),
            listOf("z", "x", "c", "v", "b", "n", "m")
        ),
        longPressAlternates = mapOf(
            "a" to listOf("à", "á", "â", "ä", "æ"),
            "e" to listOf("è", "é", "ê", "ë"),
            "i" to listOf("ì", "í", "î", "ï"),
            "o" to listOf("ò", "ó", "ô", "ö", "œ"),
            "u" to listOf("ù", "ú", "û", "ü"),
            "c" to listOf("ç"),
            "n" to listOf("ñ")
        )
    ),
    ES_ES(
        localeTag = "es_ES",
        displayLabel = "ES",
        alphaRows = listOf(
            listOf("q", "w", "e", "r", "t", "y", "u", "i", "o", "p"),
            listOf("a", "s", "d", "f", "g", "h", "j", "k", "l", "ñ"),
            listOf("z", "x", "c", "v", "b", "n", "m")
        ),
        longPressAlternates = mapOf(
            "a" to listOf("á"),
            "e" to listOf("é"),
            "i" to listOf("í"),
            "o" to listOf("ó"),
            "u" to listOf("ú", "ü"),
            "?" to listOf("¿"),
            "!" to listOf("¡")
        )
    ),
    FR_FR(
        localeTag = "fr_FR",
        displayLabel = "FR",
        alphaRows = listOf(
            listOf("a", "z", "e", "r", "t", "y", "u", "i", "o", "p"),
            listOf("q", "s", "d", "f", "g", "h", "j", "k", "l", "m"),
            listOf("w", "x", "c", "v", "b", "n")
        ),
        longPressAlternates = mapOf(
            "a" to listOf("à", "â", "æ"),
            "e" to listOf("é", "è", "ê", "ë"),
            "i" to listOf("î", "ï"),
            "o" to listOf("ô", "œ"),
            "u" to listOf("ù", "û", "ü"),
            "c" to listOf("ç")
        )
    ),
    DE_DE(
        localeTag = "de_DE",
        displayLabel = "DE",
        alphaRows = listOf(
            listOf("q", "w", "e", "r", "t", "z", "u", "i", "o", "p", "ü"),
            listOf("a", "s", "d", "f", "g", "h", "j", "k", "l", "ö", "ä"),
            listOf("y", "x", "c", "v", "b", "n", "m")
        ),
        longPressAlternates = mapOf(
            "s" to listOf("ß"),
            "a" to listOf("ä"),
            "o" to listOf("ö"),
            "u" to listOf("ü")
        )
    )
}

// ---------------------------------------------------------------------------
// 2. Offline Prefix-Trie + Bigram Predictor (Zero Network, Zero Persistence)
// ---------------------------------------------------------------------------

class OfflineLexiconPredictor(
    seedVocabulary: Map<String, Int> = AospFrequencyLexicon.UNIGRAMS,
    seedBigrams: Map<String, List<String>> = AospFrequencyLexicon.BIGRAMS,
    var systemSpellCheckerSuggester: ((String) -> List<String>)? = null
) {
    private val frequencies: MutableMap<String, Int> = LinkedHashMap(seedVocabulary)
    private val prefixBuckets: MutableMap<Char, MutableList<String>> = HashMap<Char, MutableList<String>>().apply {
        for (word in frequencies.keys) {
            if (word.isNotEmpty()) {
                getOrPut(word[0]) { mutableListOf() }.add(word)
            }
        }
    }

    @Synchronized
    fun learnDynamicTerms(
        terms: List<String>,
        weightBoost: Int = 650,
        consentGranted: Boolean = true
    ) {
        if (!consentGranted) return
        for (raw in terms) {
            val clean = raw.trim().lowercase()
            if (clean.length in 2..24 && clean.any { it.isLetter() }) {
                val isNew = !frequencies.containsKey(clean)
                val current = frequencies[clean] ?: weightBoost
                frequencies[clean] = (current + 25).coerceAtMost(985)
                if (isNew) {
                    prefixBuckets.getOrPut(clean[0]) { mutableListOf() }.add(clean)
                }
            }
        }
    }

    @Synchronized
    fun vocabularySnapshot(): Set<String> = frequencies.keys.toSet()

    @Synchronized
    fun vocabularySize(): Int = frequencies.size

    private val bigrams: Map<String, List<String>> = seedBigrams

    @Synchronized
    fun suggest(
        currentPrefix: String,
        previousWord: String? = null,
        predictionsAllowed: Boolean = true,
        limit: Int = 3
    ): List<String> {
        if (!predictionsAllowed || limit <= 0) return emptyList()
        val prefix = currentPrefix.trim().lowercase()
        if (prefix.isEmpty()) {
            val prev = previousWord?.trim()?.lowercase()
            return if (prev != null) bigrams[prev].orEmpty().take(limit) else emptyList()
        }

        val firstCharPool = prefixBuckets[prefix[0]].orEmpty()
        val exactAndPrefix = firstCharPool
            .asSequence()
            .filter { word -> word.startsWith(prefix) }
            .sortedByDescending { frequencies[it] ?: 0 }
            .toMutableList()

        if (exactAndPrefix.size < limit && prefix.length >= 3) {
            // Candidate words within edit-distance <= 1 either share first char or differ at position 0
            val candidatePool: Sequence<String> = if (firstCharPool.size >= 32) {
                firstCharPool.asSequence()
            } else {
                frequencies.keys.asSequence()
            }
            val fuzzy = candidatePool
                .filter { word ->
                    kotlin.math.abs(word.length - prefix.length) <= 1 &&
                        word !in exactAndPrefix &&
                        isEditDistanceAtMostOne(prefix, word)
                }
                .sortedByDescending { frequencies[it] ?: 0 }
            for (cand in fuzzy) {
                exactAndPrefix.add(cand)
                if (exactAndPrefix.size >= limit) break
            }
        }

        if (exactAndPrefix.size < limit && prefix.length >= 2) {
            val spellExtras = runCatching { systemSpellCheckerSuggester?.invoke(prefix).orEmpty() }.getOrDefault(emptyList())
            for (extra in spellExtras) {
                val clean = extra.trim().lowercase()
                if (clean.isNotEmpty() && clean !in exactAndPrefix) {
                    exactAndPrefix.add(clean)
                    if (exactAndPrefix.size >= limit) break
                }
            }
        }

        return exactAndPrefix.take(limit)
    }

    private fun isEditDistanceAtMostOne(a: String, b: String): Boolean {
        if (a == b) return true
        val la = a.length
        val lb = b.length
        if (kotlin.math.abs(la - lb) > 1) return false
        var i = 0
        var j = 0
        var edits = 0
        while (i < la && j < lb) {
            if (a[i] == b[j]) {
                i++
                j++
            } else {
                edits++
                if (edits > 1) return false
                // Check adjacent transposition
                if (la == lb && i + 1 < la && a[i] == b[j + 1] && a[i + 1] == b[j]) {
                    i += 2
                    j += 2
                } else if (la > lb) {
                    i++
                } else if (lb > la) {
                    j++
                } else {
                    i++
                    j++
                }
            }
        }
        if (i < la || j < lb) edits++
        return edits <= 1
    }

    companion object {
        val DEFAULT_VOCABULARY: Map<String, Int>
            get() = AospFrequencyLexicon.UNIGRAMS

        val DEFAULT_BIGRAMS: Map<String, List<String>>
            get() = AospFrequencyLexicon.BIGRAMS
    }
}

/**
 * Loads the bundled Apache-2.0 AOSP + OSIRIS English frequency unigram (~7,300+ words) and bigram
 * lexicon from Java/APK classpath resources (`lexicon/en_us_aosp_unigrams.tsv` & `en_us_aosp_bigrams.tsv`),
 * with a deterministic fallback seed if resources are stripped.
 */
object AospFrequencyLexicon {
    private val FALLBACK_SEED: Map<String, Int> = mapOf(
        "the" to 1000, "and" to 950, "for" to 900, "with" to 880, "that" to 860,
        "this" to 850, "from" to 830, "have" to 810, "verify" to 790, "quantum" to 995,
        "circuit" to 910, "organism" to 865, "genome" to 860, "gene" to 855, "syndrome" to 850,
        "qubit" to 992, "qubits" to 990, "statevector" to 890, "ledger" to 885, "receipt" to 880,
        "governance" to 870, "capability" to 725, "sandbox" to 720, "terminal" to 715,
        "kotlin" to 750, "python" to 745, "function" to 700, "return" to 695, "import" to 690,
        "osiris" to 996, "enhance" to 950, "alpha" to 735, "beta" to 730, "deploy" to 670, "test" to 665,
        "hola" to 610, "gracias" to 600, "bonjour" to 610, "merci" to 600, "danke" to 600
    )

    private val FALLBACK_BIGRAMS: Map<String, List<String>> = mapOf(
        "quantum" to listOf("circuit", "statevector", "syndrome"),
        "verify" to listOf("ledger", "receipt", "circuit"),
        "node" to listOf("alpha", "beta", "status"),
        "osiris" to listOf("enhance", "ledger", "governance"),
        "thank" to listOf("you", "everyone"),
        "looking" to listOf("forward", "into")
    )

    val UNIGRAMS: Map<String, Int> by lazy {
        val out = LinkedHashMap<String, Int>(8192)
        val stream = AospFrequencyLexicon::class.java.classLoader
            ?.getResourceAsStream("lexicon/en_us_aosp_unigrams.tsv")
        if (stream != null) {
            BufferedReader(InputStreamReader(stream, StandardCharsets.UTF_8)).useLines { lines ->
                for (raw in lines) {
                    val line = raw.trim()
                    if (line.isEmpty() || line.startsWith("#")) continue
                    val tab = line.indexOf('\t')
                    if (tab <= 0) continue
                    val word = line.substring(0, tab).trim().lowercase()
                    val weight = line.substring(tab + 1).trim().toIntOrNull() ?: continue
                    if (word.isNotEmpty()) out[word] = weight
                }
            }
        }
        for ((k, v) in FALLBACK_SEED) {
            val cur = out[k]
            if (cur == null || v > cur) out[k] = v
        }
        out
    }

    val BIGRAMS: Map<String, List<String>> by lazy {
        val out = LinkedHashMap<String, List<String>>(512)
        val stream = AospFrequencyLexicon::class.java.classLoader
            ?.getResourceAsStream("lexicon/en_us_aosp_bigrams.tsv")
        if (stream != null) {
            BufferedReader(InputStreamReader(stream, StandardCharsets.UTF_8)).useLines { lines ->
                for (raw in lines) {
                    val line = raw.trim()
                    if (line.isEmpty() || line.startsWith("#")) continue
                    val tab = line.indexOf('\t')
                    if (tab <= 0) continue
                    val prev = line.substring(0, tab).trim().lowercase()
                    val nextList = line.substring(tab + 1).split(",")
                        .map { it.trim().lowercase() }
                        .filter { it.isNotEmpty() }
                    if (prev.isNotEmpty() && nextList.isNotEmpty()) {
                        out[prev] = nextList
                    }
                }
            }
        }
        for ((k, v) in FALLBACK_BIGRAMS) {
            if (!out.containsKey(k)) out[k] = v
        }
        out
    }
}

/**
 * Split-keyboard center key partitioner (Fold 8 inner display ergonomics, S5/S6 vs S9).
 * When `repeatCenterKeys = true`, centre letters (`G` on 9-key row, `V` on 7-key row) appear
 * on BOTH halves so either thumb can reach them comfortably.
 */
object SplitRowPartitioner {
    fun partition(
        chars: List<String>,
        isAlphaRow: Boolean,
        repeatCenterKeys: Boolean
    ): Pair<List<String>, List<String>> {
        if (chars.isEmpty()) return emptyList<String>() to emptyList()
        val splitMid = (chars.size + 1) / 2
        if (!repeatCenterKeys || !isAlphaRow || chars.size % 2 == 0) {
            return chars.subList(0, splitMid) to chars.subList(splitMid, chars.size)
        }
        // Odd-length alpha rows (9 keys: A..G | G..L; 7 keys: Z..V | V..M) duplicate index `splitMid - 1`
        val left = chars.subList(0, splitMid)
        val right = chars.subList((splitMid - 1).coerceAtLeast(0), chars.size)
        return left to right
    }
}

// ---------------------------------------------------------------------------
// 3. Offline Glide / Swipe Path Gesture Decoder (Requirement 3)
// ---------------------------------------------------------------------------

@Serializable
data class TouchPoint(val x: Float, val y: Float, val timeMs: Long = 0L)

@Serializable
data class KeyCenter(val label: String, val centerX: Float, val centerY: Float)

object GlideGestureDecoder {

    fun decodeGesture(
        trail: List<TouchPoint>,
        keyCenters: List<KeyCenter>,
        dictionary: Set<String> = OfflineLexiconPredictor.DEFAULT_VOCABULARY.keys,
        gestureAllowed: Boolean = true
    ): List<String> {
        if (!gestureAllowed || trail.size < 2 || keyCenters.isEmpty() || dictionary.isEmpty()) {
            return emptyList()
        }
        val centerMap = keyCenters.associateBy { it.label.lowercase() }
        val startKey = nearestKey(trail.first(), keyCenters)?.lowercase() ?: return emptyList()
        val endKey = nearestKey(trail.last(), keyCenters)?.lowercase() ?: return emptyList()

        val candidates = dictionary.filter { word ->
            word.length >= 2 &&
                word.first().toString() == startKey &&
                word.last().toString() == endKey &&
                word.all { ch -> centerMap.containsKey(ch.toString()) }
        }
        if (candidates.isEmpty()) return emptyList()

        return candidates
            .map { word -> word to pathScore(trail, word, centerMap) }
            .sortedBy { it.second }
            .map { it.first }
            .take(3)
    }

    private fun nearestKey(pt: TouchPoint, keys: List<KeyCenter>): String? =
        keys.minByOrNull { hypot((pt.x - it.centerX).toDouble(), (pt.y - it.centerY).toDouble()) }?.label

    private fun pathScore(trail: List<TouchPoint>, word: String, centerMap: Map<String, KeyCenter>): Double {
        val idealPoints = word.mapNotNull { centerMap[it.toString()] }
        if (idealPoints.isEmpty()) return Double.MAX_VALUE
        var totalDist = 0.0
        for ((idx, keyPt) in idealPoints.withIndex()) {
            val tIdx = ((idx.toDouble() / (idealPoints.size - 1).coerceAtLeast(1)) * (trail.size - 1)).roundToInt()
                .coerceIn(0, trail.lastIndex)
            val sample = trail[tIdx]
            totalDist += hypot((sample.x - keyPt.centerX).toDouble(), (sample.y - keyPt.centerY).toDouble())
        }
        return totalDist / idealPoints.size
    }
}

// ---------------------------------------------------------------------------
// 4. Ephemeral TTL Safe Clipboard Buffer (Zero Secret / Password Capture)
// ---------------------------------------------------------------------------

@Serializable
data class SafeClipboardEntry(
    val entryId: String,
    val text: String,
    val capturedAtEpochMs: Long,
    val pinned: Boolean = false
)

class SafeClipboardBuffer(
    private val maxItems: Int = 12,
    private val ttlMillis: Long = 15 * 60 * 1000L
) {
    private val items = ArrayDeque<SafeClipboardEntry>()
    private val secretFingerprints = ArrayDeque<SecretClipFingerprint>()

    @Synchronized
    fun recordCopiedText(
        text: String,
        isExtraSensitiveFlagSet: Boolean,
        isCurrentFieldSensitive: Boolean,
        nowEpochMs: Long = System.currentTimeMillis()
    ): Boolean {
        pruneExpired(nowEpochMs)
        if (isExtraSensitiveFlagSet || isCurrentFieldSensitive) return false
        if (text.isBlank() || text.length > 16_384) return false

        // NEXUS Invariant 8: token-shaped clips NEVER enter raw clipboard storage, ledgers, or models;
        // only `(kind, length, sha256[:10])` is retained until TTL expiry.
        val secretFp = SecretFingerprintFormatter.fingerprintIfSecret(text, nowEpochMs)
        if (secretFp != null) {
            secretFingerprints.removeAll { it.sha256Prefix10 == secretFp.sha256Prefix10 && it.kind == secretFp.kind }
            while (secretFingerprints.size >= maxItems) {
                secretFingerprints.removeFirst()
            }
            secretFingerprints.addLast(secretFp)
            return false
        }

        items.removeAll { it.text == text && !it.pinned }
        while (items.size >= maxItems) {
            val removable = items.firstOrNull { !it.pinned } ?: items.first()
            items.remove(removable)
        }
        items.addLast(
            SafeClipboardEntry(
                entryId = "clip-$nowEpochMs-${items.size}",
                text = text,
                capturedAtEpochMs = nowEpochMs
            )
        )
        return true
    }

    @Synchronized
    fun listActive(nowEpochMs: Long = System.currentTimeMillis()): List<SafeClipboardEntry> {
        pruneExpired(nowEpochMs)
        return items.reversed()
    }

    @Synchronized
    fun listSecretFingerprints(nowEpochMs: Long = System.currentTimeMillis()): List<SecretClipFingerprint> {
        pruneExpired(nowEpochMs)
        return secretFingerprints.reversed()
    }

    @Synchronized
    fun clearAll() {
        items.clear()
        secretFingerprints.clear()
    }

    private fun pruneExpired(nowEpochMs: Long) {
        items.removeAll { !it.pinned && (nowEpochMs - it.capturedAtEpochMs) > ttlMillis }
        secretFingerprints.removeAll { (nowEpochMs - it.capturedAtEpochMs) > ttlMillis }
    }
}

// ---------------------------------------------------------------------------
// 5. Themes, Accessibility Spokesperson & Spacebar Cursor Trackpad (Req 3)
// ---------------------------------------------------------------------------


object AccessibilityKeyDescriber {
    private val SPOKEN_NAMES: Map<String, String> = mapOf(
        "{" to "Left curly brace",
        "}" to "Right curly brace",
        "[" to "Left square bracket",
        "]" to "Right square bracket",
        "(" to "Left parenthesis",
        ")" to "Right parenthesis",
        "|" to "Pipe operator",
        "::}{::" to "DNA-Lang namespace operator",
        "dna::}{::lang" to "DNA-Lang literal identifier",
        "->" to "Right arrow operator",
        "=>" to "Fat arrow operator",
        "|0⟩" to "Ket zero state",
        "|1⟩" to "Ket one state",
        "|ψ⟩" to "Ket psi quantum state",
        "⊗" to "Tensor product",
        "†" to "Hermitian adjoint dagger",
        "ESC" to "Escape key",
        "TAB" to "Tab key",
        "CTRL" to "Control modifier",
        "ALT" to "Alt modifier",
        "⌫" to "Backspace",
        "⏎" to "Enter action"
    )

    fun describeKey(label: String, isLatchedModifier: Boolean = false): String {
        val base = SPOKEN_NAMES[label] ?: label
        return if (isLatchedModifier) "$base latched" else base
    }
}

class SpacebarTrackpadController(
    private val dpPerCursorStep: Float = 14f
) {
    private var accumulatedDp: Float = 0f

    fun onHorizontalDrag(deltaDp: Float): Int {
        accumulatedDp += deltaDp
        val steps = (accumulatedDp / dpPerCursorStep).toInt()
        if (steps != 0) {
            accumulatedDp -= steps * dpPerCursorStep
        }
        return steps
    }

    fun reset() {
        accumulatedDp = 0f
    }
}
