package com.jarvis.overlay

import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier

import androidx.compose.ui.graphics.*
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.*
import androidx.compose.ui.unit.*
import kotlinx.coroutines.*
import okhttp3.*
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONObject
import kotlin.math.*

internal const val PHONE = "http://127.0.0.1:8765"
private val peach = Color(0xFFFFC5A5)
private val mist = Color(0xFFB4B1CB)
private val ink = Color(0xFF14121D)
private val panel = Color(0xFF211F30)
private val client = OkHttpClient.Builder().followRedirects(false).followSslRedirects(false)
    .proxy(java.net.Proxy.NO_PROXY).build()

@Composable
internal fun Wave(running: Boolean) {
    Box(Modifier.fillMaxWidth().height(185.dp).background(
        Brush.linearGradient(listOf(Color(0xFF352B50), Color(0xFF241F38), Color(0xFF473034))),
        RoundedCornerShape(28.dp)), contentAlignment = Alignment.Center) {
        Canvas(Modifier.fillMaxSize()) {
            val w = size.width
            val h = size.height
            repeat(28) { i ->
                val path = Path()
                for (n in 0..160) {
                    val x = n / 160f
                    val y = h * (.46f + .32f * sin(PI*x).toFloat() *
                        sin(8f*x + i*.061f) + (i-14)*.004f)
                    if(n==0) path.moveTo(0f,y) else path.lineTo(w*x,y)
                }
                drawPath(path, Brush.horizontalGradient(listOf(Color(0xFFAA92FF), peach)),
                    alpha=.24f, style=androidx.compose.ui.graphics.drawscope.Stroke(1.dp.toPx()))
            }
        }
        Row(Modifier.offset(y=(-9).dp).background(ink, RoundedCornerShape(40.dp))
            .border(1.dp, Color(0x556D6188), RoundedCornerShape(40.dp))
            .padding(horizontal=22.dp,vertical=14.dp), verticalAlignment=Alignment.CenterVertically,
            horizontalArrangement=Arrangement.spacedBy(4.dp)) {
            listOf(9,20,30,15,23).forEachIndexed { i,h ->
                Spacer(Modifier.width(4.dp).height(h.dp).background(if(i<3) peach else Color(0xFFC0A9FF),RoundedCornerShape(5.dp)))
            }
            Spacer(Modifier.width(7.dp))
            Text("JARVIS", letterSpacing=2.sp, fontSize=14.sp, fontWeight=FontWeight.Bold)
        }
        Text(if(running) "悬浮服务已启动  ·  轻触胶囊展开" else "悬浮服务未启动",
            Modifier.align(Alignment.BottomCenter).padding(16.dp), color=Color(0xFFE0D8F3),fontSize=12.sp)
    }
}

private val presets = linkedMapOf("OpenRouter" to "openai/gpt-4o-mini", "Qwen" to "qwen-vl-max",
    "DeepSeek" to "deepseek-v4-flash", "OpenAI" to "gpt-4o-mini", "Gemini" to "")

private suspend fun request(base:String, token:String, path:String, body:JSONObject? = null) =
    withContext(Dispatchers.IO) {
        require(token.isNotBlank())
        if(path=="phone/provider") require(base==PHONE)
        val req=Request.Builder().url("$base/api/$path").header("Authorization","Bearer $token")
        if(body!=null) req.post(body.toString().toRequestBody("application/json".toMediaType()))
        client.newCall(req.build()).execute().use {
            check(it.isSuccessful) { it.code.toString() }
            JSONObject(requireNotNull(it.body).string())
        }
    }

