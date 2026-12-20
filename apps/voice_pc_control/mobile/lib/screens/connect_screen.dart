import 'package:material_ui/material_ui.dart';
import 'package:mobile_scanner/mobile_scanner.dart';

import '../models/agent_models.dart';
import '../services/discovery_service.dart';
import '../services/pc_client.dart';
import '../services/storage_service.dart';

class ConnectScreen extends StatefulWidget {
  const ConnectScreen({
    super.key,
    required this.client,
    required this.storage,
    required this.onConnected,
  });

  final PcClient client;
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
    _scanHotspot();
  }

  @override
  void dispose() {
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

  Future<void> _reconnectSaved() async {
    final saved = widget.client.laptop;
    if (saved == null) return;
    setState(() {
      _pairing = true;
      _error = null;
    });
    try {
      await widget.client.connect(saved);
      if (mounted) widget.onConnected();
    } catch (err) {
      if (mounted) setState(() => _error = 'Could not reconnect: $err');
    } finally {
      if (mounted) setState(() => _pairing = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final connected = widget.client.status == ConnectionStatus.connected;

    return SafeArea(
      child: SingleChildScrollView(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            const Text('Connect over Hotspot', style: TextStyle(fontSize: 20, fontWeight: FontWeight.w700)),
            const SizedBox(height: 4),
            const Text(
              '1. Turn on your phone hotspot\n2. Connect your Windows laptop to it\n3. Run start_windows.bat on the laptop',
              style: TextStyle(color: Colors.white60, fontSize: 13, height: 1.4),
            ),
            const SizedBox(height: 16),

            // QR Scan Hero Button
            FilledButton.icon(
              onPressed: _pairing ? null : _openQrScanner,
              style: FilledButton.styleFrom(
                backgroundColor: const Color(0xFF0891B2),
                padding: const EdgeInsets.symmetric(vertical: 14),
                shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
              ),
              icon: const Icon(Icons.qr_code_scanner),
              label: const Text('Scan Laptop QR Code', style: TextStyle(fontWeight: FontWeight.w700)),
            ),
            const SizedBox(height: 12),

            // Saved laptop card
            if (widget.client.laptop != null)
              Card(
                color: const Color(0xFF111827),
                child: ListTile(
                  leading: Icon(
                    connected ? Icons.check_circle : Icons.laptop_windows,
                    color: connected ? const Color(0xFF10B981) : const Color(0xFF22D3EE),
                  ),
                  title: Text(widget.client.laptop!.name),
                  subtitle: Text('${widget.client.laptop!.ip}:${widget.client.laptop!.port}'),
                  trailing: connected
                      ? TextButton(
                          onPressed: () => widget.client.disconnect(),
                          child: const Text('Disconnect'),
                        )
                      : FilledButton.tonal(
                          onPressed: _pairing ? null : _reconnectSaved,
                          child: const Text('Reconnect'),
                        ),
                ),
              ),

            const SizedBox(height: 14),
            Row(
              children: [
                const Text('Auto-discovered Laptops', style: TextStyle(fontWeight: FontWeight.w600)),
                const Spacer(),
                TextButton.icon(
                  onPressed: _scanning ? null : _scanHotspot,
                  icon: _scanning
                      ? const SizedBox(width: 14, height: 14, child: CircularProgressIndicator(strokeWidth: 2))
                      : const Icon(Icons.refresh, size: 18),
                  label: Text(_scanning ? 'Scanning...' : 'Scan Hotspot'),
                ),
              ],
            ),
            if (_discovered.isEmpty)
              Container(
                padding: const EdgeInsets.all(14),
                decoration: BoxDecoration(
                  color: const Color(0xFF0F172A),
                  borderRadius: BorderRadius.circular(12),
                  border: Border.all(color: const Color(0xFF1E293B)),
                ),
                child: const Text(
                  'No laptop found yet. Check that Windows Firewall allows TCP 8765 & UDP 8766, or scan the QR code / enter the IP below.',
                  style: TextStyle(fontSize: 12, color: Colors.white54),
                ),
              )
            else
              ..._discovered.map(
                (pc) => Card(
                  color: const Color(0xFF111827),
                  child: ListTile(
                    leading: const Icon(Icons.laptop, color: Color(0xFF22D3EE)),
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

            const SizedBox(height: 18),
            const Text('Manual IP + 6-Digit PIN', style: TextStyle(fontWeight: FontWeight.w600)),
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
                      hintText: '192.168.43.12',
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
            const SizedBox(height: 10),
            TextField(
              controller: _pinController,
              keyboardType: TextInputType.number,
              decoration: const InputDecoration(
                labelText: '6-digit Pairing PIN (shown on laptop terminal)',
                filled: true,
                fillColor: Color(0xFF111827),
                border: OutlineInputBorder(),
              ),
            ),
            if (_error != null) ...[
              const SizedBox(height: 10),
              Text(_error!, style: const TextStyle(color: Color(0xFFF87171), fontSize: 13)),
            ],
            const SizedBox(height: 12),
            FilledButton(
              onPressed: _pairing ? null : _pairAndConnect,
              style: FilledButton.styleFrom(padding: const EdgeInsets.symmetric(vertical: 14)),
              child: _pairing
                  ? const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2))
                  : const Text('Pair & Connect'),
            ),
          ],
        ),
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
                    'Point at QR code on Windows terminal',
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
