import 'dart:async';

import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import '../services/pc_client.dart';

enum _TapClickMode { left, doubleClick, right }

class ScreenShareScreen extends StatefulWidget {
  const ScreenShareScreen({
    super.key,
    required this.client,
    required this.onOpenConnect,
    this.isFullscreen = false,
    this.onToggleFullscreen,
  });

  final PcClient client;
  final VoidCallback onOpenConnect;
  final bool isFullscreen;
  final VoidCallback? onToggleFullscreen;

  @override
  State<ScreenShareScreen> createState() => _ScreenShareScreenState();
}

class _ScreenShareScreenState extends State<ScreenShareScreen> {
  Timer? _streamTimer;
  bool _streaming = false;
  bool _showGrid = false;
  int _fps = 2;
  _TapClickMode _tapMode = _TapClickMode.left;
  Offset? _lastTapDot;
  Timer? _dotTimer;

  @override
  void dispose() {
    _streamTimer?.cancel();
    _dotTimer?.cancel();
    super.dispose();
  }

  void _setStreaming(bool active) {
    _streamTimer?.cancel();
    setState(() => _streaming = active);
    if (active && widget.client.isWifiConnected) {
      widget.client.requestScreenshot(includeGrid: _showGrid);
      final intervalMs = (1000 / _fps).round().clamp(250, 2000);
      _streamTimer = Timer.periodic(Duration(milliseconds: intervalMs), (_) {
        if (!mounted || !widget.client.isWifiConnected) {
          _streamTimer?.cancel();
          if (mounted) setState(() => _streaming = false);
          return;
        }
        widget.client.requestScreenshot(includeGrid: _showGrid);
      });
    }
  }

  void _cycleFps() {
    const options = [1, 2, 4];
    final nextIdx = (options.indexOf(_fps) + 1) % options.length;
    setState(() => _fps = options[nextIdx]);
    if (_streaming) _setStreaming(true);
    HapticFeedback.selectionClick();
  }

  void _handleScreenTap(TapUpDetails details, Size viewSize, int remoteW, int remoteH) {
    if (!widget.client.isWifiConnected) return;
    HapticFeedback.lightImpact();

    setState(() => _lastTapDot = details.localPosition);
    _dotTimer?.cancel();
    _dotTimer = Timer(const Duration(milliseconds: 500), () {
      if (mounted) setState(() => _lastTapDot = null);
    });

    if (_showGrid) {
      final col = (details.localPosition.dx / (viewSize.width / 3)).floor().clamp(0, 2);
      final row = (details.localPosition.dy / (viewSize.height / 3)).floor().clamp(0, 2);
      final cell = row * 3 + col + 1;
      widget.client.sendAction('grid_click', {
        'cell': cell,
        'button': _tapMode == _TapClickMode.right ? 'right' : 'left',
        'clicks': _tapMode == _TapClickMode.doubleClick ? 2 : 1,
      });
      return;
    }

    final nx = (details.localPosition.dx / viewSize.width).clamp(0.0, 1.0);
    final ny = (details.localPosition.dy / viewSize.height).clamp(0.0, 1.0);
    final absX = (nx * remoteW).round();
    final absY = (ny * remoteH).round();
    widget.client.sendAction('move_cursor_abs', {'x': absX, 'y': absY});
    widget.client.sendAction('click', {
      'button': _tapMode == _TapClickMode.right ? 'right' : 'left',
      'clicks': _tapMode == _TapClickMode.doubleClick ? 2 : 1,
    });
  }

