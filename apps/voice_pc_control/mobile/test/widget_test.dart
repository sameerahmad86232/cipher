import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:voice_pc_control/models/agent_models.dart';
import 'package:voice_pc_control/screens/file_drop_screen.dart';
import 'package:voice_pc_control/screens/kashmiri_keyboard_screen.dart';
import 'package:voice_pc_control/screens/screen_share_screen.dart';
import 'package:voice_pc_control/screens/settings_screen.dart';
import 'package:voice_pc_control/screens/touchpad_screen.dart';
import 'package:voice_pc_control/services/local_voice_parser.dart';
import 'package:voice_pc_control/services/ollama_service.dart';
import 'package:voice_pc_control/services/pc_client.dart';
import 'package:voice_pc_control/widgets/numpad_sheet.dart';
import 'package:voice_pc_control/widgets/remote_deck_sheet.dart';
import 'package:voice_pc_control/widgets/workflow_builder_sheet.dart';

void main() {
  test('SavedLaptop parses valid Voice PC Control QR payload', () {
    final qr = jsonEncode({
      'v': 1,
      'service': 'voice_pc_control',
      'name': 'MY-LAPTOP',
      'ip': '192.168.43.10',
      'port': 8765,
      'token': 'abc123secret',
    });
    final laptop = SavedLaptop.fromQrString(qr);
    expect(laptop, isNotNull);
    expect(laptop!.name, 'MY-LAPTOP');
    expect(laptop.ip, '192.168.43.10');
    expect(laptop.port, 8765);
    expect(laptop.token, 'abc123secret');
  });

  test('SavedLaptop rejects unrelated QR payload', () {
    expect(SavedLaptop.fromQrString('https://example.com'), isNull);
    expect(SavedLaptop.fromQrString('{"service":"other","ip":"1.1.1.1","token":"x"}'), isNull);
  });

  test('DiscoveredLaptop validates service field', () {
    final pc = DiscoveredLaptop.fromJson({
      'service': 'voice_pc_control',
      'name': 'OFFICE-PC',
      'ip': '192.168.43.22',
      'port': 8765,
    });
    expect(pc, isNotNull);
    expect(pc!.name, 'OFFICE-PC');
    expect(DiscoveredLaptop.fromJson({'service': 'wrong', 'ip': '1.2.3.4'}), isNull);
  });

  test('LocalVoiceParser handles zero-install Bluetooth voice commands', () {
    final ws = LocalVoiceParser.parse('go to windows search and search for calculator');
    expect(ws.length, 1);
    expect(ws.first.action, 'windows_search');
    expect(ws.first.params['query'], 'calculator');

    final turtle = LocalVoiceParser.parse('move turtle left 200 pixels then double click');
    expect(turtle.length, 2);
    expect(turtle[0].action, 'move_cursor_rel');
    expect(turtle[0].params['dx'], -200);
    expect(turtle[1].action, 'click');
    expect(turtle[1].params['clicks'], 2);

    final typing = LocalVoiceParser.parse('Type Hello World and press enter');
    expect(typing.length, 1);
    expect(typing.first.action, 'type_text');
    expect(typing.first.params['text'], 'Hello World');
    expect(typing.first.params['press_enter'], isTrue);

    final lock = LocalVoiceParser.parse('lock laptop');
    expect(lock.length, 1);
    expect(lock.first.action, 'hotkey');
    expect(lock.first.params['keys'], ['win', 'l']);
  });

  testWidgets('SettingsScreen renders AI modes and cheat sheet', (tester) async {
    final client = PcClient();
    await tester.pumpWidget(
      MaterialApp(
        theme: ThemeData.dark(),
        home: Scaffold(
          body: SettingsScreen(
            client: client,
            sendScreenshotWithAi: false,
            onToggleScreenshotAi: (_) {},
            onForgetLaptop: () {},
          ),
        ),
      ),
    );
    expect(find.text('Settings & Cheat Sheet'), findsOneWidget);
    expect(find.text('Ollama Local AI (Real)'), findsOneWidget);
    expect(find.text('AI Routing Mode (Wi-Fi Pro Agent)'), findsOneWidget);
    client.dispose();
  });

  testWidgets('TouchpadScreen renders full-screen mouse deck and scroll rail', (tester) async {
    final client = PcClient();
    await tester.pumpWidget(
      MaterialApp(
        theme: ThemeData.dark(),
        home: Scaffold(
          body: TouchpadScreen(
            client: client,
            onToggleFullscreen: () {},
          ),
        ),
      ),
    );
    expect(find.text('GLIDE TO MOVE'), findsOneWidget);
    expect(find.text('SCROLL'), findsOneWidget);
    expect(find.text('LEFT'), findsOneWidget);
    expect(find.text('RIGHT'), findsOneWidget);
    expect(find.text('2× CLICK'), findsOneWidget);
    expect(find.text('DRAG'), findsOneWidget);
    expect(find.text('MID'), findsOneWidget);
    client.dispose();
  });

  testWidgets('ScreenShareScreen renders Wi-Fi Pro prompt when disconnected', (tester) async {
    final client = PcClient();
    await tester.pumpWidget(
      MaterialApp(
        theme: ThemeData.dark(),
        home: Scaffold(
          body: ScreenShareScreen(client: client, onOpenConnect: () {}),
        ),
      ),
    );
    expect(find.text('Live Screen Share (Wi-Fi Pro)'), findsOneWidget);
    client.dispose();
  });

  testWidgets('FileDropScreen renders drop zone and Bluetooth fallback', (tester) async {
    final client = PcClient();
    await tester.pumpWidget(
      MaterialApp(
        theme: ThemeData.dark(),
        home: Scaffold(
          body: FileDropScreen(client: client, onOpenConnect: () {}),
        ),
      ),
    );
    expect(find.text('Instant File Drop'), findsOneWidget);
    expect(find.text('Send via Bluetooth'), findsOneWidget);
    client.dispose();
  });

  testWidgets('KashmiriKeyboardScreen inserts authentic Kashmiri characters', (tester) async {
    final client = PcClient();
    await tester.pumpWidget(
      MaterialApp(
        theme: ThemeData.dark(),
        home: Scaffold(
          body: KashmiriKeyboardScreen(client: client),
        ),
      ),
    );
    expect(find.text('کٲشُر Keyboard'), findsOneWidget);
    expect(find.text('LIVE'), findsOneWidget);
    expect(find.text('ژ'), findsOneWidget);
    expect(find.text('ؠ'), findsOneWidget);
    expect(find.text('ٲ'), findsOneWidget);
    await tester.tap(find.text('ژ'));
    await tester.pump();
    final tf = tester.widget<TextField>(find.byType(TextField));
    expect(tf.controller?.text, 'ژ');
    client.dispose();
  });

  test('LocalVoiceParser supports web search, URLs, and power parity', () {
    final yt = LocalVoiceParser.parse('search youtube for kashmiri music');
    expect(yt.single.action, 'web_search');
    expect(yt.single.params['engine'], 'youtube');

    final gh = LocalVoiceParser.parse('open github');
    expect(gh.single.action, 'open_url');
    expect(gh.single.params['url'], 'https://github.com');

    final sd = LocalVoiceParser.parse('shut down laptop');
    expect(sd.single.action, 'power_action');
    expect(sd.single.params['mode'], 'shutdown');
  });

  testWidgets('RemoteDeckSheet renders Media, Slides, and Macros sections', (tester) async {
    final client = PcClient();
    await tester.pumpWidget(
      MaterialApp(
        theme: ThemeData.dark(),
        home: Scaffold(
          body: SingleChildScrollView(child: RemoteDeckSheet(client: client)),
        ),
      ),
    );
    expect(find.text('Control Center'), findsOneWidget);
    expect(find.text('Vol +'), findsOneWidget);
    await tester.tap(find.text('Slides'));
    await tester.pump();
    expect(find.text('NEXT'), findsOneWidget);
    await tester.tap(find.text('Macros'));
    await tester.pump();
    expect(find.text('VS Code'), findsOneWidget);
    expect(find.text('My Macros'), findsOneWidget);
    client.dispose();
  });

  testWidgets('NumpadSheet renders calculator pad and F-keys', (tester) async {
    final client = PcClient();
    await tester.pumpWidget(
      MaterialApp(
        theme: ThemeData.dark(),
        home: Scaffold(
          body: SingleChildScrollView(child: NumpadSheet(client: client)),
        ),
      ),
    );
    expect(find.text('Numpad & F-Keys'), findsOneWidget);
    expect(find.text('F1'), findsOneWidget);
    expect(find.text('Home'), findsOneWidget);
    expect(find.text('7'), findsOneWidget);
    expect(find.text('Enter'), findsOneWidget);
    client.dispose();
  });

  test('OllamaService extracts fenced JSON action plans cleanly', () {
    const raw = '```json\n{"reply":"Opening notepad","actions":[{"action":"open_app","params":{"name":"Notepad"},"reason":"Open"}]}\n```';
    final parsed = OllamaService.extractJsonObject(raw);
    expect(parsed['reply'], 'Opening notepad');
    expect((parsed['actions'] as List).length, 1);
  });

  testWidgets('WorkflowBuilderSheet renders step builder and Save button', (tester) async {
    final client = PcClient();
    await tester.pumpWidget(
      MaterialApp(
        theme: ThemeData.dark(),
        home: Scaffold(
          body: WorkflowBuilderSheet(client: client),
        ),
      ),
    );
    expect(find.text('Workflow Builder'), findsOneWidget);
    expect(find.text('Save Workflow'), findsOneWidget);
    client.dispose();
  });
}
