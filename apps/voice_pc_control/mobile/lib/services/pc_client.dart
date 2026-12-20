import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:http/http.dart' as http;
import 'package:web_socket_channel/web_socket_channel.dart';

import '../models/agent_models.dart';
import 'bluetooth_hid_service.dart';
import 'local_voice_parser.dart';
import 'ollama_service.dart';
import 'storage_service.dart';

/// Authenticated HTTP pairing + WebSocket control client for the Windows agent,
/// with automatic zero-install fallback to native Android Bluetooth HID mode.
class PcClient extends ChangeNotifier {
  PcClient({this.hid}) {
    hid?.addListener(_onHidChanged);
  }

  final BluetoothHidService? hid;

  ConnectionStatus status = ConnectionStatus.disconnected;
  SavedLaptop? laptop;
  String aiMode = 'auto';
  List<String> availableProviders = const ['offline'];
  int stepPx = 120;
  bool isBusy = false;
  ScreenSnapshot? screenSnapshot;
  ConfirmationRequest? pendingConfirmation;
  final List<ActionLogEntry> logs = [];

  WebSocketChannel? _channel;
  StreamSubscription<dynamic>? _sub;

  bool get isWifiConnected => status == ConnectionStatus.connected;
  bool get isBtConnected => hid?.connected == true;
  bool get isAnyConnected => isWifiConnected || isBtConnected;

  String get activeDeviceName {
    if (isWifiConnected) return laptop?.name ?? 'Laptop';
    if (isBtConnected) return hid?.hostName ?? 'Bluetooth PC';
    return 'Not connected';
  }

  String get activeTransportLabel {
    if (isWifiConnected) return 'Wi-Fi Pro • AI: ${aiMode.toUpperCase()}';
    if (isBtConnected) return 'Direct Bluetooth (Zero PC Install)';
    return 'Tap to connect (No PC install needed!)';
  }

  void _onHidChanged() {
    notifyListeners();
  }

  void _addLog(String message, {String tier = 'app', LogLevel level = LogLevel.info}) {
    logs.insert(0, ActionLogEntry(message: message, tier: tier, level: level));
    if (logs.length > 60) {
      logs.removeRange(60, logs.length);
    }
    notifyListeners();
  }

  Future<SavedLaptop> pairWithPin({
    required String ip,
    required int port,
    required String pin,
  }) async {
    final uri = Uri.parse('http://$ip:$port/pair');
    final resp = await http
        .post(
          uri,
          headers: {'Content-Type': 'application/json'},
          body: jsonEncode({'pin': pin.trim()}),
        )
        .timeout(const Duration(seconds: 6));

    if (resp.statusCode != 200) {
      String detail = 'Pairing failed (${resp.statusCode})';
      try {
        final data = jsonDecode(resp.body);
        if (data is Map && data['detail'] != null) {
          detail = data['detail'].toString();
        }
      } catch (_) {}
      throw Exception(detail);
    }

    final body = jsonDecode(resp.body) as Map<String, dynamic>;
    final token = body['token']?.toString() ?? '';
    final name = body['name']?.toString() ?? 'Windows PC';
    if (token.isEmpty) {
      throw Exception('Agent did not return a pairing token');
    }
    return SavedLaptop(name: name, ip: ip.trim(), port: port, token: token);
  }

  Future<void> connect(SavedLaptop target) async {
    await disconnect(silent: true);
    laptop = target;
    status = ConnectionStatus.connecting;
    notifyListeners();

    final wsUri = Uri(
      scheme: 'ws',
      host: target.ip,
      port: target.port,
      path: '/ws',
      queryParameters: {'token': target.token},
    );

    try {
      final channel = WebSocketChannel.connect(wsUri);
      await channel.ready.timeout(const Duration(seconds: 6));
      _channel = channel;
      status = ConnectionStatus.connected;
      _addLog('Connected to ${target.name} (${target.ip})', tier: 'link', level: LogLevel.ok);

      _sub = channel.stream.listen(
        _handleMessage,
        onError: (Object err) {
          _addLog('Connection error: $err', tier: 'link', level: LogLevel.error);
          disconnect(silent: true);
        },
        onDone: () {
          if (status != ConnectionStatus.disconnected) {
            _addLog('Disconnected from laptop', tier: 'link', level: LogLevel.warn);
            disconnect(silent: true);
          }
        },
      );
      notifyListeners();
    } catch (err) {
      status = ConnectionStatus.disconnected;
      _addLog('Could not connect: $err', tier: 'link', level: LogLevel.error);
      notifyListeners();
      rethrow;
    }
  }

