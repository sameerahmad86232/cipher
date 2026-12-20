package com.voicepc.voice_pc_control

import android.Manifest
import android.annotation.SuppressLint
import android.app.Activity
import android.bluetooth.BluetoothAdapter
import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothHidDevice
import android.bluetooth.BluetoothHidDeviceAppSdpSettings
import android.bluetooth.BluetoothManager
import android.bluetooth.BluetoothProfile
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Handler
import android.os.Looper
import androidx.core.app.ActivityCompat
import androidx.core.content.ContextCompat
import io.flutter.plugin.common.EventChannel
import java.util.concurrent.Executors

/**
 * Turns the Android phone into a standard USB/Bluetooth HID combo device:
 *  - Report ID 1: Keyboard (all letters, digits, symbols, Win/Ctrl/Alt/Shift, F1-F12, arrows)
 *  - Report ID 2: Mouse (relative dx/dy, left/right/middle buttons, scroll wheel)
 *  - Report ID 3: Consumer Control (volume, mute, play/pause, next/prev, brightness)
 *
 * Works with Windows 10/11 natively — ZERO software, scripts, or Python required on the laptop.
 */
class BluetoothHidController(
    private val activity: Activity,
) {
    private val mainHandler = Handler(Looper.getMainLooper())
    private val ioExecutor = Executors.newSingleThreadExecutor()

    private var hidDevice: BluetoothHidDevice? = null
    private var hostDevice: BluetoothDevice? = null
    private var isAppRegistered = false
    private var isConnected = false
    private var heldMouseButtons: Int = 0
    private var eventSink: EventChannel.EventSink? = null

    private val bluetoothManager: BluetoothManager? =
        activity.getSystemService(Context.BLUETOOTH_SERVICE) as? BluetoothManager
    private val bluetoothAdapter: BluetoothAdapter?
        get() = bluetoothManager?.adapter

    companion object {
        const val PERMISSION_REQ_CODE = 4401

        private const val REPORT_ID_KEYBOARD = 1
        private const val REPORT_ID_MOUSE = 2
        private const val REPORT_ID_CONSUMER = 3

        // Standard HID 1.11 combo descriptor: Keyboard (1) + Mouse (2) + Consumer Control (3)
        private val HID_DESCRIPTOR = byteArrayOf(
            // --- Keyboard (Report ID 1) ---
            0x05, 0x01,       // Usage Page (Generic Desktop)
            0x09, 0x06,       // Usage (Keyboard)
            0xA1.toByte(), 0x01, // Collection (Application)
            0x85.toByte(), REPORT_ID_KEYBOARD.toByte(),
            0x05, 0x07,       //   Usage Page (Keyboard/Keypad)
            0x19, 0xE0.toByte(), // Usage Minimum (Left Control)
            0x29, 0xE7.toByte(), // Usage Maximum (Right GUI)
            0x15, 0x00,       //   Logical Minimum (0)
            0x25, 0x01,       //   Logical Maximum (1)
            0x75, 0x01,       //   Report Size (1)
            0x95.toByte(), 0x08, // Report Count (8)
            0x81.toByte(), 0x02, // Input (Data, Var, Abs) - Modifier byte
            0x95.toByte(), 0x01, // Report Count (1)
            0x75, 0x08,       //   Report Size (8)
            0x81.toByte(), 0x01, // Input (Const) - Reserved byte
            0x95.toByte(), 0x06, // Report Count (6)
            0x75, 0x08,       //   Report Size (8)
            0x15, 0x00,       //   Logical Minimum (0)
            0x25, 0x65,       //   Logical Maximum (101)
            0x05, 0x07,       //   Usage Page (Keyboard/Keypad)
            0x19, 0x00,       //   Usage Minimum (0)
            0x29, 0x65,       //   Usage Maximum (101)
            0x81.toByte(), 0x00, // Input (Data, Array) - Keycodes
            0xC0.toByte(),    // End Collection

            // --- Mouse (Report ID 2) ---
            0x05, 0x01,       // Usage Page (Generic Desktop)
            0x09, 0x02,       // Usage (Mouse)
            0xA1.toByte(), 0x01, // Collection (Application)
            0x85.toByte(), REPORT_ID_MOUSE.toByte(),
            0x09, 0x01,       //   Usage (Pointer)
            0xA1.toByte(), 0x00, // Collection (Physical)
            0x05, 0x09,       //     Usage Page (Button)
            0x19, 0x01,       //     Usage Minimum (Button 1)
            0x29, 0x03,       //     Usage Maximum (Button 3)
            0x15, 0x00,       //     Logical Minimum (0)
            0x25, 0x01,       //     Logical Maximum (1)
            0x95.toByte(), 0x03, //   Report Count (3)
            0x75, 0x01,       //     Report Size (1)
            0x81.toByte(), 0x02, //   Input (Data, Var, Abs)
            0x95.toByte(), 0x01, //   Report Count (1)
            0x75, 0x05,       //     Report Size (5)
            0x81.toByte(), 0x01, //   Input (Const) - Padding
            0x05, 0x01,       //     Usage Page (Generic Desktop)
            0x09, 0x30,       //     Usage (X)
            0x09, 0x31,       //     Usage (Y)
            0x09, 0x38,       //     Usage (Wheel)
            0x15, 0x81.toByte(), //   Logical Minimum (-127)
            0x25, 0x7F,       //     Logical Maximum (127)
            0x75, 0x08,       //     Report Size (8)
            0x95.toByte(), 0x03, //   Report Count (3)
            0x81.toByte(), 0x06, //   Input (Data, Var, Rel)
            0xC0.toByte(),    //   End Collection
            0xC0.toByte(),    // End Collection

            // --- Consumer Control / Media & Volume (Report ID 3) ---
            0x05, 0x0C,       // Usage Page (Consumer)
            0x09, 0x01,       // Usage (Consumer Control)
            0xA1.toByte(), 0x01, // Collection (Application)
            0x85.toByte(), REPORT_ID_CONSUMER.toByte(),
            0x15, 0x00,       //   Logical Minimum (0)
            0x26, 0xFF.toByte(), 0x03, // Logical Maximum (0x03FF)
            0x19, 0x00,       //   Usage Minimum (0)
            0x2A, 0xFF.toByte(), 0x03, // Usage Maximum (0x03FF)
            0x75, 0x10,       //   Report Size (16)
            0x95.toByte(), 0x01, // Report Count (1)
            0x81.toByte(), 0x00, // Input (Data, Array, Abs)
            0xC0.toByte(),    // End Collection
        )
    }

    fun setEventSink(sink: EventChannel.EventSink?) {
        eventSink = sink
        emitState()
    }

    private fun emitState(error: String? = null) {
        val state = hashMapOf<String, Any?>(
            "supported" to (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P && bluetoothAdapter != null),
            "bluetoothEnabled" to (bluetoothAdapter?.isEnabled == true),
            "registered" to isAppRegistered,
            "connected" to isConnected,
            "hostName" to safeDeviceName(hostDevice),
            "hostAddress" to hostDevice?.address,
            "error" to error,
        )
        mainHandler.post { eventSink?.success(state) }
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
        val perms = requiredPermissions()
        return perms.all {
            ContextCompat.checkSelfPermission(activity, it) == PackageManager.PERMISSION_GRANTED
        }
    }

    fun requestPermissions() {
        val perms = requiredPermissions()
        if (perms.isNotEmpty() && !hasPermissions()) {
            ActivityCompat.requestPermissions(activity, perms, PERMISSION_REQ_CODE)
        } else {
            initHid()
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
            requestPermissions()
            return false
        }
        if (!adapter.isEnabled) {
            emitState("Turn on Bluetooth on your phone first")
            return false
        }
        if (hidDevice != null && isAppRegistered) {
            emitState()
            return true
        }
        return adapter.getProfileProxy(activity, serviceListener, BluetoothProfile.HID_DEVICE)
    }

    @SuppressLint("MissingPermission")
    fun makeDiscoverable() {
        if (!hasPermissions()) {
            requestPermissions()
            return
        }
        val intent = Intent(BluetoothAdapter.ACTION_REQUEST_DISCOVERABLE).apply {
            putExtra(BluetoothAdapter.EXTRA_DISCOVERABLE_DURATION, 180)
        }
        activity.startActivity(intent)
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
        val hid = hidDevice ?: run {
            initHid()
            return false
        }
        val adapter = bluetoothAdapter ?: return false
        if (!hasPermissions()) {
            requestPermissions()
            return false
        }
        val device = try {
            adapter.getRemoteDevice(address)
        } catch (_: IllegalArgumentException) {
            emitState("Invalid Bluetooth address")
            return false
        }
        return hid.connect(device)
    }

    @SuppressLint("MissingPermission")
    fun disconnect(): Boolean {
        val hid = hidDevice ?: return false
        val host = hostDevice ?: return false
        if (!hasPermissions()) return false
        return hid.disconnect(host)
    }

    private val serviceListener = object : BluetoothProfile.ServiceListener {
        @SuppressLint("MissingPermission")
        override fun onServiceConnected(profile: Int, proxy: BluetoothProfile) {
            if (profile != BluetoothProfile.HID_DEVICE) return
            val hid = proxy as BluetoothHidDevice
            hidDevice = hid
            val sdp = BluetoothHidDeviceAppSdpSettings(
                "Voice PC Control",
                "Voice Keyboard, Mouse & Media Controller",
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
            hostDevice = null
            hidDevice = null
            emitState()
        }
    }

    private val hidCallback = object : BluetoothHidDevice.Callback() {
        override fun onAppStatusChanged(pluggedDevice: BluetoothDevice?, registered: Boolean) {
            isAppRegistered = registered
            if (registered && pluggedDevice != null) {
                hostDevice = pluggedDevice
            }
            emitState()
        }

        override fun onConnectionStateChanged(device: BluetoothDevice, state: Int) {
            when (state) {
                BluetoothProfile.STATE_CONNECTED -> {
                    hostDevice = device
                    isConnected = true
                    emitState()
                }
                BluetoothProfile.STATE_DISCONNECTED -> {
                    if (hostDevice?.address == device.address) {
                        isConnected = false
                        heldMouseButtons = 0
                    }
                    emitState()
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
                if (remX != 0 || remY != 0 || remW != 0) Thread.sleep(10)
            }
        }
    }

    fun sendMouseClick(buttonMask: Int, clicks: Int) {
        ioExecutor.execute {
            repeat(clicks.coerceIn(1, 2)) {
                sendReport(REPORT_ID_MOUSE, byteArrayOf((heldMouseButtons or buttonMask).toByte(), 0, 0, 0))
                Thread.sleep(28)
                sendReport(REPORT_ID_MOUSE, byteArrayOf(heldMouseButtons.toByte(), 0, 0, 0))
                Thread.sleep(45)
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
        Thread.sleep(18)
        sendReport(REPORT_ID_KEYBOARD, up)
        Thread.sleep(16)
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
                Thread.sleep(24)
                sendReport(REPORT_ID_CONSUMER, release)
                Thread.sleep(28)
            }
        }
    }

    fun windowsSearch(query: String, pressEnter: Boolean) {
        ioExecutor.execute {
            // Left GUI (Win key) = modifier 0x08
            sendKeySync(0x08, 0)
            Thread.sleep(480)
            for (ch in query.take(200)) {
                val mapped = charToHid(ch) ?: continue
                sendKeySync(mapped.first, mapped.second)
            }
            if (pressEnter) {
                Thread.sleep(160)
                sendKeySync(0, 0x28)
            }
        }
    }

    fun release() {
        try {
            if (hasPermissions()) {
                hidDevice?.unregisterApp()
            }
            bluetoothAdapter?.closeProfileProxy(BluetoothProfile.HID_DEVICE, hidDevice)
        } catch (_: Exception) {
        }
        ioExecutor.shutdownNow()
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
