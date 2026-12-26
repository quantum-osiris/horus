package org.horus.app

import androidx.compose.foundation.layout.Box
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.ArrowDropDown
import androidx.compose.material3.AssistChip
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.sp

/**
 * One chip that shows the current choice and opens a menu of the others. Used where a whole row
 * of chips would otherwise sit on screen for a choice that rarely changes.
 */
@Composable
fun HorusPickerChip(
    label: String,
    options: List<String>,
    selectedIndex: Int,
    onSelect: (Int) -> Unit,
    modifier: Modifier = Modifier,
    testTag: String? = null,
) {
    var open by remember { mutableStateOf(false) }
    Box(modifier) {
        AssistChip(
            onClick = { open = true },
            label = { Text(label, fontSize = 12.sp, maxLines = 1) },
            trailingIcon = { Icon(Icons.Default.ArrowDropDown, contentDescription = null) },
            modifier = if (testTag != null) Modifier.testTag(testTag) else Modifier,
        )
        DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
            options.forEachIndexed { idx, option ->
                DropdownMenuItem(
                    text = {
                        Text(
                            option,
                            fontSize = 13.sp,
                            fontWeight = if (idx == selectedIndex) FontWeight.SemiBold else FontWeight.Normal,
                            color = if (idx == selectedIndex) HorusPalette.AccentCyan else HorusPalette.TextPrimary,
                        )
                    },
                    onClick = {
                        open = false
                        onSelect(idx)
                    },
                )
            }
        }
    }
}
