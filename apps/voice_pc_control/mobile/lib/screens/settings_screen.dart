import 'package:material_ui/material_ui.dart';

import '../services/pc_client.dart';
import '../services/storage_service.dart';
import '../theme/apple_theme.dart';

class SettingsScreen extends StatefulWidget {
  const SettingsScreen({
    super.key,
    required this.client,
    required this.sendScreenshotWithAi,
    required this.onToggleScreenshotAi,
    required this.onForgetLaptop,
  });

  final PcClient client;
  final bool sendScreenshotWithAi;
  final ValueChanged<bool> onToggleScreenshotAi;
  final VoidCallback onForgetLaptop;

  @override
  State<SettingsScreen> createState() => _SettingsScreenState();
}

class _SettingsScreenState extends State<SettingsScreen> {
  final StorageService _storage = StorageService();
  late final TextEditingController _ollamaUrlCtrl;
  late final TextEditingController _ollamaModelCtrl;
  bool _ollamaEnabled = true;
  bool _fetchingModels = false;
  String? _ollamaStatus;

  static const _modes = [
    ('auto', 'Auto (Offline → Ollama → Free Cloud)'),
    ('offline', 'Offline Rules Only (Zero AI, Fastest)'),
    ('ollama', 'Ollama Local (100% Free & Offline)'),
    ('gemini', 'Gemini Free Tier (API key on PC)'),
    ('groq', 'Groq Free Tier (API key on PC)'),
    ('openrouter', 'OpenRouter Free Tier (API key on PC)'),
  ];

  @override
  void initState() {
    super.initState();
    final cfg = widget.client.ollamaConfig;
    _ollamaEnabled = cfg.enabled;
    _ollamaUrlCtrl = TextEditingController(text: cfg.url);
    _ollamaModelCtrl = TextEditingController(text: cfg.model);
  }

  @override
  void dispose() {
    _ollamaUrlCtrl.dispose();
    _ollamaModelCtrl.dispose();
    super.dispose();
  }

  Future<void> _saveOllama() async {
    final cfg = OllamaConfig(
      enabled: _ollamaEnabled,
      url: _ollamaUrlCtrl.text.trim(),
      model: _ollamaModelCtrl.text.trim().isEmpty ? 'qwen2.5:3b' : _ollamaModelCtrl.text.trim(),
    );
    await _storage.saveOllamaConfig(cfg);
    widget.client.applyOllamaConfig(cfg, pushToAgent: true);
    if (mounted) {
      setState(() => _ollamaStatus = 'Saved Ollama settings (${cfg.model})');
    }
  }

  Future<void> _fetchModels() async {
    setState(() {
      _fetchingModels = true;
      _ollamaStatus = 'Checking Ollama /api/tags...';
    });
    try {
      final models = await widget.client.fetchOllamaModels(urlOverride: _ollamaUrlCtrl.text.trim());
      if (!mounted) return;
      if (models.isEmpty) {
        setState(() => _ollamaStatus = 'Connected! No models pulled yet — run: ollama pull qwen2.5:3b');
      } else {
        if (!models.contains(_ollamaModelCtrl.text.trim())) {
          _ollamaModelCtrl.text = models.first;
        }
        await _saveOllama();
        if (mounted) {
          setState(() => _ollamaStatus = 'Connected! Found ${models.length} model(s).');
        }
      }
    } catch (e) {
      if (mounted) {
        setState(() => _ollamaStatus = 'Failed: ${e.toString().replaceFirst('Exception: ', '')}');
      }
    } finally {
      if (mounted) setState(() => _fetchingModels = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final client = widget.client;
    final discoveredModels = client.ollamaModels;

    return SafeArea(
      child: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          const Text('Settings & Cheat Sheet', style: TextStyle(fontSize: 20, fontWeight: FontWeight.w700)),
          const SizedBox(height: 16),

          // REAL OLLAMA LOCAL AI CARD
          GlassSurface(
            radius: 20,
            padding: const EdgeInsets.all(14),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Row(
                  children: [
                    const Icon(Icons.memory_rounded, color: AppleColors.cyan, size: 22),
                    const SizedBox(width: 8),
                    const Expanded(
                      child: Text(
                        'Ollama Local AI (Real)',
                        style: TextStyle(fontSize: 15, fontWeight: FontWeight.w700),
                      ),
                    ),
                    Switch(
                      value: _ollamaEnabled,
                      onChanged: (v) async {
                        setState(() => _ollamaEnabled = v);
                        await _saveOllama();
                      },
                    ),
                  ],
                ),
                const Text(
                  'Runs 100% free & offline on your laptop. For direct phone→Ollama over hotspot, start Ollama with OLLAMA_HOST=0.0.0.0.',
                  style: TextStyle(fontSize: 11, color: AppleColors.labelSecondary),
                ),
                const SizedBox(height: 10),
                TextField(
                  controller: _ollamaUrlCtrl,
                  decoration: InputDecoration(
                    labelText: 'Ollama URL',
                    hintText: 'http://192.168.43.10:11434',
                    filled: true,
                    fillColor: AppleColors.surface,
                    border: OutlineInputBorder(borderRadius: BorderRadius.circular(12)),
                  ),
                ),
                const SizedBox(height: 8),
                TextField(
                  controller: _ollamaModelCtrl,
                  decoration: InputDecoration(
                    labelText: 'Model Name',
                    hintText: 'qwen2.5:3b',
                    filled: true,
                    fillColor: AppleColors.surface,
                    border: OutlineInputBorder(borderRadius: BorderRadius.circular(12)),
                  ),
                ),
                if (discoveredModels.isNotEmpty) ...[
                  const SizedBox(height: 8),
                  Wrap(
                    spacing: 6,
                    runSpacing: 6,
                    children: discoveredModels
                        .map(
                          (m) => ChoiceChip(
                            label: Text(m, style: const TextStyle(fontSize: 11)),
                            selected: _ollamaModelCtrl.text.trim() == m,
                            onSelected: (_) {
                              _ollamaModelCtrl.text = m;
                              _saveOllama();
                            },
                          ),
                        )
                        .toList(),
                  ),
                ],
                const SizedBox(height: 10),
                Row(
                  children: [
                    Expanded(
                      child: OutlinedButton.icon(
                        onPressed: _fetchingModels ? null : _fetchModels,
                        icon: _fetchingModels
                            ? const SizedBox(width: 14, height: 14, child: CircularProgressIndicator(strokeWidth: 2))
                            : const Icon(Icons.radar_rounded, size: 17),
                        label: const Text('Fetch Models'),
                      ),
                    ),
                    const SizedBox(width: 8),
                    Expanded(
                      child: FilledButton(
                        style: FilledButton.styleFrom(backgroundColor: AppleColors.blue),
                        onPressed: _saveOllama,
                        child: const Text('Save Ollama'),
                      ),
                    ),
                  ],
                ),
                if (_ollamaStatus != null) ...[
                  const SizedBox(height: 8),
                  Text(
                    _ollamaStatus!,
                    style: TextStyle(
                      fontSize: 11,
                      color: _ollamaStatus!.startsWith('Failed') ? AppleColors.red : AppleColors.green,
                    ),
                  ),
                ],
              ],
            ),
          ),
          const SizedBox(height: 16),

          const Text('AI Routing Mode (Wi-Fi Pro Agent)', style: TextStyle(fontWeight: FontWeight.w600)),
          const SizedBox(height: 8),
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 12),
            decoration: BoxDecoration(
              color: AppleColors.surface,
              borderRadius: BorderRadius.circular(12),
              border: Border.all(color: AppleColors.hairline),
            ),
            child: DropdownButtonHideUnderline(
              child: DropdownButton<String>(
                isExpanded: true,
                value: _modes.any((m) => m.$1 == client.aiMode) ? client.aiMode : 'auto',
                dropdownColor: AppleColors.surface,
                items: _modes
                    .map((m) => DropdownMenuItem<String>(value: m.$1, child: Text(m.$2, style: const TextStyle(fontSize: 13))))
                    .toList(),
                onChanged: (value) {
                  if (value != null) client.setAiMode(value);
                },
              ),
            ),
          ),
          const SizedBox(height: 6),
          Text(
            'Active PC providers: ${client.availableProviders.join(", ")}',
            style: const TextStyle(fontSize: 12, color: Colors.white54),
          ),
          const SizedBox(height: 16),

