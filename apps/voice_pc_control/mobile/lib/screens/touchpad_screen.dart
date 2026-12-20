import 'package:material_ui/material_ui.dart';

import '../services/pc_client.dart';

class TouchpadScreen extends StatefulWidget {
  const TouchpadScreen({super.key, required this.client});

  final PcClient client;

  @override
  State<TouchpadScreen> createState() => _TouchpadScreenState();
}

class _TouchpadScreenState extends State<TouchpadScreen> {
  final TextEditingController _typeController = TextEditingController();
  double _accumDx = 0;
  double _accumDy = 0;
  DateTime _lastSent = DateTime.fromMillisecondsSinceEpoch(0);
  double _sensitivity = 2.0;

  @override
  void dispose() {
    _typeController.dispose();
    super.dispose();
  }

  void _onPanUpdate(DragUpdateDetails details) {
    _accumDx += details.delta.dx * _sensitivity;
    _accumDy += details.delta.dy * _sensitivity;
    final now = DateTime.now();
    if (now.difference(_lastSent).inMilliseconds >= 35) {
      final dx = _accumDx.round();
      final dy = _accumDy.round();
      if (dx != 0 || dy != 0) {
        widget.client.sendAction('move_cursor_rel', {'dx': dx, 'dy': dy});
        _accumDx = 0;
        _accumDy = 0;
        _lastSent = now;
      }
    }
  }

  void _sendText({required bool pressEnter}) {
    final text = _typeController.text;
    if (text.isEmpty) return;
    widget.client.sendAction('type_text', {'text': text, 'press_enter': pressEnter});
    _typeController.clear();
  }

