package org.osiris.android.ime.typing

import android.content.Context
import android.content.SharedPreferences

/**
 * Keeps [TouchFit]'s averages between sessions, in a private file on this phone. Settings clears it
 * by calling [forget]; a running keyboard notices and starts over.
 */
class TouchFitStore(context: Context, private val fit: TouchFit) {

    private val prefs = context.getSharedPreferences(FILE, Context.MODE_PRIVATE)

    // SharedPreferences holds its listeners weakly, so this reference keeps it alive.
    private val onForget = SharedPreferences.OnSharedPreferenceChangeListener { p, _ ->
        if (!p.contains(KEY)) fit.clear()
    }

    init {
        fit.restore(prefs.getString(KEY, null))
        prefs.registerOnSharedPreferenceChangeListener(onForget)
    }

    fun save() {
        if (fit.changed) prefs.edit().putString(KEY, fit.encode()).apply()
    }

    fun close() = prefs.unregisterOnSharedPreferenceChangeListener(onForget)

    companion object {
        private const val FILE = "osiris_ime_touch_fit"
        private const val KEY = "averages"

        fun forget(context: Context) {
            context.getSharedPreferences(FILE, Context.MODE_PRIVATE).edit().remove(KEY).apply()
        }
    }
}
