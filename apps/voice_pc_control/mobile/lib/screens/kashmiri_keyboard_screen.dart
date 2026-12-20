import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import '../services/pc_client.dart';

/// Authentic Kashmiri (کٲشُر Perso-Arabic) + English remote keyboard.
/// Uses the exact Kashmiri Unicode characters from language-guide.html in this repo
/// including palatalization ؠ (U+0620), ٲ (U+0672), ۄ (U+06C4), ژ, ٹ, ڈ, ڑ, ک, گ, ں, ھ, ے,
/// and Kashmiri vowel diacritics (َ ُ ِ ٔ ٕ ٗ ٚ ٟ).
class KashmiriKeyboardScreen extends StatefulWidget {
  const KashmiriKeyboardScreen({super.key, required this.client});

  final PcClient client;

  @override
  State<KashmiriKeyboardScreen> createState() => _KashmiriKeyboardScreenState();
}

class _KashmiriKeyboardScreenState extends State<KashmiriKeyboardScreen> {
  final TextEditingController _editor = TextEditingController();
  bool _isKashmiri = true;
  bool _showDigits = false;
  bool _shifted = false;

  static const _quickPhrases = [
    'اَسَلامُ عَلَیکُم',
    'کیٛا چھُ حال؟',
    'تُہِند شُکرِیہ',
    'کٲشُر',
    'مےٚ چھُ ناو',
    'صُبح بَخیر',
  ];

  // Authentic Kashmiri diacritics / vowel marks (from cipher/language-guide.html)
  static const _diacritics = [
    ('َ', 'زَبَر'),
    ('ِ', 'زیر'),
    ('ُ', 'پیش'),
    ('ٔ', 'ہمزہ↑'),
    ('ٕ', 'ہمزہ↓'),
    ('ٗ', 'اُلٹ'),
    ('ٚ', 'مَدد'),
    ('ٟ', 'یِ'),
    ('ّ', 'شَد'),
    ('ْ', 'جَزم'),
  ];

  // Kashmiri Perso-Arabic keyboard rows (right-to-left order visually)
  static const _ksRow1 = ['ق', 'و', 'ع', 'ر', 'ڑ', 'ت', 'ٹ', 'ے', 'ء', 'ی', 'ہ', 'پ'];
  static const _ksRow2 = ['ا', 'آ', 'ٲ', 'س', 'ش', 'د', 'ڈ', 'ف', 'گ', 'ھ', 'ج', 'ک', 'ل'];
  static const _ksRow3 = ['ز', 'ژ', 'خ', 'چ', 'ۄ', 'ب', 'ن', 'ں', 'م', 'ؠ', 'ۆ', 'ط', 'غ'];
  static const _ksPunct = ['۔', '،', '؛', '؟', 'ص', 'ض', 'ظ', 'ح', 'ذ', 'ث'];

  static const _ksDigits = ['۰', '۱', '۲', '۳', '۴', '۵', '۶', '۷', '۸', '۹'];
  static const _enDigits = ['1', '2', '3', '4', '5', '6', '7', '8', '9', '0'];

  static const _enRow1 = ['q', 'w', 'e', 'r', 't', 'y', 'u', 'i', 'o', 'p'];
  static const _enRow2 = ['a', 's', 'd', 'f', 'g', 'h', 'j', 'k', 'l'];
  static const _enRow3 = ['z', 'x', 'c', 'v', 'b', 'n', 'm'];

  @override
  void dispose() {
    _editor.dispose();
    super.dispose();
  }

  void _insert(String text) {
    HapticFeedback.selectionClick();
    final value = _editor.value;
    final sel = value.selection;
    final start = sel.isValid ? sel.start : value.text.length;
    final end = sel.isValid ? sel.end : value.text.length;
    final nextText = value.text.replaceRange(start, end, text);
    _editor.value = TextEditingValue(
      text: nextText,
      selection: TextSelection.collapsed(offset: start + text.length),
    );
    if (_shifted && _isKashmiri == false) {
      setState(() => _shifted = false);
    }
  }

