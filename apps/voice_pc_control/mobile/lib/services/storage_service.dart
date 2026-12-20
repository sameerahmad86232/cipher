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

class StorageService {
  static const _laptopKey = 'vpc_saved_laptop';
  static const _sendScreenshotKey = 'vpc_send_screenshot_ai';
  static const _customMacrosKey = 'vpc_custom_macros';

  Future<SavedLaptop?> loadLaptop() async {
    final prefs = await SharedPreferences.getInstance();
    final raw = prefs.getString(_laptopKey);
    if (raw == null || raw.isEmpty) return null;
    try {
      final decoded = jsonDecode(raw);
      if (decoded is Map<String, dynamic>) {
        return SavedLaptop.fromJson(decoded);
      }
    } catch (_) {
      // Corrupted entry; treat as unset.
    }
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
}