  Future<void> disconnect({bool silent = false}) async {
    await _sub?.cancel();
    _sub = null;
    try {
      await _channel?.sink.close();
    } catch (_) {}
    _channel = null;
    status = ConnectionStatus.disconnected;
    isBusy = false;
    pendingConfirmation = null;
    if (!silent) {
      _addLog('Disconnected', tier: 'link', level: LogLevel.info);
    }
    notifyListeners();
  }

  void _handleMessage(dynamic raw) {
    try {
      final map = jsonDecode(raw.toString()) as Map<String, dynamic>;
      final type = map['type']?.toString() ?? '';

      switch (type) {
        case 'welcome':
          aiMode = map['ai_mode']?.toString() ?? aiMode;
          stepPx = int.tryParse(map['step_px']?.toString() ?? '') ?? stepPx;
          final providers = map['available_providers'];
          if (providers is List) {
            availableProviders = providers.map((e) => e.toString()).toList();
          }
          notifyListeners();
          break;
        case 'config':
          aiMode = map['ai_mode']?.toString() ?? aiMode;
          stepPx = int.tryParse(map['step_px']?.toString() ?? '') ?? stepPx;
          _addLog('Updated AI mode: $aiMode, step: ${stepPx}px', tier: 'cfg');
          break;
        case 'status':
          isBusy = true;
          _addLog(
            map['message']?.toString() ?? 'Working...',
            tier: map['tier']?.toString() ?? 'ai',
          );
          break;
        case 'result':
          final ok = map['ok'] == true;
          _addLog(
            map['message']?.toString() ?? '',
            tier: map['tier']?.toString() ?? 'ok',
            level: ok ? LogLevel.ok : LogLevel.error,
          );
          break;
        case 'screenshot':
          final b64 = map['image_jpeg_b64']?.toString() ?? '';
          if (b64.isNotEmpty) {
            screenSnapshot = ScreenSnapshot(
              bytes: base64Decode(b64),
              width: int.tryParse(map['width']?.toString() ?? '') ?? 1920,
              height: int.tryParse(map['height']?.toString() ?? '') ?? 1080,
              hasGrid: map['grid'] == true,
            );
            notifyListeners();
          }
          break;
        case 'needs_confirmation':
          isBusy = false;
          pendingConfirmation = ConfirmationRequest(
            confirmId: map['confirm_id']?.toString() ?? '',
            action: map['action']?.toString() ?? '',
            prompt: map['prompt']?.toString() ?? 'Confirm this action?',
          );
          _addLog('Awaiting confirmation: ${pendingConfirmation!.action}', tier: 'safe', level: LogLevel.warn);
          break;
        case 'stopped':
          isBusy = false;
          _addLog(map['message']?.toString() ?? 'Stopped', tier: 'stop', level: LogLevel.warn);
          break;
        case 'done':
          isBusy = false;
          _addLog(
            map['message']?.toString() ?? 'Done',
            tier: map['tier']?.toString() ?? 'done',
            level: LogLevel.ok,
          );
          break;
        case 'error':
          isBusy = false;
          _addLog(
            map['message']?.toString() ?? 'Unknown error',
            tier: 'err',
            level: LogLevel.error,
          );
          break;
        default:
          break;
      }
    } catch (_) {
      // Ignore malformed server payload.
    }
  }

  void _send(Map<String, dynamic> payload) {
    final ch = _channel;
    if (ch == null || status != ConnectionStatus.connected) {
      _addLog('Not connected to laptop', tier: 'link', level: LogLevel.warn);
      return;
    }
    ch.sink.add(jsonEncode(payload));
  }

