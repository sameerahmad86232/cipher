import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import '../models/agent_models.dart';
import '../services/pc_client.dart';
import '../services/voice_service.dart';
import '../theme/apple_theme.dart';
import '../widgets/remote_deck_sheet.dart';

class VoiceScreen extends StatefulWidget {
  const VoiceScreen({
    super.key,
    required this.client,
    required this.voice,
    required this.sendScreenshotWithAi,
    required this.onOpenConnect,
    this.onOpenSettings,
  });

  final PcClient client;
  final VoiceService voice;
  final bool sendScreenshotWithAi;
  final VoidCallback onOpenConnect;
  final VoidCallback? onOpenSettings;

  @override
  State<VoiceScreen> createState() => _VoiceScreenState();
}

class _VoiceScreenState extends State<VoiceScreen> {
  final TextEditingController _textController = TextEditingController();
  bool _listening = false;
  bool _continuousMode = false;
  String _transcript = '';

  @override
  void dispose() {
    _continuousMode = false;
    _textController.dispose();
    super.dispose();
  }

  Future<void> _toggleMic() async {
    if (_listening) {
      _continuousMode = false;
      await widget.voice.stopListening();
      if (mounted) {
        setState(() => _listening = false);
      }
      if (_transcript.trim().isNotEmpty && _transcript != 'Listening...') {
        widget.client.sendVoiceCommand(
          _transcript.trim(),
          includeScreenshot: widget.sendScreenshotWithAi,
        );
      }
      return;
    }

    await _startListenPass();
  }

  Future<void> _startListenPass() async {
    setState(() {
      _listening = true;
      _transcript = 'Listening...';
    });

    final ok = await widget.voice.startListening(
      onResult: (words, isFinal) {
        if (!mounted) return;
        setState(() => _transcript = words);
        if (isFinal && words.trim().isNotEmpty) {
          setState(() => _listening = false);
          widget.client.sendVoiceCommand(
            words.trim(),
            includeScreenshot: widget.sendScreenshotWithAi,
          );
          if (_continuousMode) {
            Future<void>.delayed(const Duration(milliseconds: 650), () {
              if (mounted && _continuousMode && !_listening) {
                _startListenPass();
              }
            });
          }
        }
      },
      onStatus: (msg) {
        if (!mounted) return;
        setState(() {
          _listening = false;
          _transcript = msg;
        });
      },
    );

    if (!ok && mounted) {
      setState(() {
        _listening = false;
        _continuousMode = false;
      });
    }
  }

  void _submitTyped() {
    final text = _textController.text.trim();
    if (text.isEmpty) return;
    _textController.clear();
    widget.client.sendVoiceCommand(
      text,
      includeScreenshot: widget.sendScreenshotWithAi,
    );
  }

  Color _tierColor(LogLevel level) {
    switch (level) {
      case LogLevel.ok:
        return const Color(0xFF10B981);
      case LogLevel.warn:
        return const Color(0xFFF59E0B);
      case LogLevel.error:
        return const Color(0xFFEF4444);
      case LogLevel.info:
        return const Color(0xFF22D3EE);
    }
  }

