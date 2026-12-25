package com.jarvis.overlay

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class UrlTokenParserTest {

    @Test
    fun parseUrlInput_splitsFullUrlAndToken() {
        val res = UrlTokenParser.parseUrlInput("https://vps.ts.net/?token=abc123xyz", "")
        assertEquals("https://vps.ts.net", res.baseUrl)
        assertEquals("abc123xyz", res.token)
        assertTrue(res.extractedUrlAndToken)
    }

    @Test
    fun parseTokenInput_splitsFullUrlPastedIntoTokenField() {
        val res = UrlTokenParser.parseTokenInput(
            "http://100.64.0.10:8765/?token=my_secret_tok",
            "http://192.168.1.224:8765",
        )
        assertEquals("http://100.64.0.10:8765", res.baseUrl)
        assertEquals("my_secret_tok", res.token)
        assertTrue(res.extractedUrlAndToken)
    }

    @Test
    fun parseTokenInput_stripsAccidentalPrefixes() {
        val cases = listOf(
            "token=tok123" to "tok123",
            "?token=tok123" to "tok123",
            "&token=tok123" to "tok123",
            "Bearer tok123" to "tok123",
            "JARVIS_MCP_AUTH_TOKEN=tok123" to "tok123",
        )
        for ((raw, expected) in cases) {
            val res = UrlTokenParser.parseTokenInput(raw, "https://vps.ts.net")
            assertEquals("https://vps.ts.net", res.baseUrl)
            assertEquals(expected, res.token)
            assertTrue("Expected strippedTokenPrefix=true for '$raw'", res.strippedTokenPrefix)
            assertFalse(res.extractedUrlAndToken)
        }
    }

    @Test
    fun parseTokenInput_keepsPlainTokenUnchanged() {
        val res = UrlTokenParser.parseTokenInput("plain_token_999", "https://vps.ts.net")
        assertEquals("https://vps.ts.net", res.baseUrl)
        assertEquals("plain_token_999", res.token)
        assertFalse(res.extractedUrlAndToken)
        assertFalse(res.strippedTokenPrefix)
    }
}
