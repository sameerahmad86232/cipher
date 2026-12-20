import 'package:material_ui/material_ui.dart';
import 'package:mobile_scanner/mobile_scanner.dart';

import '../models/agent_models.dart';
import '../services/bluetooth_hid_service.dart';
import '../services/discovery_service.dart';
import '../services/pc_client.dart';
import '../services/storage_service.dart';

class ConnectScreen extends StatefulWidget {
  const ConnectScreen({
    super.key,
    required this.client,
    required this.hid,
    required this.storage,
    required this.onConnected,
  });

  final PcClient client;
  final BluetoothHidService hid;
  final StorageService storage;
  final VoidCallback onConnected;

  @override
  State<ConnectScreen> createState() => _ConnectScreenState();
}

class _ConnectScreenState extends State<ConnectScreen> {
  final DiscoveryService _discovery = DiscoveryService();
  final TextEditingController _ipController = TextEditingController();
  final TextEditingController _portController = TextEditingController(text: '8765');
  final TextEditingController _pinController = TextEditingController();

  bool _scanning = false;
  bool _pairing = false;
  String? _error;
  List<DiscoveredLaptop> _discovered = const [];

  @override
  void initState() {
    super.initState();
    final saved = widget.client.laptop;
    if (saved != null) {
      _ipController.text = saved.ip;
      _portController.text = saved.port.toString();
    }
    widget.hid.addListener(_onHidUpdate);
    widget.hid.init();
    widget.hid.checkSystemCapabilities();
  }

  void _onHidUpdate() {
    if (mounted) setState(() {});
  }

  @override
  void dispose() {
    widget.hid.removeListener(_onHidUpdate);
    _ipController.dispose();
    _portController.dispose();
    _pinController.dispose();
    super.dispose();
  }

  Future<void> _scanHotspot() async {
    setState(() {
      _scanning = true;
      _error = null;
    });
    final devices = await _discovery.scan();
    if (!mounted) return;
    setState(() {
      _discovered = devices;
      _scanning = false;
      if (devices.isNotEmpty && _ipController.text.trim().isEmpty) {
        _ipController.text = devices.first.ip;
        _portController.text = devices.first.port.toString();
      }
    });
  }

  Future<void> _pairAndConnect() async {
    final ip = _ipController.text.trim();
    final port = int.tryParse(_portController.text.trim()) ?? 8765;
    final pin = _pinController.text.trim();
    if (ip.isEmpty || pin.length < 4) {
      setState(() => _error = 'Enter your laptop hotspot IP and 6-digit PIN');
      return;
    }

    setState(() {
      _pairing = true;
      _error = null;
    });

    try {
      final laptop = await widget.client.pairWithPin(ip: ip, port: port, pin: pin);
      await widget.storage.saveLaptop(laptop);
      await widget.client.connect(laptop);
      if (mounted) widget.onConnected();
    } catch (err) {
      if (mounted) setState(() => _error = err.toString().replaceFirst('Exception: ', ''));
    } finally {
      if (mounted) setState(() => _pairing = false);
    }
  }

