import 'dart:convert';

import 'package:shared_preferences/shared_preferences.dart';

import '../models/agent_models.dart';

class StorageService {
  static const _laptopKey = 'vpc_saved_laptop';
  static const _sendScreenshotKey = 'vpc_send_screenshot_ai';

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
}
