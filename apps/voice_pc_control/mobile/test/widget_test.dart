import 'dart:convert';

import 'package:material_ui/material_ui.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:voice_pc_control/models/agent_models.dart';
import 'package:voice_pc_control/screens/settings_screen.dart';
import 'package:voice_pc_control/services/pc_client.dart';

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
    expect(find.text('Free AI Mode'), findsOneWidget);
    expect(find.text('Turtle Pointer & Mouse'), findsOneWidget);
    client.dispose();
  });
}
