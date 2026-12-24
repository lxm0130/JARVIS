package com.jarvis.overlay

import android.content.Context
import android.net.Uri

data class OverlayConfig(
    val baseUrl: String,
    val token: String,
    val ttsEnabled: Boolean,
)

object OverlayPrefs {
    private const val PREFS_NAME = "jarvis_overlay_prefs"
    private const val KEY_BASE_URL = "base_url"
    private const val KEY_TOKEN = "token"
    private const val KEY_TTS = "tts_enabled"

    fun load(context: Context): OverlayConfig {
        val prefs = context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
        return OverlayConfig(
            baseUrl = prefs.getString(KEY_BASE_URL, "http://192.168.1.224:8765") ?: "",
            token = prefs.getString(KEY_TOKEN, "") ?: "",
            ttsEnabled = prefs.getBoolean(KEY_TTS, false),
        )
    }

    fun save(context: Context, config: OverlayConfig) {
        context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            .edit()
            .putString(KEY_BASE_URL, config.baseUrl.trim().trimEnd('/'))
            .putString(KEY_TOKEN, config.token.trim())
            .putBoolean(KEY_TTS, config.ttsEnabled)
            .apply()
    }

    fun setTtsEnabled(context: Context, enabled: Boolean) {
        context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            .edit()
            .putBoolean(KEY_TTS, enabled)
            .apply()
    }

    /**
     * Parses either a bare server URL or a full link with `?token=...` into (baseUrl, token).
     */
    fun parsePastedUrl(raw: String, currentToken: String): Pair<String, String> {
        val trimmed = raw.trim()
        if (trimmed.isEmpty()) return "" to currentToken
        val withScheme = if (trimmed.startsWith("http://") || trimmed.startsWith("https://")) {
            trimmed
        } else {
            "http://$trimmed"
        }
        return try {
            val uri = Uri.parse(withScheme)
            val parsedToken = uri.getQueryParameter("token")?.trim().orEmpty()
            val cleanBase = buildString {
                append(uri.scheme ?: "http")
                append("://")
                append(uri.authority ?: "")
            }.trimEnd('/')
            cleanBase to (if (parsedToken.isNotEmpty()) parsedToken else currentToken)
        } catch (_: Exception) {
            withScheme.trimEnd('/') to currentToken
        }
    }
}
