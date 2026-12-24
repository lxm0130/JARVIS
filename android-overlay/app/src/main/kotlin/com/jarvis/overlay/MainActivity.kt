package com.jarvis.overlay

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import androidx.activity.ComponentActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.content.ContextCompat

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContent {
            MaterialTheme(
                colorScheme = darkColorScheme(
                    primary = Color(0xFF3B82F6),
                    background = Color(0xFF0B0F17),
                    surface = Color(0xFF131B2C),
                )
            ) {
                Surface(modifier = Modifier.fillMaxSize(), color = Color(0xFF0B0F17)) {
                    JarvisSetupScreen()
                }
            }
        }
    }
}

@Composable
private fun JarvisSetupScreen() {
    val context = LocalContext.current
    val initial = remember { OverlayPrefs.load(context) }

    var urlText by remember { mutableStateOf(initial.baseUrl) }
    var tokenText by remember { mutableStateOf(initial.token) }
    var ttsEnabled by remember { mutableStateOf(initial.ttsEnabled) }
    var running by remember { mutableStateOf(OverlayService.isRunning) }
    var statusBanner by remember { mutableStateOf("粘贴 VPS 或局域网的 JARVIS 链接（可带 ?token= 自动解析）") }

    var hasOverlayPerm by remember { mutableStateOf(Settings.canDrawOverlays(context)) }
    var hasAudioPerm by remember {
        mutableStateOf(
            ContextCompat.checkSelfPermission(context, Manifest.permission.RECORD_AUDIO)
                == PackageManager.PERMISSION_GRANTED
        )
    }

    val permLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestMultiplePermissions()
    ) { result ->
        hasAudioPerm = result[Manifest.permission.RECORD_AUDIO] == true || hasAudioPerm
    }

    val overlayLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.StartActivityForResult()
    ) {
        hasOverlayPerm = Settings.canDrawOverlays(context)
    }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .background(Color(0xFF0B0F17))
            .verticalScroll(rememberScrollState())
            .padding(20.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp)
    ) {
        Spacer(modifier = Modifier.height(12.dp))
        Text("JARVIS 悬浮交互框", fontSize = 24.sp, fontWeight = FontWeight.Bold, color = Color(0xFFEEF2FF))
        Text(
            "零无障碍权限 · 零 Root 权限 · 零录屏权限 · 截屏自动隐身",
            fontSize = 12.sp,
            color = Color(0xFF94A3B8)
        )

        Card(
            colors = CardDefaults.cardColors(containerColor = Color(0xFF131B2C)),
            shape = RoundedCornerShape(16.dp),
            modifier = Modifier.fillMaxWidth()
        ) {
            Column(modifier = Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                Text("连接配置", fontWeight = FontWeight.SemiBold, color = Color(0xFFE2E8F0))

                OutlinedTextField(
                    value = urlText,
                    onValueChange = { raw ->
                        if (raw.contains("token=")) {
                            val (parsedUrl, parsedToken) = OverlayPrefs.parsePastedUrl(raw, tokenText)
                            urlText = parsedUrl
                            tokenText = parsedToken
                            statusBanner = "已自动从链接中提取服务器地址与 Token"
                        } else {
                            urlText = raw
                        }
                    },
                    label = { Text("JARVIS Hub 地址（Tailscale / LAN）") },
                    placeholder = { Text("https://xxx.ts.net 或 http://100.x.y.z:8765") },
                    singleLine = true,
                    colors = OutlinedTextFieldDefaults.colors(
                        focusedBorderColor = Color(0xFF3B82F6),
                        unfocusedBorderColor = Color(0xFF334155),
                        focusedTextColor = Color.White,
                        unfocusedTextColor = Color.White,
                    ),
                    modifier = Modifier.fillMaxWidth()
                )

                OutlinedTextField(
                    value = tokenText,
                    onValueChange = { tokenText = it },
                    label = { Text("访问令牌（JARVIS_MCP_AUTH_TOKEN）") },
                    singleLine = true,
                    colors = OutlinedTextFieldDefaults.colors(
                        focusedBorderColor = Color(0xFF3B82F6),
                        unfocusedBorderColor = Color(0xFF334155),
                        focusedTextColor = Color.White,
                        unfocusedTextColor = Color.White,
                    ),
                    modifier = Modifier.fillMaxWidth()
                )

                Row(
                    modifier = Modifier.fillMaxWidth(),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.SpaceBetween
                ) {
                    Text("AI 回复自动语音播报 (TTS)", color = Color(0xFFCBD5E1), fontSize = 14.sp)
                    Switch(checked = ttsEnabled, onCheckedChange = { ttsEnabled = it })
                }
            }
        }

        Card(
            colors = CardDefaults.cardColors(containerColor = Color(0xFF131B2C)),
            shape = RoundedCornerShape(16.dp),
            modifier = Modifier.fillMaxWidth()
        ) {
            Column(modifier = Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Text("最小权限检查", fontWeight = FontWeight.SemiBold, color = Color(0xFFE2E8F0))

                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text(
                        if (hasOverlayPerm) "✅ 悬浮窗权限已授予" else "⚠️ 需要悬浮窗权限",
                        color = if (hasOverlayPerm) Color(0xFF86EFAC) else Color(0xFFFDE68A),
                        fontSize = 14.sp
                    )
                    OutlinedButton(onClick = {
                        val intent = Intent(
                            Settings.ACTION_MANAGE_OVERLAY_PERMISSION,
                            Uri.parse("package:${context.packageName}")
                        )
                        overlayLauncher.launch(intent)
                    }) {
                        Text("去授权")
                    }
                }

                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text(
                        if (hasAudioPerm) "✅ 麦克风语音权限已授予" else "🎤 语音输入权限（可选）",
                        color = if (hasAudioPerm) Color(0xFF86EFAC) else Color(0xFFCBD5E1),
                        fontSize = 14.sp
                    )
                    OutlinedButton(onClick = {
                        val req = mutableListOf(Manifest.permission.RECORD_AUDIO)
                        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                            req.add(Manifest.permission.POST_NOTIFICATIONS)
                        }
                        permLauncher.launch(req.toTypedArray())
                    }) {
                        Text("授权")
                    }
                }
            }
        }

        Text(statusBanner, fontSize = 12.sp, color = Color(0xFF94A3B8))

        Button(
            onClick = {
                hasOverlayPerm = Settings.canDrawOverlays(context)
                if (!hasOverlayPerm) {
                    statusBanner = "请先点击上方「悬浮窗权限 -> 去授权」"
                    return@Button
                }
                val (cleanUrl, cleanTok) = OverlayPrefs.parsePastedUrl(urlText, tokenText)
                urlText = cleanUrl
                tokenText = cleanTok
                OverlayPrefs.save(context, OverlayConfig(cleanUrl, cleanTok, ttsEnabled))

                val svcIntent = Intent(context, OverlayService::class.java).apply {
                    action = OverlayService.ACTION_START
                }
                ContextCompat.startForegroundService(context, svcIntent)
                running = true
                statusBanner = "悬浮胶囊已启动！点击屏幕边缘「JARVIS」胶囊即可展开交互框。"
            },
            colors = ButtonDefaults.buttonColors(containerColor = Color(0xFF2563EB)),
            shape = RoundedCornerShape(14.dp),
            modifier = Modifier
                .fillMaxWidth()
                .height(52.dp)
        ) {
            Text(
                if (running) "保存配置并重启悬浮框" else "启动悬浮交互框",
                fontSize = 16.sp,
                fontWeight = FontWeight.Bold
            )
        }

        if (running) {
            OutlinedButton(
                onClick = {
                    val stopIntent = Intent(context, OverlayService::class.java).apply {
                        action = OverlayService.ACTION_STOP
                    }
                    context.startService(stopIntent)
                    running = false
                    statusBanner = "悬浮框已停止。"
                },
                shape = RoundedCornerShape(14.dp),
                modifier = Modifier
                    .fillMaxWidth()
                    .height(48.dp)
            ) {
                Text("停止悬浮框", color = Color(0xFFFCA5A5))
            }
        }
    }
}
