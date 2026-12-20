package com.voicepc.voice_pc_control

import android.content.ActivityNotFoundException
import android.content.Intent
import android.content.pm.PackageManager
import androidx.core.content.FileProvider
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.EventChannel
import io.flutter.plugin.common.MethodChannel
import java.io.File

class MainActivity : FlutterActivity() {
    private lateinit var hidController: BluetoothHidController

    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        hidController = BluetoothHidController(this)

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
                    "init" -> result.success(hidController.initHid())
                    "requestPermissions" -> {
                        hidController.requestPermissions()
                        result.success(true)
                    }
                    "makeDiscoverable" -> {
                        hidController.makeDiscoverable()
                        result.success(true)
                    }
                    "getBondedDevices" -> result.success(hidController.getBondedDevices())
                    "connect" -> {
                        val address = call.argument<String>("address") ?: ""
                        result.success(hidController.connectTo(address))
                    }
                    "disconnect" -> result.success(hidController.disconnect())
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

    override fun onRequestPermissionsResult(
        requestCode: Int,
        permissions: Array<out String>,
        grantResults: IntArray,
    ) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        if (requestCode == BluetoothHidController.PERMISSION_REQ_CODE &&
            grantResults.all { it == PackageManager.PERMISSION_GRANTED }
        ) {
            hidController.initHid()
        }
    }

    override fun onDestroy() {
        if (::hidController.isInitialized) {
            hidController.release()
        }
        super.onDestroy()
    }
}
