package com.voicepc.voice_pc_control

import android.Manifest
import android.annotation.SuppressLint
import android.bluetooth.BluetoothAdapter
import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothHidDevice
import android.bluetooth.BluetoothHidDeviceAppSdpSettings
import android.bluetooth.BluetoothManager
import android.bluetooth.BluetoothProfile
import android.content.Context
import android.content.pm.PackageManager
import android.os.Build
import android.os.Handler
import android.os.Looper
import androidx.core.content.ContextCompat
import io.flutter.plugin.common.EventChannel
import java.util.concurrent.Executors

/**
 * Persistent Bluetooth HID combo controller owned by HidForegroundService:
 *  - Report ID 1: Keyboard (all ASCII letters, digits, symbols, Win/Ctrl/Alt/Shift, F1-F12, arrows)
 *  - Report ID 2: Mouse (relative dx/dy, left/right/middle buttons, scroll wheel)
 *  - Report ID 3: Consumer Control (volume, mute, play/pause, next/prev, brightness)
 *
 * Uses Application Context so closing or swiping the app NEVER drops the Bluetooth connection.
 */
class BluetoothHidController(
    private val appContext: Context,
) {
    private val mainHandler = Handler(Looper.getMainLooper())
    private val ioExecutor = Executors.newSingleThreadExecutor()
    private val prefs = appContext.getSharedPreferences("vpc_hid_prefs", Context.MODE_PRIVATE)

    private var hidDevice: BluetoothHidDevice? = null
    private var hostDevice: BluetoothDevice? = null
    private var isAppRegistered = false
    private var isConnected = false
    private var heldMouseButtons: Int = 0
    private var eventSink: EventChannel.EventSink? = null
    private var userDisconnected = false
    private var reconnectRunnable: Runnable? = null
    private var reconnectAttempt = 0

    var onStatusChangedForService: ((hostName: String?, connected: Boolean) -> Unit)? = null

    private val bluetoothManager: BluetoothManager?
        get() = appContext.getSystemService(Context.BLUETOOTH_SERVICE) as? BluetoothManager
    private val bluetoothAdapter: BluetoothAdapter?
        get() = bluetoothManager?.adapter

    companion object {
        const val PERMISSION_REQ_CODE = 4401
        private const val KEY_LAST_HOST = "last_host_address"

        private const val REPORT_ID_KEYBOARD = 1
        private const val REPORT_ID_MOUSE = 2
        private const val REPORT_ID_CONSUMER = 3

        private val HID_DESCRIPTOR = byteArrayOf(
            // --- Keyboard (Report ID 1) ---
            0x05, 0x01,
            0x09, 0x06,
            0xA1.toByte(), 0x01,
            0x85.toByte(), REPORT_ID_KEYBOARD.toByte(),
            0x05, 0x07,
            0x19, 0xE0.toByte(),
            0x29, 0xE7.toByte(),
            0x15, 0x00,
            0x25, 0x01,
            0x75, 0x01,
            0x95.toByte(), 0x08,
            0x81.toByte(), 0x02,
            0x95.toByte(), 0x01,
            0x75, 0x08,
            0x81.toByte(), 0x01,
            0x95.toByte(), 0x06,
            0x75, 0x08,
            0x15, 0x00,
            0x25, 0x65,
            0x05, 0x07,
            0x19, 0x00,
            0x29, 0x65,
            0x81.toByte(), 0x00,
            0xC0.toByte(),

            // --- Mouse (Report ID 2) ---
            0x05, 0x01,
            0x09, 0x02,
            0xA1.toByte(), 0x01,
            0x85.toByte(), REPORT_ID_MOUSE.toByte(),
            0x09, 0x01,
            0xA1.toByte(), 0x00,
            0x05, 0x09,
            0x19, 0x01,
            0x29, 0x03,
            0x15, 0x00,
            0x25, 0x01,
            0x95.toByte(), 0x03,
            0x75, 0x01,
            0x81.toByte(), 0x02,
            0x95.toByte(), 0x01,
            0x75, 0x05,
            0x81.toByte(), 0x01,
            0x05, 0x01,
            0x09, 0x30,
            0x09, 0x31,
            0x09, 0x38,
            0x15, 0x81.toByte(),
            0x25, 0x7F,
            0x75, 0x08,
            0x95.toByte(), 0x03,
            0x81.toByte(), 0x06,
            0xC0.toByte(),
            0xC0.toByte(),

            // --- Consumer Control / Media & Volume (Report ID 3) ---
            0x05, 0x0C,
            0x09, 0x01,
            0xA1.toByte(), 0x01,
            0x85.toByte(), REPORT_ID_CONSUMER.toByte(),
            0x15, 0x00,
            0x26, 0xFF.toByte(), 0x03,
            0x19, 0x00,
            0x2A, 0xFF.toByte(), 0x03,
            0x75, 0x10,
            0x95.toByte(), 0x01,
            0x81.toByte(), 0x00,
            0xC0.toByte(),
        )
    }

    fun isDeviceConnected(): Boolean = isConnected
    fun currentHostName(): String? = safeDeviceName(hostDevice)

    fun setEventSink(sink: EventChannel.EventSink?) {
        eventSink = sink
        emitState()
    }

    private fun emitState(error: String? = null) {
        val name = safeDeviceName(hostDevice)
        val state = hashMapOf<String, Any?>(
            "supported" to (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P && bluetoothAdapter != null),
            "bluetoothEnabled" to (bluetoothAdapter?.isEnabled == true),
            "registered" to isAppRegistered,
            "connected" to isConnected,
            "hostName" to name,
            "hostAddress" to hostDevice?.address,
            "error" to error,
        )
        mainHandler.post {
            eventSink?.success(state)
            onStatusChangedForService?.invoke(name, isConnected)
        }
    }

    @SuppressLint("MissingPermission")
    private fun safeDeviceName(device: BluetoothDevice?): String? {
        if (device == null || !hasPermissions()) return null
        return try {
            device.name ?: device.address
        } catch (_: SecurityException) {
            device.address
        }
    }

    fun requiredPermissions(): Array<String> {
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            arrayOf(
                Manifest.permission.BLUETOOTH_CONNECT,
                Manifest.permission.BLUETOOTH_ADVERTISE,
                Manifest.permission.BLUETOOTH_SCAN,
            )
        } else {
            emptyArray()
        }
    }

    fun hasPermissions(): Boolean {
        return requiredPermissions().all {
            ContextCompat.checkSelfPermission(appContext, it) == PackageManager.PERMISSION_GRANTED
        }
    }

    @SuppressLint("MissingPermission")
    fun initHid(): Boolean {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.P) {
            emitState("Bluetooth Direct mode requires Android 9+")
            return false
        }
        val adapter = bluetoothAdapter ?: run {
            emitState("Bluetooth adapter unavailable")
            return false
        }
        if (!hasPermissions()) {
            emitState("Grant Bluetooth permissions to stay connected")
            return false
        }
        if (!adapter.isEnabled) {
            emitState("Turn on Bluetooth on your phone")
            return false
        }
        if (hidDevice != null && isAppRegistered) {
            if (!isConnected && !userDisconnected) {
                tryAutoReconnect()
            }
            emitState()
            return true
        }
        return try {
            adapter.getProfileProxy(appContext, serviceListener, BluetoothProfile.HID_DEVICE)
        } catch (_: Exception) {
            false
        }
    }

    @SuppressLint("MissingPermission")
    fun getBondedDevices(): List<Map<String, String>> {
        val adapter = bluetoothAdapter ?: return emptyList()
        if (!hasPermissions() || !adapter.isEnabled) return emptyList()
        return try {
            adapter.bondedDevices.map { dev ->
                mapOf(
                    "name" to (dev.name ?: dev.address),
                    "address" to dev.address,
                )
            }.sortedBy { it["name"]?.lowercase() ?: "" }
        } catch (_: SecurityException) {
            emptyList()
        }
    }

    @SuppressLint("MissingPermission")
    fun connectTo(address: String): Boolean {
        userDisconnected = false
        val hid = hidDevice ?: run {
            initHid()
            return false
        }
        val adapter = bluetoothAdapter ?: return false
        if (!hasPermissions()) return false
        val device = try {
            adapter.getRemoteDevice(address)
        } catch (_: IllegalArgumentException) {
            emitState("Invalid Bluetooth address")
            return false
        }
        prefs.edit().putString(KEY_LAST_HOST, address).apply()
        return try {
            hid.connect(device)
        } catch (_: SecurityException) {
            false
        }
    }

    @SuppressLint("MissingPermission")
    fun disconnect(userInitiated: Boolean = true): Boolean {
        if (userInitiated) {
            userDisconnected = true
            cancelAutoReconnect()
        }
        val hid = hidDevice ?: return false
        val host = hostDevice ?: return false
        if (!hasPermissions()) return false
        return try {
            hid.disconnect(host)
        } catch (_: SecurityException) {
            false
        }
    }

    private fun cancelAutoReconnect() {
        reconnectRunnable?.let { mainHandler.removeCallbacks(it) }
        reconnectRunnable = null
    }

    fun onBluetoothTurnedOn() {
        reconnectAttempt = 0
        if (!userDisconnected) {
            initHid()
            scheduleAutoReconnect(1500L)
        }
    }

    @SuppressLint("MissingPermission")
    private fun scheduleAutoReconnect(delayMs: Long? = null) {
        if (userDisconnected || isConnected) return
        val lastAddr = prefs.getString(KEY_LAST_HOST, null) ?: return
        val backoffTable = longArrayOf(2000L, 5000L, 10000L, 20000L, 30000L)
        val wait = delayMs ?: backoffTable[reconnectAttempt.coerceAtMost(backoffTable.lastIndex)]
        cancelAutoReconnect()
        val task = Runnable {
            if (!userDisconnected && !isConnected && isAppRegistered && hasPermissions()) {
                try {
                    val dev = bluetoothAdapter?.getRemoteDevice(lastAddr)
                    if (dev != null) {
                        hidDevice?.connect(dev)
                    }
                } catch (_: Exception) {
                }
                reconnectAttempt = (reconnectAttempt + 1).coerceAtMost(10)
                if (reconnectAttempt < 8) {
                    scheduleAutoReconnect()
                }
            }
        }
        reconnectRunnable = task
        mainHandler.postDelayed(task, wait)
    }

    private fun tryAutoReconnect() {
        reconnectAttempt = 0
        scheduleAutoReconnect(800L)
    }

    private val serviceListener = object : BluetoothProfile.ServiceListener {
        @SuppressLint("MissingPermission")
        override fun onServiceConnected(profile: Int, proxy: BluetoothProfile) {
            if (profile != BluetoothProfile.HID_DEVICE) return
            val hid = proxy as BluetoothHidDevice
            hidDevice = hid
            val sdp = BluetoothHidDeviceAppSdpSettings(
                "Voice PC Control",
                "Persistent Keyboard, Mouse & Media Remote",
                "VoicePC",
                BluetoothHidDevice.SUBCLASS1_COMBO,
                HID_DESCRIPTOR,
            )
            try {
                hid.registerApp(sdp, null, null, ioExecutor, hidCallback)
            } catch (e: SecurityException) {
                emitState("Bluetooth permission denied: ${e.message}")
            }
        }

        override fun onServiceDisconnected(profile: Int) {
            if (profile != BluetoothProfile.HID_DEVICE) return
            isAppRegistered = false
            isConnected = false
            hidDevice = null
            emitState()
        }
    }

    private val hidCallback = object : BluetoothHidDevice.Callback() {
        override fun onAppStatusChanged(pluggedDevice: BluetoothDevice?, registered: Boolean) {
            isAppRegistered = registered
            if (registered && pluggedDevice != null) {
                hostDevice = pluggedDevice
                prefs.edit().putString(KEY_LAST_HOST, pluggedDevice.address).apply()
            } else if (registered && !userDisconnected) {
                tryAutoReconnect()
            }
            emitState()
        }

        override fun onConnectionStateChanged(device: BluetoothDevice, state: Int) {
            when (state) {
                BluetoothProfile.STATE_CONNECTED -> {
                    cancelAutoReconnect()
                    hostDevice = device
                    isConnected = true
                    userDisconnected = false
                    prefs.edit().putString(KEY_LAST_HOST, device.address).apply()
                    emitState()
                }
                BluetoothProfile.STATE_DISCONNECTED -> {
                    if (hostDevice?.address == device.address) {
                        isConnected = false
                        heldMouseButtons = 0
                    }
                    emitState()
                    if (!userDisconnected) {
                        scheduleAutoReconnect(2800L)
                    }
                }
                else -> emitState()
            }
        }
    }

    @SuppressLint("MissingPermission")
    private fun sendReport(reportId: Int, data: ByteArray): Boolean {
        val hid = hidDevice ?: return false
        val host = hostDevice ?: return false
        if (!isConnected || !hasPermissions()) return false
        return try {
            hid.sendReport(host, reportId, data)
        } catch (_: Exception) {
            false
        }
    }

    fun sendMouseMove(dx: Int, dy: Int, wheel: Int = 0) {
        ioExecutor.execute {
            var remX = dx
            var remY = dy
            var remW = wheel
            while (remX != 0 || remY != 0 || remW != 0) {
                val stepX = remX.coerceIn(-127, 127)
                val stepY = remY.coerceIn(-127, 127)
                val stepW = remW.coerceIn(-127, 127)
                val report = byteArrayOf(
                    heldMouseButtons.toByte(),
                    stepX.toByte(),
                    stepY.toByte(),
                    stepW.toByte(),
                )
                sendReport(REPORT_ID_MOUSE, report)
                remX -= stepX
                remY -= stepY
                remW -= stepW
                if (remX != 0 || remY != 0 || remW != 0) Thread.sleep(8)
            }
        }
    }

    fun sendMouseClick(buttonMask: Int, clicks: Int) {
        ioExecutor.execute {
            repeat(clicks.coerceIn(1, 2)) {
                sendReport(REPORT_ID_MOUSE, byteArrayOf((heldMouseButtons or buttonMask).toByte(), 0, 0, 0))
                Thread.sleep(24)
                sendReport(REPORT_ID_MOUSE, byteArrayOf(heldMouseButtons.toByte(), 0, 0, 0))
                Thread.sleep(40)
            }
        }
    }

    fun setMouseButtonDown(buttonMask: Int, down: Boolean) {
        heldMouseButtons = if (down) (heldMouseButtons or buttonMask) else (heldMouseButtons and buttonMask.inv())
        ioExecutor.execute {
            sendReport(REPORT_ID_MOUSE, byteArrayOf(heldMouseButtons.toByte(), 0, 0, 0))
        }
    }

    fun sendKey(modifier: Int, keyCode: Int) {
        ioExecutor.execute {
            sendKeySync(modifier, keyCode)
        }
    }

    private fun sendKeySync(modifier: Int, keyCode: Int) {
        val down = byteArrayOf(modifier.toByte(), 0, keyCode.toByte(), 0, 0, 0, 0, 0)
        val up = byteArrayOf(0, 0, 0, 0, 0, 0, 0, 0)
        sendReport(REPORT_ID_KEYBOARD, down)
        Thread.sleep(14)
        sendReport(REPORT_ID_KEYBOARD, up)
        Thread.sleep(12)
    }

    fun sendText(text: String, pressEnter: Boolean) {
        ioExecutor.execute {
            for (ch in text.take(1500)) {
                val mapped = charToHid(ch) ?: continue
                sendKeySync(mapped.first, mapped.second)
            }
            if (pressEnter) {
                sendKeySync(0, 0x28)
            }
        }
    }

    fun sendConsumerUsage(usage: Int, repeatCount: Int = 1) {
        ioExecutor.execute {
            val lo = (usage and 0xFF).toByte()
            val hi = ((usage shr 8) and 0xFF).toByte()
            val release = byteArrayOf(0, 0)
            repeat(repeatCount.coerceIn(1, 15)) {
                sendReport(REPORT_ID_CONSUMER, byteArrayOf(lo, hi))
                Thread.sleep(22)
                sendReport(REPORT_ID_CONSUMER, release)
                Thread.sleep(24)
            }
        }
    }

    fun windowsSearch(query: String, pressEnter: Boolean) {
        ioExecutor.execute {
            sendKeySync(0x08, 0)
            Thread.sleep(460)
            for (ch in query.take(200)) {
                val mapped = charToHid(ch) ?: continue
                sendKeySync(mapped.first, mapped.second)
            }
            if (pressEnter) {
                Thread.sleep(150)
                sendKeySync(0, 0x28)
            }
        }
    }

    /** Opens Windows Run (Win+R), types command/URL, presses Enter — unlocks URLs, web search & power actions over BT! */
    fun runCommand(command: String) {
        ioExecutor.execute {
            // Left GUI (0x08) + R (0x15)
            sendKeySync(0x08, 0x15)
            Thread.sleep(360)
            for (ch in command.take(350)) {
                val mapped = charToHid(ch) ?: continue
                sendKeySync(mapped.first, mapped.second)
            }
            Thread.sleep(120)
            sendKeySync(0, 0x28)
        }
    }

    private fun charToHid(ch: Char): Pair<Int, Int>? {
        val shift = 0x02
        return when (ch) {
            in 'a'..'z' -> 0 to (0x04 + (ch - 'a'))
            in 'A'..'Z' -> shift to (0x04 + (ch - 'A'))
            in '1'..'9' -> 0 to (0x1E + (ch - '1'))
            '0' -> 0 to 0x27
            ' ' -> 0 to 0x2C
            '\n' -> 0 to 0x28
            '\t' -> 0 to 0x2B
            '-' -> 0 to 0x2D
            '_' -> shift to 0x2D
            '=' -> 0 to 0x2E
            '+' -> shift to 0x2E
            '[' -> 0 to 0x2F
            '{' -> shift to 0x2F
            ']' -> 0 to 0x30
            '}' -> shift to 0x30
            '\\' -> 0 to 0x31
            '|' -> shift to 0x31
            ';' -> 0 to 0x33
            ':' -> shift to 0x33
            '\'' -> 0 to 0x34
            '"' -> shift to 0x34
            '`' -> 0 to 0x35
            '~' -> shift to 0x35
            ',' -> 0 to 0x36
            '<' -> shift to 0x36
            '.' -> 0 to 0x37
            '>' -> shift to 0x37
            '/' -> 0 to 0x38
            '?' -> shift to 0x38
            '!' -> shift to 0x1E
            '@' -> shift to 0x1F
            '#' -> shift to 0x20
            '$' -> shift to 0x21
            '%' -> shift to 0x22
            '^' -> shift to 0x23
            '&' -> shift to 0x24
            '*' -> shift to 0x25
            '(' -> shift to 0x26
            ')' -> shift to 0x27
            else -> null
        }
    }
}