@Composable
internal fun Studio(base:String,token:String,connect:()->Unit) {
    var provider by remember { mutableStateOf("OpenRouter") }
    var model by remember { mutableStateOf(presets.getValue(provider)) }
    var secret by remember { mutableStateOf("") }
    var result by remember { mutableStateOf<JSONObject?>(null) }
    var note by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    var confirm by remember { mutableStateOf(false) }
    val scope=rememberCoroutineScope()
    suspend fun perform(path:String="models",body:JSONObject?=null) {
        if(busy) return
        busy=true
        try {
            val response=request(base,token,path,body)
            result=if(path=="model") request(base,token,"models") else response
            note=when(path) {
                "model" -> "已切换，下一条指令生效"
                "phone/provider" -> if(body?.optBoolean("remove")==true) "已清除本机保存的密钥和模型" else "已保存并切换 · 尚未验证模型推理"
                else -> ""
            }
            secret=""
        } catch(e:Exception) {
            if(e is CancellationException) throw e
            note=when(e.message) {
                "400" -> "检查模型 ID 和密钥，首次添加必须填写 Key"
                "401","403" -> "请检查 Hub 令牌和独立服务版本"
                "404" -> "请更新 Termux 独立服务"
                else -> "请检查服务地址、令牌与网络"
            }
        } finally { busy=false }
    }
    LaunchedEffect(Unit) { perform() }
    val models=result?.optJSONArray("models")
    val active=result?.optString("active_model_id")
    val rows=(0 until (models?.length() ?: 0)).map { models!!.getJSONObject(it) }
    Text("当前模型",color=mist,fontSize=13.sp)
    Text(rows.find { it.optString("id")==active }?.optString("label") ?: "未连接或未选择",
        fontSize=21.sp,fontWeight=FontWeight.Bold)
    if(note.isNotBlank()) Text(note,color=peach)
    var catalog by remember { mutableStateOf(false) }
    if(catalog) RouterCatalog(base,token,{catalog=false}) { slug ->
        catalog=false
        if(base==PHONE) {
            provider="OpenRouter"
            model=slug
            note="已选择 $slug，请保存并使用"
        } else scope.launch { perform("model",JSONObject().put("provider","openrouter").put("custom_model",slug)) }
    }
    if(base!=PHONE && result!=null) {
        OutlinedButton(onClick={catalog=true},enabled=!busy){Text("从 OpenRouter 目录切换")}
    }
    if(base==PHONE && token.isNotBlank()) {
        CliAccounts(token,busy) { id ->
            scope.launch { perform("model", JSONObject().put("model_id",id)) }
        }
        Column(Modifier.fillMaxWidth().background(panel,RoundedCornerShape(24.dp)).padding(16.dp),
            verticalArrangement=Arrangement.spacedBy(12.dp)) {
            Text("添加模型",fontWeight=FontWeight.Bold)
            presets.keys.chunked(3).forEach { group ->
                Row(horizontalArrangement=Arrangement.spacedBy(6.dp)) {
                    group.forEach { p ->
                        Text(p,Modifier.background(if(provider==p) peach else ink,RoundedCornerShape(16.dp))
                            .clickable(enabled=!busy){ provider=p; model=presets.getValue(p);secret="";note="" }
                            .padding(horizontal=10.dp,vertical=11.dp),color=if(provider==p) ink else mist,fontSize=12.sp)
                    }
                }
            }
            if(provider=="OpenRouter") {
                OutlinedButton(onClick={catalog=true},enabled=!busy,modifier=Modifier.fillMaxWidth()) {
                    Text("浏览全部 OpenRouter 模型   ↗")
                }
            }
            Text(when(provider) {
                "Qwen" -> "百炼 · 北京地域，选用支持图像的模型"
                "DeepSeek" -> "兼容接口预留 · 纯文本模型不能识别手机截图"
                "Gemini" -> "填写支持 Interactions 的模型 ID"
                else -> "手机操作需要支持图像输入的模型"
            },color=mist,fontSize=12.sp)
            OutlinedTextField(model,{model=it},Modifier.fillMaxWidth(),enabled=!busy,
                label={Text("模型 ID")}, singleLine=true,shape=RoundedCornerShape(16.dp))
            OutlinedTextField(secret,{secret=it},Modifier.fillMaxWidth(),enabled=!busy,
                label={Text("API Key")},singleLine=true,shape=RoundedCornerShape(16.dp),
                keyboardOptions=KeyboardOptions(keyboardType=KeyboardType.Password),
                visualTransformation=PasswordVisualTransformation())
            Text("保存在本机 Termux 私有目录。同一平台共用密钥，留空沿用已保存的 Key。",color=mist,fontSize=12.sp)
            Button(onClick={scope.launch {perform("phone/provider",JSONObject()
                .put("provider",provider.lowercase()).put("model",model.trim()).put("key",secret.trim()))}},
                enabled=!busy && model.isNotBlank(),modifier=Modifier.fillMaxWidth().height(48.dp)) { Text("保存并使用") }
            if(rows.any { it.optString("id").startsWith("phone:"+provider.lowercase()+":") })
                TextButton(onClick={confirm=true},enabled=!busy) {Text("移除 $provider 的本机配置",color=Color(0xFFFFACA8))}
        }
    } else TextButton(onClick=connect) {Text("本机录入密钥需先连接 Termux  →")}
    if(confirm) AlertDialog(onDismissRequest={confirm=false}, title={Text("移除 $provider？")},
        text={Text("删除此平台在应用中保存的密钥和模型，不影响环境变量。")},
        confirmButton={TextButton(onClick={confirm=false;scope.launch {perform("phone/provider",
            JSONObject().put("provider",provider.lowercase()).put("remove",true))}}){ Text("移除") }},
        dismissButton={TextButton(onClick={confirm=false}){Text("取消")}})
    Row(Modifier.fillMaxWidth(),horizontalArrangement=Arrangement.SpaceBetween,verticalAlignment=Alignment.CenterVertically) {
        Text("切换模型",fontWeight=FontWeight.Bold)
        TextButton(onClick={scope.launch{perform()}}, enabled=!busy){Text(if(busy)"连接中…" else "刷新")}
    }
    rows.sortedByDescending { it.optBoolean("available") }.forEach { row ->
        val id=row.getString("id")
        val ok=row.optBoolean("available")
        Row(Modifier.fillMaxWidth().background(if(id==active) Color(0xFF3B3042) else panel,RoundedCornerShape(16.dp))
            .clickable(enabled=ok && !busy) { scope.launch { perform("model",JSONObject().put("model_id",id)) } }
            .padding(16.dp),verticalAlignment=Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                Text(row.optString("label"),color=if(ok) Color.White else mist,fontSize=15.sp)
                Text(row.optString("provider"),color=mist,fontSize=12.sp)
            }
            Text(if(!ok)"不可用" else if(id==active)"已选择" else "切换",color=if(ok) peach else mist,fontSize=12.sp)
        }
    }
}


