import 'package:material_ui/material_ui.dart';

import '../services/pc_client.dart';

class SettingsScreen extends StatelessWidget {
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

  static const _modes = [
    ('auto', 'Auto (Offline → Ollama → Free Cloud)'),
    ('offline', 'Offline Rules Only (Zero AI, Fastest)'),
    ('ollama', 'Ollama Local (100% Free & Offline)'),
    ('gemini', 'Gemini Free Tier (API key on PC)'),
    ('groq', 'Groq Free Tier (API key on PC)'),
    ('openrouter', 'OpenRouter Free Tier (API key on PC)'),
  ];

  @override
  Widget build(BuildContext context) {
    return SafeArea(
      child: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          const Text('Settings & Cheat Sheet', style: TextStyle(fontSize: 20, fontWeight: FontWeight.w700)),
          const SizedBox(height: 16),

          const Text('Free AI Mode', style: TextStyle(fontWeight: FontWeight.w600)),
          const SizedBox(height: 8),
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 12),
            decoration: BoxDecoration(
              color: const Color(0xFF111827),
              borderRadius: BorderRadius.circular(12),
              border: Border.all(color: const Color(0xFF1E293B)),
            ),
            child: DropdownButtonHideUnderline(
              child: DropdownButton<String>(
                isExpanded: true,
                value: _modes.any((m) => m.$1 == client.aiMode) ? client.aiMode : 'auto',
                dropdownColor: const Color(0xFF111827),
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
            value: sendScreenshotWithAi,
            onChanged: onToggleScreenshotAi,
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
              onPressed: onForgetLaptop,
              icon: const Icon(Icons.link_off, color: Color(0xFFF87171)),
              label: const Text('Forget Paired Laptop', style: TextStyle(color: Color(0xFFF87171))),
            ),

          const SizedBox(height: 22),
          const Text('Voice Command Cheat Sheet', style: TextStyle(fontSize: 16, fontWeight: FontWeight.w700)),
          const SizedBox(height: 8),
          const _CheatCard(
            title: 'Turtle Pointer & Mouse',
            lines: [
              '“Move turtle left / right / up / down”',
              '“Move pointer up a little” / “Move right 250”',
              '“Move mouse to center / top left / taskbar”',
              '“Click” / “Double click” / “Right click”',
              '“Scroll down” / “Scroll up a lot”',
              '“Show grid” → then say “Click 5” (or tap tile)',
            ],
          ),
          const _CheatCard(
            title: 'Windows Search, Apps & UI',
            lines: [
              '“Go to Windows search and search for Calculator”',
              '“Open Chrome / VS Code / Notepad / Settings”',
              '“Search YouTube for …” / “Google …”',
              '“Click Save” / “Click Search button”',
            ],
          ),
          const _CheatCard(
            title: 'Typing & Shortcuts',
            lines: [
              '“Type hello world and press enter”',
              '“Copy” / “Paste” / “Undo” / “Select all”',
              '“New tab” / “Close tab” / “Switch window”',
              '“Show desktop” / “Maximize” / “Close window”',
            ],
          ),
          const _CheatCard(
            title: 'Volume, Media & Power',
            lines: [
              '“Set volume to 50%” / “Volume up” / “Mute”',
              '“Play / Pause” / “Next song” / “Brightness down”',
              '“Lock laptop” (instant)',
              '“Sleep” / “Restart” / “Shut down” (asks confirmation)',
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
        color: const Color(0xFF0F172A),
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: const Color(0xFF1E293B)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(title, style: const TextStyle(fontWeight: FontWeight.w700, color: Color(0xFF22D3EE), fontSize: 13)),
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
