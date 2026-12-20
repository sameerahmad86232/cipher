/// Pure-Dart offline voice intent parser used by Direct Bluetooth HID Mode
/// (ZERO software, scripts, or Python required on the Windows laptop).
class ParsedVoiceAction {
  const ParsedVoiceAction(this.action, this.params, this.label);

  final String action;
  final Map<String, dynamic> params;
  final String label;
}

class LocalVoiceParser {
  static const Map<String, String> _appSearchTerms = {
    'chrome': 'Google Chrome',
    'google chrome': 'Google Chrome',
    'browser': 'Chrome',
    'edge': 'Microsoft Edge',
    'microsoft edge': 'Microsoft Edge',
    'firefox': 'Firefox',
    'notepad': 'Notepad',
    'note pad': 'Notepad',
    'calculator': 'Calculator',
    'calc': 'Calculator',
    'vs code': 'Visual Studio Code',
    'vscode': 'Visual Studio Code',
    'visual studio code': 'Visual Studio Code',
    'file explorer': 'File Explorer',
    'explorer': 'File Explorer',
    'files': 'File Explorer',
    'settings': 'Settings',
    'windows settings': 'Settings',
    'task manager': 'Task Manager',
    'terminal': 'Terminal',
    'cmd': 'Command Prompt',
    'command prompt': 'Command Prompt',
    'powershell': 'PowerShell',
    'paint': 'Paint',
    'spotify': 'Spotify',
    'word': 'Word',
    'excel': 'Excel',
    'powerpoint': 'PowerPoint',
    'whatsapp': 'WhatsApp',
    'discord': 'Discord',
    'telegram': 'Telegram',
    'vlc': 'VLC',
  };

  static const Map<String, List<String>> _hotkeys = {
    'close window': ['alt', 'f4'],
    'close this window': ['alt', 'f4'],
    'close app': ['alt', 'f4'],
    'switch window': ['alt', 'tab'],
    'switch app': ['alt', 'tab'],
    'next window': ['alt', 'tab'],
    'show desktop': ['win', 'd'],
    'go to desktop': ['win', 'd'],
    'minimize all': ['win', 'm'],
    'minimize window': ['win', 'down'],
    'minimize': ['win', 'down'],
    'maximize window': ['win', 'up'],
    'maximize': ['win', 'up'],
    'open start menu': ['win'],
    'start menu': ['win'],
    'open start': ['win'],
    'open file explorer': ['win', 'e'],
    'open search': ['win', 's'],
    'open windows search': ['win', 's'],
    'windows search': ['win', 's'],
    'go to windows search': ['win', 's'],
    'open run': ['win', 'r'],
    'lock laptop': ['win', 'l'],
    'lock pc': ['win', 'l'],
    'lock screen': ['win', 'l'],
    'lock computer': ['win', 'l'],
    'lock': ['win', 'l'],
    'new tab': ['ctrl', 't'],
    'close tab': ['ctrl', 'w'],
    'reopen tab': ['ctrl', 'shift', 't'],
    'next tab': ['ctrl', 'tab'],
    'previous tab': ['ctrl', 'shift', 'tab'],
    'address bar': ['ctrl', 'l'],
    'refresh page': ['ctrl', 'r'],
    'reload page': ['ctrl', 'r'],
    'refresh': ['f5'],
    'reload': ['f5'],
    'copy': ['ctrl', 'c'],
    'paste': ['ctrl', 'v'],
    'cut': ['ctrl', 'x'],
    'undo': ['ctrl', 'z'],
    'redo': ['ctrl', 'y'],
    'select all': ['ctrl', 'a'],
    'save file': ['ctrl', 's'],
    'save': ['ctrl', 's'],
    'find': ['ctrl', 'f'],
    'new window': ['ctrl', 'n'],
    'zoom in': ['ctrl', '='],
    'zoom out': ['ctrl', '-'],
    'reset zoom': ['ctrl', '0'],
    'full screen': ['f11'],
    'fullscreen': ['f11'],
    'go back': ['alt', 'left'],
    'go forward': ['alt', 'right'],
    'open task manager': ['ctrl', 'shift', 'esc'],
  };

  static const Map<String, String> _simpleKeys = {
    'enter': 'enter',
    'return': 'enter',
    'escape': 'esc',
    'esc': 'esc',
    'tab': 'tab',
    'space': 'space',
    'spacebar': 'space',
    'backspace': 'backspace',
    'delete': 'delete',
    'up': 'up',
    'down': 'down',
    'left': 'left',
    'right': 'right',
    'up arrow': 'up',
    'down arrow': 'down',
    'left arrow': 'left',
    'right arrow': 'right',
    'home': 'home',
    'end': 'end',
    'page up': 'pageup',
    'page down': 'pagedown',
    'windows key': 'win',
  };