@Composable
private fun RouterCatalog(base:String, token:String, close:()->Unit, choose:(String)->Unit) {
    var catalog by remember { mutableStateOf<List<JSONObject>>(emptyList()) }
    var query by remember { mutableStateOf("") }
    var vision by remember { mutableStateOf(true) }
    var refresh by remember { mutableIntStateOf(0) }
    var loading by remember { mutableStateOf(true) }
    var error by remember { mutableStateOf(false) }
    val state=rememberLazyListState()
    LaunchedEffect(refresh) {
        loading=true
        error=false
        try {
            val json=request(base,token,"openrouter/models?vision_only=false&limit=2000&refresh="+(refresh>0))
            val array=json.getJSONArray("models")
            catalog=List(array.length()) { array.getJSONObject(it) }
        } catch(e:Exception) {
            if(e is CancellationException) throw e
            error=true
        } finally { loading=false }
    }
    val filtered=remember(catalog,query,vision) {
        catalog.filter { row -> (!vision || row.optBoolean("supports_vision")) &&
            listOf("name","id").any { row.optString(it).contains(query.trim(),ignoreCase=true) } }
    }
    LaunchedEffect(query,vision) { state.scrollToItem(0) }
    androidx.compose.ui.window.Dialog(onDismissRequest=close,
        properties=androidx.compose.ui.window.DialogProperties(usePlatformDefaultWidth=false)) {
        Column(Modifier.fillMaxWidth().fillMaxHeight(.9f).padding(12.dp)
            .background(ink,RoundedCornerShape(24.dp)).padding(16.dp),
            verticalArrangement=Arrangement.spacedBy(8.dp)) {
            Row(verticalAlignment=Alignment.CenterVertically) {
                Text("OpenRouter",Modifier.weight(1f),fontSize=22.sp,fontWeight=FontWeight.Bold)
                TextButton(onClick={refresh++},enabled=!loading){ Text("刷新") }
                TextButton(onClick=close){ Text("关闭") }
            }
            OutlinedTextField(query,{query=it},Modifier.fillMaxWidth(),singleLine=true,
                placeholder={Text("搜索名称、厂商或模型 ID")},shape=RoundedCornerShape(16.dp))
            Row(verticalAlignment=Alignment.CenterVertically) {
                Text("仅视觉模型",Modifier.weight(1f))
                Text("${filtered.size} / ${catalog.size}  ",color=mist,fontSize=12.sp)
                Switch(checked=vision,onCheckedChange={vision=it})
            }
            if(loading) LinearProgressIndicator(Modifier.fillMaxWidth())
            if(error) Text("目录加载失败，请刷新或关闭后手填 ID",color=peach)
            if(!vision) Text("纯文本模型无法识别手机截图",color=peach,fontSize=12.sp)
            if(!loading && !error && filtered.isEmpty()) Text("没有匹配的模型",color=mist)
            LazyColumn(Modifier.weight(1f),state=state,verticalArrangement=Arrangement.spacedBy(8.dp)) {
                items(filtered) { item ->
                    val id=item.getString("id")
                    Column(Modifier.fillMaxWidth().background(panel,RoundedCornerShape(16.dp))
                        .clickable { choose(id) }.padding(14.dp)) {
                        Text(item.optString("name"),fontWeight=FontWeight.SemiBold)
                        Text(id,color=mist,fontSize=12.sp)
                        Text((if(item.optBoolean("supports_vision")) "视觉" else "非视觉")+
                            "   ·   上下文 "+item.optInt("context_length"),color=peach,fontSize=12.sp)
                    }
                }
            }
        }
    }
}


