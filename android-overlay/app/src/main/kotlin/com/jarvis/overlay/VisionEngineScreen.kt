package com.jarvis.overlay

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Slider
import androidx.compose.material3.SliderDefaults
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONObject
import java.net.Proxy
import java.util.concurrent.TimeUnit
import kotlin.math.roundToInt

private val vInk = Color(0xFF14121D)
private val vPanel = Color(0xFF211F30)
private val vPeach = Color(0xFFFFC5A5)
private val vMist = Color(0xFFB4B1CB)
private val vGreen = Color(0xFF86EFAC)
private val vAmber = Color(0xFFFDE68A)
private val vRed = Color(0xFFFCA5A5)
private val vSky = Color(0xFF93C5FD)

private val visionHttp = OkHttpClient.Builder()
    .followRedirects(false)
    .followSslRedirects(false)
    .proxy(Proxy.NO_PROXY)
    .connectTimeout(5, TimeUnit.SECONDS)
    .readTimeout(10, TimeUnit.SECONDS)
    .writeTimeout(10, TimeUnit.SECONDS)
    .build()

private fun parseVisionSnapshot(json: JSONObject): VisionStatusSnapshot {
    val cfgObj = json.optJSONObject("config")
    val parsedCfg = if (cfgObj != null) {
        VisionEngineModels.clamp(
            VisionConfigState(
                mode = cfgObj.optString("mode", json.optString("mode", "snapshot")),
                streamMaxFps = cfgObj.optInt("stream_max_fps", 15),
                screenMaxDim = cfgObj.optInt("screen_max_dim", 1280),
                screenQuality = cfgObj.optInt("screen_quality", 80),
                keyframeFilter = cfgObj.optBoolean("keyframe_filter", true),
                keyframeDiff = cfgObj.optInt("keyframe_diff", 3),
                idleSeconds = cfgObj.optDouble("idle_seconds", 10.0).roundToInt(),
                burstSeconds = cfgObj.optDouble("burst_seconds", 3.0),
            )
        )
    } else {
        null
    }
    val ageMs = if (json.isNull("last_frame_age_ms") || !json.has("last_frame_age_ms")) {
        null
    } else {
        json.optInt("last_frame_age_ms", -1).takeIf { it >= 0 }
    }
    return VisionStatusSnapshot(
        mode = json.optString("mode", "unknown"),
        actualSource = json.optString("actual_source", "unknown"),
        available = json.optBoolean("available", false),
        started = json.optBoolean("started", false),
        live = json.optBoolean("live", false),
        keyframeFilter = json.optBoolean("keyframe_filter", true),
        keyframes = json.optInt("keyframes", 0),
        duplicates = json.optInt("duplicates", 0),
        fallback = json.optInt("fallback", 0),
        recentKeyframes1m = json.optInt("recent_keyframes_1m", 0),
        recentDuplicates1m = json.optInt("recent_duplicates_1m", 0),
        lastFrameAgeMs = ageMs,
        degradeReason = json.optString("degrade_reason", ""),
        fallbackAlwaysOn = json.optBoolean("fallback_always_on", true),
        editable = json.optBoolean("editable", false),
        config = parsedCfg,
    )
}

private suspend fun callVisionApi(
    base: String,
    token: String,
    path: String,
    jsonBody: String? = null,
    isPost: Boolean = jsonBody != null,
): VisionStatusSnapshot = withContext(Dispatchers.IO) {
    require(base.isNotBlank() && token.isNotBlank()) { "请先配置 Hub 地址和令牌" }
    val reqBuilder = Request.Builder()
        .url("$base/api/$path")
        .header("Authorization", "Bearer $token")
    if (isPost) {
        val payload = jsonBody ?: "{}"
        reqBuilder.post(payload.toRequestBody("application/json; charset=utf-8".toMediaType()))
    } else {
        reqBuilder.get()
    }
    visionHttp.newCall(reqBuilder.build()).execute().use { resp ->
        val text = resp.body?.string().orEmpty()
        if (!resp.isSuccessful) {
            val detail = runCatching { JSONObject(text).optString("error", "") }.getOrDefault("")
            throw IllegalStateException("HTTP ${resp.code}${if (detail.isNotBlank()) ": $detail" else ""}")
        }
        parseVisionSnapshot(JSONObject(text))
    }
}