  Future<void> _openQrScanner() async {
    final raw = await showModalBottomSheet<String>(
      context: context,
      isScrollControlled: true,
      backgroundColor: Colors.black,
      builder: (_) => const _QrScannerSheet(),
    );
    if (raw == null) return;
    final parsed = SavedLaptop.fromQrString(raw);
    if (parsed == null) {
      setState(() => _error = 'QR code is not a valid Voice PC Control pairing code');
      return;
    }
    setState(() {
      _pairing = true;
      _error = null;
    });
    try {
      await widget.storage.saveLaptop(parsed);
      await widget.client.connect(parsed);
      if (mounted) widget.onConnected();
    } catch (err) {
      if (mounted) setState(() => _error = 'QR paired, but connection failed: $err');
    } finally {
      if (mounted) setState(() => _pairing = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final hid = widget.hid;
    final wifiConnected = widget.client.isWifiConnected;

    return SafeArea(
      child: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          // HERO: Zero-Install Direct Bluetooth Mode
          Container(
            padding: const EdgeInsets.all(16),
            decoration: BoxDecoration(
              gradient: LinearGradient(
                colors: [
                  const Color(0xFF0891B2).withValues(alpha: 0.28),
                  const Color(0xFF0F172A),
                ],
                begin: Alignment.topLeft,
                end: Alignment.bottomRight,
              ),
              borderRadius: BorderRadius.circular(18),
              border: Border.all(
                color: hid.connected ? const Color(0xFF10B981) : const Color(0xFF06B6D4),
                width: 1.5,
              ),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Row(
                  children: [
                    Icon(
                      hid.connected ? Icons.bluetooth_connected : Icons.bluetooth,
                      color: hid.connected ? const Color(0xFF10B981) : const Color(0xFF22D3EE),
                      size: 26,
                    ),
                    const SizedBox(width: 10),
                    const Expanded(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text(
                            'Direct Mode (Zero PC Install)',
                            style: TextStyle(fontSize: 16, fontWeight: FontWeight.w800),
                          ),
                          Text(
                            'No .bat, no Python, no scripts, no firewall needed',
                            style: TextStyle(fontSize: 12, color: Colors.white70),
                          ),
                        ],
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 10),
                if (hid.connected) ...[
                  Text(
                    'Connected to ${hid.hostName ?? "your PC"} as wireless keyboard, mouse & media remote.',
                    style: const TextStyle(fontSize: 13, color: Color(0xFF6EE7B7)),
                  ),
                  const SizedBox(height: 10),
                  Row(
                    children: [
                      Expanded(
                        child: FilledButton(
                          onPressed: widget.onConnected,
                          style: FilledButton.styleFrom(backgroundColor: const Color(0xFF10B981)),
                          child: const Text('Start Voice Control'),
                        ),
                      ),
                      const SizedBox(width: 8),
                      OutlinedButton(
                        onPressed: hid.disconnect,
                        child: const Text('Disconnect'),
                      ),
                    ],
                  ),
                ] else ...[
                  const Text(
                    '1. Tap "Pair New Windows PC" below\n'
                    '2. On Windows: Settings → Bluetooth → Add device → choose your phone\n'
                    '3. Speak! Works immediately for mouse, typing, Windows Search, apps, volume & media.',
                    style: TextStyle(fontSize: 12, color: Colors.white70, height: 1.45),
                  ),
                  if (hid.lastError != null && hid.lastError!.isNotEmpty) ...[
                    const SizedBox(height: 8),
                    Text(hid.lastError!, style: const TextStyle(fontSize: 12, color: Color(0xFFFBBF24))),
                  ],
                  const SizedBox(height: 12),
                  if (hid.isBatteryOptimized) ...[
                    OutlinedButton.icon(
                      onPressed: hid.requestIgnoreBatteryOptimizations,
                      icon: const Icon(Icons.battery_saver_rounded, size: 18, color: Color(0xFFFF9F0A)),
                      label: const Text(
                        'Allow Background (Stop Auto-Disconnect)',
                        style: TextStyle(fontSize: 12, color: Color(0xFFFF9F0A)),
                      ),
                    ),
                    const SizedBox(height: 8),
                  ],
                  Row(
                    children: [
                      Expanded(
                        child: FilledButton.icon(
                          onPressed: hid.makeDiscoverable,
                          style: FilledButton.styleFrom(
                            backgroundColor: const Color(0xFF0891B2),
                            padding: const EdgeInsets.symmetric(vertical: 12),
                          ),
                          icon: const Icon(Icons.bluetooth_searching),
                          label: const Text('Pair New Windows PC', style: TextStyle(fontWeight: FontWeight.w700)),
                        ),
                      ),
                      const SizedBox(width: 8),
                      IconButton.filledTonal(
                        tooltip: 'Refresh paired PCs',
                        onPressed: hid.init,
                        icon: const Icon(Icons.refresh),
                      ),
                    ],
                  ),
                ],
                if (hid.bondedDevices.isNotEmpty) ...[
                  const SizedBox(height: 12),
                  const Text(
                    'Paired Devices (tap to auto-connect):',
                    style: TextStyle(fontSize: 12, fontWeight: FontWeight.w600, color: Colors.white70),
                  ),
                  const SizedBox(height: 6),
                  ...hid.bondedDevices.map(
                    (dev) => Card(
                      color: const Color(0xFF111827),
                      margin: const EdgeInsets.only(bottom: 6),
                      child: ListTile(
                        dense: true,
                        leading: const Icon(Icons.laptop_windows, color: Color(0xFF22D3EE)),
                        title: Text(dev.name, style: const TextStyle(fontWeight: FontWeight.w600)),
                        subtitle: Text(dev.address, style: const TextStyle(fontSize: 11)),
                        trailing: FilledButton.tonal(
                          onPressed: () async {
                            await hid.connect(dev.address);
                          },
                          child: const Text('Connect'),
                        ),
                      ),
                    ),
                  ),
                ],
              ],
            ),
          ),

          const SizedBox(height: 18),

          // Optional Hotspot Pro Mode (single standalone EXE — unlocks 3x3 screen grid + free AI)
          ExpansionTile(
            tilePadding: const EdgeInsets.symmetric(horizontal: 12),
            collapsedBackgroundColor: const Color(0xFF0F172A),
            backgroundColor: const Color(0xFF0F172A),
            shape: RoundedRectangleBorder(
              borderRadius: BorderRadius.circular(14),
              side: const BorderSide(color: Color(0xFF1E293B)),
            ),
            collapsedShape: RoundedRectangleBorder(
              borderRadius: BorderRadius.circular(14),
              side: const BorderSide(color: Color(0xFF1E293B)),
            ),
            leading: Icon(
              wifiConnected ? Icons.wifi_tethering : Icons.wifi,
              color: wifiConnected ? const Color(0xFF10B981) : Colors.white54,
            ),
            title: const Text(
              'Optional: Wi-Fi Hotspot Pro Mode',
              style: TextStyle(fontSize: 14, fontWeight: FontWeight.w700),
            ),
            subtitle: const Text(
              'Adds live 3x3 screen preview, click-by-label & free AI (uses single VoicePCControl.exe)',
              style: TextStyle(fontSize: 11, color: Colors.white54),
            ),
            childrenPadding: const EdgeInsets.fromLTRB(14, 0, 14, 14),
            children: [
              FilledButton.icon(
                onPressed: _pairing ? null : _openQrScanner,
                style: FilledButton.styleFrom(backgroundColor: const Color(0xFF0E7490)),
                icon: const Icon(Icons.qr_code_scanner),
                label: const Text('Scan Laptop QR Code'),
              ),
              const SizedBox(height: 10),
              Row(
                children: [
                  const Text('Hotspot Auto-Discovery', style: TextStyle(fontSize: 12, fontWeight: FontWeight.w600)),
                  const Spacer(),
                  TextButton.icon(
                    onPressed: _scanning ? null : _scanHotspot,
                    icon: _scanning
                        ? const SizedBox(width: 14, height: 14, child: CircularProgressIndicator(strokeWidth: 2))
                        : const Icon(Icons.refresh, size: 16),
                    label: Text(_scanning ? 'Scanning...' : 'Scan'),
                  ),
                ],
              ),
              ..._discovered.map(
                (pc) => Card(
                  color: const Color(0xFF111827),
                  child: ListTile(
                    dense: true,
                    title: Text(pc.name),
                    subtitle: Text('${pc.ip}:${pc.port}'),
                    trailing: const Text('Select', style: TextStyle(color: Color(0xFF22D3EE))),
                    onTap: () => setState(() {
                      _ipController.text = pc.ip;
                      _portController.text = pc.port.toString();
                    }),
                  ),
                ),
              ),
              const SizedBox(height: 8),
              Row(
                children: [
                  Expanded(
                    flex: 3,
                    child: TextField(
                      controller: _ipController,
                      keyboardType: TextInputType.url,
                      decoration: const InputDecoration(
                        labelText: 'Laptop IP',
                        filled: true,
                        fillColor: Color(0xFF111827),
                        border: OutlineInputBorder(),
                      ),
                    ),
                  ),
                  const SizedBox(width: 8),
                  Expanded(
                    flex: 1,
                    child: TextField(
                      controller: _portController,
                      keyboardType: TextInputType.number,
                      decoration: const InputDecoration(
                        labelText: 'Port',
                        filled: true,
                        fillColor: Color(0xFF111827),
                        border: OutlineInputBorder(),
                      ),
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 8),
              TextField(
                controller: _pinController,
                keyboardType: TextInputType.number,
                decoration: const InputDecoration(
                  labelText: '6-digit Pairing PIN',
                  filled: true,
                  fillColor: Color(0xFF111827),
                  border: OutlineInputBorder(),
                ),
              ),
              if (_error != null) ...[
                const SizedBox(height: 8),
                Text(_error!, style: const TextStyle(color: Color(0xFFF87171), fontSize: 12)),
              ],
              const SizedBox(height: 10),
              FilledButton(
                onPressed: _pairing ? null : _pairAndConnect,
                child: _pairing
                    ? const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2))
                    : const Text('Pair & Connect Wi-Fi Pro'),
              ),
            ],
          ),
        ],
      ),
    );
  }
}

class _QrScannerSheet extends StatefulWidget {
  const _QrScannerSheet();

  @override
  State<_QrScannerSheet> createState() => _QrScannerSheetState();
}

class _QrScannerSheetState extends State<_QrScannerSheet> {
  bool _returned = false;

  @override
  Widget build(BuildContext context) {
    return SizedBox(
      height: MediaQuery.of(context).size.height * 0.72,
      child: Stack(
        children: [
          MobileScanner(
            onDetect: (capture) {
              if (_returned) return;
              for (final barcode in capture.barcodes) {
                final raw = barcode.rawValue;
                if (raw != null && raw.contains('voice_pc_control')) {
                  _returned = true;
                  Navigator.of(context).pop(raw);
                  return;
                }
              }
            },
          ),
          Positioned(
            top: 14,
            left: 16,
            right: 16,
            child: Row(
              children: [
                const Expanded(
                  child: Text(
                    'Point at QR code from VoicePCControl.exe',
                    style: TextStyle(color: Colors.white, fontWeight: FontWeight.w600),
                  ),
                ),
                IconButton(
                  onPressed: () => Navigator.of(context).pop(),
                  icon: const Icon(Icons.close, color: Colors.white),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}