  @override
  Widget build(BuildContext context) {
    final client = widget.client;
    final connected = client.isAnyConnected;

    return Container(
      color: AppleColors.bg,
      child: SafeArea(
        bottom: false,
        child: Padding(
          padding: const EdgeInsets.fromLTRB(16, 10, 16, 88),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              // Dynamic-Island-inspired Connection Capsule
              InkWell(
                onTap: widget.onOpenConnect,
                borderRadius: BorderRadius.circular(28),
                child: GlassSurface(
                  radius: 28,
                  padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
                  borderColor: connected
                      ? AppleColors.green.withValues(alpha: 0.45)
                      : AppleColors.hairline,
                  child: Row(
                    children: [
                      Container(
                        width: 10,
                        height: 10,
                        decoration: BoxDecoration(
                          shape: BoxShape.circle,
                          color: connected ? AppleColors.green : AppleColors.amber,
                          boxShadow: [
                            BoxShadow(
                              color: (connected ? AppleColors.green : AppleColors.amber).withValues(alpha: 0.7),
                              blurRadius: 8,
                            ),
                          ],
                        ),
                      ),
                      const SizedBox(width: 10),
                      Expanded(
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Text(
                              connected ? client.activeDeviceName : 'Not Connected',
                              style: const TextStyle(
                                fontSize: 13,
                                fontWeight: FontWeight.w700,
                                letterSpacing: -0.2,
                              ),
                              overflow: TextOverflow.ellipsis,
                            ),
                            Text(
                              client.activeTransportLabel,
                              style: const TextStyle(fontSize: 11, color: AppleColors.labelSecondary),
                              overflow: TextOverflow.ellipsis,
                            ),
                          ],
                        ),
                      ),
                      IconButton(
                        visualDensity: VisualDensity.compact,
                        tooltip: 'Control Center (Media, Slides, Macros)',
                        onPressed: () => RemoteDeckSheet.show(context, client),
                        icon: const Icon(Icons.widgets_outlined, size: 19, color: AppleColors.cyan),
                      ),
                      if (widget.onOpenSettings != null)
                        IconButton(
                          visualDensity: VisualDensity.compact,
                          tooltip: 'Settings',
                          onPressed: widget.onOpenSettings,
                          icon: const Icon(Icons.settings_outlined, size: 19, color: Colors.white70),
                        )
                      else
                        const Icon(Icons.chevron_right, size: 18, color: Colors.white54),
                    ],
                  ),
                ),
              ),
            const SizedBox(height: 10),

            // Live Screen Preview with optional 3x3 clickable grid
            if (client.screenSnapshot != null) ...[
              _ScreenGridCard(
                snapshot: client.screenSnapshot!,
                onGridTap: (cell) => client.sendAction('grid_click', {
                  'cell': cell,
                  'button': 'left',
                  'clicks': 1,
                }),
                onRefresh: () => client.requestScreenshot(
                  includeGrid: client.screenSnapshot?.hasGrid ?? false,
                ),
                onToggleGrid: () => client.requestScreenshot(
                  includeGrid: !(client.screenSnapshot?.hasGrid ?? false),
                ),
              ),
              const SizedBox(height: 10),
            ],

            // Quick Action Chips
            SizedBox(
              height: 40,
              child: ListView(
                scrollDirection: Axis.horizontal,
                children: [
                  _QuickChip(
                    icon: Icons.grid_3x3,
                    label: '3x3 Grid',
                    onTap: () => client.requestScreenshot(includeGrid: true),
                  ),
                  _QuickChip(
                    icon: Icons.search,
                    label: 'Win Search',
                    onTap: () => client.sendAction('hotkey', {'keys': ['win', 's']}),
                  ),
                  _QuickChip(
                    icon: Icons.play_arrow,
                    label: 'Play/Pause',
                    onTap: () => client.sendAction('media_control', {'command': 'play_pause'}),
                  ),
                  _QuickChip(
                    icon: Icons.volume_down,
                    label: 'Vol -',
                    onTap: () => client.sendAction('volume_change', {'delta': -10}),
                  ),
                  _QuickChip(
                    icon: Icons.volume_up,
                    label: 'Vol +',
                    onTap: () => client.sendAction('volume_change', {'delta': 10}),
                  ),
                  _QuickChip(
                    icon: Icons.volume_off,
                    label: 'Mute',
                    onTap: () => client.sendAction('volume_mute', {'muted': null}),
                  ),
                  _QuickChip(
                    icon: Icons.screenshot_monitor,
                    label: 'Screen',
                    onTap: () => client.requestScreenshot(includeGrid: false),
                  ),
                  _QuickChip(
                    icon: Icons.lock,
                    label: 'Lock',
                    onTap: () => client.sendAction('power_action', {'mode': 'lock'}),
                  ),
                ],
              ),
            ),
            const SizedBox(height: 10),

            // Transcript + Activity Log
            Expanded(
              child: Container(
                padding: const EdgeInsets.all(12),
                decoration: BoxDecoration(
                  color: const Color(0xFF0F172A),
                  borderRadius: BorderRadius.circular(16),
                  border: Border.all(color: const Color(0xFF1E293B)),
                ),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Row(
                      children: [
                        const Text(
                          'Activity',
                          style: TextStyle(fontSize: 12, fontWeight: FontWeight.w700, color: Colors.white60),
                        ),
                        const Spacer(),
                        if (client.logs.isNotEmpty)
                          GestureDetector(
                            onTap: client.clearLogs,
                            child: const Text('Clear', style: TextStyle(fontSize: 12, color: Color(0xFF22D3EE))),
                          ),
                      ],
                    ),
                    const SizedBox(height: 6),
                    if (_transcript.isNotEmpty)
                      Container(
                        margin: const EdgeInsets.only(bottom: 8),
                        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
                        decoration: BoxDecoration(
                          color: const Color(0xFF1E293B),
                          borderRadius: BorderRadius.circular(10),
                        ),
                        child: Text(
                          _transcript,
                          style: const TextStyle(fontSize: 13, color: Color(0xFF67E8F9)),
                        ),
                      ),
                    Expanded(
                      child: client.logs.isEmpty
                          ? const Center(
                              child: Text(
                                'Try saying:\n'
                                '• "Go to Windows search and search for Calculator"\n'
                                '• "Move turtle left" / "Double click"\n'
                                '• "Show grid" then "Click 5"\n'
                                '• "Type hello world and press enter"',
                                textAlign: TextAlign.center,
                                style: TextStyle(color: Colors.white38, fontSize: 13, height: 1.5),
                              ),
                            )
                          : ListView.builder(
                              itemCount: client.logs.length,
                              itemBuilder: (_, idx) {
                                final entry = client.logs[idx];
                                return Padding(
                                  padding: const EdgeInsets.symmetric(vertical: 4),
                                  child: Row(
                                    crossAxisAlignment: CrossAxisAlignment.start,
                                    children: [
                                      Container(
                                        padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
                                        margin: const EdgeInsets.only(right: 8, top: 1),
                                        decoration: BoxDecoration(
                                          color: _tierColor(entry.level).withValues(alpha: 0.16),
                                          borderRadius: BorderRadius.circular(6),
                                        ),
                                        child: Text(
                                          entry.tier.toUpperCase(),
                                          style: TextStyle(
                                            fontSize: 9,
                                            fontWeight: FontWeight.w700,
                                            color: _tierColor(entry.level),
                                          ),
                                        ),
                                      ),
                                      Expanded(
                                        child: Text(
                                          entry.message,
                                          style: const TextStyle(fontSize: 13, color: Colors.white70),
                                        ),
                                      ),
                                    ],
                                  ),
                                );
                              },
                            ),
                    ),
                  ],
                ),
              ),
            ),
            const SizedBox(height: 10),

