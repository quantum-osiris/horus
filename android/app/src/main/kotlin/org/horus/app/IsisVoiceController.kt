package org.horus.app

import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.speech.tts.TextToSpeech
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import java.util.Locale

data class IsisVoiceUiState(
    val listening: Boolean = false,
    val speaking: Boolean = false,
    val recognizerAvailable: Boolean = true,
    val ttsReady: Boolean = false,
    val partialTranscript: String = "",
    val finalTranscript: String = "",
    val lastError: String? = null,
)

/**
 * ISIS voice controller using Android's standard SpeechRecognizer (preferring offline recognition)
 * and TextToSpeech output. Starts listening only on explicit user tap and places recognized speech
 * into an editable draft before any command or mission submission.
 */
class IsisVoiceController(context: Context) {
    private val appContext = context.applicationContext
    private val _state = MutableStateFlow(
        IsisVoiceUiState(recognizerAvailable = SpeechRecognizer.isRecognitionAvailable(appContext))
    )
    val state: StateFlow<IsisVoiceUiState> = _state.asStateFlow()

    private var recognizer: SpeechRecognizer? = null
    private var tts: TextToSpeech? = null
    private var onFinalTextCallback: ((String) -> Unit)? = null

    init {
        tts = TextToSpeech(appContext) { status ->
            if (status == TextToSpeech.SUCCESS) {
                tts?.language = Locale.US
                _state.value = _state.value.copy(ttsReady = true)
            }
        }
    }

    fun startListening(onFinalText: (String) -> Unit) {
        stopSpeaking()
        if (!SpeechRecognizer.isRecognitionAvailable(appContext)) {
            _state.value = _state.value.copy(
                recognizerAvailable = false,
                lastError = "Speech recognition service is unavailable on this device.",
            )
            return
        }
        onFinalTextCallback = onFinalText
        if (recognizer == null) {
            recognizer = SpeechRecognizer.createSpeechRecognizer(appContext).apply {
                setRecognitionListener(listener)
            }
        }
        val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
            putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
            putExtra(RecognizerIntent.EXTRA_PREFER_OFFLINE, true)
            putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 1)
        }
        _state.value = _state.value.copy(listening = true, partialTranscript = "", lastError = null)
        runCatching { recognizer?.startListening(intent) }.onFailure { err ->
            _state.value = _state.value.copy(listening = false, lastError = err.message)
        }
    }

    fun stopListening() {
        runCatching { recognizer?.stopListening() }
        _state.value = _state.value.copy(listening = false)
    }

    fun speak(text: String) {
        val clean = text.trim()
        if (clean.isEmpty() || !_state.value.ttsReady) return
        _state.value = _state.value.copy(speaking = true)
        tts?.speak(clean.take(1800), TextToSpeech.QUEUE_FLUSH, null, "isis_${System.currentTimeMillis()}")
    }

    fun stopSpeaking() {
        runCatching { tts?.stop() }
        _state.value = _state.value.copy(speaking = false)
    }

    fun shutdown() {
        runCatching { recognizer?.destroy() }
        recognizer = null
        runCatching { tts?.stop(); tts?.shutdown() }
        tts = null
    }

    private val listener = object : RecognitionListener {
        override fun onReadyForSpeech(params: Bundle?) {
            _state.value = _state.value.copy(listening = true, lastError = null)
        }

        override fun onBeginningOfSpeech() = Unit
        override fun onRmsChanged(rmsdB: Float) = Unit
        override fun onBufferReceived(buffer: ByteArray?) = Unit

        override fun onEndOfSpeech() {
            _state.value = _state.value.copy(listening = false)
        }

        override fun onError(error: Int) {
            val label = when (error) {
                SpeechRecognizer.ERROR_NO_MATCH -> "No speech detected. Tap the microphone to try again."
                SpeechRecognizer.ERROR_SPEECH_TIMEOUT -> "Listening timed out."
                SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS -> "Microphone permission is required for ISIS voice."
                else -> "Voice recognition stopped (code $error)."
            }
            _state.value = _state.value.copy(listening = false, lastError = label)
        }

        override fun onResults(results: Bundle?) {
            val text = results?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)
                ?.firstOrNull()
                ?.trim()
                .orEmpty()
            _state.value = _state.value.copy(
                listening = false,
                partialTranscript = "",
                finalTranscript = text,
                lastError = null,
            )
            if (text.isNotEmpty()) {
                onFinalTextCallback?.invoke(text)
            }
        }

        override fun onPartialResults(partialResults: Bundle?) {
            val partial = partialResults?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)
                ?.firstOrNull()
                ?.trim()
                .orEmpty()
            _state.value = _state.value.copy(partialTranscript = partial)
        }

        override fun onEvent(eventType: Int, params: Bundle?) = Unit
    }
}
