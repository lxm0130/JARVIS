package com.jarvis.overlay

import java.util.Locale

data class VisionConfigState(
    val mode: String = "hybrid",
    val streamMaxFps: Int = 15,
    val screenMaxDim: Int = 1280,
    val screenQuality: Int = 80,
    val keyframeFilter: Boolean = true,
    val keyframeDiff: Int = 3,
    val idleSeconds: Int = 10,
    val burstSeconds: Double = 3.0,
)

data class VisionStatusSnapshot(
    val mode: String = "unknown",
    val actualSource: String = "unknown",
    val available: Boolean = false,
    val started: Boolean = false,
    val live: Boolean = false,
    val keyframeFilter: Boolean = true,
    val keyframes: Int = 0,
    val duplicates: Int = 0,
    val fallback: Int = 0,
    val recentKeyframes1m: Int = 0,
    val recentDuplicates1m: Int = 0,
    val lastFrameAgeMs: Int? = null,
    val degradeReason: String = "",
    val fallbackAlwaysOn: Boolean = true,
    val editable: Boolean = false,
    val config: VisionConfigState? = null,
)

object VisionEngineModels {
    private val validModes = setOf("snapshot", "hybrid", "stream")

    fun recommendedDefaults(): VisionConfigState = VisionConfigState(
        mode = "hybrid",
        streamMaxFps = 15,
        screenMaxDim = 1280,
        screenQuality = 80,
        keyframeFilter = true,
        keyframeDiff = 3,
        idleSeconds = 10,
        burstSeconds = 3.0,
    )

    fun clamp(cfg: VisionConfigState): VisionConfigState = VisionConfigState(
        mode = if (cfg.mode in validModes) cfg.mode else "snapshot",
        streamMaxFps = cfg.streamMaxFps.coerceIn(1, 60),
        screenMaxDim = cfg.screenMaxDim.coerceIn(256, 4096),
        screenQuality = cfg.screenQuality.coerceIn(30, 95),
        keyframeFilter = cfg.keyframeFilter,
        keyframeDiff = cfg.keyframeDiff.coerceIn(0, 64),
        idleSeconds = cfg.idleSeconds.coerceIn(1, 120),
        burstSeconds = cfg.burstSeconds.coerceIn(0.1, 30.0),
    )

    fun toConfigJsonString(cfg: VisionConfigState): String {
        val safe = clamp(cfg)
        val burstText = String.format(Locale.US, "%.1f", safe.burstSeconds)
        return buildString {
            append('{')
            append("\"mode\":\"").append(safe.mode).append("\",")
            append("\"stream_max_fps\":").append(safe.streamMaxFps).append(',')
            append("\"screen_max_dim\":").append(safe.screenMaxDim).append(',')
            append("\"screen_quality\":").append(safe.screenQuality).append(',')
            append("\"keyframe_filter\":").append(safe.keyframeFilter).append(',')
            append("\"keyframe_diff\":").append(safe.keyframeDiff).append(',')
            append("\"idle_seconds\":").append(safe.idleSeconds).append(',')
            append("\"burst_seconds\":").append(burstText)
            append('}')
        }
    }

    fun modeLabel(mode: String): String = when (mode) {
        "snapshot" -> "省电截图"
        "hybrid" -> "智能混合"
        "stream" -> "按需高性能"
        else -> "未知"
    }

    fun modeSummary(mode: String): String = when (mode) {
        "snapshot" -> "仅使用 L1 单帧截屏，最省电，不拉起视频流。"
        "hybrid" -> "单次请求走 L1；3 秒突发或等待稳定时按需开 L2，空闲自动关闭。"
        "stream" -> "首次视觉请求即开启 L2 视频流，空闲后自动关闭，启动不预录。"
        else -> "暂未获取到模式信息。"
    }

    fun sourceLabel(source: String): String = when (source) {
        "L1" -> "L1 截图"
        "L2" -> "L2 视频流"
        "idle" -> "空闲待机"
        "degraded" -> "已降级回退"
        else -> "未知"
    }

    fun degradeReasonLabel(reason: String): String = when (reason) {
        "" -> ""
        "missing_ffmpeg" -> "未检测到 FFmpeg 解码器（请在 Termux 运行 vision-install）"
        "stream_disconnected" -> "视频流断开，已自动回退 L1 截图"
        "frame_stale" -> "帧超时（>650 ms 无新帧），已自动回退 L1 截图"
        "cold_start" -> "L2 视频流冷启动中，暂由 L1 截图兜底"
        "daemon_unreachable" -> "本机执行守护进程暂不可达"
        "driver_unavailable" -> "当前驱动未提供视觉状态"
        else -> reason
    }

    fun formatFrameAge(ageMs: Int?): String {
        if (ageMs == null || ageMs < 0) return "暂无有效帧"
        if (ageMs < 1000) return "$ageMs ms 前"
        if (ageMs < 60_000) return String.format(Locale.US, "%.1f 秒前", ageMs / 1000.0)
        return "${ageMs / 60_000} 分钟前"
    }
}
