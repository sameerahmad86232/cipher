import 'dart:io';

import 'package:file_picker/file_picker.dart';
import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import '../services/pc_client.dart';

class _DropRecord {
  const _DropRecord({
    required this.name,
    required this.bytes,
    required this.mode,
    required this.savedPath,
    required this.ok,
  });

  final String name;
  final int bytes;
  final String mode;
  final String savedPath;
  final bool ok;
}

class FileDropScreen extends StatefulWidget {
  const FileDropScreen({
    super.key,
    required this.client,
    required this.onOpenConnect,
  });

  final PcClient client;
  final VoidCallback onOpenConnect;

  @override
  State<FileDropScreen> createState() => _FileDropScreenState();
}

class _FileDropScreenState extends State<FileDropScreen> {
  final List<_DropRecord> _history = [];
  bool _sending = false;
  double _progress = 0;
  String _currentFile = '';
  String _speedText = '';

  String _formatBytes(int bytes) {
    if (bytes < 1024) return '$bytes B';
    if (bytes < 1024 * 1024) return '${(bytes / 1024).toStringAsFixed(1)} KB';
    if (bytes < 1024 * 1024 * 1024) return '${(bytes / (1024 * 1024)).toStringAsFixed(2)} MB';
    return '${(bytes / (1024 * 1024 * 1024)).toStringAsFixed(2)} GB';
  }

