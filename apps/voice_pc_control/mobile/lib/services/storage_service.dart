import 'dart:convert';

import 'package:shared_preferences/shared_preferences.dart';

import '../models/agent_models.dart';

class UserMacro {
  const UserMacro({
    required this.label,
    required this.kind, // 'url' | 'app' | 'text' | 'hotkey'
    required this.value,
  });

  final String label;
  final String kind;
  final String value;

  Map<String, dynamic> toJson() => {'label': label, 'kind': kind, 'value': value};

  static UserMacro? fromJson(Map<String, dynamic> json) {
    final label = json['label']?.toString().trim() ?? '';
    final kind = json['kind']?.toString().trim() ?? '';
    final value = json['value']?.toString().trim() ?? '';
    if (label.isEmpty || kind.isEmpty || value.isEmpty) return null;
    return UserMacro(label: label, kind: kind, value: value);
  }
}

class WorkflowStep {
  const WorkflowStep({
    required this.kind, // open_url | open_app | web_search | type_text | hotkey | press_key | volume | media | wait | ollama
    required this.value,
  });

  final String kind;
  final String value;

  String get displayLabel {
    return switch (kind) {
      'open_url' => 'Open URL: $value',
      'open_app' => 'Open App: $value',
      'web_search' => 'Search: $value',
      'type_text' => 'Type: "$value"',
      'hotkey' => 'Hotkey: ${value.toUpperCase()}',
      'press_key' => 'Press Key: ${value.toUpperCase()}',
      'volume' => 'Volume: $value',
      'media' => 'Media: $value',
      'wait' => 'Wait: ${value}s',
      'ollama' => 'Ollama AI: "$value"',
      _ => '$kind: $value',
    };
  }

  Map<String, dynamic> toJson() => {'kind': kind, 'value': value};

  static WorkflowStep? fromJson(Map<String, dynamic> json) {
    final kind = json['kind']?.toString().trim() ?? '';
    final value = json['value']?.toString().trim() ?? '';
    if (kind.isEmpty || value.isEmpty) return null;
    return WorkflowStep(kind: kind, value: value);
  }
}

class WorkflowModel {
  const WorkflowModel({
    required this.id,
    required this.name,
    required this.steps,
  });

  final String id;
  final String name;
  final List<WorkflowStep> steps;

  Map<String, dynamic> toJson() => {
        'id': id,
        'name': name,
        'steps': steps.map((s) => s.toJson()).toList(),
      };

  static WorkflowModel? fromJson(Map<String, dynamic> json) {
    final id = json['id']?.toString().trim() ?? '';
    final name = json['name']?.toString().trim() ?? '';
    final rawSteps = json['steps'];
    if (name.isEmpty || rawSteps is! List) return null;
    final steps = rawSteps
        .whereType<Map<String, dynamic>>()
        .map(WorkflowStep.fromJson)
        .whereType<WorkflowStep>()
        .toList();
    if (steps.isEmpty) return null;
    return WorkflowModel(
      id: id.isEmpty ? 'wf_${name.hashCode}' : id,
      name: name,
      steps: steps,
    );
  }

  static List<WorkflowModel> defaults() => const [
        WorkflowModel(
          id: 'wf_coding',
          name: 'Coding Mode',
          steps: [
            WorkflowStep(kind: 'open_app', value: 'Visual Studio Code'),
            WorkflowStep(kind: 'wait', value: '1.5'),
            WorkflowStep(kind: 'open_url', value: 'https://github.com'),
          ],
        ),
        WorkflowModel(
          id: 'wf_nasheeds',
          name: 'Nasheeds & Chill',
          steps: [
            WorkflowStep(
              kind: 'open_url',
              value: 'https://www.youtube.com/results?search_query=islamic+nasheeds',
            ),
            WorkflowStep(kind: 'wait', value: '1.2'),
            WorkflowStep(kind: 'volume', value: '+10'),
          ],
        ),
        WorkflowModel(
          id: 'wf_study',
          name: 'Study Focus',
          steps: [
            WorkflowStep(kind: 'hotkey', value: 'win+d'),
            WorkflowStep(kind: 'wait', value: '0.4'),
            WorkflowStep(kind: 'open_app', value: 'Notepad'),
            WorkflowStep(kind: 'wait', value: '1.2'),
            WorkflowStep(kind: 'type_text', value: 'Study Plan:'),
          ],
        ),
      ];
}