  final OllamaService _ollama = OllamaService();
  OllamaConfig ollamaConfig = const OllamaConfig();
  List<String> ollamaModels = const [];
  bool _cancelWorkflow = false;

  void applyOllamaConfig(OllamaConfig cfg, {bool pushToAgent = false}) {
    ollamaConfig = cfg;
    notifyListeners();
    if (pushToAgent && isWifiConnected) {
      _send({'type': 'set_ollama', 'url': cfg.url, 'model': cfg.model});
    }
  }

  Future<List<String>> fetchOllamaModels({String? urlOverride}) async {
    final targetUrl = (urlOverride ?? ollamaConfig.url).trim();
    if (isWifiConnected && laptop != null && (targetUrl.contains('127.0.0.1') || targetUrl.contains('localhost'))) {
      final uri = Uri(
        scheme: 'http',
        host: laptop!.ip,
        port: laptop!.port,
        path: '/ollama/models',
      );
      final resp = await http
          .get(uri, headers: {'Authorization': 'Bearer ${laptop!.token}'})
          .timeout(const Duration(seconds: 6));
      final body = jsonDecode(resp.body) as Map<String, dynamic>;
      if (body['ok'] != true) {
        throw Exception(body['error']?.toString() ?? 'Could not reach Ollama on PC');
      }
      final list = (body['models'] as List).map((e) => e.toString()).toList();
      ollamaModels = list;
      notifyListeners();
      return list;
    }

    final models = await _ollama.fetchModels(targetUrl);
    ollamaModels = models;
    notifyListeners();
    return models;
  }

  Future<void> runWorkflow(WorkflowModel workflow) async {
    if (!isAnyConnected) {
      _addLog('Not connected — pair PC first to run "${workflow.name}"', tier: 'wf', level: LogLevel.warn);
      return;
    }
    _cancelWorkflow = false;
    isBusy = true;
    _addLog('Running workflow: ${workflow.name} (${workflow.steps.length} steps)', tier: 'wf', level: LogLevel.info);

    try {
      for (int i = 0; i < workflow.steps.length; i++) {
        if (_cancelWorkflow) {
          _addLog('Workflow stopped by user', tier: 'stop', level: LogLevel.warn);
          return;
        }
        final step = workflow.steps[i];
        _addLog('Step ${i + 1}/${workflow.steps.length}: ${step.displayLabel}', tier: 'wf');
        await _executeWorkflowStep(step);
      }
      _addLog('Workflow "${workflow.name}" finished!', tier: 'wf', level: LogLevel.ok);
    } catch (e) {
      _addLog('Workflow error: $e', tier: 'wf', level: LogLevel.error);
    } finally {
      isBusy = false;
      notifyListeners();
    }
  }

  Future<void> _executeWorkflowStep(WorkflowStep step) async {
    switch (step.kind) {
      case 'open_url':
        await sendAction('open_url', {'url': step.value});
        break;
      case 'open_app':
        await sendAction('open_app', {'name': step.value});
        break;
      case 'web_search':
        await sendAction('web_search', {'query': step.value, 'engine': 'google'});
        break;
      case 'type_text':
        await sendAction('type_text', {'text': step.value, 'press_enter': true});
        break;
      case 'press_key':
        await sendAction('press_key', {'key': step.value.toLowerCase()});
        break;
      case 'hotkey':
        final keys = step.value.split('+').map((e) => e.trim().toLowerCase()).where((e) => e.isNotEmpty).toList();
        await sendAction('hotkey', {'keys': keys});
        break;
      case 'volume':
        final delta = int.tryParse(step.value.replaceAll('%', '').trim()) ?? 10;
        await sendAction('volume_change', {'delta': delta});
        break;
      case 'media':
        await sendAction('media_control', {'command': step.value.trim().toLowerCase()});
        break;
      case 'wait':
        final secs = (double.tryParse(step.value) ?? 1.0).clamp(0.1, 10.0);
        await Future<void>.delayed(Duration(milliseconds: (secs * 1000).round()));
        break;
      case 'ollama':
        await _runDirectOllama(step.value);
        break;
    }
  }