@Composable
internal fun VisionEngineScreen(
    base: String,
    token: String,
    onBack: () -> Unit,
    onOpenConnect: () -> Unit,
) {
    val scope = rememberCoroutineScope()
    var snapshot by remember { mutableStateOf<VisionStatusSnapshot?>(null) }
    var draft by remember { mutableStateOf(VisionEngineModels.recommendedDefaults()) }
    var busy by remember { mutableStateOf(false) }
    var notice by remember { mutableStateOf("") }
    var isError by remember { mutableStateOf(false) }

    suspend fun runAction(
        path: String,
        body: String? = null,
        isPost: Boolean = body != null,
        successNote: String = "",
    ) {
        if (busy) return
        busy = true
        isError = false
        try {
            val res = callVisionApi(base, token, path, body, isPost)
            snapshot = res
            res.config?.let { draft = it }
            if (successNote.isNotBlank()) notice = successNote
        } catch (e: Exception) {
            if (e is CancellationException) throw e
            isError = true
            notice = when {
                base.isBlank() || token.isBlank() -> "请先在「连接」中配置 Hub 地址与令牌"
                e.message?.startsWith("HTTP 401") == true -> "令牌无效（401），请核对 Hub 令牌"
                e.message?.startsWith("HTTP 403") == true -> "远程模式只读，仅本机 Termux 支持修改"
                e.message?.startsWith("HTTP 404") == true -> "服务端尚未更新视觉接口（404），请升级并重启 Termux 服务"
                else -> "读取或应用视觉状态失败：${e.message ?: "请检查连接"}"
            }
        } finally {
            busy = false
        }
    }

    LaunchedEffect(base, token) {
        if (base.isNotBlank() && token.isNotBlank()) {
            runAction("vision", isPost = false)
        }
    }

    val status = snapshot
    val editable = status?.editable == true
    val sourceColor = when (status?.actualSource) {
        "L2" -> vGreen
        "L1" -> vSky
        "degraded" -> vAmber
        "idle" -> Color(0xFFD8CEFA)
        else -> vMist
    }

    // Header
    Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.SpaceBetween,
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Column {
            Text("视觉引擎", fontSize = 22.sp, fontWeight = FontWeight.Bold, color = Color.White)
            Text("按需 L1/L2 采集与智能关键帧控制", fontSize = 12.sp, color = vMist)
        }
        Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
            TextButton(
                onClick = { scope.launch { runAction("vision", isPost = false, successNote = "状态已刷新") } },
                enabled = !busy && base.isNotBlank() && token.isNotBlank(),
            ) {
                Text("刷新", color = vPeach)
            }
            TextButton(onClick = onBack) {
                Text("返回", color = vMist)
            }
        }
    }

    if (busy) {
        LinearProgressIndicator(
            modifier = Modifier.fillMaxWidth(),
            color = vPeach,
            trackColor = vPanel,
        )
    }

    if (base.isBlank() || token.isBlank()) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .background(vPanel, RoundedCornerShape(20.dp))
                .padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            Text("尚未配置 Hub 连接", fontWeight = FontWeight.Bold, color = Color.White)
            Text("配置本机 Termux（127.0.0.1:8765）或远程 Hub 令牌后可查看视觉引擎状态。", fontSize = 12.5.sp, color = vMist)
            OutlinedButton(onClick = onOpenConnect) {
                Text("去配置连接  →")
            }
        }
        return
    }

    if (notice.isNotBlank()) {
        Text(
            text = notice,
            fontSize = 12.5.sp,
            color = if (isError) vRed else vPeach,
            modifier = Modifier
                .fillMaxWidth()
                .background(if (isError) Color(0xFF3A1F28) else Color(0xFF2B2438), RoundedCornerShape(14.dp))
                .padding(horizontal = 14.dp, vertical = 10.dp),
        )
    }

    // 1. Live Status Card (never fakes live frame delivery from WebSocket connected)
    Column(
        modifier = Modifier
            .fillMaxWidth()
            .background(vPanel, RoundedCornerShape(22.dp))
            .border(1.dp, if (status?.live == true) Color(0x6686EFAC) else Color(0x336D6188), RoundedCornerShape(22.dp))
            .padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text("实时采集状态", fontWeight = FontWeight.Bold, color = Color.White, fontSize = 15.sp)
            Text(
                text = if (status == null) "未知" else "${VisionEngineModels.modeLabel(status.mode)}  ·  ${VisionEngineModels.sourceLabel(status.actualSource)}",
                color = sourceColor,
                fontSize = 12.sp,
                fontWeight = FontWeight.SemiBold,
                modifier = Modifier
                    .background(vInk, RoundedCornerShape(12.dp))
                    .padding(horizontal = 10.dp, vertical = 5.dp),
            )
        }

        if (status?.started == true) {
            Text(
                text = if (status.live) "● L2 视频流采集中（无新需求将按空闲计时自动关闭）" else "● L2 管道已启动，等待新帧或回退 L1 中",
                fontSize = 12.sp,
                color = if (status.live) vGreen else vAmber,
            )
        }

        Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
            StatusMetric("上次有效帧", VisionEngineModels.formatFrameAge(status?.lastFrameAgeMs))
            StatusMetric("近 1 分钟关键帧", if (status == null) "未知" else "${status.recentKeyframes1m}")
            StatusMetric("近 1 分钟去重", if (status == null) "未知" else "${status.recentDuplicates1m}")
        }

        Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
            StatusMetric("累计关键帧", if (status == null) "未知" else "${status.keyframes}")
            StatusMetric("累计去重", if (status == null) "未知" else "${status.duplicates}")
            StatusMetric("累计回退", if (status == null) "未知" else "${status.fallback}")
        }

        val reasonText = VisionEngineModels.degradeReasonLabel(status?.degradeReason.orEmpty())
        if (reasonText.isNotBlank()) {
            Text("降级/回退说明：$reasonText", fontSize = 12.sp, color = vAmber)
        }

        if (status != null && !editable) {
            Text(
                "只读模式：当前为远程 Hub 连接，仅查看状态，不支持远程修改手机采集参数。",
                fontSize = 12.sp,
                color = vMist,
            )
        }

        if (editable) {
            OutlinedButton(
                onClick = {
                    scope.launch {
                        runAction("vision/stop", isPost = true, successNote = "已停止当前视频流采集")
                    }
                },
                enabled = !busy && (status?.started == true || status?.live == true),
                modifier = Modifier.fillMaxWidth(),
                shape = RoundedCornerShape(12.dp),
            ) {
                Text(
                    if (status?.started == true || status?.live == true) "立即停止当前采集" else "当前为空闲待机（无后台录屏）",
                    color = if (status?.started == true || status?.live == true) vRed else vMist,
                )
            }
        }
    }

    // 2. Mode Picker Card
    Column(
        modifier = Modifier
            .fillMaxWidth()
            .background(vPanel, RoundedCornerShape(22.dp))
            .padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Text("视觉模式", fontWeight = FontWeight.Bold, color = Color.White, fontSize = 15.sp)
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            listOf("snapshot" to "省电截图", "hybrid" to "智能混合", "stream" to "按需高性能").forEach { (key, label) ->
                val selected = draft.mode == key
                Text(
                    text = label,
                    color = if (selected) vInk else vMist,
                    fontSize = 12.5.sp,
                    fontWeight = if (selected) FontWeight.Bold else FontWeight.Normal,
                    modifier = Modifier
                        .weight(1f)
                        .background(if (selected) vPeach else vInk, RoundedCornerShape(14.dp))
                        .clickable(enabled = editable && !busy) { draft = draft.copy(mode = key) }
                        .padding(vertical = 11.dp, horizontal = 6.dp),
                    textAlign = androidx.compose.ui.text.style.TextAlign.Center,
                )
            }
        }
        Text(VisionEngineModels.modeSummary(draft.mode), fontSize = 12.sp, color = vMist)
    }

    // 3. Sampling, Quality, Keyframe Filter, Idle & Fallback Card
    Column(
        modifier = Modifier
            .fillMaxWidth()
            .background(vPanel, RoundedCornerShape(22.dp))
            .padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        Text("采集与关键帧参数", fontWeight = FontWeight.Bold, color = Color.White, fontSize = 15.sp)

        // FPS
        ParamHeader("采样帧率上限", "${draft.streamMaxFps} FPS")
        Slider(
            value = draft.streamMaxFps.toFloat(),
            onValueChange = { draft = draft.copy(streamMaxFps = it.roundToInt().coerceIn(1, 60)) },
            valueRange = 1f..60f,
            enabled = editable && !busy,
            colors = SliderDefaults.colors(thumbColor = vPeach, activeTrackColor = vPeach),
        )
        PresetChips(
            values = listOf(10, 15, 24, 30),
            selected = draft.streamMaxFps,
            labelOf = { "$it FPS" },
            enabled = editable && !busy,
            onPick = { draft = draft.copy(streamMaxFps = it) },
        )
        Text("应用层进入解码的采样上限（非硬件编码帧率）。", fontSize = 11.5.sp, color = vMist)

        // Max dim
        ParamHeader("分辨率最大长边", "${draft.screenMaxDim} px")
        Slider(
            value = draft.screenMaxDim.toFloat(),
            onValueChange = {
                val snapped = ((it / 64f).roundToInt() * 64).coerceIn(256, 2560)
                draft = draft.copy(screenMaxDim = snapped)
            },
            valueRange = 256f..2560f,
            enabled = editable && !busy,
            colors = SliderDefaults.colors(thumbColor = vPeach, activeTrackColor = vPeach),
        )
        PresetChips(
            values = listOf(720, 1080, 1280, 1600),
            selected = draft.screenMaxDim,
            labelOf = { "$it px" },
            enabled = editable && !busy,
            onPick = { draft = draft.copy(screenMaxDim = it) },
        )
        Text("L2 H.264 视频流会自动按 16 px 宏块对齐。", fontSize = 11.5.sp, color = vMist)

        // Quality
        ParamHeader("图片质量（L1 截图）", "${draft.screenQuality}%")
        Slider(
            value = draft.screenQuality.toFloat(),
            onValueChange = { draft = draft.copy(screenQuality = it.roundToInt().coerceIn(30, 95)) },
            valueRange = 30f..95f,
            enabled = editable && !busy,
            colors = SliderDefaults.colors(thumbColor = vPeach, activeTrackColor = vPeach),
        )
        Text("用于 L1 JPEG 压缩；L2 MJPEG 为 FFmpeg 量化等级而非百分比。", fontSize = 11.5.sp, color = vMist)

        // Keyframe filter toggle + diff
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Column(modifier = Modifier.weight(1f)) {
                Text("智能关键帧过滤", color = Color.White, fontSize = 14.sp, fontWeight = FontWeight.Medium)
                Text("过滤重复画面，保留变化帧与 400 ms 心跳帧", fontSize = 11.5.sp, color = vMist)
            }
            Switch(
                checked = draft.keyframeFilter,
                onCheckedChange = { draft = draft.copy(keyframeFilter = it) },
                enabled = editable && !busy,
            )
        }

        if (draft.keyframeFilter) {
            ParamHeader("关键帧变化阈值 (dHash)", "${draft.keyframeDiff}")
            Slider(
                value = draft.keyframeDiff.toFloat(),
                onValueChange = { draft = draft.copy(keyframeDiff = it.roundToInt().coerceIn(0, 20)) },
                valueRange = 0f..20f,
                enabled = editable && !busy,
                colors = SliderDefaults.colors(thumbColor = vPeach, activeTrackColor = vPeach),
            )
            Text("独立于停滞检测阈值；越小越敏感，推荐 3。", fontSize = 11.5.sp, color = vMist)
        }

        // Idle timeout & burst window
        ParamHeader("空闲自动关闭", "${draft.idleSeconds} 秒")
        Slider(
            value = draft.idleSeconds.toFloat(),
            onValueChange = { draft = draft.copy(idleSeconds = it.roundToInt().coerceIn(1, 120)) },
            valueRange = 1f..60f,
            enabled = editable && !busy,
            colors = SliderDefaults.colors(thumbColor = vPeach, activeTrackColor = vPeach),
        )
        PresetChips(
            values = listOf(5, 10, 20, 30),
            selected = draft.idleSeconds,
            labelOf = { "${it}s" },
            enabled = editable && !busy,
            onPick = { draft = draft.copy(idleSeconds = it) },
        )

        ParamHeader("混合模式突发触发窗口", "${draft.burstSeconds.roundToInt()} 秒")
        PresetChips(
            values = listOf(1, 3, 5, 10),
            selected = draft.burstSeconds.roundToInt(),
            labelOf = { "${it}s" },
            enabled = editable && !busy,
            onPick = { draft = draft.copy(burstSeconds = it.toDouble()) },
        )

        // Always-on fallback row (no off switch by design)
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .background(vInk, RoundedCornerShape(14.dp))
                .padding(horizontal = 14.dp, vertical = 12.dp),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Column(modifier = Modifier.weight(1f)) {
                Text("断流自动回退 L1", color = Color.White, fontSize = 13.5.sp, fontWeight = FontWeight.Medium)
                Text("安全保底策略，不可关闭", fontSize = 11.5.sp, color = vMist)
            }
            Text(
                "始终开启",
                color = vGreen,
                fontSize = 12.sp,
                fontWeight = FontWeight.Bold,
            )
        }
    }

    // 4. Apply & Reset buttons
    if (editable) {
        Button(
            onClick = {
                scope.launch {
                    val json = VisionEngineModels.toConfigJsonString(draft)
                    runAction(
                        path = "vision/config",
                        body = json,
                        isPost = true,
                        successNote = "配置已原子保存并热生效",
                    )
                }
            },
            enabled = !busy,
            colors = ButtonDefaults.buttonColors(containerColor = vPeach, contentColor = vInk),
            shape = RoundedCornerShape(14.dp),
            modifier = Modifier
                .fillMaxWidth()
                .height(50.dp),
        ) {
            Text("保存并热生效", fontSize = 15.sp, fontWeight = FontWeight.Bold)
        }

        OutlinedButton(
            onClick = {
                scope.launch {
                    runAction(
                        path = "vision/reset",
                        isPost = true,
                        successNote = "已恢复推荐默认（智能混合 · 15 FPS · 1280 px · 80% · 关键帧开 · 空闲 10s）",
                    )
                }
            },
            enabled = !busy,
            shape = RoundedCornerShape(14.dp),
            modifier = Modifier
                .fillMaxWidth()
                .height(46.dp),
        ) {
            Text("恢复推荐默认", color = vMist)
        }
    }

    Spacer(modifier = Modifier.height(8.dp))
}

@Composable
private fun StatusMetric(label: String, value: String) {
    Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
        Text(label, fontSize = 11.sp, color = vMist)
        Text(value, fontSize = 13.sp, fontWeight = FontWeight.SemiBold, color = Color.White)
    }
}

@Composable
private fun ParamHeader(label: String, value: String) {
    Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.SpaceBetween,
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(label, color = Color.White, fontSize = 14.sp, fontWeight = FontWeight.Medium)
        Text(value, color = vPeach, fontSize = 13.5.sp, fontWeight = FontWeight.Bold)
    }
}

@Composable
private fun PresetChips(
    values: List<Int>,
    selected: Int,
    labelOf: (Int) -> String,
    enabled: Boolean,
    onPick: (Int) -> Unit,
) {
    Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        values.forEach { v ->
            val active = v == selected
            Text(
                text = labelOf(v),
                color = if (active) vInk else vMist,
                fontSize = 12.sp,
                modifier = Modifier
                    .weight(1f)
                    .background(if (active) vPeach else vInk, RoundedCornerShape(10.dp))
                    .clickable(enabled = enabled) { onPick(v) }
                    .padding(vertical = 7.dp),
                textAlign = androidx.compose.ui.text.style.TextAlign.Center,
            )
        }
    }
}