            // Typed command bar fallback
            Row(
              children: [
                Expanded(
                  child: TextField(
                    controller: _textController,
                    onSubmitted: (_) => _submitTyped(),
                    decoration: InputDecoration(
                      hintText: 'Or type any command...',
                      hintStyle: const TextStyle(color: Colors.white38, fontSize: 13),
                      filled: true,
                      fillColor: const Color(0xFF111827),
                      contentPadding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
                      border: OutlineInputBorder(
                        borderRadius: BorderRadius.circular(14),
                        borderSide: const BorderSide(color: Color(0xFF1E293B)),
                      ),
                    ),
                  ),
                ),
                const SizedBox(width: 8),
                IconButton.filled(
                  onPressed: _submitTyped,
                  style: IconButton.styleFrom(backgroundColor: const Color(0xFF0891B2)),
                  icon: const Icon(Icons.send_rounded),
                ),
              ],
            ),
            const SizedBox(height: 12),

            // Big Push-to-Talk Mic + Red STOP button
            Row(
              mainAxisAlignment: MainAxisAlignment.center,
              children: [
                if (client.isBusy) ...[
                  FilledButton.icon(
                    onPressed: client.stopCurrentTask,
                    style: FilledButton.styleFrom(
                      backgroundColor: const Color(0xFFDC2626),
                      padding: const EdgeInsets.symmetric(horizontal: 18, vertical: 18),
                      shape: const StadiumBorder(),
                    ),
                    icon: const Icon(Icons.stop_circle_outlined),
                    label: const Text('STOP', style: TextStyle(fontWeight: FontWeight.w800)),
                  ),
                  const SizedBox(width: 14),
                ],
                IconButton.filledTonal(
                  tooltip: _continuousMode ? 'Hands-Free ON (Tap to stop)' : 'Hands-Free Continuous Voice',
                  style: IconButton.styleFrom(
                    backgroundColor: _continuousMode ? AppleColors.green.withValues(alpha: 0.25) : AppleColors.surface,
                  ),
                  onPressed: () {
                    HapticFeedback.selectionClick();
                    setState(() => _continuousMode = !_continuousMode);
                    if (_continuousMode && !_listening) {
                      _startListenPass();
                    }
                  },
                  icon: Icon(
                    _continuousMode ? Icons.hearing_rounded : Icons.all_inclusive_rounded,
                    color: _continuousMode ? AppleColors.green : Colors.white70,
                  ),
                ),
                const SizedBox(width: 14),
                GestureDetector(
                  onTap: () {
                    HapticFeedback.mediumImpact();
                    _toggleMic();
                  },
                  child: AnimatedContainer(
                    duration: const Duration(milliseconds: 200),
                    width: _listening ? 86 : 78,
                    height: _listening ? 86 : 78,
                    decoration: BoxDecoration(
                      shape: BoxShape.circle,
                      gradient: SweepGradient(
                        colors: _listening
                            ? const [Color(0xFFFF453A), Color(0xFFFF9F0A), Color(0xFFBF5AF2), Color(0xFFFF453A)]
                            : const [Color(0xFF0A84FF), Color(0xFF5E5CE6), Color(0xFF64D2FF), Color(0xFF0A84FF)],
                      ),
                      boxShadow: [
                        BoxShadow(
                          color: (_listening ? AppleColors.red : AppleColors.indigo).withValues(alpha: 0.5),
                          blurRadius: _listening ? 30 : 20,
                          spreadRadius: _listening ? 6 : 2,
                        ),
                      ],
                    ),
                    child: Container(
                      margin: const EdgeInsets.all(3),
                      decoration: const BoxDecoration(
                        shape: BoxShape.circle,
                        color: Color(0xCC0B0B0F),
                      ),
                      child: Icon(
                        _listening ? Icons.graphic_eq : Icons.mic_rounded,
                        size: 34,
                        color: Colors.white,
                      ),
                    ),
                  ),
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

class _QuickChip extends StatelessWidget {
  const _QuickChip({required this.icon, required this.label, required this.onTap});

  final IconData icon;
  final String label;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.only(right: 8),
      child: ActionChip(
        avatar: Icon(icon, size: 16, color: const Color(0xFF22D3EE)),
        label: Text(label, style: const TextStyle(fontSize: 12)),
        backgroundColor: const Color(0xFF111827),
        side: const BorderSide(color: Color(0xFF1E293B)),
        onPressed: onTap,
      ),
    );
  }
}

class _ScreenGridCard extends StatelessWidget {
  const _ScreenGridCard({
    required this.snapshot,
    required this.onGridTap,
    required this.onRefresh,
    required this.onToggleGrid,
  });

  final ScreenSnapshot snapshot;
  final void Function(int cell) onGridTap;
  final VoidCallback onRefresh;
  final VoidCallback onToggleGrid;

  @override
  Widget build(BuildContext context) {
    return ClipRRect(
      borderRadius: BorderRadius.circular(14),
      child: Stack(
        children: [
          AspectRatio(
            aspectRatio: 16 / 9,
            child: LayoutBuilder(
              builder: (context, constraints) {
                return GestureDetector(
                  onTapUp: snapshot.hasGrid
                      ? (details) {
                          final col = (details.localPosition.dx / (constraints.maxWidth / 3)).floor().clamp(0, 2);
                          final row = (details.localPosition.dy / (constraints.maxHeight / 3)).floor().clamp(0, 2);
                          onGridTap(row * 3 + col + 1);
                        }
                      : null,
                  child: Image.memory(
                    snapshot.bytes,
                    fit: BoxFit.cover,
                    gaplessPlayback: true,
                  ),
                );
              },
            ),
          ),
          Positioned(
            top: 6,
            right: 6,
            child: Row(
              children: [
                _MiniOverlayBtn(
                  icon: Icons.grid_3x3,
                  tooltip: 'Toggle 3x3 grid',
                  onTap: onToggleGrid,
                ),
                const SizedBox(width: 6),
                _MiniOverlayBtn(
                  icon: Icons.refresh,
                  tooltip: 'Refresh screen',
                  onTap: onRefresh,
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

class _MiniOverlayBtn extends StatelessWidget {
  const _MiniOverlayBtn({required this.icon, required this.tooltip, required this.onTap});

  final IconData icon;
  final String tooltip;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return Material(
      color: Colors.black54,
      borderRadius: BorderRadius.circular(8),
      child: IconButton(
        visualDensity: VisualDensity.compact,
        iconSize: 18,
        tooltip: tooltip,
        icon: Icon(icon, color: Colors.white),
        onPressed: onTap,
      ),
    );
  }
}
