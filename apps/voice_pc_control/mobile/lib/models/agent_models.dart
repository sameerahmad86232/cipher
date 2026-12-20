import 'dart:convert';
import 'dart:typed_data';

class SavedLaptop {
  const SavedLaptop({
    required this.name,
    required this.ip,
    required this.port,
    required this.token,
  });

  final String name;
  final String ip;
  final int port;
  final String token;

  Map<String, dynamic> toJson() => {
        'name': name,
        'ip': ip,
        'port': port,
        'token': token,
      };

  static SavedLaptop? fromJson(Map<String, dynamic> json) {
    final ip = json['ip']?.toString().trim() ?? '';
    final token = json['token']?.toString().trim() ?? '';
    final port = int.tryParse(json['port']?.toString() ?? '') ?? 8765;
    final name = json['name']?.toString().trim() ?? 'Windows PC';
    if (ip.isEmpty || token.isEmpty) return null;
    return SavedLaptop(name: name, ip: ip, port: port, token: token);
  }

  static SavedLaptop? fromQrString(String raw) {
    try {
      final decoded = jsonDecode(raw);
      if (decoded is! Map<String, dynamic>) return null;
      if (decoded['service'] != 'voice_pc_control') return null;
      return fromJson(decoded);
    } catch (_) {
      return null;
    }
  }
}

class DiscoveredLaptop {
  const DiscoveredLaptop({
    required this.name,
    required this.ip,
    required this.port,
  });

  final String name;
  final String ip;
  final int port;

  static DiscoveredLaptop? fromJson(Map<String, dynamic> json) {
    if (json['service'] != 'voice_pc_control') return null;
    final ip = json['ip']?.toString().trim() ?? '';
    if (ip.isEmpty) return null;
    return DiscoveredLaptop(
      name: json['name']?.toString().trim() ?? 'Windows PC',
      ip: ip,
      port: int.tryParse(json['port']?.toString() ?? '') ?? 8765,
    );
  }
}

enum LogLevel { info, ok, warn, error }

class ActionLogEntry {
  ActionLogEntry({
    required this.message,
    required this.tier,
    required this.level,
    DateTime? timestamp,
  }) : timestamp = timestamp ?? DateTime.now();

  final String message;
  final String tier;
  final LogLevel level;
  final DateTime timestamp;
}

class ConfirmationRequest {
  const ConfirmationRequest({
    required this.confirmId,
    required this.action,
    required this.prompt,
  });

  final String confirmId;
  final String action;
  final String prompt;
}

class ScreenSnapshot {
  const ScreenSnapshot({
    required this.bytes,
    required this.width,
    required this.height,
    required this.hasGrid,
  });

  final Uint8List bytes;
  final int width;
  final int height;
  final bool hasGrid;
}

enum ConnectionStatus { disconnected, connecting, connected }
