import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import '../services/pc_client.dart';
import '../services/storage_service.dart';
import '../theme/apple_theme.dart';

/// Apple-styled Real Multi-Step Workflow Builder.
/// Lets users create, reorder, edit, delete, and live-run multi-step PC automations
/// (including Ollama AI steps) over Bluetooth HID or Wi-Fi Pro.
class WorkflowBuilderSheet extends StatefulWidget {
  const WorkflowBuilderSheet({
    super.key,
    required this.client,
    this.initialWorkflow,
  });

  final PcClient client;
  final WorkflowModel? initialWorkflow;

  static Future<WorkflowModel?> show(
    BuildContext context,
    PcClient client, {
    WorkflowModel? existing,
  }) {
    HapticFeedback.selectionClick();
    return showModalBottomSheet<WorkflowModel>(
      context: context,
      isScrollControlled: true,
      backgroundColor: Colors.transparent,
      builder: (_) => WorkflowBuilderSheet(client: client, initialWorkflow: existing),
    );
  }

  @override
  State<WorkflowBuilderSheet> createState() => _WorkflowBuilderSheetState();
}

class _WorkflowBuilderSheetState extends State<WorkflowBuilderSheet> {
  late final TextEditingController _nameCtrl;
  final TextEditingController _stepValCtrl = TextEditingController();
  late List<WorkflowStep> _steps;
  String _newKind = 'open_app';

  static const _stepKinds = [
    ('open_app', 'Open App', 'e.g. Visual Studio Code'),
    ('open_url', 'Open URL', 'https://youtube.com'),
    ('web_search', 'Google Search', 'e.g. kashmiri poems'),
    ('type_text', 'Type Text + Enter', 'e.g. Hello world'),
    ('hotkey', 'Hotkey', 'e.g. win+d or ctrl+shift+n'),
    ('press_key', 'Press Key', 'e.g. enter, f5, f11, esc'),
    ('volume', 'Volume Change', 'e.g. +10 or -20'),
    ('media', 'Media Control', 'play_pause, next, prev'),
    ('wait', 'Wait (seconds)', 'e.g. 1.5'),
    ('ollama', 'Ollama AI Step', 'e.g. open notepad and write a greeting'),
  ];

  @override
  void initState() {
    super.initState();
    _nameCtrl = TextEditingController(text: widget.initialWorkflow?.name ?? '');
    _steps = List<WorkflowStep>.from(widget.initialWorkflow?.steps ?? const []);
  }

  @override
  void dispose() {
    _nameCtrl.dispose();
    _stepValCtrl.dispose();
    super.dispose();
  }

  String _hintFor(String kind) {
    return _stepKinds.firstWhere((e) => e.$1 == kind, orElse: () => _stepKinds.first).$3;
  }

  void _addStep() {
    final val = _stepValCtrl.text.trim();
    if (val.isEmpty) return;
    HapticFeedback.lightImpact();
    setState(() {
      _steps.add(WorkflowStep(kind: _newKind, value: val));
      _stepValCtrl.clear();
    });
  }

  void _moveStep(int idx, int delta) {
    final target = idx + delta;
    if (target < 0 || target >= _steps.length) return;
    HapticFeedback.selectionClick();
    setState(() {
      final item = _steps.removeAt(idx);
      _steps.insert(target, item);
    });
  }

  void _save() {
    final name = _nameCtrl.text.trim();
    if (name.isEmpty || _steps.isEmpty) return;
    HapticFeedback.mediumImpact();
    final wf = WorkflowModel(
      id: widget.initialWorkflow?.id ?? 'wf_${DateTime.now().millisecondsSinceEpoch}',
      name: name,
      steps: List<WorkflowStep>.unmodifiable(_steps),
    );
    Navigator.of(context).pop(wf);
  }