  Future<void> _runDirectOllama(String utterance) async {
    if (!ollamaConfig.enabled || ollamaConfig.url.trim().isEmpty || ollamaConfig.model.trim().isEmpty) {
      _addLog('Ollama disabled — configure URL & model in Settings', tier: 'ai', level: LogLevel.warn);
      return;
    }
    _addLog('Ollama (${ollamaConfig.model}) planning...', tier: 'ollama', level: LogLevel.info);
    isBusy = true;
    notifyListeners();
    try {
      final plan = await _ollama.planCommand(
        baseUrl: ollamaConfig.url,
        model: ollamaConfig.model,
        utterance: utterance,
      );
      _addLog(plan.reply, tier: 'ollama', level: LogLevel.ok);
      for (final step in plan.steps) {
        if (_cancelWorkflow) break;
        if (step.action == 'wait') {
          final secs = ((step.params['seconds'] as num?)?.toDouble() ?? 1.0).clamp(0.1, 5.0);
          await Future<void>.delayed(Duration(milliseconds: (secs * 1000).round()));
          continue;
        }
        await sendAction(step.action, step.params);
        _addLog('• ${step.reason}', tier: 'ollama');
      }
    } catch (e) {
      _addLog('Ollama error: $e', tier: 'ollama', level: LogLevel.error);
    } finally {
      isBusy = false;
      notifyListeners();
    }
  }

  final Map<String, ({String action, Map<String, dynamic> params})> _pendingBtConfirms = {};

  Future<void> sendVoiceCommand(String text, {bool includeScreenshot = false}) async {
    final trimmed = text.trim();
    if (trimmed.isEmpty) return;
    _cancelWorkflow = false;
    _addLog('You: "$trimmed"', tier: 'mic', level: LogLevel.info);

    if (isWifiConnected) {
      isBusy = true;
      _send({
        'type': 'voice',
        'text': trimmed,
        'include_screenshot': includeScreenshot,
      });
      return;
    }

    if (isBtConnected && hid != null) {
      final actions = LocalVoiceParser.parse(trimmed, stepSize: stepPx);
      if (actions.isEmpty) {
        if (ollamaConfig.enabled) {
          await _runDirectOllama(trimmed);
          return;
        }
        _addLog('No matching offline command for "$trimmed"', tier: 'bt', level: LogLevel.warn);
        return;
      }
      for (final act in actions) {
        final mode = act.params['mode']?.toString().toLowerCase() ?? '';
        if (act.action == 'power_action' && (mode == 'sleep' || mode == 'restart' || mode == 'shutdown')) {
          final id = 'bt_${DateTime.now().microsecondsSinceEpoch}';
          _pendingBtConfirms[id] = (action: act.action, params: act.params);
          pendingConfirmation = ConfirmationRequest(
            confirmId: id,
            action: act.action,
            prompt: 'Are you sure you want to $mode your laptop?',
          );
          _addLog('Awaiting confirmation: $mode', tier: 'safe', level: LogLevel.warn);
          return;
        }
        final ok = await hid!.executeAction(act.action, act.params);
        _addLog(ok ? act.label : 'Needs Wi-Fi Pro: ${act.label}', tier: 'bt', level: ok ? LogLevel.ok : LogLevel.warn);
      }
      return;
    }

    _addLog('Not connected — tap status bar to pair', tier: 'link', level: LogLevel.warn);
  }

  Future<void> sendAction(String action, Map<String, dynamic> params, {bool confirmed = false}) async {
    if (isWifiConnected) {
      _send({
        'type': 'action',
        'action': action,
        'params': params,
        'confirmed': confirmed,
      });
      return;
    }

    if (isBtConnected && hid != null) {
      final mode = params['mode']?.toString().toLowerCase() ?? '';
      if (!confirmed && action == 'power_action' && (mode == 'sleep' || mode == 'restart' || mode == 'shutdown')) {
        final id = 'bt_${DateTime.now().microsecondsSinceEpoch}';
        _pendingBtConfirms[id] = (action: action, params: params);
        pendingConfirmation = ConfirmationRequest(
          confirmId: id,
          action: action,
          prompt: 'Are you sure you want to $mode your laptop?',
        );
        notifyListeners();
        return;
      }
      final ok = await hid!.executeAction(action, params);
      if (!ok) {
        _addLog('"$action" requires Wi-Fi Pro helper (.exe)', tier: 'bt', level: LogLevel.warn);
      }
      return;
    }

    _addLog('Not connected to laptop', tier: 'link', level: LogLevel.warn);
  }