class OllamaConfig {
  const OllamaConfig({
    this.enabled = true,
    this.url = 'http://127.0.0.1:11434',
    this.model = 'qwen2.5:3b',
  });

  final bool enabled;
  final String url;
  final String model;
}

class StorageService {
  static const _laptopKey = 'vpc_saved_laptop';
  static const _sendScreenshotKey = 'vpc_send_screenshot_ai';
  static const _customMacrosKey = 'vpc_custom_macros';
  static const _workflowsKey = 'vpc_workflows_v1';
  static const _ollamaEnabledKey = 'vpc_ollama_enabled';
  static const _ollamaUrlKey = 'vpc_ollama_url';
  static const _ollamaModelKey = 'vpc_ollama_model';

  Future<SavedLaptop?> loadLaptop() async {
    final prefs = await SharedPreferences.getInstance();
    final raw = prefs.getString(_laptopKey);
    if (raw == null || raw.isEmpty) return null;
    try {
      final decoded = jsonDecode(raw);
      if (decoded is Map<String, dynamic>) {
        return SavedLaptop.fromJson(decoded);
      }
    } catch (_) {}
    return null;
  }

  Future<void> saveLaptop(SavedLaptop laptop) async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString(_laptopKey, jsonEncode(laptop.toJson()));
  }

  Future<void> clearLaptop() async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.remove(_laptopKey);
  }

  Future<bool> loadSendScreenshotWithAi() async {
    final prefs = await SharedPreferences.getInstance();
    return prefs.getBool(_sendScreenshotKey) ?? false;
  }

  Future<void> saveSendScreenshotWithAi(bool enabled) async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.setBool(_sendScreenshotKey, enabled);
  }

  Future<List<UserMacro>> loadCustomMacros() async {
    final prefs = await SharedPreferences.getInstance();
    final raw = prefs.getString(_customMacrosKey);
    if (raw == null || raw.isEmpty) {
      return const [
        UserMacro(
          label: 'Nasheeds',
          kind: 'url',
          value: 'https://www.youtube.com/results?search_query=islamic+nasheeds',
        ),
      ];
    }
    try {
      final decoded = jsonDecode(raw);
      if (decoded is List) {
        return decoded
            .whereType<Map<String, dynamic>>()
            .map(UserMacro.fromJson)
            .whereType<UserMacro>()
            .toList();
      }
    } catch (_) {}
    return const [];
  }

  Future<void> saveCustomMacros(List<UserMacro> macros) async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString(_customMacrosKey, jsonEncode(macros.map((m) => m.toJson()).toList()));
  }

  Future<List<WorkflowModel>> loadWorkflows() async {
    final prefs = await SharedPreferences.getInstance();
    final raw = prefs.getString(_workflowsKey);
    if (raw == null || raw.isEmpty) {
      return WorkflowModel.defaults();
    }
    try {
      final decoded = jsonDecode(raw);
      if (decoded is List) {
        final parsed = decoded
            .whereType<Map<String, dynamic>>()
            .map(WorkflowModel.fromJson)
            .whereType<WorkflowModel>()
            .toList();
        return parsed.isEmpty ? WorkflowModel.defaults() : parsed;
      }
    } catch (_) {}
    return WorkflowModel.defaults();
  }

  Future<void> saveWorkflows(List<WorkflowModel> workflows) async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString(_workflowsKey, jsonEncode(workflows.map((w) => w.toJson()).toList()));
  }

  Future<OllamaConfig> loadOllamaConfig() async {
    final prefs = await SharedPreferences.getInstance();
    return OllamaConfig(
      enabled: prefs.getBool(_ollamaEnabledKey) ?? true,
      url: prefs.getString(_ollamaUrlKey) ?? 'http://127.0.0.1:11434',
      model: prefs.getString(_ollamaModelKey) ?? 'qwen2.5:3b',
    );
  }

  Future<void> saveOllamaConfig(OllamaConfig cfg) async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.setBool(_ollamaEnabledKey, cfg.enabled);
    await prefs.setString(_ollamaUrlKey, cfg.url.trim());
    await prefs.setString(_ollamaModelKey, cfg.model.trim());
  }
}
