package com.voicepc.voice_pc_control

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.bluetooth.BluetoothAdapter
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import androidx.core.app.NotificationCompat

/**
 * Persistent foreground service keeping Bluetooth HID connected even when the user
 * closes or swipes away the Voice PC Control app from Recents.
 * Includes Bluetooth state BroadcastReceiver + Lock-Screen Remote Notification Actions.
 */
class HidForegroundService : Service() {
    companion object {
        const val CHANNEL_ID = "vpc_bt_persistent"
        const val NOTIFICATION_ID = 4409
        const val ACTION_START = "com.voicepc.voice_pc_control.START_HID"
        const val ACTION_DISCONNECT = "com.voicepc.voice_pc_control.DISCONNECT_HID"
        const val ACTION_STOP_SERVICE = "com.voicepc.voice_pc_control.STOP_SERVICE"
        const val ACTION_MEDIA_PLAY_PAUSE = "com.voicepc.voice_pc_control.MEDIA_PLAY_PAUSE"
        const val ACTION_MEDIA_MUTE = "com.voicepc.voice_pc_control.MEDIA_MUTE"
        const val ACTION_PC_LOCK = "com.voicepc.voice_pc_control.PC_LOCK"

        @Volatile
        private var sharedController: BluetoothHidController? = null

        fun getController(context: Context): BluetoothHidController {
            return sharedController ?: synchronized(this) {
                sharedController ?: BluetoothHidController(context.applicationContext).also {
                    sharedController = it
                }
            }
        }

        fun ensureRunning(context: Context) {
            val intent = Intent(context.applicationContext, HidForegroundService::class.java).apply {
                action = ACTION_START
            }
            try {
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                    context.applicationContext.startForegroundService(intent)
                } else {
                    context.applicationContext.startService(intent)
                }
            } catch (_: Exception) {
            }
        }
    }

    private var btStateReceiverRegistered = false

    private val btStateReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context?, intent: Intent?) {
            if (intent?.action != BluetoothAdapter.ACTION_STATE_CHANGED) return
            val state = intent.getIntExtra(BluetoothAdapter.EXTRA_STATE, BluetoothAdapter.ERROR)
            val controller = getController(applicationContext)
            when (state) {
                BluetoothAdapter.STATE_ON -> {
                    controller.onBluetoothTurnedOn()
                }
                BluetoothAdapter.STATE_OFF, BluetoothAdapter.STATE_TURNING_OFF -> {
                    updateNotification(null, false)
                }
            }
        }
    }

    override fun onCreate() {
        super.onCreate()
        createChannel()
        val controller = getController(applicationContext)
        controller.onStatusChangedForService = { hostName, connected ->
            updateNotification(hostName, connected)
        }
        startForegroundCompat(buildNotification(controller.currentHostName(), controller.isDeviceConnected()))
        registerBtReceiver()
        controller.initHid()
    }

    override fun onDestroy() {
        if (btStateReceiverRegistered) {
            try {
                unregisterReceiver(btStateReceiver)
            } catch (_: Exception) {
            }
            btStateReceiverRegistered = false
        }
        super.onDestroy()
    }

    private fun registerBtReceiver() {
        if (btStateReceiverRegistered) return
        try {
            val filter = IntentFilter(BluetoothAdapter.ACTION_STATE_CHANGED)
            registerReceiver(btStateReceiver, filter)
            btStateReceiverRegistered = true
        } catch (_: Exception) {
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val controller = getController(applicationContext)
        when (intent?.action) {
            ACTION_MEDIA_PLAY_PAUSE -> controller.sendConsumerUsage(0x00CD, 1)
            ACTION_MEDIA_MUTE -> controller.sendConsumerUsage(0x00E2, 1)
            ACTION_PC_LOCK -> controller.sendKey(0x08, 0x0F) // Win + L
            ACTION_DISCONNECT -> {
                controller.disconnect(userInitiated = true)
                updateNotification(null, false)
            }
            ACTION_STOP_SERVICE -> {
                controller.disconnect(userInitiated = true)
                stopForeground(STOP_FOREGROUND_REMOVE)
                stopSelf()
                return START_NOT_STICKY
            }
            else -> {
                controller.initHid()
                updateNotification(controller.currentHostName(), controller.isDeviceConnected())
            }
        }
        return START_STICKY
    }

    override fun onTaskRemoved(rootIntent: Intent?) {
        val controller = getController(applicationContext)
        if (controller.isDeviceConnected()) {
            updateNotification(controller.currentHostName(), true)
        }
        super.onTaskRemoved(rootIntent)
    }

    override fun onBind(intent: Intent?): IBinder? = null

    private fun startForegroundCompat(notification: Notification) {
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                startForeground(
                    NOTIFICATION_ID,
                    notification,
                    ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE,
                )
            } else {
                startForeground(NOTIFICATION_ID, notification)
            }
        } catch (_: Exception) {
        }
    }

    private fun createChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val nm = getSystemService(Context.NOTIFICATION_SERVICE) as? NotificationManager ?: return
            val channel = NotificationChannel(
                CHANNEL_ID,
                "Persistent PC Connection",
                NotificationManager.IMPORTANCE_LOW,
            ).apply {
                description = "Keeps your Bluetooth PC mouse & keyboard connected with quick remote controls"
                setShowBadge(false)
            }
            nm.createNotificationChannel(channel)
        }
    }

    private fun updateNotification(hostName: String?, connected: Boolean) {
        val nm = getSystemService(Context.NOTIFICATION_SERVICE) as? NotificationManager ?: return
        nm.notify(NOTIFICATION_ID, buildNotification(hostName, connected))
    }

    private fun servicePending(action: String, reqCode: Int): PendingIntent {
        val intent = Intent(this, HidForegroundService::class.java).apply { this.action = action }
        return PendingIntent.getService(
            this,
            reqCode,
            intent,
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
    }

    private fun buildNotification(hostName: String?, connected: Boolean): Notification {
        val openIntent = Intent(this, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP
        }
        val openPending = PendingIntent.getActivity(
            this,
            0,
            openIntent,
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )

        val title = if (connected) {
            "Connected to ${hostName ?: "Windows PC"}"
        } else {
            "Voice PC Control Active"
        }
        val text = if (connected) {
            "Remote ready — Play/Pause, Mute & Lock from notification"
        } else {
            "Auto-reconnecting when your PC wakes up"
        }

        val builder = NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(android.R.drawable.stat_sys_data_bluetooth)
            .setContentTitle(title)
            .setContentText(text)
            .setContentIntent(openPending)
            .setOngoing(connected)
            .setPriority(NotificationCompat.PRIORITY_LOW)
            .setCategory(NotificationCompat.CATEGORY_SERVICE)

        if (connected) {
            builder.addAction(
                android.R.drawable.ic_media_play,
                "Play/Pause",
                servicePending(ACTION_MEDIA_PLAY_PAUSE, 2),
            )
            builder.addAction(
                android.R.drawable.ic_lock_silent_mode,
                "Mute",
                servicePending(ACTION_MEDIA_MUTE, 3),
            )
            builder.addAction(
                android.R.drawable.ic_lock_lock,
                "Lock",
                servicePending(ACTION_PC_LOCK, 4),
            )
            builder.addAction(
                android.R.drawable.ic_menu_close_clear_cancel,
                "Disconnect",
                servicePending(ACTION_DISCONNECT, 1),
            )
        }
        return builder.build()
    }
}
