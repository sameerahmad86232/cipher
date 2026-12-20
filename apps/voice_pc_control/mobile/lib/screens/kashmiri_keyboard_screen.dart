import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import '../services/pc_client.dart';
import '../theme/apple_theme.dart';
import '../widgets/numpad_sheet.dart';

/// Authentic Kashmiri (کٲشُر Perso-Arabic) + English LIVE remote keyboard
/// styled after iOS Dark Mode with sculpted floating keycaps.
class KashmiriKeyboardScreen extends StatefulWidget {
  const KashmiriKeyboardScreen({super.key, required this.client});

  final PcClient client;

  @override
  State<KashmiriKeyboardScreen> createState() => _KashmiriKeyboardScreenState();
}

class _KashmiriKeyboardScreenState extends State<KashmiriKeyboardScreen> {
  final TextEditingController _editor = TextEditingController();
  final TextEditingController _systemKb = TextEditingController();
  String _prevSystemText = '';

  bool _isKashmiri = true;
  bool _liveMode = true;
  bool _showDigits = false;
  bool _shifted = false;
  bool _useSystemKb = false;

  static const _quickPhrases = [
    'اَسَلامُ عَلَیکُم',
    'کیٛا چھُ حال؟',
    'تُہِند شُکرِیہ',
    'کٲشُر',
    'مےٚ چھُ ناو',
    'صُبح بَخیر',
  ];

  // Roman-to-Kashmiri transliteration tap helpers
  static const _romanHints = [
    ('salaam', 'سَلام'),
    ('kya chhu', 'کیٛا چھُ'),
    ('shukriya', 'شُکرِیہ'),
    ('koshur', 'کٲشُر'),
    ('naav', 'ناو'),
    ('ghar', 'گَرٕ'),
    ('subah', 'صُبح'),
    ('allah', 'اَللہ'),
    ('mubarak', 'مُبارَک'),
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
    _systemKb.dispose();
    super.dispose();
  }

  bool get _canStreamLiveAscii => widget.client.isWifiConnected || widget.client.isBtConnected;

  void _streamLiveKeystroke(String text) {
    if (!_liveMode || !_canStreamLiveAscii) return;
    final hasNonAscii = text.codeUnits.any((c) => c > 127);
    if (text == '\n') {
      widget.client.sendAction('press_key', {'key': 'enter'});
      return;
    }
    if (widget.client.isWifiConnected) {
      widget.client.sendAction('type_text', {'text': text, 'press_enter': false});
    } else if (!hasNonAscii) {
      widget.client.sendAction('type_text', {'text': text, 'press_enter': false});
    }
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
    _streamLiveKeystroke(text);
    if (_shifted && !_isKashmiri) {
      setState(() => _shifted = false);
    }
  }

  void _backspace() {
    HapticFeedback.selectionClick();
    if (_liveMode && _canStreamLiveAscii) {
      widget.client.sendAction('press_key', {'key': 'backspace'});
    }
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

  void _onSystemKbChanged(String next) {
    if (!_liveMode || !_canStreamLiveAscii) {
      _prevSystemText = next;
      return;
    }
    // Diff previous vs current text to stream live keystrokes from Gboard / SwiftKey!
    int common = 0;
    final minLen = next.length < _prevSystemText.length ? next.length : _prevSystemText.length;
    while (common < minLen && next[common] == _prevSystemText[common]) {
      common++;
    }
    final deletes = _prevSystemText.length - common;
    for (int i = 0; i < deletes; i++) {
      widget.client.sendAction('press_key', {'key': 'backspace'});
    }
    if (next.length > common) {
      final added = next.substring(common);
      _streamLiveKeystroke(added);
    }
    _prevSystemText = next;
  }

  Future<void> _sendToPc({required bool pressEnter}) async {
    final text = _useSystemKb ? _systemKb.text : _editor.text;
    if (text.isEmpty) return;
    HapticFeedback.mediumImpact();

    final hasNonAscii = text.codeUnits.any((c) => c > 127);
    if (widget.client.isWifiConnected) {
      await widget.client.sendAction('type_text', {'text': text, 'press_enter': pressEnter});
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(pressEnter ? 'Typed on PC + Enter' : 'Sent to PC'),
          duration: const Duration(milliseconds: 900),
        ),
      );
      (_useSystemKb ? _systemKb : _editor).clear();
      _prevSystemText = '';
      return;
    }