  Future<void> _pickAndDrop({required bool forceBluetooth}) async {
    HapticFeedback.selectionClick();
    final result = await FilePicker.platform.pickFiles(allowMultiple: true);
    if (result == null || result.files.isEmpty) return;

    final useWifi = !forceBluetooth && widget.client.isWifiConnected;

    setState(() {
      _sending = true;
      _progress = 0;
      _speedText = '';
    });

    for (final picked in result.files) {
      final path = picked.path;
      if (path == null) continue;
      final file = File(path);
      final name = picked.name;
      final size = picked.size;

      setState(() {
        _currentFile = name;
        _progress = 0;
      });

      if (useWifi) {
        final sw = Stopwatch()..start();
        try {
          final resp = await widget.client.uploadFile(
            file: file,
            filename: name,
            onProgress: (sent, total) {
              if (!mounted || total <= 0) return;
              final secs = sw.elapsedMilliseconds / 1000.0;
              final mbps = secs > 0.05 ? (sent / (1024 * 1024)) / secs : 0.0;
              setState(() {
                _progress = (sent / total).clamp(0.0, 1.0);
                _speedText = '${mbps.toStringAsFixed(1)} MB/s';
              });
            },
          );
          HapticFeedback.mediumImpact();
          if (mounted) {
            setState(() {
              _history.insert(
                0,
                _DropRecord(
                  name: resp['filename']?.toString() ?? name,
                  bytes: size,
                  mode: 'Wi-Fi Fast',
                  savedPath: resp['saved_to']?.toString() ?? 'Downloads/VoicePCDrop/',
                  ok: true,
                ),
              );
            });
          }
        } catch (e) {
          if (mounted) {
            setState(() {
              _history.insert(
                0,
                _DropRecord(
                  name: name,
                  bytes: size,
                  mode: 'Failed',
                  savedPath: e.toString().replaceFirst('Exception: ', ''),
                  ok: false,
                ),
              );
            });
          }
        }
      } else {
        // Native Bluetooth Object Push (works even with ZERO PC install!)
        final hid = widget.client.hid;
        final ok = hid != null ? await hid.shareViaBluetooth(path: path) : false;
        HapticFeedback.mediumImpact();
        if (mounted) {
          setState(() {
            _history.insert(
              0,
              _DropRecord(
                name: name,
                bytes: size,
                mode: ok ? 'Bluetooth Send' : 'Unavailable',
                savedPath: ok
                    ? 'Sent to Android Bluetooth share (accept on Windows)'
                    : 'Bluetooth share unavailable',
                ok: ok,
              ),
            );
          });
        }
      }
    }

    if (mounted) {
      setState(() {
        _sending = false;
        _currentFile = '';
        _progress = 0;
        _speedText = '';
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final c = widget.client;
    final wifiOk = c.isWifiConnected;

    return Container(
      decoration: const BoxDecoration(
        gradient: LinearGradient(
          colors: [Color(0xFF020617), Color(0xFF081428), Color(0xFF020617)],
          begin: Alignment.topCenter,
          end: Alignment.bottomCenter,
        ),
      ),
      child: SafeArea(
        child: Padding(
          padding: const EdgeInsets.fromLTRB(16, 12, 16, 10),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              // Header
              Row(
                children: [
                  const Text('Instant File Drop', style: TextStyle(fontSize: 22, fontWeight: FontWeight.w800)),
                  const Spacer(),
                  if (wifiOk)
                    TextButton.icon(
                      onPressed: c.openDropFolder,
                      icon: const Icon(Icons.folder_open, size: 18, color: Color(0xFF22D3EE)),
                      label: const Text('Open on PC', style: TextStyle(fontSize: 12, color: Color(0xFF67E8F9))),
                    ),
                ],
              ),
              Text(
                wifiOk
                    ? 'Hotspot Wi-Fi Pro ready • Auto-saves to Downloads\\VoicePCDrop\\'
                    : 'Direct Bluetooth Share ready • Works with zero PC install',
                style: const TextStyle(fontSize: 12, color: Colors.white60),
              ),
              const SizedBox(height: 18),

              // Best-Ever Glowing Drop Zone
              GestureDetector(
                onTap: _sending ? null : () => _pickAndDrop(forceBluetooth: false),
                child: AnimatedContainer(
                  duration: const Duration(milliseconds: 220),
                  padding: const EdgeInsets.symmetric(vertical: 34, horizontal: 20),
                  decoration: BoxDecoration(
                    gradient: RadialGradient(
                      center: Alignment.center,
                      radius: 1.0,
                      colors: [
                        (wifiOk ? const Color(0xFF0891B2) : const Color(0xFF2563EB)).withValues(alpha: 0.24),
                        const Color(0xFF0B1222),
                      ],
                    ),
                    borderRadius: BorderRadius.circular(28),
                    border: Border.all(
                      color: (wifiOk ? const Color(0xFF22D3EE) : const Color(0xFF60A5FA))
                          .withValues(alpha: _sending ? 0.9 : 0.45),
                      width: 1.8,
                    ),
                    boxShadow: [
                      BoxShadow(
                        color: (wifiOk ? const Color(0xFF06B6D4) : const Color(0xFF3B82F6))
                            .withValues(alpha: 0.18),
                        blurRadius: 28,
                        spreadRadius: 2,
                      ),
                    ],
                  ),
                  child: Column(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Container(
                        width: 78,
                        height: 78,
                        decoration: BoxDecoration(
                          shape: BoxShape.circle,
                          gradient: LinearGradient(
                            colors: wifiOk
                                ? const [Color(0xFF06B6D4), Color(0xFF0284C7)]
                                : const [Color(0xFF3B82F6), Color(0xFF1D4ED8)],
                          ),
                        ),
                        child: Icon(
                          _sending ? Icons.bolt_rounded : Icons.file_upload_rounded,
                          size: 38,
                          color: Colors.white,
                        ),
                      ),
                      const SizedBox(height: 14),
                      Text(
                        _sending
                            ? 'Sending $_currentFile'
                            : (wifiOk ? 'Tap to Drop Any File Instantly' : 'Tap to Send File via Bluetooth'),
                        style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w800),
                        textAlign: TextAlign.center,
                        overflow: TextOverflow.ellipsis,
                      ),
                      const SizedBox(height: 6),
                      if (_sending) ...[
                        ClipRRect(
                          borderRadius: BorderRadius.circular(10),
                          child: LinearProgressIndicator(
                            value: _progress > 0 ? _progress : null,
                            minHeight: 8,
                            backgroundColor: Colors.white12,
                            color: const Color(0xFF22D3EE),
                          ),
                        ),
                        const SizedBox(height: 6),
                        Text(
                          '${(_progress * 100).round()}% ${_speedText.isNotEmpty ? "• $_speedText" : ""}',
                          style: const TextStyle(fontSize: 12, color: Color(0xFF67E8F9), fontWeight: FontWeight.w600),
                        ),
                      ] else
                        const Text(
                          'Photos, videos, PDFs, APKs, zips, docs — pick one or many',
                          style: TextStyle(fontSize: 12, color: Colors.white54),
                          textAlign: TextAlign.center,
                        ),
                    ],
                  ),
                ),
              ),
              const SizedBox(height: 12),

              // Secondary transport buttons
              Row(
                children: [
                  Expanded(
                    child: OutlinedButton.icon(
                      onPressed: _sending ? null : () => _pickAndDrop(forceBluetooth: true),
                      icon: const Icon(Icons.bluetooth_rounded, size: 18),
                      label: const Text('Send via Bluetooth'),
                    ),
                  ),
                  const SizedBox(width: 8),
                  if (!wifiOk)
                    Expanded(
                      child: FilledButton.tonalIcon(
                        onPressed: widget.onOpenConnect,
                        icon: const Icon(Icons.wifi_tethering, size: 18),
                        label: const Text('Enable Fast Wi-Fi'),
                      ),
                    ),
                ],
              ),
              const SizedBox(height: 16),

              // Recent Drops History
              Row(
                children: [
                  const Text('Recent Drops', style: TextStyle(fontSize: 13, fontWeight: FontWeight.w700, color: Colors.white70)),
                  const Spacer(),
                  if (_history.isNotEmpty)
                    GestureDetector(
                      onTap: () => setState(_history.clear),
                      child: const Text('Clear', style: TextStyle(fontSize: 12, color: Color(0xFF22D3EE))),
                    ),
                ],
              ),
              const SizedBox(height: 8),
              Expanded(
                child: _history.isEmpty
                    ? Container(
                        padding: const EdgeInsets.all(16),
                        decoration: BoxDecoration(
                          color: const Color(0xFF0F172A),
                          borderRadius: BorderRadius.circular(18),
                          border: Border.all(color: const Color(0xFF1E293B)),
                        ),
                        child: const Center(
                          child: Text(
                            'Your transferred files will appear here.\n\n'
                            '• Over Hotspot Wi-Fi Pro: saves automatically at full Wi-Fi speed to Downloads\\VoicePCDrop\\\n'
                            '• Over Bluetooth: sends straight through Android Bluetooth (on Windows: Bluetooth icon → Receive a File)',
                            textAlign: TextAlign.center,
                            style: TextStyle(fontSize: 12, color: Colors.white38, height: 1.5),
                          ),
                        ),
                      )
                    : ListView.builder(
                        itemCount: _history.length,
                        itemBuilder: (_, idx) {
                          final item = _history[idx];
                          return Card(
                            color: const Color(0xFF0F172A),
                            margin: const EdgeInsets.only(bottom: 8),
                            child: ListTile(
                              leading: CircleAvatar(
                                backgroundColor: (item.ok ? const Color(0xFF10B981) : const Color(0xFFEF4444))
                                    .withValues(alpha: 0.18),
                                child: Icon(
                                  item.ok ? Icons.check_rounded : Icons.error_outline,
                                  color: item.ok ? const Color(0xFF34D399) : const Color(0xFFF87171),
                                ),
                              ),
                              title: Text(
                                item.name,
                                maxLines: 1,
                                overflow: TextOverflow.ellipsis,
                                style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w600),
                              ),
                              subtitle: Text(
                                '${_formatBytes(item.bytes)} • ${item.mode}\n${item.savedPath}',
                                maxLines: 2,
                                overflow: TextOverflow.ellipsis,
                                style: const TextStyle(fontSize: 11, color: Colors.white54),
                              ),
                            ),
                          );
                        },
                      ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
