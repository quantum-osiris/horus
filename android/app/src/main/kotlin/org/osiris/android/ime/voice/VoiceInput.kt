package org.osiris.android.ime.voice

import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import java.util.Locale

/**
 * Dictation with Android's on-device recognizer: the audio is never sent off the phone, and no
 * language pack is downloaded without being asked. Call on the main thread.
 */
class VoiceInput(
    private val context: Context,
    private val onText: (String) -> Unit
) : RecognitionListener {

    sealed interface State {
        data object Idle : State
        data class Listening(val partial: String = "") : State
        data class Message(val text: String) : State
    }

    private val _state = MutableStateFlow<State>(State.Idle)
    val state: StateFlow<State> = _state.asStateFlow()

    private var recognizer: SpeechRecognizer? = null

    val listening: Boolean get() = _state.value is State.Listening

    fun start(language: String = Locale.getDefault().toLanguageTag()) {
        if (!SpeechRecognizer.isOnDeviceRecognitionAvailable(context)) {
            _state.value = State.Message("This phone has no on-device speech recognition.")
            return
        }
        val active = recognizer ?: SpeechRecognizer.createOnDeviceSpeechRecognizer(context).also {
            it.setRecognitionListener(this)
            recognizer = it
        }
        _state.value = State.Listening()
        active.startListening(
            Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
                .putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
                .putExtra(RecognizerIntent.EXTRA_LANGUAGE, language)
                .putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
                .putExtra(RecognizerIntent.EXTRA_PREFER_OFFLINE, true)
        )
    }

    /** Finish now and keep what was heard. */
    fun stop() {
        recognizer?.stopListening()
    }

    /** Clear a status message. */
    fun dismiss() {
        if (_state.value is State.Message) _state.value = State.Idle
    }

    /** Drop everything, e.g. when the field changes. */
    fun cancel() {
        recognizer?.cancel()
        _state.value = State.Idle
    }

    fun destroy() {
        recognizer?.destroy()
        recognizer = null
        _state.value = State.Idle
    }

    private fun first(bundle: Bundle?): String =
        bundle?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull().orEmpty()

    override fun onResults(results: Bundle?) {
        if (!listening) return // cancelled meanwhile
        val text = first(results).trim()
        _state.value = State.Idle
        if (text.isNotEmpty()) onText(text)
    }

    override fun onPartialResults(partialResults: Bundle?) {
        if (listening) _state.value = State.Listening(first(partialResults))
    }

    override fun onError(error: Int) {
        if (!listening) return
        _state.value = State.Message(
            when (error) {
                SpeechRecognizer.ERROR_NO_MATCH, SpeechRecognizer.ERROR_SPEECH_TIMEOUT ->
                    "Didn't catch that. Tap the mic to try again."
                SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS -> "Microphone permission is off."
                SpeechRecognizer.ERROR_LANGUAGE_NOT_SUPPORTED, SpeechRecognizer.ERROR_LANGUAGE_UNAVAILABLE ->
                    "The offline voice pack for this language isn't installed."
                else -> "Voice input stopped (error $error)."
            }
        )
    }

    override fun onReadyForSpeech(params: Bundle?) = Unit
    override fun onBeginningOfSpeech() = Unit
    override fun onRmsChanged(rmsdB: Float) = Unit
    override fun onBufferReceived(buffer: ByteArray?) = Unit
    override fun onEndOfSpeech() = Unit
    override fun onEvent(eventType: Int, params: Bundle?) = Unit
}
