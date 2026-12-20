package com.voicepc.voice_pc_control

import android.content.Intent
import android.os.Build
import android.service.quicksettings.Tile
import android.service.quicksettings.TileService
import androidx.annotation.RequiresApi

/**
 * Android Quick Settings Tile (pull down notification shade).
 * Single tap toggles PC Mute when connected, or opens Voice PC Control to reconnect.
 */
@RequiresApi(Build.VERSION_CODES.N)
class PcQuickTileService : TileService() {

    override fun onStartListening() {
        super.onStartListening()
        refreshTile()
    }

    override fun onClick() {
        super.onClick()
        val controller = HidForegroundService.getController(applicationContext)
        if (controller.isDeviceConnected()) {
            // Consumer Usage 0x00E2 = Mute toggle
            controller.sendConsumerUsage(0x00E2, 1)
            refreshTile()
        } else {
            HidForegroundService.ensureRunning(applicationContext)
            val intent = Intent(this, MainActivity::class.java).apply {
                flags = Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP
            }
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
                startActivityAndCollapse(
                    android.app.PendingIntent.getActivity(
                        this,
                        42,
                        intent,
                        android.app.PendingIntent.FLAG_IMMUTABLE or android.app.PendingIntent.FLAG_UPDATE_CURRENT,
                    )
                )
            } else {
                @Suppress("DEPRECATION")
                startActivityAndCollapse(intent)
            }
        }
    }

    private fun refreshTile() {
        val tile = qsTile ?: return
        val controller = HidForegroundService.getController(applicationContext)
        val connected = controller.isDeviceConnected()
        tile.state = if (connected) Tile.STATE_ACTIVE else Tile.STATE_INACTIVE
        tile.label = if (connected) "Mute PC" else "PC Remote"
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            tile.subtitle = if (connected) (controller.currentHostName() ?: "Connected") else "Tap to connect"
        }
        tile.updateTile()
    }
}