  @override
  Widget build(BuildContext context) {
    final bottomInset = MediaQuery.of(context).viewInsets.bottom;

    return Padding(
      padding: EdgeInsets.fromLTRB(10, 48, 10, bottomInset + 10),
      child: GlassSurface(
        radius: 30,
        padding: const EdgeInsets.fromLTRB(16, 12, 16, 16),
        borderColor: Colors.white.withValues(alpha: 0.16),
        child: SingleChildScrollView(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Center(
                child: Container(
                  width: 40,
                  height: 4,
                  decoration: BoxDecoration(color: Colors.white24, borderRadius: BorderRadius.circular(4)),
                ),
              ),
              const SizedBox(height: 10),
              Row(
                children: [
                  const Text(
                    'Workflow Builder',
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

              TextField(
                controller: _nameCtrl,
                decoration: InputDecoration(
                  labelText: 'Workflow Name',
                  hintText: 'e.g. Morning Coding Setup',
                  filled: true,
                  fillColor: AppleColors.surface,
                  border: OutlineInputBorder(borderRadius: BorderRadius.circular(14)),
                ),
              ),
              const SizedBox(height: 12),

              // Add-step builder row
              const Text(
                'Add Step',
                style: TextStyle(fontSize: 12, fontWeight: FontWeight.w700, color: AppleColors.labelSecondary),
              ),
              const SizedBox(height: 6),
              DropdownButtonFormField<String>(
                initialValue: _newKind,
                dropdownColor: AppleColors.surface,
                decoration: InputDecoration(
                  filled: true,
                  fillColor: AppleColors.surface,
                  contentPadding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
                  border: OutlineInputBorder(borderRadius: BorderRadius.circular(14)),
                ),
                items: _stepKinds
                    .map((k) => DropdownMenuItem(value: k.$1, child: Text(k.$2, style: const TextStyle(fontSize: 13))))
                    .toList(),
                onChanged: (v) {
                  if (v != null) setState(() => _newKind = v);
                },
              ),
              const SizedBox(height: 8),
              Row(
                children: [
                  Expanded(
                    child: TextField(
                      controller: _stepValCtrl,
                      onSubmitted: (_) => _addStep(),
                      decoration: InputDecoration(
                        hintText: _hintFor(_newKind),
                        filled: true,
                        fillColor: AppleColors.surface,
                        contentPadding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
                        border: OutlineInputBorder(borderRadius: BorderRadius.circular(14)),
                      ),
                    ),
                  ),
                  const SizedBox(width: 8),
                  FilledButton.icon(
                    style: FilledButton.styleFrom(
                      backgroundColor: AppleColors.blue,
                      padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 12),
                      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
                    ),
                    onPressed: _addStep,
                    icon: const Icon(Icons.add_rounded, size: 18),
                    label: const Text('Add'),
                  ),
                ],
              ),
              const SizedBox(height: 12),

              // Ordered step chain preview
              Text(
                'Steps (${_steps.length})',
                style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w700, color: AppleColors.labelSecondary),
              ),
              const SizedBox(height: 6),
              if (_steps.isEmpty)
                Container(
                  padding: const EdgeInsets.all(14),
                  decoration: BoxDecoration(
                    color: AppleColors.surface,
                    borderRadius: BorderRadius.circular(14),
                    border: Border.all(color: AppleColors.hairline),
                  ),
                  child: const Text(
                    'Add 1 or more steps above to build a real automation.',
                    style: TextStyle(fontSize: 12, color: AppleColors.labelTertiary),
                    textAlign: TextAlign.center,
                  ),
                )
              else
                ..._steps.asMap().entries.map((entry) {
                  final i = entry.key;
                  final step = entry.value;
                  return Container(
                    margin: const EdgeInsets.only(bottom: 6),
                    padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
                    decoration: BoxDecoration(
                      color: AppleColors.surfaceElevated,
                      borderRadius: BorderRadius.circular(12),
                      border: Border.all(color: AppleColors.hairline),
                    ),
                    child: Row(
                      children: [
                        CircleAvatar(
                          radius: 12,
                          backgroundColor: AppleColors.blue.withValues(alpha: 0.25),
                          child: Text(
                            '${i + 1}',
                            style: const TextStyle(fontSize: 11, fontWeight: FontWeight.w700, color: AppleColors.cyan),
                          ),
                        ),
                        const SizedBox(width: 8),
                        Expanded(
                          child: Text(
                            step.displayLabel,
                            style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w500),
                            overflow: TextOverflow.ellipsis,
                          ),
                        ),
                        IconButton(
                          visualDensity: VisualDensity.compact,
                          iconSize: 18,
                          icon: const Icon(Icons.arrow_upward_rounded, color: Colors.white54),
                          onPressed: i == 0 ? null : () => _moveStep(i, -1),
                        ),
                        IconButton(
                          visualDensity: VisualDensity.compact,
                          iconSize: 18,
                          icon: const Icon(Icons.arrow_downward_rounded, color: Colors.white54),
                          onPressed: i == _steps.length - 1 ? null : () => _moveStep(i, 1),
                        ),
                        IconButton(
                          visualDensity: VisualDensity.compact,
                          iconSize: 18,
                          icon: const Icon(Icons.delete_outline, color: AppleColors.red),
                          onPressed: () => setState(() => _steps.removeAt(i)),
                        ),
                      ],
                    ),
                  );
                }),
              const SizedBox(height: 12),

              FilledButton.icon(
                style: FilledButton.styleFrom(
                  backgroundColor: AppleColors.green,
                  foregroundColor: Colors.black,
                  padding: const EdgeInsets.symmetric(vertical: 14),
                  shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(16)),
                ),
                onPressed: (_nameCtrl.text.trim().isNotEmpty || _steps.isNotEmpty) ? _save : null,
                icon: const Icon(Icons.check_rounded),
                label: const Text('Save Workflow', style: TextStyle(fontWeight: FontWeight.w800)),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
