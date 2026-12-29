package org.osiris.android.ime.hud

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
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
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.TextUnit
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import org.osiris.android.ime.ai.AiAction
import org.osiris.android.ime.bridge.BetaRefusal
import org.osiris.android.ime.context.EnhanceContext
import org.osiris.android.ime.context.PendingSend
import org.osiris.android.ime.prefs.ImeThemePalette

/**
 * Everything that is about to leave the phone, and where it goes. Tapping an item takes it out;
 * "Show all" opens the full text of a long one.
 * Nothing is sent until Send, or a second tap on the action.
 */
@Composable
fun SendPreviewCard(
    pending: PendingSend,
    palette: ImeThemePalette,
    onToggle: (String) -> Unit,
    onSend: () -> Unit,
    onCancel: () -> Unit
) {
    var opened by remember { mutableStateOf(emptySet<String>()) }
    Surface(
        shape = RoundedCornerShape(10.dp),
        color = palette.keyboardBackground,
        border = BorderStroke(1.dp, palette.actionKeyContainer),
        modifier = Modifier.fillMaxWidth().padding(horizontal = 8.dp, vertical = 4.dp)
    ) {
        Column(modifier = Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Text(
                text = SendPreviewText.title(pending),
                color = palette.keyLabelPrimary,
                fontSize = 12.sp,
                fontWeight = FontWeight.SemiBold
            )
            Column(
                modifier = Modifier.heightIn(max = 150.dp).verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(2.dp)
            ) {
                pending.textFromClip?.let {
                    Text(
                        text = "Your last copy: “${SendPreviewText.oneLine(it)}”",
                        color = palette.keyLabelPrimary,
                        fontSize = 12.sp,
                        maxLines = 3,
                        overflow = TextOverflow.Ellipsis
                    )
                }
                pending.offered.items.forEach { item ->
                    val out = item.id in pending.leftOut
                    val open = item.id in opened
                    val shown = if (open) "\n${item.text}" else " “${SendPreviewText.oneLine(item.text)}”"
                    Row(verticalAlignment = Alignment.Top) {
                        Text(
                            text = "${if (out) "☐" else "☑"} ${item.label}:$shown",
                            color = if (out) palette.keyLabelSecondary else palette.keyLabelPrimary,
                            fontSize = 12.sp,
                            maxLines = if (open) Int.MAX_VALUE else 2,
                            overflow = TextOverflow.Ellipsis,
                            modifier = Modifier.weight(1f).clickable { onToggle(item.id) }.padding(vertical = 6.dp)
                        )
                        if (SendPreviewText.isCut(item.text)) {
                            Text(
                                text = if (open) "Less" else "Show all",
                                color = palette.keyLabelSecondary,
                                fontSize = 12.sp,
                                modifier = Modifier
                                    .clickable { opened = if (open) opened - item.id else opened + item.id }
                                    .padding(6.dp)
                            )
                        }
                    }
                }
            }
            Row(horizontalArrangement = Arrangement.spacedBy(16.dp)) {
                Text(
                    text = "Send",
                    color = palette.actionKeyLabel,
                    fontSize = 14.sp,
                    fontWeight = FontWeight.Bold,
                    modifier = Modifier.clickable(onClick = onSend).padding(vertical = 8.dp, horizontal = 6.dp)
                )
                Text(
                    text = "Cancel",
                    color = palette.keyLabelSecondary,
                    fontSize = 14.sp,
                    modifier = Modifier.clickable(onClick = onCancel).padding(vertical = 8.dp, horizontal = 6.dp)
                )
            }
        }
    }
}

object SendPreviewText {
    fun title(p: PendingSend): String {
        val what = when {
            p.textFromClip != null -> "your last copy"
            p.mode == "ai:${AiAction.ANALYZE_REPO.name}" -> "a request to look over your repo"
            else -> "your text (${p.textChars} characters)"
        }
        val materials = EnhanceContext.inWords(listOf(what) + p.context.parts)
        val label = p.autoLabel?.let { "$it · " }.orEmpty()
        val passes = if (p.passLimit > 1) {
            " Up to ${p.passLimit} passes. Later passes include the original and previous draft."
        } else ""
        return "${label}Send $materials to ${p.destination}?$passes"
    }

    const val PREVIEW_CHARS = 160

    fun oneLine(text: String): String = text.replace(Regex("\\s+"), " ").trim().take(PREVIEW_CHARS)

    /** True when the one-line preview leaves something out, so the operator can open all of it. */
    fun isCut(text: String): Boolean = text.trim().length > PREVIEW_CHARS || text.trim().contains('\n')
}

/** A message from the last action, with a Copy button when it holds a command to run on the PC. */
@Composable
fun HudMessage(
    text: String,
    palette: ImeThemePalette,
    color: Color = palette.bypassBadgeTint,
    fontSize: TextUnit = 12.sp,
    modifier: Modifier = Modifier
) {
    val context = LocalContext.current
    Column(modifier = modifier) {
        Text(text = text, color = color, fontSize = fontSize)
        BetaRefusal.fixCommand(text)?.let { command ->
            Text(
                text = "Copy the command",
                color = palette.keyLabelPrimary,
                fontSize = fontSize,
                fontWeight = FontWeight.SemiBold,
                modifier = Modifier
                    .clickable {
                        (context.getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager)
                            ?.setPrimaryClip(ClipData.newPlainText("HORUS", command))
                    }
                    .padding(vertical = 8.dp)
            )
        }
    }
}