@Composable
private fun CliAccounts(token:String, switching:Boolean, select:(String)->Unit) {
    val context=androidx.compose.ui.platform.LocalContext.current
    val scope=rememberCoroutineScope()
    var state by remember { mutableStateOf<JSONObject?>(null) }
    var info by remember { mutableStateOf("") }
    var working by remember { mutableStateOf(false) }
    var polling by remember { mutableStateOf(false) }
    suspend fun refresh() {
        working=true
        try {
            state=request(PHONE,token,"phone/cli")
            info=""
        } catch(e:Exception) {
            if(e is CancellationException) throw e
            info="无法读取账号，请检查本机连接或更新服务"
        } finally { working=false }
    }
    LaunchedEffect(token) { refresh() }
    LaunchedEffect(polling) {
        if(polling) {
            for(i in 1..40) {
                delay(3000)
                if(!working) refresh()
                if(state?.optString("agy")=="ready") break
            }
            polling=false
        }
    }
    Column(Modifier.fillMaxWidth().background(panel,RoundedCornerShape(24.dp)).padding(16.dp)) {
        Row(verticalAlignment=Alignment.CenterVertically) {
            Text("CLI 账号",Modifier.weight(1f),fontWeight=FontWeight.Bold)
            TextButton(onClick={scope.launch {refresh()}},enabled=!working){Text(if(working)"查询中…" else "刷新")}
        }
        listOf("codex" to "Codex","agy" to "Antigravity").forEach { (kind,label) ->
            val status=state?.optString(kind)
            Row(verticalAlignment=Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(label)
                    Text(when(status) {
                        "ready" -> "已登录"
                        "login" -> "未登录"
                        "missing" -> "未安装"
                        "network" -> "请检查 Termux 网络后刷新"
                        else -> "状态未知"
                    },color=mist,fontSize=12.sp)
                }
                when(status) {
                    "ready" -> TextButton(enabled=!switching && !working,onClick={select(kind+"-default")}) {Text("使用")}
                    "login" -> TextButton(enabled=!working && !polling,onClick={
                        if(kind=="codex") {
                            info="在 Termux 执行 codex login --device-auth，按提示授权后回来刷新。"
                            runCatching { context.startActivity(android.content.Intent(android.content.Intent.ACTION_MAIN)
                                .setClassName("com.termux","com.termux.app.TermuxActivity")) }
                        } else scope.launch {
                            working=true
                            try {
                                val uri=android.net.Uri.parse(request(PHONE,token,"phone/cli",JSONObject()).getString("url"))
                                check(uri.scheme=="https" && uri.authority=="accounts.google.com" &&
                                    uri.path in listOf("/o/oauth2/auth","/o/oauth2/v2/auth"))
                                context.startActivity(android.content.Intent(android.content.Intent.ACTION_VIEW,uri))
                                polling=true
                            } catch(e:Exception) {
                                if(e is CancellationException) throw e
                                info="无法打开 Google 授权，请刷新状态或在 Termux 中登录。"
                            } finally {working=false}
                        }
                    }) {Text(if(kind=="codex") "打开 Termux" else "Google 登录")}
                }
            }
            if(kind=="codex" && status=="login")
                androidx.compose.foundation.text.selection.SelectionContainer {
                    Text("codex login --device-auth",color=peach,fontSize=13.sp)
                }
        }
        if(polling) Text("请在浏览器完成 Google 授权，再回到这里。",color=peach,fontSize=12.sp)
        if(info.isNotEmpty()) Text(info,color=peach,fontSize=12.sp)
    }
}
