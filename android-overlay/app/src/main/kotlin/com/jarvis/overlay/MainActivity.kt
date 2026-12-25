package com.jarvis.overlay

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.ui.text.input.PasswordVisualTransformation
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
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.content.ContextCompat
import kotlinx.coroutines.launch

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.addFlags(android.view.WindowManager.LayoutParams.FLAG_SECURE)
        setContent {
            MaterialTheme(
                colorScheme = darkColorScheme(
                    primary = Color(0xFFFFC5A5), onPrimary = Color(0xFF241923), onSurface = Color(0xFFF8F4FF),
                    background = Color(0xFF14121D),
                    surface = Color(0xFF211F30),
                )
            ) {
                Surface(modifier = Modifier.fillMaxSize(), color = Color(0xFF14121D)) {
                    JarvisSetupScreen()
                }
            }
        }
    }
}

@Composable
private fun JarvisSetupScreen() {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var page by remember { mutableStateOf(0) }
    val initial = remember { OverlayPrefs.load(context) }

    var urlText by remember { mutableStateOf(initial.baseUrl) }
    var tokenText by remember { mutableStateOf(initial.token) }
    var ttsEnabled by remember { mutableStateOf(initial.ttsEnabled) }
    var running by remember { mutableStateOf(OverlayService.isRunning) }
    var statusBanner by remember { mutableStateOf("首次使用请先在「连接」中配置 Hub。") }

    var testingConnection by remember { mutableStateOf(false) }
    var testResult by remember { mutableStateOf<ConnectionTestResult?>(null) }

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

    fun normalizeInputs(): Pair<String, String> {
        val tokParsed = UrlTokenParser.parseTokenInput(tokenText, urlText)
        val urlParsed = UrlTokenParser.parseUrlInput(tokParsed.baseUrl, tokParsed.token)
        urlText = urlParsed.baseUrl
        tokenText = urlParsed.token
        return urlParsed.baseUrl to urlParsed.token
    }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .background(Color(0xFF14121D))
            .systemBarsPadding().imePadding()
            .padding(20.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp)
    ) {
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically) {
            Text("JARVIS", fontSize=26.sp, fontWeight=FontWeight.Bold,letterSpacing=3.sp)
            Text(if(urlText.trimEnd('/')==PHONE) "本机  /  Termux" else "远程  /  Hub",
                fontSize=12.sp, color=Color(0xFFBDB4D7))
        }
        Row(Modifier.fillMaxWidth().background(Color(0xFF211F30), RoundedCornerShape(28.dp)).padding(4.dp)) {
            listOf("胶囊","模型","连接").forEachIndexed { index, title ->
                Text(title,Modifier.weight(1f).background(if(page==index) Color(0xFF49405E) else Color.Transparent,
                    RoundedCornerShape(24.dp)).clickable { page=index }.padding(vertical=12.dp),
                    textAlign=androidx.compose.ui.text.style.TextAlign.Center,
                    color=if(page==index) Color.White else Color(0xFFB4B1CB),fontSize=15.sp)
            }
        }
        androidx.compose.runtime.key(page) {
        Column(Modifier.weight(1f).fillMaxWidth().verticalScroll(rememberScrollState()),
            verticalArrangement=Arrangement.spacedBy(14.dp)) {
        if(page==1) {
            Studio(urlText.trim().trimEnd('/'), tokenText.trim()) { page=2 }
        } else if(page==3) {
            VisionEngineScreen(
                base = urlText.trim().trimEnd('/'),
                token = tokenText.trim(),
                onBack = { page = 0 },
                onOpenConnect = { page = 2 },
            )
        } else if(page==2) {
            Text("连接到哪里？",fontSize=22.sp,fontWeight=FontWeight.Bold)
            Text("本机使用 127.0.0.1，远程可粘贴完整 Hub 链接。",fontSize=13.sp,color=Color(0xFFB4B1CB))
            OutlinedButton(onClick={if(urlText!=PHONE) tokenText=""; urlText=PHONE;testResult=null}) {Text("使用本机 Termux")}
        Card(
            colors = CardDefaults.cardColors(containerColor = Color(0xFF211F30)),
            shape = RoundedCornerShape(16.dp),
            modifier = Modifier.fillMaxWidth()
        ) {
            Column(modifier = Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                Text("Hub 服务", fontWeight = FontWeight.SemiBold, color = Color(0xFFE2E8F0))

                OutlinedTextField(
                    value = urlText,
                    onValueChange = { raw ->
                        testResult = null
                        if (raw.contains("token=", ignoreCase = true)) {
                            val parsed = UrlTokenParser.parseUrlInput(raw, "")
                            urlText = parsed.baseUrl
                            tokenText = parsed.token
                            if (parsed.extractedUrlAndToken) {
                                statusBanner = "已自动从链接中提取服务器地址与 Token"
                            }
                        } else {
                            if(raw.trimEnd('/')!=urlText.trimEnd('/')) tokenText=""
                            urlText = raw
                        }
                    },
                    label = { Text("Hub 地址") },
                    placeholder = { Text("https://xxx.ts.net 或 http://100.x.y.z:8765") },
                    singleLine = true,
                    colors = OutlinedTextFieldDefaults.colors(
                        focusedBorderColor = Color(0xFFFFC5A5),
                        unfocusedBorderColor = Color(0xFF514B65),
                        focusedTextColor = Color.White,
                        unfocusedTextColor = Color.White,
                    ),
                    modifier = Modifier.fillMaxWidth()
                )

                OutlinedTextField(
                    value = tokenText,
                    onValueChange = { raw ->
                        testResult = null
                        val parsed = OverlayPrefs.parsePastedToken(raw, urlText)
                        if (parsed.extractedUrlAndToken) {
                            urlText = parsed.baseUrl
                            tokenText = parsed.token
                            statusBanner = "已自动从令牌栏粘贴的完整链接中拆分服务器地址与 Token"
                        } else if (parsed.strippedTokenPrefix) {
                            tokenText = parsed.token
                            statusBanner = "已自动去除令牌前缀（如 token= / Bearer）"
                        } else {
                            tokenText = raw
                        }
                    },
                    label = { Text("Hub 访问令牌") },
                    visualTransformation = PasswordVisualTransformation(),
                    keyboardOptions = androidx.compose.foundation.text.KeyboardOptions(keyboardType=androidx.compose.ui.text.input.KeyboardType.Password),
                    placeholder = { Text("直接粘贴 Token 或完整带 ?token= 链接") },
                    singleLine = true,
                    colors = OutlinedTextFieldDefaults.colors(
                        focusedBorderColor = Color(0xFFFFC5A5),
                        unfocusedBorderColor = Color(0xFF514B65),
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

                OutlinedButton(
                    onClick = {
                        if (testingConnection) return@OutlinedButton
                        val (cleanUrl, cleanTok) = normalizeInputs()
                        testingConnection = true
                        testResult = null
                        scope.launch {
                            val res = JarvisHubClient.testConnection(cleanUrl, cleanTok)
                            testResult = res
                            testingConnection = false
                            if (res.ok) {
                                OverlayPrefs.save(context, OverlayConfig(cleanUrl, cleanTok, ttsEnabled))
                            }
                        }
                    },
                    enabled = !testingConnection,
                    shape = RoundedCornerShape(12.dp),
                    modifier = Modifier.fillMaxWidth()
                ) {
                    Text(if (testingConnection) "正在测试连接..." else "测试并保存连接")
                }

                testResult?.let { res ->
                    Text(
                        text = if (res.ok) "${res.message}" else "${res.message}",
                        fontSize = 12.5.sp,
                        color = if (res.ok) Color(0xFF86EFAC) else Color(0xFFFCA5A5),
                    )
                }
            }
        }

        } else {
            Wave(running)
            Row(Modifier.fillMaxWidth(),horizontalArrangement=Arrangement.spacedBy(10.dp)) {
                listOf("管理模型" to 1,"配置连接" to 2).forEach { (title,index) ->
                    Text(title+"    ↗",Modifier.weight(1f).background(Color(0xFF2C293F),RoundedCornerShape(18.dp))
                        .clickable{ page=index }.padding(16.dp),color=Color(0xFFEADFFF),fontSize=14.sp)
                }
            }
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .background(Color(0xFF2C293F), RoundedCornerShape(18.dp))
                    .clickable { page = 3 }
                    .padding(horizontal = 16.dp, vertical = 14.dp),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
                    Text("视觉引擎", color = Color(0xFFEADFFF), fontSize = 14.5.sp, fontWeight = FontWeight.SemiBold)
                    Text("智能混合模式 · 采样帧率 · 关键帧过滤 · 空闲自动关闭", color = Color(0xFFB4B1CB), fontSize = 11.5.sp)
                }
                Text("↗", color = Color(0xFFFFC5A5), fontSize = 16.sp)
            }
        Text(statusBanner, fontSize = 12.sp, color = Color(0xFFB4B1CB))

        Button(
            onClick = {
                hasOverlayPerm = Settings.canDrawOverlays(context)
                if (!hasOverlayPerm) {
                    statusBanner = "请先点击上方「悬浮窗权限 -> 去授权」"
                    return@Button
                }
                val (cleanUrl, cleanTok) = normalizeInputs()
                if(cleanUrl.isBlank() || (cleanUrl.trimEnd('/')==PHONE && cleanTok.isBlank())) {
                    page=2
                    return@Button
                }
                OverlayPrefs.save(context, OverlayConfig(cleanUrl, cleanTok, ttsEnabled))

                val svcIntent = Intent(context, OverlayService::class.java).apply {
                    action = OverlayService.ACTION_START
                }
                ContextCompat.startForegroundService(context, svcIntent)
                running = true
                statusBanner = "悬浮胶囊已启动！点击屏幕边缘「JARVIS」胶囊即可展开交互框。"
            },
            colors = ButtonDefaults.buttonColors(containerColor = Color(0xFFFFC5A5)),
            shape = RoundedCornerShape(14.dp),
            modifier = Modifier
                .fillMaxWidth()
                .height(52.dp)
        ) {
            Text(
                if (running) "应用设置并重启胶囊" else "启动胶囊",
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
                Text("停止胶囊", color = Color(0xFFFCA5A5))
            }
        }
        Card(
            colors = CardDefaults.cardColors(containerColor = Color(0xFF211F30)),
            shape = RoundedCornerShape(16.dp),
            modifier = Modifier.fillMaxWidth()
        ) {
            Column(modifier = Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Text("权限管理", fontWeight = FontWeight.SemiBold, color = Color(0xFFE2E8F0))

                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text(
                        if (hasOverlayPerm) "悬浮窗权限已授予" else "需要悬浮窗权限",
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
                        if (hasAudioPerm) "麦克风语音权限已授予" else "🎤 语音输入权限（可选）",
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

        }
        }
        }
    }
}