  static String _clean(String raw) {
    var t = raw.trim().toLowerCase();
    t = t.replaceFirst(
      RegExp(r'^(?:hey\s+|ok\s+|okay\s+)?(?:pc|laptop|computer|assistant|please)\s+'),
      '',
    );
    t = t.replaceAll(RegExp(r'\s+'), ' ');
    return t.replaceAll(RegExp(r'[.,!?]+$'), '');
  }

  static List<String> _splitClauses(String raw) {
    final trimmed = raw.trim();
    if (RegExp(r'^(?:type|write|dictate)\b', caseSensitive: false).hasMatch(trimmed)) {
      return [trimmed];
    }
    if (RegExp(r'(?:windows search|search windows|search start)', caseSensitive: false).hasMatch(trimmed) &&
        !trimmed.toLowerCase().contains(' and then ') &&
        !trimmed.toLowerCase().contains(' then ')) {
      return [trimmed];
    }
    return trimmed
        .split(RegExp(r'\s+(?:and then|then)\s+', caseSensitive: false))
        .map((e) => e.trim())
        .where((e) => e.isNotEmpty)
        .toList();
  }

  static List<ParsedVoiceAction> parse(String raw, {int stepSize = 120}) {
    final clauses = _splitClauses(raw);
    final out = <ParsedVoiceAction>[];
    for (final clause in clauses) {
      final parsed = _parseOne(clause, stepSize: stepSize);
      if (parsed != null) out.add(parsed);
    }
    return out;
  }

