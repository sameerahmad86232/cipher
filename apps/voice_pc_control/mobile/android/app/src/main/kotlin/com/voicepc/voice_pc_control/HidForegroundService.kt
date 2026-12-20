package com.voicepc.voice_pc_control

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import androidx.core.app.NotificationCompat

/**
 * Persistent foreground service keeping Bluetooth HID connected even when the user
 * closes or swipes away the Voice PC Control app from Recents.
 */
class HidForegroundService : Service() {
    companion object {
        const val CHANNEL_ID = "vpc_bt_persistent"
        const val NOTIFICATION_ID = 4409
        const val ACTION_START = "com.voicepc.voice_pc_control.START_HID"
        const val ACTION_DISCONNECT = "com.voicepc.voice_pc_control.DISCONNECT_HID"
        const val ACTION_STOP_SERVICE = "com.voicepc.voice_pc_control.STOP_SERVICE"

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
                // App will still bind controller directly if system restricts bg start.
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
        controller.initHid()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val controller = getController(applicationContext)
        when (intent?.action) {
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
        // START_STICKY keeps the Bluetooth link alive even if the app UI is swiped away.
        return START_STICKY
    }

    override fun onTaskRemoved(rootIntent: Intent?) {
        // Deliberately do NOT disconnect or unregister Bluetooth HID when user swipes the app away!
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
            // Gracefully avoid crashing if OS lacks permission temporarily.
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
                description = "Keeps your Bluetooth PC mouse & keyboard connected even when closed"
                setShowBadge(false)
            }
            nm.createNotificationChannel(channel)
        }
    }

    private fun updateNotification(hostName: String?, connected: Boolean) {
        val nm = getSystemService(Context.NOTIFICATION_SERVICE) as? NotificationManager ?: return
        nm.notify(NOTIFICATION_ID, buildNotification(hostName, connected))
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

        val disconnectIntent = Intent(this, HidForegroundService::class.java).apply {
            action = ACTION_DISCONNECT
        }
        val disconnectPending = PendingIntent.getService(
            this,
            1,
            disconnectIntent,
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )

        val title = if (connected) {
            "Connected to ${hostName ?: "Windows PC"}"
        } else {
            "Voice PC Control Active"
        }
        val text = if (connected) {
            "Bluetooth mouse & keyboard staying alive in background"
        } else {
            "Tap to open and connect your laptop"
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
                android.R.drawable.ic_menu_close_clear_cancel,
                "Disconnect",
                disconnectPending,
            )
        }
        return builder.build()
    }
}