  void requestScreenshot({bool includeGrid = false}) {
    if (!isWifiConnected) {
      if (isBtConnected) {
        hid?.executeAction('screenshot', const {});
        _addLog('Opened Windows Snipping Tool (Win+Shift+S)', tier: 'bt', level: LogLevel.ok);
        return;
      }
      _addLog('Live screen / 3x3 grid needs optional Wi-Fi Pro helper (.exe)', tier: 'bt', level: LogLevel.warn);
      return;
    }
    _send({
      'type': 'screenshot',
      'include_grid': includeGrid,
    });
  }

  void stopCurrentTask() {
    _cancelWorkflow = true;
    isBusy = false;
    notifyListeners();
    if (isWifiConnected) _send({'type': 'cancel'});
  }

  void respondConfirmation(bool approved) {
    final req = pendingConfirmation;
    if (req == null) return;
    pendingConfirmation = null;
    notifyListeners();
    final btPending = _pendingBtConfirms.remove(req.confirmId);
    if (btPending != null) {
      if (approved) {
        hid?.executeAction(btPending.action, btPending.params);
        _addLog('Confirmed: ${req.action}', tier: 'bt', level: LogLevel.ok);
      } else {
        _addLog('Cancelled ${req.action}', tier: 'safe', level: LogLevel.info);
      }
      return;
    }
    _send({
      'type': 'confirm',
      'confirm_id': req.confirmId,
      'approved': approved,
    });
  }

  void setAiMode(String mode) {
    aiMode = mode;
    notifyListeners();
    if (isWifiConnected) _send({'type': 'set_ai_mode', 'mode': mode});
  }

  void setStepPx(int value) {
    stepPx = value.clamp(20, 400);
    notifyListeners();
    if (isWifiConnected) _send({'type': 'set_step_px', 'step_px': stepPx});
  }

  Future<Map<String, dynamic>> uploadFile({
    required File file,
    required String filename,
    void Function(int sent, int total)? onProgress,
  }) async {
    final target = laptop;
    if (target == null || !isWifiConnected) {
      throw Exception('Connect to Wi-Fi Pro helper (.exe) for instant auto-save drop');
    }
    final totalBytes = await file.length();
    final uri = Uri(
      scheme: 'http',
      host: target.ip,
      port: target.port,
      path: '/upload',
      queryParameters: {'filename': filename},
    );

    final client = HttpClient();
    client.connectionTimeout = const Duration(seconds: 8);
    try {
      final request = await client.postUrl(uri);
      request.headers.set('Authorization', 'Bearer ${target.token}');
      request.headers.set('Content-Type', 'application/octet-stream');
      request.headers.set('X-Filename', filename);
      request.contentLength = totalBytes;

      int sent = 0;
      await for (final chunk in file.openRead()) {
        request.add(chunk);
        sent += chunk.length;
        onProgress?.call(sent, totalBytes);
      }

      final response = await request.close();
      final body = await response.transform(utf8.decoder).join();
      if (response.statusCode != 200) {
        throw Exception('Upload failed (${response.statusCode}): $body');
      }
      final parsed = jsonDecode(body) as Map<String, dynamic>;
      _addLog('Dropped "${parsed['filename']}" to PC', tier: 'drop', level: LogLevel.ok);
      return parsed;
    } finally {
      client.close(force: false);
    }
  }

  Future<void> openDropFolder() async {
    await sendAction('open_drop_folder', const {});
  }

  void clearLogs() {
    logs.clear();
    notifyListeners();
  }

  @override
  void dispose() {
    hid?.removeListener(_onHidChanged);
    _sub?.cancel();
    _channel?.sink.close();
    super.dispose();
  }
}
