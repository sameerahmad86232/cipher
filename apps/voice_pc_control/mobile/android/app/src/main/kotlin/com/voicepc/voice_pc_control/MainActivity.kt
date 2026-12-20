package com.voicepc.voice_pc_control

import android.Manifest
import android.annotation.SuppressLint
import android.bluetooth.BluetoothAdapter
import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import android.net.Uri
import android.os.Build
import android.os.PowerManager
import android.provider.Settings
import android.view.KeyEvent
import androidx.core.app.ActivityCompat
import androidx.core.content.ContextCompat
import androidx.core.content.FileProvider
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.EventChannel
import io.flutter.plugin.common.MethodChannel
import java.io.File
import kotlin.math.abs

class MainActivity : FlutterActivity(), SensorEventListener {
    private val hidController: BluetoothHidController
        get() = HidForegroundService.getController(applicationContext)

    private var sensorManager: SensorManager? = null
    private var gyroSensor: Sensor? = null
    private var gyroEnabled = false
    private var gyroSensitivity = 22.0f
    private var gyroAccumX = 0f
    private var gyroAccumY = 0f
    private var lastGyroSendMs = 0L

    private var volumeKeysControlPc = false

    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        sensorManager = getSystemService(Context.SENSOR_SERVICE) as? SensorManager
        gyroSensor = sensorManager?.getDefaultSensor(Sensor.TYPE_GYROSCOPE)

