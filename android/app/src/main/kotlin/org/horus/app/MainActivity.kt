package org.horus.app

import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.activity.compose.BackHandler
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.*
import org.json.JSONObject

class MainActivity : ComponentActivity() {
    private val shared = mutableStateOf("")

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        if (savedInstanceState == null) take(intent)
        setContent {
            MaterialTheme(colorScheme = darkColorScheme()) {
                Surface(Modifier.fillMaxSize()) {
                    Box(Modifier.safeDrawingPadding()) { App(shared) }
                }
            }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        take(intent)
    }

    private fun take(intent: Intent) {
        val text = intent.getCharSequenceExtra(Intent.EXTRA_PROCESS_TEXT)
            ?: intent.getCharSequenceExtra(Intent.EXTRA_TEXT)
        if (!text.isNullOrBlank()) shared.value = text.toString()
    }
}

@Composable
private fun App(shared: MutableState<String>) {
    val context = LocalContext.current
    var endpoint by remember { mutableStateOf(Endpoint.load(context)) }
    var connected by rememberSaveable { mutableStateOf(endpoint != null) }
    val current = endpoint
    if (!connected || current == null) {
        Connect(current) {
            it.save(context)
            endpoint = it
            connected = true
        }
        return
    }
    val client = remember(current) { HorusClient(context.applicationContext, current) }
    var selected by rememberSaveable { mutableStateOf<String?>(null) }
    BackHandler(selected != null) { selected = null }
    // Unfolded: list and conversation side by side. Cover screen: one at a time.
    BoxWithConstraints(Modifier.fillMaxSize()) {
        val wide = maxWidth >= 600.dp
        Row {
            if (wide || selected == null) {
                Sessions(client, if (wide) Modifier.width(260.dp) else Modifier.fillMaxWidth(),
                    onSettings = { connected = false }) { selected = it }
            }
            val id = selected
            if (id != null) {
                key(id) { Conversation(client, id, shared) }
            } else if (wide) {
                Text("Choose or start a session.", Modifier.padding(24.dp))
            }
        }
    }
}

@Composable
private fun Connect(old: Endpoint?, done: (Endpoint) -> Unit) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var code by rememberSaveable { mutableStateOf("") }
    var address by rememberSaveable { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    var token by rememberSaveable { mutableStateOf(old?.takeUnless { it.paired }?.token.orEmpty()) }
    var repo by rememberSaveable { mutableStateOf("horus") }
    var problem by remember { mutableStateOf<String?>(null) }

    fun startPairing() {
        busy = true
        problem = null
        scope.launch {
            try {
                done(withContext(Dispatchers.IO) { pair(code, address) })
            } catch (e: Exception) {
                problem = e.message
            }
            busy = false
        }
    }
    // Android 17 asks before an app may reach devices on the local network.
    val allow = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        if (granted) startPairing() else problem = "HORUS needs local network access to reach your PC."
    }

    Column(Modifier.verticalScroll(rememberScrollState()).padding(20.dp), Arrangement.spacedBy(12.dp)) {
        Text("Connect to your PC", style = MaterialTheme.typography.headlineSmall)
        Text("In HORUS on the PC, type  /pair  and enter the code it shows.")
        OutlinedTextField(code, { code = it.uppercase() }, label = { Text("Pairing code") }, singleLine = true,
            textStyle = androidx.compose.ui.text.TextStyle(fontFamily = FontFamily.Monospace, fontSize = 22.sp))
        OutlinedTextField(address, { address = it.trim() }, label = { Text("PC address (leave empty to search)") }, singleLine = true)
        Button({
            if (Build.VERSION.SDK_INT >= 37) allow.launch("android.permission.ACCESS_LOCAL_NETWORK") else startPairing()
        }, enabled = !busy && code.count { it.isLetterOrDigit() } == 12) { Text(if (busy) "Looking…" else "Pair with my PC") }
        problem?.let { Text(it, color = MaterialTheme.colorScheme.error) }
        if (old != null) TextButton({ done(old) }) { Text("Keep the current connection") }

        HorizontalDivider(Modifier.padding(vertical = 12.dp))
        Text("Or run HORUS on this phone", style = MaterialTheme.typography.titleMedium)
        OutlinedTextField(repo, { repo = it }, label = { Text("Project folder in Termux") }, singleLine = true)
        Button({ problem = startServerInTermux(context, repo) }) { Text("Start HORUS in Termux") }
        Text("The token is in Termux:  cat ~/.horus/serve.token")
        OutlinedTextField(token, { token = it.trim() }, label = { Text("Token") }, singleLine = true)
        Button({ done(Endpoint("127.0.0.1", 8775, token, null)) }, enabled = token.length >= 32) { Text("Connect to this phone") }
    }
}

