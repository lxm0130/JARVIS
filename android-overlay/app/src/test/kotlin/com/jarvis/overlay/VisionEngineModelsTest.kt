package com.jarvis.overlay

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class VisionEngineModelsTest {

    @Test
    fun recommendedDefaults_matchDocumentedDesignSpec() {
        val def = VisionEngineModels.recommendedDefaults()
        assertEquals("hybrid", def.mode)
        assertEquals(15, def.streamMaxFps)
        assertEquals(1280, def.screenMaxDim)
        assertEquals(80, def.screenQuality)
        assertTrue(def.keyframeFilter)
        assertEquals(3, def.keyframeDiff)
        assertEquals(10, def.idleSeconds)
        assertEquals(3.0, def.burstSeconds, 0.001)
    }

    @Test
    fun clamp_enforcesSafeRangesAndWhitelistMode() {
        val clamped = VisionEngineModels.clamp(
            VisionConfigState(
                mode = "shell;id",
                streamMaxFps = 999,
                screenMaxDim = 10,
                screenQuality = 5,
                keyframeFilter = false,
                keyframeDiff = -5,
                idleSeconds = 999,
                burstSeconds = 0.0,
            )
        )
        assertEquals("snapshot", clamped.mode)
        assertEquals(60, clamped.streamMaxFps)
        assertEquals(256, clamped.screenMaxDim)
        assertEquals(30, clamped.screenQuality)
        assertEquals(0, clamped.keyframeDiff)
        assertEquals(120, clamped.idleSeconds)
        assertEquals(0.1, clamped.burstSeconds, 0.001)
    }

    @Test
    fun toConfigJsonString_emitsExactAllowedFieldsOnly() {
        val json = VisionEngineModels.toConfigJsonString(VisionEngineModels.recommendedDefaults())
        assertTrue(json.contains("\"mode\":\"hybrid\""))
        assertTrue(json.contains("\"stream_max_fps\":15"))
        assertTrue(json.contains("\"screen_max_dim\":1280"))
        assertTrue(json.contains("\"screen_quality\":80"))
        assertTrue(json.contains("\"keyframe_filter\":true"))
        assertTrue(json.contains("\"keyframe_diff\":3"))
        assertTrue(json.contains("\"idle_seconds\":10"))
        assertTrue(json.contains("\"burst_seconds\":3.0"))
    }

    @Test
    fun labelsAndAgeFormatting_coverUnknownAndDegradedStates() {
        assertEquals("未知", VisionEngineModels.sourceLabel("unknown"))
        assertEquals("L2 视频流", VisionEngineModels.sourceLabel("L2"))
        assertEquals("已降级回退", VisionEngineModels.sourceLabel("degraded"))
        assertEquals("暂无有效帧", VisionEngineModels.formatFrameAge(null))
        assertEquals("240 ms 前", VisionEngineModels.formatFrameAge(240))
        assertEquals("2.5 秒前", VisionEngineModels.formatFrameAge(2500))
        assertTrue(VisionEngineModels.degradeReasonLabel("missing_ffmpeg").contains("FFmpeg"))
    }
}
