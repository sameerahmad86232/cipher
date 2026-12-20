import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import '../services/pc_client.dart';
import '../theme/apple_theme.dart';

/// Apple-styled Numpad + Function Row (F1–F12) + Navigation keys sheet.
class NumpadSheet extends StatelessWidget {
  const NumpadSheet({super.key, required this.client});

  final PcClient client;

  static Future<void> show(BuildContext context, PcClient client) {
    HapticFeedback.selectionClick();
    return showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      backgroundColor: Colors.transparent,
      builder: (_) => NumpadSheet(client: client),
    );
  }

  void _key(String key) {
    HapticFeedback.selectionClick();
    client.sendAction('press_key', {'key': key});
  }

  void _text(String ch) {
    HapticFeedback.selectionClick();
    client.sendAction('type_text', {'text': ch, 'press_enter': false});
  }

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.fromLTRB(10, 0, 10, 12),
      child: GlassSurface(
        radius: 30,
        padding: const EdgeInsets.fromLTRB(14, 12, 14, 20),
        borderColor: Colors.white.withValues(alpha: 0.14),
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
                  'Numpad & F-Keys',
                  style: TextStyle(fontSize: 17, fontWeight: FontWeight.w700, letterSpacing: -0.3),
                ),
                const Spacer(),
                IconButton(
                  visualDensity: VisualDensity.compact,
                  onPressed: () => Navigator.of(context).pop(),
                  icon: const Icon(Icons.close_rounded, color: Colors.white70),
                ),
              ],
            ),
            const SizedBox(height: 6),

            // F1–F12 scrollable strip
            SizedBox(
              height: 38,
              child: ListView(
                scrollDirection: Axis.horizontal,
                children: List.generate(12, (i) {
                  final fk = 'f${i + 1}';
                  return Padding(
                    padding: const EdgeInsets.only(right: 6),
                    child: _PadChip(label: fk.toUpperCase(), onTap: () => _key(fk)),
                  );
                }),
              ),
            ),
            const SizedBox(height: 8),

            // Navigation row
            Row(
              children: [
                Expanded(child: _NavKey('Home', () => _key('home'))),
                const SizedBox(width: 6),
                Expanded(child: _NavKey('End', () => _key('end'))),
                const SizedBox(width: 6),
                Expanded(child: _NavKey('PgUp', () => _key('pageup'))),
                const SizedBox(width: 6),
                Expanded(child: _NavKey('PgDn', () => _key('pagedown'))),
                const SizedBox(width: 6),
                Expanded(child: _NavKey('Del', () => _key('delete'))),
              ],
            ),
            const SizedBox(height: 10),

            // Calculator Numpad grid
            _buildNumRow([
              ('7', () => _text('7')),
              ('8', () => _text('8')),
              ('9', () => _text('9')),
              ('÷', () => _text('/')),
            ]),
            const SizedBox(height: 7),
            _buildNumRow([
              ('4', () => _text('4')),
              ('5', () => _text('5')),
              ('6', () => _text('6')),
              ('×', () => _text('*')),
            ]),
            const SizedBox(height: 7),
            _buildNumRow([
              ('1', () => _text('1')),
              ('2', () => _text('2')),
              ('3', () => _text('3')),
              ('−', () => _text('-')),
            ]),
            const SizedBox(height: 7),
            _buildNumRow([
              ('0', () => _text('0')),
              ('.', () => _text('.')),
              ('⌫', () => _key('backspace')),
              ('+', () => _text('+')),
            ]),
            const SizedBox(height: 8),
            Row(
              children: [
                Expanded(child: _NavKey('=', () => _text('='))),
                const SizedBox(width: 8),
                Expanded(child: _NavKey('PrtSc', () => _key('printscreen'))),
                const SizedBox(width: 8),
                Expanded(
                  flex: 2,
                  child: FilledButton.icon(
                    style: FilledButton.styleFrom(
                      backgroundColor: AppleColors.blue,
                      padding: const EdgeInsets.symmetric(vertical: 12),
                      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
                    ),
                    onPressed: () => _key('enter'),
                    icon: const Icon(Icons.keyboard_return_rounded, size: 18),
                    label: const Text('Enter', style: TextStyle(fontWeight: FontWeight.w700)),
                  ),
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildNumRow(List<(String, VoidCallback)> keys) {
    return Row(
      children: List.generate(keys.length, (i) {
        final isOp = i == 3;
        return Expanded(
          child: Padding(
            padding: EdgeInsets.only(right: i == 3 ? 0 : 7),
            child: Material(
              color: isOp ? AppleColors.blue.withValues(alpha: 0.25) : AppleColors.surfaceElevated,
              borderRadius: BorderRadius.circular(14),
              child: InkWell(
                borderRadius: BorderRadius.circular(14),
                onTap: keys[i].$2,
                child: SizedBox(
                  height: 50,
                  child: Center(
                    child: Text(
                      keys[i].$1,
                      style: TextStyle(
                        fontSize: isOp ? 22 : 20,
                        fontWeight: FontWeight.w600,
                        color: isOp ? AppleColors.cyan : Colors.white,
                      ),
                    ),
                  ),
                ),
              ),
            ),
          ),
        );
      }),
    );
  }
}

class _PadChip extends StatelessWidget {
  const _PadChip({required this.label, required this.onTap});
  final String label;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return ActionChip(
      label: Text(label, style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w600)),
      backgroundColor: AppleColors.surfaceElevated,
      side: const BorderSide(color: AppleColors.hairline),
      onPressed: onTap,
    );
  }
}

class _NavKey extends StatelessWidget {
  const _NavKey(this.label, this.onTap);
  final String label;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return Material(
      color: AppleColors.surface,
      borderRadius: BorderRadius.circular(11),
      child: InkWell(
        borderRadius: BorderRadius.circular(11),
        onTap: onTap,
        child: SizedBox(
          height: 36,
          child: Center(
            child: Text(label, style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w600)),
          ),
        ),
      ),
    );
  }
}