  @override
  Widget build(BuildContext context) {
    final c = widget.client;
    final wifiOk = c.isWifiConnected;
    final shot = c.screenSnapshot;

    return Container(
      decoration: const BoxDecoration(
        gradient: LinearGradient(
          colors: [Color(0xFF020617), Color(0xFF071124), Color(0xFF020617)],
          begin: Alignment.topCenter,
          end: Alignment.bottomCenter,
        ),
      ),
      child: SafeArea(
        child: Padding(
          padding: const EdgeInsets.fromLTRB(12, 8, 12, 10),
          child: Column(
            children: [
              // Floating Top Bar
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
                decoration: BoxDecoration(
                  color: const Color(0xFF0F172A).withValues(alpha: 0.9),
                  borderRadius: BorderRadius.circular(18),
                  border: Border.all(color: Colors.white.withValues(alpha: 0.08)),
                ),
                child: Row(
                  children: [
                    Icon(
                      _streaming ? Icons.cast_connected : Icons.screen_share_rounded,
                      size: 18,
                      color: _streaming ? const Color(0xFF10B981) : const Color(0xFF22D3EE),
                    ),
                    const SizedBox(width: 8),
                    Expanded(
                      child: Text(
                        _streaming ? 'LIVE • $_fps FPS' : 'Live Screen Share',
                        style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w700),
                      ),
                    ),
                    if (wifiOk) ...[
                      TextButton(
                        onPressed: _cycleFps,
                        child: Text('${_fps}fps', style: const TextStyle(fontSize: 12, color: Color(0xFF67E8F9))),
                      ),
                      IconButton(
                        visualDensity: VisualDensity.compact,
                        tooltip: 'Toggle 3x3 grid',
                        onPressed: () {
                          HapticFeedback.selectionClick();
                          setState(() => _showGrid = !_showGrid);
                          c.requestScreenshot(includeGrid: _showGrid);
                        },
                        icon: Icon(
                          Icons.grid_3x3,
                          size: 19,
                          color: _showGrid ? const Color(0xFF22D3EE) : Colors.white70,
                        ),
                      ),
                    ],
                    if (widget.onToggleFullscreen != null)
                      IconButton(
                        visualDensity: VisualDensity.compact,
                        tooltip: widget.isFullscreen ? 'Exit full screen' : 'Full screen',
                        onPressed: () {
                          HapticFeedback.selectionClick();
                          widget.onToggleFullscreen!();
                        },
                        icon: Icon(
                          widget.isFullscreen ? Icons.close_fullscreen : Icons.open_in_full,
                          size: 19,
                          color: widget.isFullscreen ? const Color(0xFF22D3EE) : Colors.white70,
                        ),
                      ),
                  ],
                ),
              ),
              const SizedBox(height: 10),

              // Main Screen Canvas
              Expanded(
                child: !wifiOk
                    ? _NotConnectedCard(onOpenConnect: widget.onOpenConnect)
                    : Container(
                        decoration: BoxDecoration(
                          color: const Color(0xFF040812),
                          borderRadius: BorderRadius.circular(20),
                          border: Border.all(
                            color: _streaming
                                ? const Color(0xFF10B981).withValues(alpha: 0.45)
                                : Colors.white.withValues(alpha: 0.12),
                          ),
                        ),
                        child: ClipRRect(
                          borderRadius: BorderRadius.circular(20),
                          child: shot == null
                              ? Center(
                                  child: Column(
                                    mainAxisSize: MainAxisSize.min,
                                    children: [
                                      const Icon(Icons.desktop_windows_outlined, size: 52, color: Colors.white24),
                                      const SizedBox(height: 12),
                                      const Text(
                                        'Tap Start Live Share to mirror your laptop',
                                        style: TextStyle(color: Colors.white54, fontSize: 13),
                                      ),
                                      const SizedBox(height: 16),
                                      FilledButton.icon(
                                        onPressed: () => _setStreaming(true),
                                        style: FilledButton.styleFrom(backgroundColor: const Color(0xFF0891B2)),
                                        icon: const Icon(Icons.play_arrow_rounded),
                                        label: const Text('Start Live Share'),
                                      ),
                                    ],
                                  ),
                                )
                              : Center(
                                  child: InteractiveViewer(
                                    minScale: 1.0,
                                    maxScale: 4.0,
                                    child: AspectRatio(
                                      aspectRatio: (shot.width / shot.height).clamp(0.5, 3.0),
                                      child: LayoutBuilder(
                                        builder: (context, constraints) {
                                          final size = Size(constraints.maxWidth, constraints.maxHeight);
                                          return GestureDetector(
                                            onTapUp: (d) => _handleScreenTap(d, size, shot.width, shot.height),
                                            child: Stack(
                                              fit: StackFit.expand,
                                              children: [
                                                Image.memory(
                                                  shot.bytes,
                                                  fit: BoxFit.contain,
                                                  gaplessPlayback: true,
                                                ),
                                                if (_lastTapDot != null)
                                                  Positioned(
                                                    left: _lastTapDot!.dx - 16,
                                                    top: _lastTapDot!.dy - 16,
                                                    child: Container(
                                                      width: 32,
                                                      height: 32,
                                                      decoration: BoxDecoration(
                                                        shape: BoxShape.circle,
                                                        border: Border.all(color: const Color(0xFF22D3EE), width: 2.5),
                                                        color: const Color(0xFF22D3EE).withValues(alpha: 0.25),
                                                      ),
                                                    ),
                                                  ),
                                              ],
                                            ),
                                          );
                                        },
                                      ),
                                    ),
                                  ),
                                ),
                        ),
                      ),
              ),
              const SizedBox(height: 10),

              // Bottom Control Bar
              if (wifiOk)
                Row(
                  children: [
                    Expanded(
                      flex: 2,
                      child: FilledButton.icon(
                        onPressed: () {
                          HapticFeedback.mediumImpact();
                          _setStreaming(!_streaming);
                        },
                        style: FilledButton.styleFrom(
                          backgroundColor: _streaming ? const Color(0xFFDC2626) : const Color(0xFF0891B2),
                          padding: const EdgeInsets.symmetric(vertical: 13),
                          shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
                        ),
                        icon: Icon(_streaming ? Icons.pause_rounded : Icons.play_arrow_rounded),
                        label: Text(
                          _streaming ? 'Pause' : 'Start Live',
                          style: const TextStyle(fontWeight: FontWeight.w700),
                        ),
                      ),
                    ),
                    const SizedBox(width: 8),
                    _ModeBtn(
                      label: 'L',
                      tooltip: 'Tap sends Left Click',
                      selected: _tapMode == _TapClickMode.left,
                      onTap: () => setState(() => _tapMode = _TapClickMode.left),
                    ),
                    const SizedBox(width: 6),
                    _ModeBtn(
                      label: '2×',
                      tooltip: 'Tap sends Double Click',
                      selected: _tapMode == _TapClickMode.doubleClick,
                      onTap: () => setState(() => _tapMode = _TapClickMode.doubleClick),
                    ),
                    const SizedBox(width: 6),
                    _ModeBtn(
                      label: 'R',
                      tooltip: 'Tap sends Right Click',
                      selected: _tapMode == _TapClickMode.right,
                      onTap: () => setState(() => _tapMode = _TapClickMode.right),
                    ),
                    const SizedBox(width: 6),
                    IconButton.filledTonal(
                      tooltip: 'Capture single frame',
                      onPressed: () => c.requestScreenshot(includeGrid: _showGrid),
                      icon: const Icon(Icons.refresh),
                    ),
                  ],
                ),
            ],
          ),
        ),
      ),
    );
  }
}

