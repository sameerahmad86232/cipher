import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';

import 'local_voice_parser.dart';

class BondedBtDevice {
  const BondedBtDevice({required this.name, required this.address});
  final String name;
  final String address;
}

/// Zero-install Windows controller using Android's native Bluetooth HID profile.
/// The laptop sees your phone as a standard wireless Keyboard + Mouse + Media Remote.
class BluetoothHidService extends ChangeNotifier {
  static const _method = MethodChannel('com.voicepc.voice_pc_control/hid');
  static const _events = EventChannel('com.voicepc.voice_pc_control/hid_events');

  bool supported = true;
  bool bluetoothEnabled = false;
  bool registered = false;
  bool connected = false;
  String? hostName;
  String? hostAddress;
  String? lastError;
  List<BondedBtDevice> bondedDevices = const [];

  StreamSubscription<dynamic>? _sub;

  void startListening() {
    _sub ??= _events.receiveBroadcastStream().listen((raw) {
      if (raw is Map) {
        supported = raw['supported'] == true;
        bluetoothEnabled = raw['bluetoothEnabled'] == true;
        registered = raw['registered'] == true;
        connected = raw['connected'] == true;
        hostName = raw['hostName']?.toString();
        hostAddress = raw['hostAddress']?.toString();
        lastError = raw['error']?.toString();
        notifyListeners();
      }
    }, onError: (_) {});
  }

  Future<bool> init() async {
    startListening();
    try {
      final ok = await _method.invokeMethod<bool>('init') ?? false;
      await refreshBondedDevices();
      return ok;
    } catch (e) {
      lastError = e.toString();
      notifyListeners();
      return false;
    }
  }

  Future<void> makeDiscoverable() async {
    try {
      await init();
      await _method.invokeMethod('makeDiscoverable');
    } catch (e) {
      lastError = e.toString();
      notifyListeners();
    }
  }

  Future<void> refreshBondedDevices() async {
    try {
      final raw = await _method.invokeMethod<List<dynamic>>('getBondedDevices') ?? const [];
      bondedDevices = raw
          .whereType<Map<dynamic, dynamic>>()
          .map((m) => BondedBtDevice(
                name: m['name']?.toString() ?? 'Unknown PC',
                address: m['address']?.toString() ?? '',
              ))
          .where((d) => d.address.isNotEmpty)
          .toList();
      notifyListeners();
    } catch (_) {}
  }

  Future<bool> connect(String address) async {
    try {
      return await _method.invokeMethod<bool>('connect', {'address': address}) ?? false;
    } catch (_) {
      return false;
    }
  }

  Future<void> disconnect() async {
    try {
      await _method.invokeMethod('disconnect');
    } catch (_) {}
  }

  Future<bool> shareViaBluetooth({
    required String path,
    String mimeType = '*/*',
  }) async {
    try {
      return await _method.invokeMethod<bool>('shareViaBluetooth', {
            'path': path,
            'mimeType': mimeType,
          }) ??
          false;
    } catch (e) {
      lastError = e.toString();
      notifyListeners();
      return false;
    }
  }

  bool gyroEnabled = false;
  bool hasGyroSensor = true;
  double gyroSensitivity = 22.0;
  bool volumeKeysControlPc = false;
  bool isBatteryOptimized = false;

  Future<void> checkSystemCapabilities() async {
    try {
      hasGyroSensor = await _method.invokeMethod<bool>('hasGyro') ?? false;
      isBatteryOptimized = await _method.invokeMethod<bool>('isBatteryOptimized') ?? false;
      notifyListeners();
    } catch (_) {}
  }

  Future<bool> setGyroEnabled(bool enabled) async {
    try {
      final ok = await _method.invokeMethod<bool>('setGyroEnabled', {
            'enabled': enabled,
            'sensitivity': gyroSensitivity,
          }) ??
          false;
      gyroEnabled = enabled && ok;
      notifyListeners();
      return gyroEnabled;
    } catch (_) {
      gyroEnabled = false;
      notifyListeners();
      return false;
    }
  }

  Future<void> setGyroSensitivity(double value) async {
    gyroSensitivity = value.clamp(6.0, 55.0);
    notifyListeners();
    try {
      await _method.invokeMethod('setGyroSensitivity', {'sensitivity': gyroSensitivity});
    } catch (_) {}
  }