  void _backspace() {
    HapticFeedback.selectionClick();
    final value = _editor.value;
    if (value.text.isEmpty) return;
    final sel = value.selection;
    final start = sel.isValid ? sel.start : value.text.length;
    final end = sel.isValid ? sel.end : value.text.length;
    if (start != end) {
      _editor.value = TextEditingValue(
        text: value.text.replaceRange(start, end, ''),
        selection: TextSelection.collapsed(offset: start),
      );
      return;
    }
    if (start <= 0) return;
    _editor.value = TextEditingValue(
      text: value.text.replaceRange(start - 1, start, ''),
      selection: TextSelection.collapsed(offset: start - 1),
    );
  }

  Future<void> _sendToPc({required bool pressEnter}) async {
    final text = _editor.text;
    if (text.isEmpty) return;
    HapticFeedback.mediumImpact();

    final hasNonAscii = text.codeUnits.any((c) => c > 127);
    if (widget.client.isWifiConnected) {
      await widget.client.sendAction('type_text', {'text': text, 'press_enter': pressEnter});
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(pressEnter ? 'Typed on PC + Enter!' : 'Sent to PC!'),
          duration: const Duration(milliseconds: 900),
        ),
      );
      _editor.clear();
      return;
    }

    if (widget.client.isBtConnected && !hasNonAscii) {
      await widget.client.sendAction('type_text', {'text': text, 'press_enter': pressEnter});
      if (!mounted) return;
      _editor.clear();
      return;
    }

    // Copy to phone clipboard cleanly so Kashmiri Unicode is never lost!
    await Clipboard.setData(ClipboardData(text: text));
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(
        content: Text(
          hasNonAscii
              ? 'Copied Kashmiri text! (Direct Bluetooth only sends English scancodes — use Wi-Fi Pro .exe to paste Unicode straight onto PC.)'
              : 'Copied! Connect Bluetooth or Wi-Fi Pro to type on PC.',
        ),
        duration: const Duration(seconds: 3),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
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
          padding: const EdgeInsets.fromLTRB(8, 8, 8, 8),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              // Header + Language Toggle
              Padding(
                padding: const EdgeInsets.symmetric(horizontal: 4),
                child: Row(
                  children: [
                    Text(
                      _isKashmiri ? 'کٲشُر Keyboard' : 'English Keyboard',
                      style: const TextStyle(fontSize: 17, fontWeight: FontWeight.w800),
                    ),
                    const Spacer(),
                    SegmentedButton<bool>(
                      style: ButtonStyle(
                        visualDensity: VisualDensity.compact,
                        backgroundColor: WidgetStateProperty.resolveWith(
                          (states) => states.contains(WidgetState.selected)
                              ? const Color(0xFF0891B2)
                              : const Color(0xFF111827),
                        ),
                      ),
                      segments: const [
                        ButtonSegment(value: true, label: Text('کٲشُر', style: TextStyle(fontSize: 12))),
                        ButtonSegment(value: false, label: Text('EN', style: TextStyle(fontSize: 12))),
                      ],
                      selected: {_isKashmiri},
                      onSelectionChanged: (s) => setState(() => _isKashmiri = s.first),
                    ),
                  ],
                ),
              ),
              const SizedBox(height: 8),

              // Live RTL/LTR Editor Box
              Expanded(
                child: Container(
                  margin: const EdgeInsets.symmetric(horizontal: 4),
                  padding: const EdgeInsets.all(12),
                  decoration: BoxDecoration(
                    color: const Color(0xFF0F172A),
                    borderRadius: BorderRadius.circular(18),
                    border: Border.all(color: const Color(0xFF1E293B)),
                  ),
                  child: TextField(
                    controller: _editor,
                    maxLines: null,
                    expands: true,
                    readOnly: true,
                    showCursor: true,
                    textDirection: _isKashmiri ? TextDirection.rtl : TextDirection.ltr,
                    textAlign: _isKashmiri ? TextAlign.right : TextAlign.left,
                    style: TextStyle(
                      fontSize: _isKashmiri ? 26 : 20,
                      height: 1.5,
                      color: Colors.white,
                    ),
                    decoration: InputDecoration(
                      border: InputBorder.none,
                      hintText: _isKashmiri ? 'ییتہِ کٲشُر لِکھو…' : 'Type English here...',
                      hintStyle: const TextStyle(color: Colors.white30),
                    ),
                  ),
                ),
              ),
              const SizedBox(height: 8),

              // Quick Action Strip (Copy / Clear / Send / Send+Enter)
              Padding(
                padding: const EdgeInsets.symmetric(horizontal: 4),
                child: Row(
                  children: [
                    IconButton.filledTonal(
                      tooltip: 'Copy text',
                      onPressed: () async {
                        if (_editor.text.isEmpty) return;
                        await Clipboard.setData(ClipboardData(text: _editor.text));
                        HapticFeedback.lightImpact();
                        if (!context.mounted) return;
                        ScaffoldMessenger.of(context).showSnackBar(
                          const SnackBar(content: Text('Copied to clipboard'), duration: Duration(milliseconds: 900)),
                        );
                      },
                      icon: const Icon(Icons.copy_rounded, size: 18),
                    ),
                    IconButton.filledTonal(
                      tooltip: 'Clear editor',
                      onPressed: () => setState(_editor.clear),
                      icon: const Icon(Icons.delete_outline, size: 18),
                    ),
                    const SizedBox(width: 6),
                    Expanded(
                      child: OutlinedButton(
                        onPressed: () => _sendToPc(pressEnter: false),
                        child: const Text('Send to PC'),
                      ),
                    ),
                    const SizedBox(width: 6),
                    Expanded(
                      child: FilledButton(
                        style: FilledButton.styleFrom(backgroundColor: const Color(0xFF0891B2)),
                        onPressed: () => _sendToPc(pressEnter: true),
                        child: const Text('Send + ↵'),
                      ),
                    ),
                  ],
                ),
              ),
              const SizedBox(height: 6),

              // Quick Kashmiri Phrases Bar
              if (_isKashmiri) ...[
                SizedBox(
                  height: 36,
                  child: ListView(
                    scrollDirection: Axis.horizontal,
                    children: _quickPhrases
                        .map(
                          (phrase) => Padding(
                            padding: const EdgeInsets.only(right: 6),
                            child: ActionChip(
                              backgroundColor: const Color(0xFF111827),
                              side: const BorderSide(color: Color(0xFF1E293B)),
                              label: Text(phrase, style: const TextStyle(fontSize: 13)),
                              onPressed: () => _insert('$phrase '),
                            ),
                          ),
                        )
                        .toList(),
                  ),
                ),
                const SizedBox(height: 6),
                // Kashmiri Diacritics Strip (Essential for Kashmiri vowels!)
                SizedBox(
                  height: 40,
                  child: ListView(
                    scrollDirection: Axis.horizontal,
                    children: _diacritics
                        .map(
                          (d) => Padding(
                            padding: const EdgeInsets.only(right: 5),
                            child: _KeyCap(
                              label: 'ـ${d.$1}',
                              sub: d.$2,
                              accent: true,
                              width: 44,
                              onTap: () => _insert(d.$1),
                            ),
                          ),
                        )
                        .toList(),
                  ),
                ),
                const SizedBox(height: 6),
              ],

              // Keyboard Grid
              if (_isKashmiri) ...[
                if (_showDigits) _buildKeyRow(_ksDigits, fontSize: 19),
                if (_showDigits) const SizedBox(height: 5),
                _buildKeyRow(_ksRow1, fontSize: 19, rtl: true),
                const SizedBox(height: 5),
                _buildKeyRow(_ksRow2, fontSize: 19, rtl: true),
                const SizedBox(height: 5),
                _buildKeyRow(_ksRow3, fontSize: 19, rtl: true),
                const SizedBox(height: 5),
                _buildKeyRow(_ksPunct, fontSize: 16, rtl: true),
              ] else ...[
                if (_showDigits) _buildKeyRow(_enDigits, fontSize: 17),
                if (_showDigits) const SizedBox(height: 5),
                _buildKeyRow(_enRow1.map((k) => _shifted ? k.toUpperCase() : k).toList(), fontSize: 18),
                const SizedBox(height: 5),
                _buildKeyRow(_enRow2.map((k) => _shifted ? k.toUpperCase() : k).toList(), fontSize: 18),
                const SizedBox(height: 5),
                Row(
                  children: [
                    _SpecialKey(
                      icon: Icons.arrow_upward_rounded,
                      active: _shifted,
                      flex: 2,
                      onTap: () => setState(() => _shifted = !_shifted),
                    ),
                    ..._enRow3.map(
                      (k) => Expanded(
                        flex: 2,
                        child: Padding(
                          padding: const EdgeInsets.symmetric(horizontal: 2),
                          child: _KeyCap(
                            label: _shifted ? k.toUpperCase() : k,
                            fontSize: 18,
                            onTap: () => _insert(_shifted ? k.toUpperCase() : k),
                          ),
                        ),
                      ),
                    ),
                    _SpecialKey(icon: Icons.backspace_outlined, flex: 2, onTap: _backspace),
                  ],
                ),
              ],
              const SizedBox(height: 6),

              // Bottom Spacebar Row
              Row(
                children: [
                  _SpecialKey(
                    label: '123',
                    active: _showDigits,
                    flex: 2,
                    onTap: () => setState(() => _showDigits = !_showDigits),
                  ),
                  const SizedBox(width: 4),
                  _SpecialKey(
                    label: _isKashmiri ? 'EN' : 'کٲشُر',
                    flex: 2,
                    onTap: () => setState(() => _isKashmiri = !_isKashmiri),
                  ),
                  const SizedBox(width: 4),
                  Expanded(
                    flex: 6,
                    child: _KeyCap(
                      label: _isKashmiri ? 'سپیس' : 'SPACE',
                      fontSize: 13,
                      onTap: () => _insert(' '),
                    ),
                  ),
                  const SizedBox(width: 4),
                  _SpecialKey(
                    icon: Icons.backspace_outlined,
                    flex: 2,
                    onTap: _backspace,
                  ),
                  const SizedBox(width: 4),
                  _SpecialKey(
                    icon: Icons.keyboard_return_rounded,
                    active: true,
                    flex: 2,
                    onTap: () => _insert('\n'),
                  ),
                ],
              ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _buildKeyRow(List<String> keys, {double fontSize = 18, bool rtl = false}) {
    final ordered = rtl ? keys.reversed.toList() : keys;
    return Row(
      children: ordered
          .map(
            (k) => Expanded(
              child: Padding(
                padding: const EdgeInsets.symmetric(horizontal: 1.5),
                child: _KeyCap(
                  label: k,
                  fontSize: fontSize,
                  onTap: () => _insert(k),
                ),
              ),
            ),
          )
          .toList(),
    );
  }
}

class _KeyCap extends StatelessWidget {
  const _KeyCap({
    required this.label,
    required this.onTap,
    this.sub,
    this.fontSize = 18,
    this.accent = false,
    this.width,
  });

  final String label;
  final String? sub;
  final double fontSize;
  final bool accent;
  final double? width;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final content = Container(
      width: width,
      height: 44,
      alignment: Alignment.center,
      decoration: BoxDecoration(
        color: accent ? const Color(0xFF083344) : const Color(0xFF131D31),
        borderRadius: BorderRadius.circular(10),
        border: Border.all(
          color: accent ? const Color(0xFF22D3EE).withValues(alpha: 0.45) : Colors.white.withValues(alpha: 0.1),
        ),
      ),
      child: sub == null
          ? Text(
              label,
              style: TextStyle(fontSize: fontSize, fontWeight: FontWeight.w600, color: Colors.white),
            )
          : Column(
              mainAxisAlignment: MainAxisAlignment.center,
              children: [
                Text(label, style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w700, color: Color(0xFF67E8F9))),
                Text(sub!, style: const TextStyle(fontSize: 8, color: Colors.white60)),
              ],
            ),
    );
    return Material(
      color: Colors.transparent,
      borderRadius: BorderRadius.circular(10),
      child: InkWell(
        borderRadius: BorderRadius.circular(10),
        onTap: onTap,
        child: content,
      ),
    );
  }
}

class _SpecialKey extends StatelessWidget {
  const _SpecialKey({
    this.label,
    this.icon,
    required this.flex,
    required this.onTap,
    this.active = false,
  });

  final String? label;
  final IconData? icon;
  final int flex;
  final bool active;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return Expanded(
      flex: flex,
      child: Material(
        color: active ? const Color(0xFF0891B2) : const Color(0xFF1E293B),
        borderRadius: BorderRadius.circular(10),
        child: InkWell(
          borderRadius: BorderRadius.circular(10),
          onTap: onTap,
          child: SizedBox(
            height: 44,
            child: Center(
              child: icon != null
                  ? Icon(icon, size: 19, color: Colors.white)
                  : Text(label ?? '', style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w700)),
            ),
          ),
        ),
      ),
    );
  }
}
