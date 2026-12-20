import 'dart:convert';

import 'package:http/http.dart' as http;

/// One structured action returned by a real Ollama model.
class OllamaActionStep {
  const OllamaActionStep({
    required this.action,
    required this.params,
    required this.reason,
  });

  final String action;
  final Map<String, dynamic> params;
  final String reason;
}

class OllamaPlanResult {
  const OllamaPlanResult({
    required this.reply,
    required this.steps,
    required this.model,
  });

  final String reply;
  final List<OllamaActionStep> steps;
  final String model;
}

/// Real Ollama REST client (`GET /api/tags` + `POST /api/chat`).
/// Works directly over phone hotspot / LAN with zero Python required on Windows
/// (set `OLLAMA_HOST=0.0.0.0` on Windows), or through the optional Wi-Fi Pro agent.
class OllamaService {
  static const String _systemPrompt = '''
You are a Windows PC automation planner. Convert the user's natural-language request into safe JSON steps.
Respond ONLY with a valid JSON object matching this exact schema:
{
  "reply": "short human-readable summary",
  "actions": [
    {"action": "<name>", "params": {...}, "reason": "short step label"}
  ]
}
Allowed actions:
- open_app: {"name": str}
- open_url: {"url": str}
- web_search: {"query": str, "engine": "google"|"youtube"}
- windows_search: {"query": str, "press_enter": bool}
- type_text: {"text": str, "press_enter": bool}
- press_key: {"key": "enter"|"esc"|"tab"|"space"|"backspace"|"up"|"down"|"left"|"right"|"win"|"f5"|"f11"}
- hotkey: {"keys": ["ctrl"|"alt"|"shift"|"win", "<key>"]}
- move_cursor_rel: {"dx": int, "dy": int}
- click: {"button": "left"|"right"|"middle", "clicks": 1|2}
- scroll: {"direction": "up"|"down", "amount": int}
- volume_change: {"delta": int}
- volume_mute: {"muted": null}
- media_control: {"command": "play_pause"|"next"|"prev"|"stop"}
- brightness_change: {"delta": int}
- screenshot: {"include_grid": false}
- power_action: {"mode": "lock"|"sleep"|"restart"|"shutdown"}
- wait: {"seconds": float}
Rules:
- Max 6 actions.
- Put a {"action":"wait","params":{"seconds":1.0}} after opening an app before typing.
- Never output shell commands or markdown fences outside JSON.
''';

  String normalizeUrl(String raw) {
    var url = raw.trim();
    if (url.isEmpty) return 'http://127.0.0.1:11434';
    if (!url.startsWith('http://') && !url.startsWith('https://')) {
      url = 'http://$url';
    }
    return url.endsWith('/') ? url.substring(0, url.length - 1) : url;
  }

  /// Queries Ollama's real `/api/tags` endpoint to list installed local models.
  Future<List<String>> fetchModels(String baseUrl) async {
    final clean = normalizeUrl(baseUrl);
    final uri = Uri.parse('$clean/api/tags');
    final resp = await http.get(uri).timeout(const Duration(seconds: 6));
    if (resp.statusCode != 200) {
      throw Exception('Ollama returned HTTP ${resp.statusCode}');
    }
    final data = jsonDecode(resp.body);
    if (data is! Map || data['models'] is! List) {
      throw Exception('Unexpected response from Ollama /api/tags');
    }
    final names = <String>[];
    for (final entry in data['models'] as List) {
      if (entry is Map && entry['name'] != null) {
        names.add(entry['name'].toString());
      }
    }
    return names;
  }

  /// Calls Ollama's real `/api/chat` endpoint with strict JSON output mode.
  Future<OllamaPlanResult> planCommand({
    required String baseUrl,
    required String model,
    required String utterance,
  }) async {
    final clean = normalizeUrl(baseUrl);
    final uri = Uri.parse('$clean/api/chat');
    final payload = {
      'model': model.trim(),
      'stream': false,
      'format': 'json',
      'messages': [
        {'role': 'system', 'content': _systemPrompt},
        {'role': 'user', 'content': utterance.trim()},
      ],
    };

    final resp = await http
        .post(
          uri,
          headers: {'Content-Type': 'application/json'},
          body: jsonEncode(payload),
        )
        .timeout(const Duration(seconds: 35));

    if (resp.statusCode != 200) {
      throw Exception('Ollama error (${resp.statusCode}): ${resp.body}');
    }
    final decoded = jsonDecode(resp.body) as Map<String, dynamic>;
    final content = (decoded['message'] as Map?)?['content']?.toString() ?? '';
    final parsed = extractJsonObject(content);
    final rawActions = parsed['actions'] is List ? parsed['actions'] as List : const [];
    final steps = <OllamaActionStep>[];
    for (final item in rawActions.take(8)) {
      if (item is Map && item['action'] != null) {
        steps.add(
          OllamaActionStep(
            action: item['action'].toString(),
            params: item['params'] is Map
                ? Map<String, dynamic>.from(item['params'] as Map)
                : <String, dynamic>{},
            reason: item['reason']?.toString() ?? item['action'].toString(),
          ),
        );
      }
    }
    return OllamaPlanResult(
      reply: parsed['reply']?.toString().trim().isNotEmpty == true
          ? parsed['reply'].toString().trim()
          : 'Planned ${steps.length} step(s)',
      steps: steps,
      model: model,
    );
  }

  static Map<String, dynamic> extractJsonObject(String raw) {
    final trimmed = raw.trim();
    final fence = RegExp(r'```(?:json)?\s*(\{[\s\S]*?\})\s*```', caseSensitive: false)
        .firstMatch(trimmed);
    String jsonStr = fence?.group(1) ?? trimmed;
    if (!jsonStr.startsWith('{')) {
      final start = jsonStr.indexOf('{');
      final end = jsonStr.lastIndexOf('}');
      if (start != -1 && end > start) {
        jsonStr = jsonStr.substring(start, end + 1);
      }
    }
    final decoded = jsonDecode(jsonStr);
    if (decoded is! Map<String, dynamic>) {
      throw Exception('Ollama response was not a JSON object');
    }
    return decoded;
  }
}