  Future<void> setVolumeKeysControlPc(bool enabled) async {
    volumeKeysControlPc = enabled;
    notifyListeners();
    try {
      await _method.invokeMethod('setVolumeKeysControlPc', {'enabled': enabled});
    } catch (_) {}
  }

  Future<void> requestIgnoreBatteryOptimizations() async {
    try {
      await _method.invokeMethod('requestIgnoreBattery');
      await Future<void>.delayed(const Duration(milliseconds: 600));
      await checkSystemCapabilities();
    } catch (_) {}
  }

  Future<void> mouseMove(int dx, int dy, {int wheel = 0}) async {
    await _method.invokeMethod('mouseMove', {'dx': dx, 'dy': dy, 'wheel': wheel});
  }

  Future<void> mouseClick({String button = 'left', int clicks = 1}) async {
    final mask = button == 'right' ? 2 : (button == 'middle' ? 4 : 1);
    await _method.invokeMethod('mouseClick', {'button': mask, 'clicks': clicks});
  }

  Future<void> mouseButton({String button = 'left', required bool down}) async {
    final mask = button == 'right' ? 2 : (button == 'middle' ? 4 : 1);
    await _method.invokeMethod('mouseButton', {'button': mask, 'down': down});
  }

  Future<void> typeText(String text, {bool pressEnter = false}) async {
    await _method.invokeMethod('sendText', {'text': text, 'pressEnter': pressEnter});
  }

  Future<void> windowsSearch(String query, {bool pressEnter = true}) async {
    await _method.invokeMethod('windowsSearch', {'query': query, 'pressEnter': pressEnter});
  }

  Future<void> runCommand(String command) async {
    await _method.invokeMethod('runCommand', {'command': command});
  }

  Future<void> sendConsumer(int usage, {int repeat = 1}) async {
    await _method.invokeMethod('sendConsumer', {'usage': usage, 'repeat': repeat});
  }

  Future<void> sendHotkey(List<String> keys) async {
    var mod = 0;
    var keyCode = 0;
    for (final raw in keys) {
      final k = raw.toLowerCase();
      if (k == 'ctrl' || k == 'control') {
        mod |= 0x01;
      } else if (k == 'shift') {
        mod |= 0x02;
      } else if (k == 'alt') {
        mod |= 0x04;
      } else if (k == 'win' || k == 'windows' || k == 'meta') {
        mod |= 0x08;
      } else {
        keyCode = _keyNameToHid(k);
      }
    }
    await _method.invokeMethod('sendKey', {'modifier': mod, 'keyCode': keyCode});
  }

