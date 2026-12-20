import 'dart:async';

import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import '../services/pc_client.dart';
import '../services/storage_service.dart';
import '../theme/apple_theme.dart';
import 'workflow_builder_sheet.dart';

/// Apple Control-Center-style modal sheet combining:
///  1. Media Remote (Play/Pause, Prev/Next, Vol ±, Mute, Brightness ±, Power)
///  2. Presentation Remote (Start F5, Prev/Next Slide, Black Screen, Live Timer)
///  3. One-Tap Macros (Coding Mode, Study Mode, YouTube, Settings, Task Manager, etc.)
class RemoteDeckSheet extends StatefulWidget {
  const RemoteDeckSheet({super.key, required this.client});

  final PcClient client;

  static Future<void> show(BuildContext context, PcClient client) {
    HapticFeedback.selectionClick();
    return showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      backgroundColor: Colors.transparent,
      builder: (_) => RemoteDeckSheet(client: client),
    );
  }

  @override
  State<RemoteDeckSheet> createState() => _RemoteDeckSheetState();
}

class _RemoteDeckSheetState extends State<RemoteDeckSheet> {
  final StorageService _storage = StorageService();
  List<UserMacro> _customMacros = const [];
  List<WorkflowModel> _workflows = const [];
  int _section = 0; // 0 = Media, 1 = Slides, 2 = Macros
  Timer? _timer;
  int _elapsedSec = 0;
  bool _timerRunning = false;

  @override
  void initState() {
    super.initState();
    _loadMacros();
  }

  Future<void> _loadMacros() async {
    final loaded = await _storage.loadCustomMacros();
    final wfs = await _storage.loadWorkflows();
    if (mounted) {
      setState(() {
        _customMacros = loaded;
        _workflows = wfs;
      });
    }
  }

  Future<void> _createOrEditWorkflow([WorkflowModel? existing]) async {
    final saved = await WorkflowBuilderSheet.show(context, widget.client, existing: existing);
    if (saved == null) return;
    final updated = List<WorkflowModel>.from(_workflows);
    final idx = updated.indexWhere((w) => w.id == saved.id);
    if (idx >= 0) {
      updated[idx] = saved;
    } else {
      updated.add(saved);
    }
    await _storage.saveWorkflows(updated);
    if (mounted) setState(() => _workflows = updated);
  }

  void _runMacro(UserMacro m) {
    final c = widget.client;
    switch (m.kind) {
      case 'url':
        c.sendAction('open_url', {'url': m.value});
        break;
      case 'app':
        c.sendAction('open_app', {'name': m.value});
        break;
      case 'text':
        c.sendAction('type_text', {'text': m.value, 'press_enter': true});
        break;
      case 'hotkey':
        final keys = m.value.split('+').map((e) => e.trim().toLowerCase()).where((e) => e.isNotEmpty).toList();
        c.sendAction('hotkey', {'keys': keys});
        break;
    }
  }