    if (widget.client.isBtConnected && !hasNonAscii) {
      await widget.client.sendAction('type_text', {'text': text, 'press_enter': pressEnter});
      if (!mounted) return;
      (_useSystemKb ? _systemKb : _editor).clear();
      _prevSystemText = '';
      return;
    }

    await Clipboard.setData(ClipboardData(text: text));
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(
        content: Text(
          hasNonAscii
              ? 'Copied Kashmiri text! (Use Wi-Fi Pro .exe to paste Unicode live straight onto PC.)'
              : 'Copied! Connect Bluetooth or Wi-Fi Pro to type live.',
        ),
        duration: const Duration(seconds: 3),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final btUnicodeHint = _isKashmiri && _liveMode && !widget.client.isWifiConnected;

    return Container(
      color: AppleColors.bg,
      child: SafeArea(
        bottom: false,
        child: Padding(
          padding: const EdgeInsets.fromLTRB(8, 8, 8, 88),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              // Apple-style Header + LIVE Pill + Language Switch
              Padding(
                padding: const EdgeInsets.symmetric(horizontal: 6),
                child: Row(
                  children: [
                    Text(
                      _isKashmiri ? 'کٲشُر Keyboard' : 'Live Keyboard',
                      style: const TextStyle(
                        fontSize: 20,
                        fontWeight: FontWeight.w700,
                        letterSpacing: -0.4,
                      ),
                    ),
                    const SizedBox(width: 8),
                    GestureDetector(
                      onTap: () {
                        HapticFeedback.selectionClick();
                        setState(() => _liveMode = !_liveMode);
                      },
                      child: AnimatedContainer(
                        duration: const Duration(milliseconds: 180),
                        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
                        decoration: BoxDecoration(
                          color: _liveMode
                              ? AppleColors.green.withValues(alpha: 0.18)
                              : AppleColors.surfaceElevated,
                          borderRadius: BorderRadius.circular(14),
                          border: Border.all(
                            color: _liveMode ? AppleColors.green : AppleColors.hairline,
                          ),
                        ),
                        child: Row(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            Container(
                              width: 6,
                              height: 6,
                              decoration: BoxDecoration(
                                shape: BoxShape.circle,
                                color: _liveMode ? AppleColors.green : AppleColors.labelTertiary,
                              ),
                            ),
                            const SizedBox(width: 5),
                            Text(
                              _liveMode ? 'LIVE' : 'DRAFT',
                              style: TextStyle(
                                fontSize: 10,
                                fontWeight: FontWeight.w800,
                                letterSpacing: 0.6,
                                color: _liveMode ? AppleColors.green : AppleColors.labelSecondary,
                              ),
                            ),
                          ],
                        ),
                      ),
                    ),
                    const Spacer(),
                    IconButton(
                      visualDensity: VisualDensity.compact,
                      tooltip: 'Numpad & F1–F12',
                      icon: const Icon(Icons.dialpad_rounded, color: AppleColors.cyan, size: 20),
                      onPressed: () => NumpadSheet.show(context, widget.client),
                    ),
                    IconButton(
                      visualDensity: VisualDensity.compact,
                      tooltip: 'Toggle phone system keyboard',
                      icon: Icon(
                        _useSystemKb ? Icons.apps_rounded : Icons.keyboard_outlined,
                        color: _useSystemKb ? AppleColors.blue : AppleColors.labelSecondary,
                        size: 20,
                      ),
                      onPressed: () => setState(() => _useSystemKb = !_useSystemKb),
                    ),
                    SegmentedButton<bool>(
                      showSelectedIcon: false,
                      style: ButtonStyle(
                        visualDensity: VisualDensity.compact,
                        backgroundColor: WidgetStateProperty.resolveWith(
                          (states) => states.contains(WidgetState.selected)
                              ? AppleColors.blue
                              : AppleColors.surface,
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

              // Live Editor Card (iOS Inset Surface)
              Expanded(
                child: GlassSurface(
                  radius: 22,
                  padding: const EdgeInsets.all(14),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      Expanded(
                        child: _useSystemKb
                            ? TextField(
                                controller: _systemKb,
                                autofocus: true,
                                maxLines: null,
                                expands: true,
                                onChanged: _onSystemKbChanged,
                                style: const TextStyle(fontSize: 20, height: 1.45),
                                decoration: const InputDecoration(
                                  border: InputBorder.none,
                                  hintText: 'Type with Gboard / SwiftKey — streams LIVE to PC...',
                                  hintStyle: TextStyle(color: AppleColors.labelTertiary, fontSize: 15),
                                ),
                              )
                            : TextField(
                                controller: _editor,
                                maxLines: null,
                                expands: true,
                                readOnly: true,
                                showCursor: true,
                                textDirection: _isKashmiri ? TextDirection.rtl : TextDirection.ltr,
                                textAlign: _isKashmiri ? TextAlign.right : TextAlign.left,
                                style: TextStyle(
                                  fontSize: _isKashmiri ? 26 : 21,
                                  height: 1.5,
                                  color: Colors.white,
                                ),
                                decoration: InputDecoration(
                                  border: InputBorder.none,
                                  hintText: _isKashmiri ? 'ییتہِ کٲشُر لِکھو…' : 'Every key types LIVE on your PC...',
                                  hintStyle: const TextStyle(color: AppleColors.labelTertiary, fontSize: 16),
                                ),
                              ),
                      ),
                      if (btUnicodeHint)
                        const Text(
                          'Live Unicode Kashmiri pasting requires Wi-Fi Pro (.exe). Over Bluetooth, English types live instantly.',
                          style: TextStyle(fontSize: 11, color: AppleColors.amber),
                          textAlign: TextAlign.center,
                        ),
                    ],
                  ),
                ),
              ),
              const SizedBox(height: 8),

              // Compact Action Bar
              Padding(
                padding: const EdgeInsets.symmetric(horizontal: 4),
                child: Row(
                  children: [
                    _RoundToolBtn(
                      icon: Icons.copy_rounded,
                      tooltip: 'Copy',
                      onTap: () async {
                        final txt = _useSystemKb ? _systemKb.text : _editor.text;
                        if (txt.isEmpty) return;
                        await Clipboard.setData(ClipboardData(text: txt));
                        HapticFeedback.lightImpact();
                        if (!context.mounted) return;
                        ScaffoldMessenger.of(context).showSnackBar(
                          const SnackBar(content: Text('Copied'), duration: Duration(milliseconds: 800)),
                        );
                      },
                    ),
                    const SizedBox(width: 6),
                    _RoundToolBtn(
                      icon: Icons.content_paste_go_rounded,
                      tooltip: 'Type phone clipboard live on PC',
                      onTap: () async {
                        final data = await Clipboard.getData(Clipboard.kTextPlain);
                        final txt = data?.text ?? '';
                        if (txt.isEmpty) return;
                        HapticFeedback.lightImpact();
                        await widget.client.sendAction('type_text', {'text': txt, 'press_enter': false});
                      },
                    ),
                    const SizedBox(width: 6),
                    _RoundToolBtn(
                      icon: Icons.delete_outline_rounded,
                      tooltip: 'Clear',
                      onTap: () {
                        setState(() {
                          _editor.clear();
                          _systemKb.clear();
                          _prevSystemText = '';
                        });
                      },
                    ),
                    const SizedBox(width: 8),
                    Expanded(
                      child: OutlinedButton(
                        style: OutlinedButton.styleFrom(
                          side: const BorderSide(color: AppleColors.hairline),
                          shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
                        ),
                        onPressed: () => _sendToPc(pressEnter: false),
                        child: const Text('Send Text', style: TextStyle(color: Colors.white)),
                      ),
                    ),
                    const SizedBox(width: 8),
                    Expanded(
                      child: FilledButton(
                        style: FilledButton.styleFrom(
                          backgroundColor: AppleColors.blue,
                          shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
                        ),
                        onPressed: () => _sendToPc(pressEnter: true),
                        child: const Text('Send + ↵', style: TextStyle(fontWeight: FontWeight.w600)),
                      ),
                    ),
                  ],
                ),
              ),

              if (!_useSystemKb) ...[
                const SizedBox(height: 8),
                if (_isKashmiri) ...[
                  SizedBox(
                    height: 34,
                    child: ListView(
                      scrollDirection: Axis.horizontal,
                      children: [
                        ..._quickPhrases.map(
                          (phrase) => Padding(
                            padding: const EdgeInsets.only(right: 6),
                            child: ActionChip(
                              backgroundColor: AppleColors.surface,
                              side: const BorderSide(color: AppleColors.hairline),
                              shape: const StadiumBorder(),
                              label: Text(phrase, style: const TextStyle(fontSize: 13)),
                              onPressed: () => _insert('$phrase '),
                            ),
                          ),
                        ),
                        ..._romanHints.map(
                          (pair) => Padding(
                            padding: const EdgeInsets.only(right: 6),
                            child: ActionChip(
                              backgroundColor: AppleColors.surfaceElevated,
                              side: BorderSide(color: AppleColors.blue.withValues(alpha: 0.3)),
                              shape: const StadiumBorder(),
                              label: Text('${pair.$1} → ${pair.$2}', style: const TextStyle(fontSize: 12)),
                              onPressed: () => _insert('${pair.$2} '),
                            ),
                          ),
                        ),
                      ],
                    ),
                  ),
                  const SizedBox(height: 6),
                  SizedBox(
                    height: 40,
                    child: ListView(
                      scrollDirection: Axis.horizontal,
                      children: _diacritics
                          .map(
                            (d) => Padding(
                              padding: const EdgeInsets.only(right: 5),
                              child: _AppleKeyCap(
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
                  _buildKeyRow(_enRow1.map((k) => _shifted ? k.toUpperCase() : k).toList(), fontSize: 19),
                  const SizedBox(height: 5),
                  _buildKeyRow(_enRow2.map((k) => _shifted ? k.toUpperCase() : k).toList(), fontSize: 19),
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
                            child: _AppleKeyCap(
                              label: _shifted ? k.toUpperCase() : k,
                              fontSize: 19,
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
                      child: _AppleKeyCap(
                        label: _isKashmiri ? 'سپیس' : 'space',
                        fontSize: 14,
                        onTap: () => _insert(' '),
                      ),
                    ),
                    const SizedBox(width: 4),
                    _SpecialKey(icon: Icons.backspace_outlined, flex: 2, onTap: _backspace),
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
                child: _AppleKeyCap(label: k, fontSize: fontSize, onTap: () => _insert(k)),
              ),
            ),
          )
          .toList(),
    );
  }
}

class _RoundToolBtn extends StatelessWidget {
  const _RoundToolBtn({required this.icon, required this.tooltip, required this.onTap});
  final IconData icon;
  final String tooltip;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return Material(
      color: AppleColors.surface,
      shape: const CircleBorder(),
      child: IconButton(
        tooltip: tooltip,
        visualDensity: VisualDensity.compact,
        icon: Icon(icon, size: 18, color: Colors.white70),
        onPressed: onTap,
      ),
    );
  }
}

class _AppleKeyCap extends StatelessWidget {
  const _AppleKeyCap({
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
    return Material(
      color: accent ? AppleColors.blue.withValues(alpha: 0.22) : AppleColors.surfaceElevated,
      borderRadius: BorderRadius.circular(9),
      elevation: 0,
      child: InkWell(
        borderRadius: BorderRadius.circular(9),
        splashColor: Colors.white24,
        onTap: onTap,
        child: Container(
          width: width,
          height: 44,
          alignment: Alignment.center,
          decoration: BoxDecoration(
            borderRadius: BorderRadius.circular(9),
            border: Border.all(
              color: accent ? AppleColors.blue.withValues(alpha: 0.45) : Colors.white.withValues(alpha: 0.08),
              width: 0.6,
            ),
            boxShadow: [
              BoxShadow(
                color: Colors.black.withValues(alpha: 0.45),
                offset: const Offset(0, 1.5),
                blurRadius: 0,
              ),
            ],
          ),
          child: sub == null
              ? Text(label, style: TextStyle(fontSize: fontSize, fontWeight: FontWeight.w500, color: Colors.white))
              : Column(
                  mainAxisAlignment: MainAxisAlignment.center,
                  children: [
                    Text(label, style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w700, color: AppleColors.cyan)),
                    Text(sub!, style: const TextStyle(fontSize: 8, color: AppleColors.labelSecondary)),
                  ],
                ),
        ),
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
        color: active ? AppleColors.blue : AppleColors.surface,
        borderRadius: BorderRadius.circular(9),
        child: InkWell(
          borderRadius: BorderRadius.circular(9),
          onTap: onTap,
          child: SizedBox(
            height: 44,
            child: Center(
              child: icon != null
                  ? Icon(icon, size: 19, color: Colors.white)
                  : Text(label ?? '', style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w600)),
            ),
          ),
        ),
      ),
    );
  }
}