  Future<bool> executeAction(String action, Map<String, dynamic> params) async {
    if (!connected) return false;
    switch (action) {
      case 'move_cursor_rel':
        await mouseMove((params['dx'] as num?)?.round() ?? 0, (params['dy'] as num?)?.round() ?? 0);
        return true;
      case 'click':
        await mouseClick(
          button: params['button']?.toString() ?? 'left',
          clicks: (params['clicks'] as num?)?.round() ?? 1,
        );
        return true;
      case 'mouse_down':
        await mouseButton(button: params['button']?.toString() ?? 'left', down: true);
        return true;
      case 'mouse_up':
        await mouseButton(button: params['button']?.toString() ?? 'left', down: false);
        return true;
      case 'scroll':
        final dir = params['direction']?.toString() ?? 'down';
        final amt = ((params['amount'] as num?)?.round() ?? 5).clamp(1, 20);
        await mouseMove(0, 0, wheel: dir == 'up' ? amt : -amt);
        return true;
      case 'type_text':
        await typeText(params['text']?.toString() ?? '', pressEnter: params['press_enter'] == true);
        return true;
      case 'windows_search':
        await windowsSearch(params['query']?.toString() ?? '', pressEnter: params['press_enter'] != false);
        return true;
      case 'open_app':
        final name = params['name']?.toString().trim() ?? '';
        if (name.isEmpty) return false;
        if (name.startsWith('ms-settings:') || name.startsWith('shell:')) {
          await runCommand(name);
        } else {
          await windowsSearch(name, pressEnter: true);
        }
        return true;
      case 'open_url':
        var url = params['url']?.toString().trim() ?? '';
        if (url.isEmpty) return false;
        if (!url.startsWith('http://') && !url.startsWith('https://')) {
          url = 'https://$url';
        }
        await runCommand(url);
        return true;
      case 'web_search':
        final query = Uri.encodeQueryComponent(params['query']?.toString().trim() ?? '');
        final engine = (params['engine']?.toString() ?? 'google').toLowerCase();
        final url = engine == 'youtube'
            ? 'https://www.youtube.com/results?search_query=$query'
            : 'https://www.google.com/search?q=$query';
        await runCommand(url);
        return true;
      case 'open_drop_folder':
        await runCommand('shell:Downloads');
        return true;
      case 'screenshot':
        // Triggers Windows Snipping Tool (Win+Shift+S) directly on PC even over Bluetooth!
        await sendHotkey(['win', 'shift', 's']);
        return true;
      case 'press_key':
        await sendHotkey([params['key']?.toString() ?? 'enter']);
        return true;
      case 'hotkey':
        final keys = (params['keys'] as List?)?.map((e) => e.toString()).toList() ?? const [];
        await sendHotkey(keys);
        return true;
      case 'volume_change':
        final delta = (params['delta'] as num?)?.round() ?? 10;
        await sendConsumer(delta >= 0 ? 0x00E9 : 0x00EA, repeat: (delta.abs() ~/ 2).clamp(1, 8));
        return true;
      case 'volume_mute':
        await sendConsumer(0x00E2);
        return true;
      case 'media_control':
        final cmd = params['command']?.toString() ?? 'play_pause';
        final usage = switch (cmd) {
          'next' => 0x00B5,
          'prev' => 0x00B6,
          'stop' => 0x00B7,
          _ => 0x00CD,
        };
        await sendConsumer(usage);
        return true;
      case 'brightness_change':
        final delta = (params['delta'] as num?)?.round() ?? 10;
        await sendConsumer(delta >= 0 ? 0x006F : 0x0070, repeat: 2);
        return true;
      case 'power_action':
        final mode = (params['mode']?.toString() ?? '').toLowerCase();
        if (mode == 'lock') {
          await sendHotkey(['win', 'l']);
          return true;
        }
        if (mode == 'sleep') {
          await runCommand('rundll32.exe powrprof.dll,SetSuspendState 0,1,0');
          return true;
        }
        if (mode == 'restart') {
          await runCommand('shutdown /r /t 3');
          return true;
        }
        if (mode == 'shutdown') {
          await runCommand('shutdown /s /t 3');
          return true;
        }
        return false;
      default:
        return false;
    }
  }

  Future<List<String>> executeVoiceUtterance(String text, {int stepSize = 120}) async {
    final actions = LocalVoiceParser.parse(text, stepSize: stepSize);
    if (actions.isEmpty) {
      return ['No matching offline command for "$text"'];
    }
    final labels = <String>[];
    for (final act in actions) {
      final ok = await executeAction(act.action, act.params);
      labels.add(ok ? act.label : 'Unsupported in Direct mode: ${act.label}');
    }
    return labels;
  }

  int _keyNameToHid(String k) {
    if (k.length == 1) {
      final code = k.codeUnitAt(0);
      if (code >= 97 && code <= 122) return 0x04 + (code - 97);
      if (code >= 49 && code <= 57) return 0x1E + (code - 49);
      if (k == '0') return 0x27;
      if (k == '-') return 0x2D;
      if (k == '=') return 0x2E;
      if (k == '+') return 0x2E;
    }
    return switch (k) {
      'enter' || 'return' => 0x28,
      'esc' || 'escape' => 0x29,
      'backspace' => 0x2A,
      'tab' => 0x2B,
      'space' => 0x2C,
      'capslock' => 0x39,
      'f1' => 0x3A,
      'f2' => 0x3B,
      'f3' => 0x3C,
      'f4' => 0x3D,
      'f5' => 0x3E,
      'f6' => 0x3F,
      'f7' => 0x40,
      'f8' => 0x41,
      'f9' => 0x42,
      'f10' => 0x43,
      'f11' => 0x44,
      'f12' => 0x45,
      'printscreen' => 0x46,
      'home' => 0x4A,
      'pageup' => 0x4B,
      'delete' => 0x4C,
      'end' => 0x4D,
      'pagedown' => 0x4E,
      'right' => 0x4F,
      'left' => 0x50,
      'down' => 0x51,
      'up' => 0x52,
      _ => 0,
    };
  }

  @override
  void dispose() {
    _sub?.cancel();
    super.dispose();
  }
}