        EventChannel(flutterEngine.dartExecutor.binaryMessenger, "com.voicepc.voice_pc_control/hid_events")
            .setStreamHandler(object : EventChannel.StreamHandler {
                override fun onListen(arguments: Any?, events: EventChannel.EventSink?) {
                    hidController.setEventSink(events)
                }

                override fun onCancel(arguments: Any?) {
                    hidController.setEventSink(null)
                }
            })

        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, "com.voicepc.voice_pc_control/hid")
            .setMethodCallHandler { call, result ->
                when (call.method) {
                    "init" -> {
                        if (!hidController.hasPermissions()) {
                            requestAllRuntimePermissions()
                            result.success(false)
                        } else {
                            HidForegroundService.ensureRunning(this)
                            result.success(hidController.initHid())
                        }
                    }
                    "requestPermissions" -> {
                        requestAllRuntimePermissions()
                        result.success(true)
                    }
                    "isBatteryOptimized" -> {
                        val pm = getSystemService(Context.POWER_SERVICE) as? PowerManager
                        val ignoring = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M && pm != null) {
                            pm.isIgnoringBatteryOptimizations(packageName)
                        } else {
                            true
                        }
                        result.success(!ignoring)
                    }
                    "requestIgnoreBattery" -> {
                        requestIgnoreBatteryOptimizations()
                        result.success(true)
                    }
                    "setGyroEnabled" -> {
                        val enabled = call.argument<Boolean>("enabled") ?: false
                        val sens = call.argument<Double>("sensitivity")?.toFloat() ?: 22.0f
                        gyroSensitivity = sens.coerceIn(6.0f, 55.0f)
                        val ok = toggleGyro(enabled)
                        result.success(ok)
                    }
                    "setGyroSensitivity" -> {
                        val sens = call.argument<Double>("sensitivity")?.toFloat() ?: 22.0f
                        gyroSensitivity = sens.coerceIn(6.0f, 55.0f)
                        result.success(true)
                    }
                    "hasGyro" -> result.success(gyroSensor != null)
                    "setVolumeKeysControlPc" -> {
                        volumeKeysControlPc = call.argument<Boolean>("enabled") ?: false
                        result.success(true)
                    }
                    "makeDiscoverable" -> {
                        if (!hidController.hasPermissions()) {
                            requestAllRuntimePermissions()
                        } else {
                            HidForegroundService.ensureRunning(this)
                            hidController.initHid()
                            val intent = Intent(BluetoothAdapter.ACTION_REQUEST_DISCOVERABLE).apply {
                                putExtra(BluetoothAdapter.EXTRA_DISCOVERABLE_DURATION, 180)
                            }
                            startActivity(intent)
                        }
                        result.success(true)
                    }
                    "getBondedDevices" -> result.success(hidController.getBondedDevices())
                    "connect" -> {
                        HidForegroundService.ensureRunning(this)
                        val address = call.argument<String>("address") ?: ""
                        result.success(hidController.connectTo(address))
                    }
                    "disconnect" -> result.success(hidController.disconnect(userInitiated = true))
                    "mouseMove" -> {
                        val dx = call.argument<Int>("dx") ?: 0
                        val dy = call.argument<Int>("dy") ?: 0
                        val wheel = call.argument<Int>("wheel") ?: 0
                        hidController.sendMouseMove(dx, dy, wheel)
                        result.success(true)
                    }
                    "mouseClick" -> {
                        val button = call.argument<Int>("button") ?: 1
                        val clicks = call.argument<Int>("clicks") ?: 1
                        hidController.sendMouseClick(button, clicks)
                        result.success(true)
                    }
                    "mouseButton" -> {
                        val button = call.argument<Int>("button") ?: 1
                        val down = call.argument<Boolean>("down") ?: false
                        hidController.setMouseButtonDown(button, down)
                        result.success(true)
                    }
                    "sendKey" -> {
                        val modifier = call.argument<Int>("modifier") ?: 0
                        val keyCode = call.argument<Int>("keyCode") ?: 0
                        hidController.sendKey(modifier, keyCode)
                        result.success(true)
                    }
                    "sendText" -> {
                        val text = call.argument<String>("text") ?: ""
                        val pressEnter = call.argument<Boolean>("pressEnter") ?: false
                        hidController.sendText(text, pressEnter)
                        result.success(true)
                    }
                    "sendConsumer" -> {
                        val usage = call.argument<Int>("usage") ?: 0
                        val repeat = call.argument<Int>("repeat") ?: 1
                        hidController.sendConsumerUsage(usage, repeat)
                        result.success(true)
                    }
                    "windowsSearch" -> {
                        val query = call.argument<String>("query") ?: ""
                        val pressEnter = call.argument<Boolean>("pressEnter") ?: true
                        hidController.windowsSearch(query, pressEnter)
                        result.success(true)
                    }
                    "runCommand" -> {
                        val command = call.argument<String>("command") ?: ""
                        hidController.runCommand(command)
                        result.success(true)
                    }
                    "shareViaBluetooth" -> {
                        val path = call.argument<String>("path") ?: ""
                        val mime = call.argument<String>("mimeType") ?: "*/*"
                        val file = File(path)
                        if (!file.exists()) {
                            result.success(false)
                            return@setMethodCallHandler
                        }
                        try {
                            val uri = FileProvider.getUriForFile(
                                this,
                                "$packageName.fileprovider",
                                file,
                            )
                            val btIntent = Intent(Intent.ACTION_SEND).apply {
                                type = mime
                                putExtra(Intent.EXTRA_STREAM, uri)
                                addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                                setPackage("com.android.bluetooth")
                            }
                            try {
                                startActivity(btIntent)
                            } catch (_: ActivityNotFoundException) {
                                val fallback = Intent(Intent.ACTION_SEND).apply {
                                    type = mime
                                    putExtra(Intent.EXTRA_STREAM, uri)
                                    addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                                }
                                startActivity(Intent.createChooser(fallback, "Send file to PC"))
                            }
                            result.success(true)
                        } catch (e: Exception) {
                            result.error("BT_SHARE_ERR", e.message, null)
                        }
                    }
                    else -> result.notImplemented()
                }
            }
    }

    // --- Native Gyroscope Air-Mouse ---

    private fun toggleGyro(enable: Boolean): Boolean {
        if (!enable) {
            if (gyroEnabled) {
                sensorManager?.unregisterListener(this)
                gyroEnabled = false
                gyroAccumX = 0f
                gyroAccumY = 0f
            }
            return true
        }
        val sensor = gyroSensor ?: return false
        if (!gyroEnabled) {
            gyroAccumX = 0f
            gyroAccumY = 0f
            sensorManager?.registerListener(this, sensor, SensorManager.SENSOR_DELAY_GAME)
            gyroEnabled = true
        }
        return true
    }

    override fun onSensorChanged(event: SensorEvent?) {
        if (!gyroEnabled || event?.sensor?.type != Sensor.TYPE_GYROSCOPE) return
        if (!hidController.isDeviceConnected()) return

        // Yaw (z) moves cursor left/right; Pitch (x) moves cursor up/down
        val wx = event.values[0]
        val wz = event.values[2]
        val deadzone = 0.045f
        val effX = if (abs(wz) > deadzone) -wz else 0f
        val effY = if (abs(wx) > deadzone) -wx else 0f

        gyroAccumX += effX * gyroSensitivity
        gyroAccumY += effY * gyroSensitivity

        val now = System.currentTimeMillis()
        if (now - lastGyroSendMs >= 18L) {
            val dx = gyroAccumX.toInt().coerceIn(-80, 80)
            val dy = gyroAccumY.toInt().coerceIn(-80, 80)
            if (dx != 0 || dy != 0) {
                hidController.sendMouseMove(dx, dy, 0)
                gyroAccumX -= dx
                gyroAccumY -= dy
                lastGyroSendMs = now
            }
        }
    }

    override fun onAccuracyChanged(sensor: Sensor?, accuracy: Int) {}

    // --- Hardware Volume Keys → PC Volume ---

    override fun onKeyDown(keyCode: Int, event: KeyEvent?): Boolean {
        if (volumeKeysControlPc && hidController.isDeviceConnected()) {
            when (keyCode) {
                KeyEvent.KEYCODE_VOLUME_UP -> {
                    hidController.sendConsumerUsage(0x00E9, 2)
                    return true
                }
                KeyEvent.KEYCODE_VOLUME_DOWN -> {
                    hidController.sendConsumerUsage(0x00EA, 2)
                    return true
                }
            }
        }
        return super.onKeyDown(keyCode, event)
    }

    // --- Battery Optimization Whitelist ---

    @SuppressLint("BatteryLife")
    private fun requestIgnoreBatteryOptimizations() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) {
            try {
                val intent = Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS).apply {
                    data = Uri.parse("package:$packageName")
                }
                startActivity(intent)
            } catch (_: Exception) {
                try {
                    startActivity(Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS))
                } catch (_: Exception) {
                }
            }
        }
    }

    private fun requestAllRuntimePermissions() {
        val needed = mutableListOf<String>()
        needed.addAll(hidController.requiredPermissions())
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            needed.add(Manifest.permission.POST_NOTIFICATIONS)
        }
        val missing = needed.filter {
            ContextCompat.checkSelfPermission(this, it) != PackageManager.PERMISSION_GRANTED
        }
        if (missing.isNotEmpty()) {
            ActivityCompat.requestPermissions(this, missing.toTypedArray(), BluetoothHidController.PERMISSION_REQ_CODE)
        } else {
            HidForegroundService.ensureRunning(this)
            hidController.initHid()
        }
    }

    override fun onRequestPermissionsResult(
        requestCode: Int,
        permissions: Array<out String>,
        grantResults: IntArray,
    ) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        if (requestCode == BluetoothHidController.PERMISSION_REQ_CODE && hidController.hasPermissions()) {
            HidForegroundService.ensureRunning(this)
            hidController.initHid()
        }
    }

    override fun onPause() {
        // Stop gyro while app is in background to save battery; Bluetooth link stays alive!
        if (gyroEnabled) {
            sensorManager?.unregisterListener(this)
        }
        super.onPause()
    }

    override fun onResume() {
        super.onResume()
        val sensor = gyroSensor
        if (gyroEnabled && sensor != null) {
            sensorManager?.registerListener(this, sensor, SensorManager.SENSOR_DELAY_GAME)
        }
    }

    override fun onDestroy() {
        sensorManager?.unregisterListener(this)
        hidController.setEventSink(null)
        super.onDestroy()
    }
}