  @override
  Widget build(BuildContext context) {
    final c = widget.client;
    final step = c.stepPx;

    return SafeArea(
      child: SingleChildScrollView(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            const Text('Touchpad & Turtle Pointer', style: TextStyle(fontSize: 18, fontWeight: FontWeight.w700)),
            const SizedBox(height: 10),

            // Finger trackpad area
            GestureDetector(
              onTap: () => c.sendAction('click', {'button': 'left', 'clicks': 1}),
              onDoubleTap: () => c.sendAction('click', {'button': 'left', 'clicks': 2}),
              onPanUpdate: _onPanUpdate,
              child: Container(
                height: 220,
                decoration: BoxDecoration(
                  color: const Color(0xFF0F172A),
                  borderRadius: BorderRadius.circular(20),
                  border: Border.all(color: const Color(0xFF1E293B), width: 2),
                ),
                child: const Center(
                  child: Column(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Icon(Icons.touch_app_outlined, color: Colors.white24, size: 38),
                      SizedBox(height: 6),
                      Text(
                        'Drag to move • Tap to click • Double-tap for double click',
                        style: TextStyle(color: Colors.white38, fontSize: 12),
                      ),
                    ],
                  ),
                ),
              ),
            ),
            const SizedBox(height: 10),

            // Mouse click buttons
            Row(
              children: [
                Expanded(
                  child: FilledButton.tonal(
                    onPressed: () => c.sendAction('click', {'button': 'left', 'clicks': 1}),
                    child: const Text('Left Click'),
                  ),
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: FilledButton.tonal(
                    onPressed: () => c.sendAction('click', {'button': 'left', 'clicks': 2}),
                    child: const Text('Double'),
                  ),
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: FilledButton.tonal(
                    onPressed: () => c.sendAction('click', {'button': 'right', 'clicks': 1}),
                    child: const Text('Right Click'),
                  ),
                ),
              ],
            ),
            const SizedBox(height: 10),

            // Directional turtle D-pad + scroll
            Row(
              mainAxisAlignment: MainAxisAlignment.spaceEvenly,
              children: [
                Column(
                  children: [
                    IconButton.filledTonal(
                      onPressed: () => c.sendAction('move_cursor_rel', {'dx': 0, 'dy': -step}),
                      icon: const Icon(Icons.keyboard_arrow_up),
                    ),
                    Row(
                      children: [
                        IconButton.filledTonal(
                          onPressed: () => c.sendAction('move_cursor_rel', {'dx': -step, 'dy': 0}),
                          icon: const Icon(Icons.keyboard_arrow_left),
                        ),
                        const SizedBox(width: 8),
                        IconButton.filled(
                          onPressed: () => c.sendAction('click', {'button': 'left', 'clicks': 1}),
                          style: IconButton.styleFrom(backgroundColor: const Color(0xFF0891B2)),
                          icon: const Icon(Icons.ads_click),
                        ),
                        const SizedBox(width: 8),
                        IconButton.filledTonal(
                          onPressed: () => c.sendAction('move_cursor_rel', {'dx': step, 'dy': 0}),
                          icon: const Icon(Icons.keyboard_arrow_right),
                        ),
                      ],
                    ),
                    IconButton.filledTonal(
                      onPressed: () => c.sendAction('move_cursor_rel', {'dx': 0, 'dy': step}),
                      icon: const Icon(Icons.keyboard_arrow_down),
                    ),
                  ],
                ),
                Column(
                  children: [
                    const Text('Scroll', style: TextStyle(fontSize: 12, color: Colors.white54)),
                    const SizedBox(height: 6),
                    IconButton.filledTonal(
                      onPressed: () => c.sendAction('scroll', {'direction': 'up', 'amount': 5}),
                      icon: const Icon(Icons.arrow_upward),
                    ),
                    const SizedBox(height: 8),
                    IconButton.filledTonal(
                      onPressed: () => c.sendAction('scroll', {'direction': 'down', 'amount': 5}),
                      icon: const Icon(Icons.arrow_downward),
                    ),
                  ],
                ),
              ],
            ),
            const SizedBox(height: 8),
            Row(
              children: [
                const Text('Trackpad speed', style: TextStyle(fontSize: 12, color: Colors.white60)),
                Expanded(
                  child: Slider(
                    value: _sensitivity,
                    min: 0.8,
                    max: 4.0,
                    onChanged: (v) => setState(() => _sensitivity = v),
                  ),
                ),
              ],
            ),
            const SizedBox(height: 8),

            // Remote keyboard typer
            TextField(
              controller: _typeController,
              onSubmitted: (_) => _sendText(pressEnter: true),
              decoration: InputDecoration(
                hintText: 'Type text directly on Windows...',
                filled: true,
                fillColor: const Color(0xFF111827),
                border: OutlineInputBorder(borderRadius: BorderRadius.circular(14)),
              ),
            ),
            const SizedBox(height: 8),
            Row(
              children: [
                Expanded(
                  child: OutlinedButton(
                    onPressed: () => _sendText(pressEnter: false),
                    child: const Text('Type Only'),
                  ),
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: FilledButton(
                    onPressed: () => _sendText(pressEnter: true),
                    style: FilledButton.styleFrom(backgroundColor: const Color(0xFF0891B2)),
                    child: const Text('Type + Enter'),
                  ),
                ),
              ],
            ),
            const SizedBox(height: 10),
            Wrap(
              spacing: 8,
              runSpacing: 8,
              children: [
                _KeyBtn('Esc', () => c.sendAction('press_key', {'key': 'esc'})),
                _KeyBtn('Tab', () => c.sendAction('press_key', {'key': 'tab'})),
                _KeyBtn('Enter', () => c.sendAction('press_key', {'key': 'enter'})),
                _KeyBtn('Back', () => c.sendAction('press_key', {'key': 'backspace'})),
                _KeyBtn('Win', () => c.sendAction('press_key', {'key': 'win'})),
                _KeyBtn('Alt+Tab', () => c.sendAction('hotkey', {'keys': ['alt', 'tab']})),
                _KeyBtn('Win+D', () => c.sendAction('hotkey', {'keys': ['win', 'd']})),
                _KeyBtn('Ctrl+C', () => c.sendAction('hotkey', {'keys': ['ctrl', 'c']})),
                _KeyBtn('Ctrl+V', () => c.sendAction('hotkey', {'keys': ['ctrl', 'v']})),
              ],
            ),
          ],
        ),
      ),
    );
  }
}

class _KeyBtn extends StatelessWidget {
  const _KeyBtn(this.label, this.onTap);

  final String label;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return ActionChip(
      label: Text(label, style: const TextStyle(fontSize: 12)),
      backgroundColor: const Color(0xFF111827),
      onPressed: onTap,
    );
  }
}