@Composable
private fun Sessions(client: HorusClient, modifier: Modifier, onSettings: () -> Unit, open: (String) -> Unit) {
    var data by remember { mutableStateOf<JSONObject?>(null) }
    var problem by remember { mutableStateOf<String?>(null) }
    var reload by remember { mutableIntStateOf(0) }
    val scope = rememberCoroutineScope()
    LaunchedEffect(client, reload) {
        while (true) {
            try {
                data = withContext(Dispatchers.IO) { client.sessions() }
                problem = null
            } catch (e: Exception) {
                problem = e.message
            }
            delay(5_000)
        }
    }
    LazyColumn(modifier.fillMaxHeight().padding(8.dp)) {
        item {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text("HORUS", Modifier.weight(1f), style = MaterialTheme.typography.titleLarge)
                TextButton(onSettings) { Text("Connection") }
            }
            problem?.let { Text(it, color = MaterialTheme.colorScheme.error) }
        }
        val repos = data?.optJSONArray("repos")
        items((0 until (repos?.length() ?: 0)).map { repos!!.getString(it) }) { repo ->
            OutlinedButton({
                scope.launch {
                    try {
                        open(withContext(Dispatchers.IO) { client.create(repo) }.getString("session_id"))
                        reload++
                    } catch (e: Exception) {
                        problem = e.message
                    }
                }
            }, Modifier.fillMaxWidth()) { Text("New session in ${repo.substringAfterLast('/')}") }
        }
        items(data?.optJSONArray("sessions")?.objects().orEmpty()) { s ->
            val id = s.getString("session_id")
            ListItem(
                headlineContent = { Text(s.optString("last_objective").ifBlank { "Empty session" }, maxLines = 2) },
                supportingContent = {
                    val state = if (s.isNull("running")) s.optString("acceptance_state") else "working…"
                    Text("${s.optString("workspace_path").substringAfterLast('/')} · $state")
                },
                modifier = Modifier.clickable { open(id) },
            )
        }
    }
}

@Composable
private fun Conversation(client: HorusClient, id: String, shared: MutableState<String>) {
    val lines = remember { mutableStateListOf<Line>() }
    var live by remember { mutableStateOf("") }
    var running by remember { mutableStateOf(false) }
    var problem by remember { mutableStateOf<String?>(null) }
    var draft by rememberSaveable { mutableStateOf("") }
    var task by rememberSaveable { mutableStateOf(false) }
    var diff by remember { mutableStateOf<String?>(null) }
    val list = rememberLazyListState()
    val scope = rememberCoroutineScope()

    LaunchedEffect(shared.value) {
        if (shared.value.isNotEmpty()) {
            draft = (draft + "\n" + shared.value).trim()
            shared.value = ""
        }
    }
    // The server's journal is the record: after a restart of either side, read on from `after`.
    LaunchedEffect(client, id) {
        var after = 0
        while (true) {
            try {
                val reply = withContext(Dispatchers.IO) { client.events(id, after, live.length) }
                lines.addAll(reply.getJSONArray("events").objects().mapNotNull(::lineFor))
                after = reply.getInt("after")
                live = reply.optString("live_text")
                running = !reply.isNull("running")
                problem = null
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                problem = e.message
                delay(3_000)
            }
        }
    }
    LaunchedEffect(lines.size, live.length) {
        val last = list.layoutInfo.totalItemsCount - 1
        if (last >= 0) list.scrollToItem(last)
    }

    fun act(block: () -> Unit) = scope.launch {
        try {
            withContext(Dispatchers.IO) { block() }
            problem = null
        } catch (e: Exception) {
            problem = e.message
        }
    }

    Column(Modifier.fillMaxSize().imePadding().padding(8.dp)) {
        SelectionContainer(Modifier.weight(1f)) {
            LazyColumn(state = list) {
                items(lines) { Bubble(it) }
                if (live.isNotEmpty()) item { Bubble(Line(Line.Who.HORUS, live)) }
            }
        }
        if (running) LinearProgressIndicator(Modifier.fillMaxWidth())
        problem?.let { Text(it, color = MaterialTheme.colorScheme.error) }
        Row(verticalAlignment = Alignment.CenterVertically) {
            FilterChip(task, { task = !task }, label = { Text(if (task) "Engineering task" else "Chat") })
            Spacer(Modifier.weight(1f))
            TextButton({
                act {
                    val d = client.diff(id)
                    val new = d.optJSONArray("untracked")
                    diff = buildString {
                        append(d.optString("diff"))
                        for (i in 0 until (new?.length() ?: 0)) append("\nNew file: ${new!!.getString(i)}")
                        if (d.optBoolean("truncated")) append("\n… cut off")
                    }.ifBlank { "No changes." }
                }
            }) { Text("Changes") }
            if (running) TextButton({ act { client.cancel(id) } }) { Text("Stop") }
        }
        Row(verticalAlignment = Alignment.Bottom) {
            OutlinedTextField(draft, { draft = it }, Modifier.weight(1f), maxLines = 6,
                placeholder = { Text("What should HORUS do?") })
            Button({
                val text = draft
                draft = ""
                scope.launch {
                    try {
                        withContext(Dispatchers.IO) { client.send(id, text, task) }
                        problem = null
                    } catch (e: Exception) {
                        draft = text // nothing typed is ever lost
                        problem = e.message
                    }
                }
            }, Modifier.padding(start = 8.dp), enabled = draft.isNotBlank() && !running) { Text("Send") }
        }
    }
    diff?.let { text ->
        AlertDialog(
            onDismissRequest = { diff = null },
            confirmButton = { TextButton({ diff = null }) { Text("Close") } },
            title = { Text("Changes") },
            text = {
                Text(text, Modifier.verticalScroll(rememberScrollState()).horizontalScroll(rememberScrollState()),
                    fontFamily = FontFamily.Monospace, fontSize = 11.sp, softWrap = false)
            },
        )
    }
}

@Composable
private fun Bubble(line: Line) {
    val colors = MaterialTheme.colorScheme
    Text(
        line.text,
        Modifier.fillMaxWidth().padding(vertical = 4.dp),
        color = when (line.who) {
            Line.Who.YOU -> colors.primary
            Line.Who.ERROR -> colors.error
            Line.Who.TOOL, Line.Who.NOTE -> colors.onSurfaceVariant
            Line.Who.HORUS -> colors.onSurface
        },
        fontFamily = if (line.who == Line.Who.TOOL) FontFamily.Monospace else FontFamily.Default,
        fontSize = if (line.who == Line.Who.TOOL) 12.sp else 15.sp,
    )
}