  Future<void> _showAddMacroDialog() async {
    final labelCtrl = TextEditingController();
    final valueCtrl = TextEditingController();
    String kind = 'url';
    final created = await showDialog<UserMacro>(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setDlg) => AlertDialog(
          backgroundColor: AppleColors.surface,
          title: const Text('New Custom Macro'),
          content: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              TextField(
                controller: labelCtrl,
                decoration: const InputDecoration(labelText: 'Button Name (e.g. Gmail)'),
              ),
              const SizedBox(height: 8),
              DropdownButtonFormField<String>(
                initialValue: kind,
                items: const [
                  DropdownMenuItem(value: 'url', child: Text('Open URL')),
                  DropdownMenuItem(value: 'app', child: Text('Open App')),
                  DropdownMenuItem(value: 'hotkey', child: Text('Hotkey (e.g. ctrl+shift+n)')),
                  DropdownMenuItem(value: 'text', child: Text('Type Text + Enter')),
                ],
                onChanged: (v) {
                  if (v != null) setDlg(() => kind = v);
                },
              ),
              const SizedBox(height: 8),
              TextField(
                controller: valueCtrl,
                decoration: InputDecoration(
                  labelText: kind == 'url'
                      ? 'https://...'
                      : kind == 'hotkey'
                          ? 'ctrl+shift+n'
                          : 'Value',
                ),
              ),
            ],
          ),
          actions: [
            TextButton(onPressed: () => Navigator.of(ctx).pop(), child: const Text('Cancel')),
            FilledButton(
              style: FilledButton.styleFrom(backgroundColor: AppleColors.blue),
              onPressed: () {
                final l = labelCtrl.text.trim();
                final v = valueCtrl.text.trim();
                if (l.isNotEmpty && v.isNotEmpty) {
                  Navigator.of(ctx).pop(UserMacro(label: l, kind: kind, value: v));
                }
              },
              child: const Text('Save'),
            ),
          ],
        ),
      ),
    );
    labelCtrl.dispose();
    valueCtrl.dispose();
    if (created != null) {
      final updated = [..._customMacros, created];
      await _storage.saveCustomMacros(updated);
      if (mounted) setState(() => _customMacros = updated);
    }
  }

  @override
  void dispose() {
    _timer?.cancel();
    super.dispose();
  }

  void _toggleTimer() {
    HapticFeedback.selectionClick();
    if (_timerRunning) {
      _timer?.cancel();
      setState(() => _timerRunning = false);
    } else {
      setState(() => _timerRunning = true);
      _timer = Timer.periodic(const Duration(seconds: 1), (_) {
        if (mounted) setState(() => _elapsedSec++);
      });
    }
  }

  String _formatTime(int sec) {
    final m = (sec ~/ 60).toString().padLeft(2, '0');
    final s = (sec % 60).toString().padLeft(2, '0');
    return '$m:$s';
  }

  @override
  Widget build(BuildContext context) {
    final c = widget.client;
    final hid = c.hid;

    return Padding(
      padding: const EdgeInsets.fromLTRB(10, 0, 10, 12),
      child: GlassSurface(
        radius: 30,
        padding: const EdgeInsets.fromLTRB(16, 12, 16, 20),
        borderColor: Colors.white.withValues(alpha: 0.14),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Center(
              child: Container(
                width: 40,
                height: 4,
                decoration: BoxDecoration(
                  color: Colors.white24,
                  borderRadius: BorderRadius.circular(4),
                ),
              ),
            ),
            const SizedBox(height: 12),
            Row(
              children: [
                const Text(
                  'Control Center',
                  style: TextStyle(fontSize: 18, fontWeight: FontWeight.w700, letterSpacing: -0.3),
                ),
                const Spacer(),
                IconButton(
                  visualDensity: VisualDensity.compact,
                  onPressed: () => Navigator.of(context).pop(),
                  icon: const Icon(Icons.close_rounded, color: Colors.white70),
                ),
              ],
            ),
            const SizedBox(height: 8),

            // Segmented section picker
            SegmentedButton<int>(
              showSelectedIcon: false,
              segments: const [
                ButtonSegment(value: 0, label: Text('Media')),
                ButtonSegment(value: 1, label: Text('Slides')),
                ButtonSegment(value: 2, label: Text('Macros')),
              ],
              selected: {_section},
              onSelectionChanged: (s) {
                HapticFeedback.selectionClick();
                setState(() => _section = s.first);
              },
            ),
            const SizedBox(height: 14),

            if (_section == 0) ...[
              // Playback cluster
              Row(
                mainAxisAlignment: MainAxisAlignment.spaceEvenly,
                children: [
                  _CircleCtrlBtn(
                    icon: Icons.skip_previous_rounded,
                    size: 56,
                    onTap: () => c.sendAction('media_control', {'command': 'prev'}),
                  ),
                  _CircleCtrlBtn(
                    icon: Icons.play_arrow_rounded,
                    size: 72,
                    bg: AppleColors.blue,
                    onTap: () => c.sendAction('media_control', {'command': 'play_pause'}),
                  ),
                  _CircleCtrlBtn(
                    icon: Icons.skip_next_rounded,
                    size: 56,
                    onTap: () => c.sendAction('media_control', {'command': 'next'}),
                  ),
                ],
              ),
              const SizedBox(height: 14),
              Row(
                children: [
                  Expanded(
                    child: _PillActionTile(
                      icon: Icons.volume_down_rounded,
                      label: 'Vol −',
                      onTap: () => c.sendAction('volume_change', {'delta': -10}),
                    ),
                  ),
                  const SizedBox(width: 8),
                  Expanded(
                    child: _PillActionTile(
                      icon: Icons.volume_off_rounded,
                      label: 'Mute',
                      onTap: () => c.sendAction('volume_mute', {'muted': null}),
                    ),
                  ),
                  const SizedBox(width: 8),
                  Expanded(
                    child: _PillActionTile(
                      icon: Icons.volume_up_rounded,
                      label: 'Vol +',
                      onTap: () => c.sendAction('volume_change', {'delta': 10}),
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 8),
              Row(
                children: [
                  Expanded(
                    child: _PillActionTile(
                      icon: Icons.brightness_low_rounded,
                      label: 'Dim',
                      onTap: () => c.sendAction('brightness_change', {'delta': -10}),
                    ),
                  ),
                  const SizedBox(width: 8),
                  Expanded(
                    child: _PillActionTile(
                      icon: Icons.brightness_high_rounded,
                      label: 'Bright',
                      onTap: () => c.sendAction('brightness_change', {'delta': 10}),
                    ),
                  ),
                  const SizedBox(width: 8),
                  Expanded(
                    child: _PillActionTile(
                      icon: Icons.lock_rounded,
                      label: 'Lock',
                      color: AppleColors.amber,
                      onTap: () => c.sendAction('power_action', {'mode': 'lock'}),
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 10),
              if (hid != null)
                SwitchListTile(
                  contentPadding: EdgeInsets.zero,
                  title: const Text('Phone Volume Buttons → PC Volume', style: TextStyle(fontSize: 13)),
                  value: hid.volumeKeysControlPc,
                  onChanged: (v) async {
                    await hid.setVolumeKeysControlPc(v);
                    if (mounted) setState(() {});
                  },
                ),
            ] else if (_section == 1) ...[
              // Presentation Remote with timer
              Container(
                padding: const EdgeInsets.symmetric(vertical: 10, horizontal: 14),
                decoration: BoxDecoration(
                  color: AppleColors.surface,
                  borderRadius: BorderRadius.circular(18),
                  border: Border.all(color: AppleColors.hairline),
                ),
                child: Row(
                  children: [
                    Text(
                      _formatTime(_elapsedSec),
                      style: const TextStyle(
                        fontSize: 28,
                        fontWeight: FontWeight.w700,
                        fontFeatures: [FontFeature.tabularFigures()],
                      ),
                    ),
                    const Spacer(),
                    IconButton.filledTonal(
                      onPressed: _toggleTimer,
                      icon: Icon(_timerRunning ? Icons.pause_rounded : Icons.play_arrow_rounded),
                    ),
                    const SizedBox(width: 6),
                    IconButton(
                      onPressed: () {
                        _timer?.cancel();
                        setState(() {
                          _elapsedSec = 0;
                          _timerRunning = false;
                        });
                      },
                      icon: const Icon(Icons.replay_rounded, color: Colors.white60),
                    ),
                  ],
                ),
              ),
              const SizedBox(height: 12),
              Row(
                children: [
                  Expanded(
                    child: SizedBox(
                      height: 82,
                      child: FilledButton.tonalIcon(
                        onPressed: () {
                          HapticFeedback.lightImpact();
                          c.sendAction('press_key', {'key': 'left'});
                        },
                        icon: const Icon(Icons.arrow_back_rounded, size: 28),
                        label: const Text('PREV', style: TextStyle(fontWeight: FontWeight.w800)),
                      ),
                    ),
                  ),
                  const SizedBox(width: 10),
                  Expanded(
                    child: SizedBox(
                      height: 82,
                      child: FilledButton.icon(
                        style: FilledButton.styleFrom(backgroundColor: AppleColors.blue),
                        onPressed: () {
                          HapticFeedback.mediumImpact();
                          c.sendAction('press_key', {'key': 'right'});
                        },
                        icon: const Icon(Icons.arrow_forward_rounded, size: 28),
                        label: const Text('NEXT', style: TextStyle(fontWeight: FontWeight.w800)),
                      ),
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 10),
              Row(
                children: [
                  Expanded(
                    child: _PillActionTile(
                      icon: Icons.slideshow_rounded,
                      label: 'Start (F5)',
                      onTap: () => c.sendAction('press_key', {'key': 'f5'}),
                    ),
                  ),
                  const SizedBox(width: 8),
                  Expanded(
                    child: _PillActionTile(
                      icon: Icons.dark_mode_rounded,
                      label: 'Black (B)',
                      onTap: () => c.sendAction('press_key', {'key': 'b'}),
                    ),
                  ),
                  const SizedBox(width: 8),
                  Expanded(
                    child: _PillActionTile(
                      icon: Icons.exit_to_app_rounded,
                      label: 'Esc',
                      onTap: () => c.sendAction('press_key', {'key': 'esc'}),
                    ),
                  ),
                ],
              ),
            ] else ...[
              // Real Multi-Step Workflows
              Row(
                children: [
                  const Text('Workflows', style: TextStyle(fontSize: 12, fontWeight: FontWeight.w700, color: AppleColors.labelSecondary)),
                  const Spacer(),
                  TextButton.icon(
                    onPressed: () => _createOrEditWorkflow(),
                    icon: const Icon(Icons.account_tree_rounded, size: 15),
                    label: const Text('+ Workflow', style: TextStyle(fontSize: 12)),
                  ),
                ],
              ),
              if (_workflows.isNotEmpty)
                Padding(
                  padding: const EdgeInsets.only(bottom: 8),
                  child: SizedBox(
                    height: 38,
                    child: ListView(
                      scrollDirection: Axis.horizontal,
                      children: _workflows.map((wf) {
                        return Padding(
                          padding: const EdgeInsets.only(right: 6),
                          child: GestureDetector(
                            onLongPress: () => _createOrEditWorkflow(wf),
                            child: ActionChip(
                              avatar: const Icon(Icons.play_arrow_rounded, size: 16, color: AppleColors.green),
                              label: Text('${wf.name} (${wf.steps.length})', style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w600)),
                              backgroundColor: AppleColors.green.withValues(alpha: 0.14),
                              side: BorderSide(color: AppleColors.green.withValues(alpha: 0.4)),
                              onPressed: () {
                                Navigator.of(context).pop();
                                widget.client.runWorkflow(wf);
                              },
                            ),
                          ),
                        );
                      }).toList(),
                    ),
                  ),
                ),
              // User Custom Macros + Add button
              Row(
                children: [
                  const Text('My Macros', style: TextStyle(fontSize: 12, fontWeight: FontWeight.w700, color: AppleColors.labelSecondary)),
                  const Spacer(),
                  TextButton.icon(
                    onPressed: _showAddMacroDialog,
                    icon: const Icon(Icons.add_rounded, size: 16),
                    label: const Text('Add', style: TextStyle(fontSize: 12)),
                  ),
                ],
              ),
              if (_customMacros.isNotEmpty)
                Padding(
                  padding: const EdgeInsets.only(bottom: 8),
                  child: SizedBox(
                    height: 36,
                    child: ListView(
                      scrollDirection: Axis.horizontal,
                      children: _customMacros
                          .asMap()
                          .entries
                          .map(
                            (e) => Padding(
                              padding: const EdgeInsets.only(right: 6),
                              child: GestureDetector(
                                onLongPress: () async {
                                  HapticFeedback.mediumImpact();
                                  final updated = [..._customMacros]..removeAt(e.key);
                                  await _storage.saveCustomMacros(updated);
                                  if (mounted) setState(() => _customMacros = updated);
                                },
                                child: ActionChip(
                                  avatar: const Icon(Icons.bolt_rounded, size: 15, color: AppleColors.cyan),
                                  label: Text(e.value.label, style: const TextStyle(fontSize: 12)),
                                  backgroundColor: AppleColors.surfaceElevated,
                                  side: const BorderSide(color: AppleColors.hairline),
                                  onPressed: () => _runMacro(e.value),
                                ),
                              ),
                            ),
                          )
                          .toList(),
                    ),
                  ),
                ),
              // One-Tap Macros Grid
              GridView.count(
                shrinkWrap: true,
                physics: const NeverScrollableScrollPhysics(),
                crossAxisCount: 3,
                crossAxisSpacing: 8,
                mainAxisSpacing: 8,
                childAspectRatio: 1.35,
                children: [
                  _MacroTile(
                    icon: Icons.code_rounded,
                    label: 'VS Code',
                    onTap: () => c.sendAction('open_app', {'name': 'Visual Studio Code'}),
                  ),
                  _MacroTile(
                    icon: Icons.terminal_rounded,
                    label: 'Terminal',
                    onTap: () => c.sendAction('open_app', {'name': 'Terminal'}),
                  ),
                  _MacroTile(
                    icon: Icons.play_circle_fill_rounded,
                    label: 'YouTube',
                    color: AppleColors.red,
                    onTap: () => c.sendAction('open_url', {'url': 'https://www.youtube.com'}),
                  ),
                  _MacroTile(
                    icon: Icons.desktop_windows_rounded,
                    label: 'Desktop',
                    onTap: () => c.sendAction('hotkey', {'keys': ['win', 'd']}),
                  ),
                  _MacroTile(
                    icon: Icons.view_carousel_rounded,
                    label: 'Task View',
                    onTap: () => c.sendAction('hotkey', {'keys': ['win', 'tab']}),
                  ),
                  _MacroTile(
                    icon: Icons.monitor_heart_rounded,
                    label: 'Task Mgr',
                    onTap: () => c.sendAction('hotkey', {'keys': ['ctrl', 'shift', 'esc']}),
                  ),
                  _MacroTile(
                    icon: Icons.screenshot_rounded,
                    label: 'Snip',
                    onTap: () => c.requestScreenshot(includeGrid: false),
                  ),
                  _MacroTile(
                    icon: Icons.folder_rounded,
                    label: 'Downloads',
                    onTap: () => c.sendAction('open_drop_folder', const {}),
                  ),
                  _MacroTile(
                    icon: Icons.settings_rounded,
                    label: 'Win Set.',
                    onTap: () => c.sendAction('open_app', {'name': 'ms-settings:'}),
                  ),
                  _MacroTile(
                    icon: Icons.bedtime_rounded,
                    label: 'Sleep',
                    color: AppleColors.indigo,
                    onTap: () {
                      Navigator.of(context).pop();
                      c.sendAction('power_action', {'mode': 'sleep'});
                    },
                  ),
                  _MacroTile(
                    icon: Icons.restart_alt_rounded,
                    label: 'Restart',
                    color: AppleColors.amber,
                    onTap: () {
                      Navigator.of(context).pop();
                      c.sendAction('power_action', {'mode': 'restart'});
                    },
                  ),
                  _MacroTile(
                    icon: Icons.power_settings_new_rounded,
                    label: 'Shutdown',
                    color: AppleColors.red,
                    onTap: () {
                      Navigator.of(context).pop();
                      c.sendAction('power_action', {'mode': 'shutdown'});
                    },
                  ),
                ],
              ),
            ],
          ],
        ),
      ),
    );
  }
}

class _CircleCtrlBtn extends StatelessWidget {
  const _CircleCtrlBtn({
    required this.icon,
    required this.size,
    required this.onTap,
    this.bg,
  });

  final IconData icon;
  final double size;
  final VoidCallback onTap;
  final Color? bg;

  @override
  Widget build(BuildContext context) {
    return Material(
      color: bg ?? AppleColors.surfaceElevated,
      shape: const CircleBorder(),
      child: InkWell(
        customBorder: const CircleBorder(),
        onTap: () {
          HapticFeedback.lightImpact();
          onTap();
        },
        child: SizedBox(
          width: size,
          height: size,
          child: Icon(icon, size: size * 0.46, color: Colors.white),
        ),
      ),
    );
  }
}

class _PillActionTile extends StatelessWidget {
  const _PillActionTile({
    required this.icon,
    required this.label,
    required this.onTap,
    this.color,
  });

  final IconData icon;
  final String label;
  final VoidCallback onTap;
  final Color? color;

  @override
  Widget build(BuildContext context) {
    return Material(
      color: AppleColors.surfaceElevated,
      borderRadius: BorderRadius.circular(14),
      child: InkWell(
        borderRadius: BorderRadius.circular(14),
        onTap: () {
          HapticFeedback.selectionClick();
          onTap();
        },
        child: Padding(
          padding: const EdgeInsets.symmetric(vertical: 12),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Icon(icon, size: 20, color: color ?? Colors.white),
              const SizedBox(height: 3),
              Text(label, style: const TextStyle(fontSize: 11, fontWeight: FontWeight.w600)),
            ],
          ),
        ),
      ),
    );
  }
}

class _MacroTile extends StatelessWidget {
  const _MacroTile({
    required this.icon,
    required this.label,
    required this.onTap,
    this.color,
  });

  final IconData icon;
  final String label;
  final VoidCallback onTap;
  final Color? color;

  @override
  Widget build(BuildContext context) {
    return Material(
      color: AppleColors.surfaceElevated,
      borderRadius: BorderRadius.circular(16),
      child: InkWell(
        borderRadius: BorderRadius.circular(16),
        onTap: () {
          HapticFeedback.lightImpact();
          onTap();
        },
        child: Column(
          mainAxisAlignment: MainAxisAlignment.center,
          children: [
            Icon(icon, size: 22, color: color ?? AppleColors.cyan),
            const SizedBox(height: 5),
            Text(label, style: const TextStyle(fontSize: 11, fontWeight: FontWeight.w600)),
          ],
        ),
      ),
    );
  }
}
