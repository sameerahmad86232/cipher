import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import '../models/agent_models.dart';
import '../services/bluetooth_hid_service.dart';
import '../services/pc_client.dart';
import '../services/storage_service.dart';
import '../services/voice_service.dart';
import 'connect_screen.dart';
import 'file_drop_screen.dart';
import 'kashmiri_keyboard_screen.dart';
import 'screen_share_screen.dart';
import 'settings_screen.dart';
import 'touchpad_screen.dart';
import 'voice_screen.dart';

class HomeShell extends StatefulWidget {
  const HomeShell({super.key});

  @override
  State<HomeShell> createState() => _HomeShellState();
}

class _HomeShellState extends State<HomeShell> {
  final BluetoothHidService _hid = BluetoothHidService();
  late final PcClient _client;
  final StorageService _storage = StorageService();
  final VoiceService _voice = VoiceService();

  int _tab = 0;
  bool _sendScreenshotWithAi = false;
  bool _dialogShowing = false;
  bool _immersiveFullscreen = false;

  void _toggleFullscreen() {
    setState(() => _immersiveFullscreen = !_immersiveFullscreen);
    if (_immersiveFullscreen) {
      SystemChrome.setEnabledSystemUIMode(SystemUiMode.immersiveSticky);
    } else {
      SystemChrome.setEnabledSystemUIMode(SystemUiMode.edgeToEdge);
    }
  }

  void _openConnectPage() {
    Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (ctx) => Scaffold(
          appBar: AppBar(
            backgroundColor: const Color(0xFF020617),
            title: const Text('Connect PC'),
            actions: [
              IconButton(
                tooltip: 'Settings & Cheat Sheet',
                icon: const Icon(Icons.settings_rounded),
                onPressed: _openSettingsPage,
              ),
            ],
          ),
          body: ConnectScreen(
            client: _client,
            hid: _hid,
            storage: _storage,
            onConnected: () {
              Navigator.of(ctx).pop();
              if (mounted) setState(() => _tab = 0);
            },
          ),
        ),
      ),
    );
  }

  void _openSettingsPage() {
    Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (ctx) => Scaffold(
          appBar: AppBar(
            backgroundColor: const Color(0xFF020617),
            title: const Text('Settings'),
          ),
          body: StatefulBuilder(
            builder: (_, setModalState) => SettingsScreen(
              client: _client,
              sendScreenshotWithAi: _sendScreenshotWithAi,
              onToggleScreenshotAi: (val) async {
                await _storage.saveSendScreenshotWithAi(val);
                if (mounted) setState(() => _sendScreenshotWithAi = val);
                setModalState(() {});
              },
              onForgetLaptop: () async {
                await _client.disconnect();
                await _storage.clearLaptop();
                _client.laptop = null;
                if (ctx.mounted) Navigator.of(ctx).pop();
                if (mounted) _openConnectPage();
              },
            ),
          ),
        ),
      ),
    );
  }

  @override
  void initState() {
    super.initState();
    _client = PcClient(hid: _hid);
    _client.addListener(_onClientUpdate);
    _bootstrap();
  }

  Future<void> _bootstrap() async {
    _sendScreenshotWithAi = await _storage.loadSendScreenshotWithAi();
    _hid.init();
    final saved = await _storage.loadLaptop();
    if (!mounted) return;
    if (saved != null) {
      try {
        await _client.connect(saved);
      } catch (_) {}
    }
    if (mounted) setState(() {});
  }

  void _onClientUpdate() {
    if (!mounted) return;
    final req = _client.pendingConfirmation;
    if (req != null && !_dialogShowing) {
      _dialogShowing = true;
      WidgetsBinding.instance.addPostFrameCallback((_) => _showConfirmationDialog(req));
    }
    setState(() {});
  }

  Future<void> _showConfirmationDialog(ConfirmationRequest req) async {
    final approved = await showDialog<bool>(
      context: context,
      barrierDismissible: false,
      builder: (ctx) => AlertDialog(
        backgroundColor: const Color(0xFF111827),
        title: const Row(
          children: [
            Icon(Icons.warning_amber_rounded, color: Color(0xFFF59E0B)),
            SizedBox(width: 8),
            Text('Confirm Action'),
          ],
        ),
        content: Text(req.prompt),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(ctx).pop(false),
            child: const Text('Cancel'),
          ),
          FilledButton(
            onPressed: () => Navigator.of(ctx).pop(true),
            style: FilledButton.styleFrom(backgroundColor: const Color(0xFFDC2626)),
            child: const Text('Confirm'),
          ),
        ],
      ),
    );
    _dialogShowing = false;
    _client.respondConfirmation(approved == true);
  }

  @override
  void dispose() {
    SystemChrome.setEnabledSystemUIMode(SystemUiMode.edgeToEdge);
    _client.removeListener(_onClientUpdate);
    _client.dispose();
    _hid.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final screens = [
      VoiceScreen(
        client: _client,
        voice: _voice,
        sendScreenshotWithAi: _sendScreenshotWithAi,
        onOpenConnect: _openConnectPage,
        onOpenSettings: _openSettingsPage,
      ),
      TouchpadScreen(
        client: _client,
        voice: _voice,
        isFullscreen: _immersiveFullscreen && _tab == 1,
        onToggleFullscreen: _toggleFullscreen,
      ),
      ScreenShareScreen(
        client: _client,
        onOpenConnect: _openConnectPage,
        isFullscreen: _immersiveFullscreen && _tab == 2,
        onToggleFullscreen: _toggleFullscreen,
      ),
      FileDropScreen(
        client: _client,
        onOpenConnect: _openConnectPage,
      ),
      KashmiriKeyboardScreen(client: _client),
    ];

    final hideNav = _immersiveFullscreen && (_tab == 1 || _tab == 2);

    return Scaffold(
      body: IndexedStack(index: _tab, children: screens),
      bottomNavigationBar: hideNav
          ? null
          : NavigationBar(
              selectedIndex: _tab,
              onDestinationSelected: (i) {
                if (_immersiveFullscreen && i != 1 && i != 2) {
                  _immersiveFullscreen = false;
                  SystemChrome.setEnabledSystemUIMode(SystemUiMode.edgeToEdge);
                }
                setState(() => _tab = i);
              },
              backgroundColor: const Color(0xFF0B1120),
              indicatorColor: const Color(0xFF0891B2).withValues(alpha: 0.25),
              destinations: const [
                NavigationDestination(icon: Icon(Icons.mic_rounded), label: 'Voice'),
                NavigationDestination(icon: Icon(Icons.mouse_rounded), label: 'Mouse'),
                NavigationDestination(icon: Icon(Icons.screen_share_rounded), label: 'Screen'),
                NavigationDestination(icon: Icon(Icons.file_upload_outlined), label: 'Drop'),
                NavigationDestination(icon: Icon(Icons.keyboard_alt_rounded), label: 'کٲشُر'),
              ],
            ),
    );
  }
}
