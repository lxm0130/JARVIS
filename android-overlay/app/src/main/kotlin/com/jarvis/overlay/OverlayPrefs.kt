package com.jarvis.overlay

import android.content.Context
import java.net.URI
import java.net.URLDecoder
import java.nio.charset.StandardCharsets

data class OverlayConfig(
    val baseUrl: String,
    val token: String,
    val ttsEnabled: Boolean,
)

data class ParsedConnectionInput(
    val baseUrl: String,
    val token: String,
    val extractedUrlAndToken: Boolean = false,
    val strippedTokenPrefix: Boolean = false,
)

/**
 * Pure JVM helper for parsing pasted JARVIS Hub URLs and access tokens (unit-testable without Android framework).
 */
object UrlTokenParser {
    private val TOKEN_PREFIX_REGEX = Regex(
        pattern = "^(?:[?&]?token=|bearer\\s+|jarvis_mcp_auth_token=)",
        option = RegexOption.IGNORE_CASE,
    )

    fun stripTokenPrefix(raw: String): Pair<String, Boolean> {
        val trimmed = raw.trim().trim('"', '\'')
        val stripped = TOKEN_PREFIX_REGEX.replace(trimmed, "").trim()
        val changed = stripped != trimmed
        return stripped to changed
    }

    private fun extractQueryToken(rawQuery: String?): String {
        if (rawQuery.isNullOrBlank()) return ""
        for (pair in rawQuery.split('&')) {
            val eqIdx = pair.indexOf('=')
            if (eqIdx <= 0) continue
            val key = pair.substring(0, eqIdx).trim()
            if (key.equals("token", ignoreCase = true)) {
                val value = pair.substring(eqIdx + 1).trim()
                return runCatching {
                    URLDecoder.decode(value, StandardCharsets.UTF_8.name())
                }.getOrDefault(value).trim()
            }
        }
        return ""
    }

    private fun looksLikeFullUrl(raw: String): Boolean {
        val t = raw.trim()
        if (t.startsWith("http://", ignoreCase = true) || t.startsWith("https://", ignoreCase = true)) {
            return true
        }
        // e.g. "100.64.0.10:8765/?token=abc" or "vps.ts.net/?token=abc"
        val qIdx = t.indexOf('?')
        if (qIdx > 0 && t.substring(qIdx + 1).contains("token=", ignoreCase = true)) {
            return true
        }
        return false
    }

    /**
     * Parses either a bare server URL or a full link with `?token=...` into baseUrl + token.
     */
    fun parseUrlInput(raw: String, currentToken: String): ParsedConnectionInput {
        val trimmed = raw.trim()
        if (trimmed.isEmpty()) {
            return ParsedConnectionInput(baseUrl = "", token = currentToken)
        }
        val hasTokenQuery = trimmed.contains("token=", ignoreCase = true)
        val withScheme = if (
            trimmed.startsWith("http://", ignoreCase = true) ||
            trimmed.startsWith("https://", ignoreCase = true)
        ) {
            trimmed
        } else {
            "http://$trimmed"
        }

        return try {
            val uri = URI(withScheme)
            val authority = uri.rawAuthority
            if (authority.isNullOrBlank()) {
                return ParsedConnectionInput(baseUrl = withScheme.trimEnd('/'), token = currentToken)
            }
            val parsedToken = extractQueryToken(uri.rawQuery)
            val cleanBase = buildString {
                append(uri.scheme?.lowercase() ?: "http")
                append("://")
                append(authority)
            }.trimEnd('/')
            val (cleanCurrent, _) = stripTokenPrefix(currentToken)
            val resolvedToken = if (parsedToken.isNotEmpty()) parsedToken else cleanCurrent
            ParsedConnectionInput(
                baseUrl = cleanBase,
                token = resolvedToken,
                extractedUrlAndToken = hasTokenQuery && parsedToken.isNotEmpty(),
            )
        } catch (_: Exception) {
            ParsedConnectionInput(baseUrl = withScheme.trimEnd('/'), token = currentToken)
        }
    }

    /**
     * Parses text pasted into the Token field:
     * - If a full URL (e.g. `https://xxx.ts.net/?token=abc`) is pasted, auto-splits both URL and Token.
     * - Strips accidental prefixes such as `?token=`, `token=`, `Bearer `, or `JARVIS_MCP_AUTH_TOKEN=`.
     */
    fun parseTokenInput(raw: String, currentUrl: String): ParsedConnectionInput {
        val trimmed = raw.trim()
        if (trimmed.isEmpty()) {
            return ParsedConnectionInput(baseUrl = currentUrl, token = "")
        }
        if (looksLikeFullUrl(trimmed)) {
            val parsed = parseUrlInput(trimmed, "")
            return ParsedConnectionInput(
                baseUrl = if (parsed.baseUrl.isNotBlank()) parsed.baseUrl else currentUrl,
                token = parsed.token,
                extractedUrlAndToken = parsed.token.isNotEmpty() && parsed.baseUrl.isNotBlank(),
            )
        }
        val (cleanToken, stripped) = stripTokenPrefix(trimmed)
        return ParsedConnectionInput(
            baseUrl = currentUrl,
            token = cleanToken,
            strippedTokenPrefix = stripped,
        )
    }
}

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

    fun parsePastedUrl(raw: String, currentToken: String): Pair<String, String> {
        val res = UrlTokenParser.parseUrlInput(raw, currentToken)
        return res.baseUrl to res.token
    }

    fun parsePastedToken(raw: String, currentUrl: String): ParsedConnectionInput {
        return UrlTokenParser.parseTokenInput(raw, currentUrl)
    }
}