          SwitchListTile(
            contentPadding: EdgeInsets.zero,
            title: const Text('Send screenshot to Gemini Free AI'),
            subtitle: const Text(
              'Lets Gemini see the screen for complex multi-step voice tasks (only when Gemini key is set on PC).',
              style: TextStyle(fontSize: 12, color: Colors.white54),
            ),
            value: widget.sendScreenshotWithAi,
            onChanged: widget.onToggleScreenshotAi,
          ),
          const SizedBox(height: 8),

          Text('Pointer / Turtle step size: ${client.stepPx}px', style: const TextStyle(fontWeight: FontWeight.w600)),
          Slider(
            value: client.stepPx.toDouble().clamp(20, 400),
            min: 20,
            max: 400,
            divisions: 19,
            label: '${client.stepPx}px',
            onChanged: (v) => client.setStepPx(v.round()),
          ),
          const SizedBox(height: 12),

          if (client.laptop != null)
            OutlinedButton.icon(
              onPressed: widget.onForgetLaptop,
              icon: const Icon(Icons.link_off, color: AppleColors.red),
              label: const Text('Forget Paired Laptop', style: TextStyle(color: AppleColors.red)),
            ),

          const SizedBox(height: 22),
          const Text('Voice Command Cheat Sheet', style: TextStyle(fontSize: 16, fontWeight: FontWeight.w700)),
          const SizedBox(height: 8),
          const _CheatCard(
            title: 'Turtle Pointer & Mouse',
            lines: [
              '“Move turtle left / right / up / down”',
              '“Move pointer up a little” / “Move right 250”',
              '“Double-tap Mousepad” → opens Live Keyboard',
              '“Pinch” = Zoom • “3-finger swipe” = Win Gestures',
            ],
          ),
          const _CheatCard(
            title: 'Windows Search, Apps & Workflows',
            lines: [
              '“Go to Windows search and search for Calculator”',
              '“Open Chrome / VS Code / Notepad / Settings”',
              '“Search YouTube for …” / “Google …”',
              'Control Center → Macros → “+ Workflow” for multi-step chains',
            ],
          ),
        ],
      ),
    );
  }
}

class _CheatCard extends StatelessWidget {
  const _CheatCard({required this.title, required this.lines});

  final String title;
  final List<String> lines;

  @override
  Widget build(BuildContext context) {
    return Container(
      margin: const EdgeInsets.only(bottom: 10),
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: AppleColors.surface,
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: AppleColors.hairline),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(title, style: const TextStyle(fontWeight: FontWeight.w700, color: AppleColors.cyan, fontSize: 13)),
          const SizedBox(height: 6),
          ...lines.map(
            (l) => Padding(
              padding: const EdgeInsets.symmetric(vertical: 2),
              child: Text('• $l', style: const TextStyle(fontSize: 12, color: Colors.white70)),
            ),
          ),
        ],
      ),
    );
  }
}