class _ModeBtn extends StatelessWidget {
  const _ModeBtn({
    required this.label,
    required this.tooltip,
    required this.selected,
    required this.onTap,
  });

  final String label;
  final String tooltip;
  final bool selected;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return Tooltip(
      message: tooltip,
      child: Material(
        color: selected ? const Color(0xFF0891B2).withValues(alpha: 0.35) : const Color(0xFF111827),
        borderRadius: BorderRadius.circular(12),
        child: InkWell(
          borderRadius: BorderRadius.circular(12),
          onTap: () {
            HapticFeedback.selectionClick();
            onTap();
          },
          child: Container(
            width: 42,
            height: 44,
            alignment: Alignment.center,
            decoration: BoxDecoration(
              borderRadius: BorderRadius.circular(12),
              border: Border.all(
                color: selected ? const Color(0xFF22D3EE) : Colors.white.withValues(alpha: 0.12),
              ),
            ),
            child: Text(
              label,
              style: TextStyle(
                fontWeight: FontWeight.w800,
                color: selected ? const Color(0xFF67E8F9) : Colors.white70,
              ),
            ),
          ),
        ),
      ),
    );
  }
}

class _NotConnectedCard extends StatelessWidget {
  const _NotConnectedCard({required this.onOpenConnect});
  final VoidCallback onOpenConnect;

  @override
  Widget build(BuildContext context) {
    return Center(
      child: Container(
        margin: const EdgeInsets.all(16),
        padding: const EdgeInsets.all(22),
        decoration: BoxDecoration(
          color: const Color(0xFF0F172A),
          borderRadius: BorderRadius.circular(24),
          border: Border.all(color: const Color(0xFF1E293B)),
        ),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Container(
              padding: const EdgeInsets.all(16),
              decoration: BoxDecoration(
                shape: BoxShape.circle,
                color: const Color(0xFF0891B2).withValues(alpha: 0.15),
              ),
              child: const Icon(Icons.screen_share_rounded, size: 42, color: Color(0xFF22D3EE)),
            ),
            const SizedBox(height: 16),
            const Text(
              'Live Screen Share (Wi-Fi Pro)',
              style: TextStyle(fontSize: 17, fontWeight: FontWeight.w800),
              textAlign: TextAlign.center,
            ),
            const SizedBox(height: 8),
            const Text(
              'Bluetooth HID is one-way (Phone → PC), so seeing your live laptop screen needs VoicePCControl.exe connected over your phone hotspot.\n\nOnce connected, you can pinch-zoom, tap directly on screen to click, or toggle the 3×3 grid!',
              textAlign: TextAlign.center,
              style: TextStyle(fontSize: 13, color: Colors.white60, height: 1.45),
            ),
            const SizedBox(height: 18),
            FilledButton.icon(
              onPressed: onOpenConnect,
              style: FilledButton.styleFrom(
                backgroundColor: const Color(0xFF0891B2),
                padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 12),
              ),
              icon: const Icon(Icons.wifi_tethering),
              label: const Text('Connect Wi-Fi Pro'),
            ),
          ],
        ),
      ),
    );
  }
}