  static ParsedVoiceAction? _parseOne(String raw, {int stepSize = 120}) {
    final text = _clean(raw);
    if (text.isEmpty) return null;

    // Typing / dictation
    final typeMatch = RegExp(r'^(?:type|write|dictate)(?:\s+text)?\s+(.+)$', caseSensitive: false)
        .firstMatch(raw.trim());
    if (typeMatch != null) {
      var payload = typeMatch.group(1)!.trim();
      var pressEnter = false;
      if (RegExp(r'\s+and\s+press\s+enter$', caseSensitive: false).hasMatch(payload)) {
        payload = payload.replaceFirst(RegExp(r'\s+and\s+press\s+enter$', caseSensitive: false), '').trim();
        pressEnter = true;
      }
      return ParsedVoiceAction(
        'type_text',
        {'text': payload, 'press_enter': pressEnter},
        'Type "$payload"',
      );
    }

    // Windows Search
    final wsPatterns = [
      RegExp(r'^(?:go\s+to\s+)?(?:windows|start(?:\s+menu)?)\s+search(?:\s+bar)?\s+(?:and\s+)?(?:search|look|find|type)(?:\s+for)?\s+(.+)$'),
      RegExp(r'^search\s+(?:in\s+)?(?:windows|start(?:\s+menu)?)\s+(?:for\s+)?(.+)$'),
      RegExp(r'^windows\s+search\s+(?:for\s+)?(.+)$'),
    ];
    for (final re in wsPatterns) {
      final m = re.firstMatch(text);
      if (m != null) {
        var q = m.group(1)!.trim();
        var enter = true;
        if (q.contains('without enter') || q.contains("don't press enter")) {
          q = q.replaceAll(RegExp(r"\s*(?:without enter|don't press enter)\s*"), '').trim();
          enter = false;
        }
        return ParsedVoiceAction(
          'windows_search',
          {'query': q, 'press_enter': enter},
          'Windows Search: "$q"',
        );
      }
    }

    // Relative mouse / turtle pointer moves
    final dirMap = <String, (int, int)>{
      'left': (-1, 0),
      'right': (1, 0),
      'up': (0, -1),
      'down': (0, 1),
      'up left': (-1, -1),
      'up right': (1, -1),
      'down left': (-1, 1),
      'down right': (1, 1),
    };
    final moveMatch = RegExp(
      r'^(?:move|go|nudge|slide|shift)(?:\s+(?:the\s+)?(?:mouse|pointer|cursor|turtle))?\s+(up\s+left|up\s+right|down\s+left|down\s+right|left|right|up|down)(?:\s+(?:by\s+)?(\d+)\s*(?:px|pixels)?)?(?:\s+(a\s+little|slightly|bit|small|far|fast|a\s+lot|more))?$',
    ).firstMatch(text);
    if (moveMatch != null) {
      final dir = moveMatch.group(1)!.replaceAll(RegExp(r'\s+'), ' ');
      final vec = dirMap[dir]!;
      final numStr = moveMatch.group(2);
      final mod = moveMatch.group(3) ?? '';
      final int dist;
      if (numStr != null) {
        dist = int.parse(numStr).clamp(5, 1200);
      } else if (mod.contains('little') || mod.contains('slightly') || mod.contains('bit') || mod.contains('small')) {
        dist = (stepSize ~/ 3).clamp(20, 400);
      } else if (mod.contains('far') || mod.contains('fast') || mod.contains('lot')) {
        dist = (stepSize * 2).clamp(60, 600);
      } else {
        dist = stepSize;
      }
      return ParsedVoiceAction(
        'move_cursor_rel',
        {'dx': vec.$1 * dist, 'dy': vec.$2 * dist},
        'Move pointer $dir ${dist}px',
      );
    }

    // Mouse clicks
    if (RegExp(r'^(?:double\s*click|click\s+twice)$').hasMatch(text)) {
      return const ParsedVoiceAction('click', {'button': 'left', 'clicks': 2}, 'Double click');
    }
    if (RegExp(r'^(?:right\s*click|context\s+click)$').hasMatch(text)) {
      return const ParsedVoiceAction('click', {'button': 'right', 'clicks': 1}, 'Right click');
    }
    if (RegExp(r'^middle\s*click$').hasMatch(text)) {
      return const ParsedVoiceAction('click', {'button': 'middle', 'clicks': 1}, 'Middle click');
    }
    if (RegExp(r'^(?:left\s*click|click(?:\s+here)?|tap(?:\s+here)?)$').hasMatch(text)) {
      return const ParsedVoiceAction('click', {'button': 'left', 'clicks': 1}, 'Left click');
    }
    if (RegExp(r'^(?:hold|press\s+and\s+hold|drag\s+start|mouse\s+down)(?:\s+mouse|\s+click)?$').hasMatch(text)) {
      return const ParsedVoiceAction('mouse_down', {'button': 'left'}, 'Hold mouse button');
    }
    if (RegExp(r'^(?:release|drop|let\s+go|mouse\s+up)(?:\s+mouse|\s+click)?$').hasMatch(text)) {
      return const ParsedVoiceAction('mouse_up', {'button': 'left'}, 'Release mouse button');
    }

    // Scroll
    final scrollMatch = RegExp(r'^scroll\s+(up|down)(?:\s+(a\s+little|a\s+lot|far|fast|\d+))?$').firstMatch(text);
    if (scrollMatch != null) {
      final dir = scrollMatch.group(1)!;
      final mod = scrollMatch.group(2) ?? '';
      final amount = int.tryParse(mod)?.clamp(1, 20) ??
          (mod.contains('little') ? 2 : (mod.contains('lot') || mod.contains('far') || mod.contains('fast') ? 10 : 5));
      return ParsedVoiceAction('scroll', {'direction': dir, 'amount': amount}, 'Scroll $dir');
    }

    // Volume & media & brightness
    if (RegExp(r'^(?:volume\s+up|turn\s+(?:up|it\s+up)(?:\s+the)?\s*(?:volume)?|increase\s+volume|louder)$').hasMatch(text)) {
      return const ParsedVoiceAction('volume_change', {'delta': 10}, 'Volume up');
    }
    if (RegExp(r'^(?:volume\s+down|turn\s+(?:down|it\s+down)(?:\s+the)?\s*(?:volume)?|decrease\s+volume|quieter|lower\s+volume)$').hasMatch(text)) {
      return const ParsedVoiceAction('volume_change', {'delta': -10}, 'Volume down');
    }
    if (RegExp(r'^(?:mute(?:\s+volume|\s+sound|\s+audio)?|unmute(?:\s+volume|\s+sound|\s+audio)?|toggle\s+mute|silence)$').hasMatch(text)) {
      return const ParsedVoiceAction('volume_mute', {'muted': null}, 'Toggle mute');
    }
    if (RegExp(r'^(?:play|pause|resume|play\s+pause|pause\s+music|play\s+music|pause\s+video|play\s+video)$').hasMatch(text)) {
      return const ParsedVoiceAction('media_control', {'command': 'play_pause'}, 'Play/Pause');
    }
    if (RegExp(r'^(?:next(?:\s+track|\s+song|\s+video)?|skip(?:\s+song|\s+track)?)$').hasMatch(text)) {
      return const ParsedVoiceAction('media_control', {'command': 'next'}, 'Next track');
    }
    if (RegExp(r'^(?:previous|prev|last)(?:\s+track|\s+song|\s+video)?$').hasMatch(text)) {
      return const ParsedVoiceAction('media_control', {'command': 'prev'}, 'Previous track');
    }
    if (RegExp(r'^(?:brightness\s+up|increase\s+brightness|brighter|screen\s+brighter)$').hasMatch(text)) {
      return const ParsedVoiceAction('brightness_change', {'delta': 10}, 'Brightness up');
    }
    if (RegExp(r'^(?:brightness\s+down|decrease\s+brightness|dimmer|dim\s+screen|lower\s+brightness)$').hasMatch(text)) {
      return const ParsedVoiceAction('brightness_change', {'delta': -10}, 'Brightness down');
    }

    // Hotkeys
    final hk = _hotkeys[text];
    if (hk != null) {
      return ParsedVoiceAction('hotkey', {'keys': hk}, text);
    }

    // Single keys
    final pressMatch = RegExp(r'^(?:press|hit|tap)\s+(.+)$').firstMatch(text);
    final keyName = _simpleKeys[pressMatch?.group(1)?.trim() ?? text];
    if (keyName != null) {
      return ParsedVoiceAction('press_key', {'key': keyName}, 'Press $keyName');
    }

    // Web search & URLs (works over BOTH Bluetooth Win+R and Wi-Fi Pro!)
    final ytMatch = RegExp(r'^(?:search\s+youtube\s+for|youtube\s+search)\s+(.+)$').firstMatch(text);
    if (ytMatch != null) {
      final q = ytMatch.group(1)!.trim();
      return ParsedVoiceAction('web_search', {'query': q, 'engine': 'youtube'}, 'YouTube: "$q"');
    }
    final googleMatch = RegExp(r'^(?:search\s+(?:google|the\s+web|online)\s+for|google\s+search|google)\s+(.+)$').firstMatch(text);
    if (googleMatch != null) {
      final q = googleMatch.group(1)!.trim();
      return ParsedVoiceAction('web_search', {'query': q, 'engine': 'google'}, 'Google: "$q"');
    }
    final siteMap = <String, String>{
      'youtube': 'https://www.youtube.com',
      'google': 'https://www.google.com',
      'gmail': 'https://mail.google.com',
      'github': 'https://github.com',
      'chatgpt': 'https://chatgpt.com',
      'whatsapp web': 'https://web.whatsapp.com',
      'reddit': 'https://www.reddit.com',
    };

    // Screenshot / Snipping Tool
    if (RegExp(r'^(?:take|capture|show|send)\s+(?:a\s+|the\s+)?(?:screen\s*shot|screen|snip)$|^screenshot$').hasMatch(text)) {
      return const ParsedVoiceAction('screenshot', {'include_grid': false}, 'Screenshot / Snip');
    }

    // Power (sleep/restart/shutdown guarded safely in UI!)
    if (RegExp(r'^(?:sleep|put\s+(?:laptop|pc|computer)\s+to\s+sleep|go\s+to\s+sleep)$').hasMatch(text)) {
      return const ParsedVoiceAction('power_action', {'mode': 'sleep'}, 'Sleep laptop');
    }
    if (RegExp(r'^(?:restart|reboot)(?:\s+(?:my\s+|the\s+)?(?:laptop|pc|computer))?$').hasMatch(text)) {
      return const ParsedVoiceAction('power_action', {'mode': 'restart'}, 'Restart laptop');
    }
    if (RegExp(r'^(?:shut\s*down|power\s+off|turn\s+off)(?:\s+(?:my\s+|the\s+)?(?:laptop|pc|computer))?$').hasMatch(text)) {
      return const ParsedVoiceAction('power_action', {'mode': 'shutdown'}, 'Shut down laptop');
    }

    // Open app / site / URL via Windows Start Search or Win+R (zero software needed!)
    final openMatch = RegExp(r'^(?:open|launch|start|go\s+to)\s+(.+)$').firstMatch(text);
    if (openMatch != null) {
      final target = openMatch.group(1)!.trim();
      final site = siteMap[target];
      if (site != null) {
        return ParsedVoiceAction('open_url', {'url': site}, 'Open $target');
      }
      if (RegExp(r'^(?:https?://)?[a-z0-9-]+(?:\.[a-z0-9-]+)+(?:/.*)?$').hasMatch(target)) {
        return ParsedVoiceAction('open_url', {'url': target}, 'Open $target');
      }
      final mapped = _appSearchTerms[target] ?? target;
      return ParsedVoiceAction(
        'windows_search',
        {'query': mapped, 'press_enter': true},
        'Open $mapped',
      );
    }

    return null;
  }
}
