import 'dart:async';
import 'dart:math' as math;

import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import '../services/pc_client.dart';
import '../services/voice_service.dart';
import '../theme/apple_theme.dart';
import '../widgets/numpad_sheet.dart';
import '../widgets/remote_deck_sheet.dart';

class _TouchTrailPoint {
  _TouchTrailPoint(this.pos, this.createdAt);
  final Offset pos;
  final int createdAt;
}

class _RippleEffect {
  _RippleEffect(this.pos, this.createdAt, this.color);
  final Offset pos;
  final int createdAt;
  final Color color;
}

class TouchpadScreen extends StatefulWidget {
  const TouchpadScreen({
    super.key,
    required this.client,
    this.voice,
    this.isFullscreen = false,
    this.onToggleFullscreen,
  });

  final PcClient client;
  final VoiceService? voice;
  final bool isFullscreen;
  final VoidCallback? onToggleFullscreen;

  @override
  State<TouchpadScreen> createState() => _TouchpadScreenState();
}

class _TouchpadScreenState extends State<TouchpadScreen> with SingleTickerProviderStateMixin {
  final TextEditingController _typeController = TextEditingController();

  // Pointer & scroll state
  final Map<int, Offset> _activePointers = {};
  Offset? _downPos;
  int _downTimestampMs = 0;
  int _lastTapUpMs = 0;
  Offset? _lastTapUpPos;
  bool _movedBeyondTap = false;
  bool _isTwoFingerGesture = false;
  bool _isThreeFingerGesture = false;
  Offset? _threeFingerStart;
  bool _threeFingerFired = false;
  double? _prevPinchDist;
  double _accumDx = 0;
  double _accumDy = 0;
  double _accumScroll = 0;
  double _scrollRailAccum = 0;
  double _scrollRailGlow = 0;
  int _lastMoveSentMs = 0;
  int _lastScrollSentMs = 0;
  Timer? _longPressTimer;
  bool _longPressFired = false;

  // Visual feel
  final List<_TouchTrailPoint> _trail = [];
  final List<_RippleEffect> _ripples = [];
  Offset? _activeCursorPos;
  late final AnimationController _animCtrl;

  // Controls & settings
  double _sensitivity = 1.9;
  bool _acceleration = true;
  bool _naturalScroll = true;
  bool _doubleTapOpensKeyboard = true;
  bool _liveTypingEnabled = true;
  bool _liveKeyboardOpen = false;
  String _prevLiveText = '';
  bool _dragLocked = false;
  bool _showDpad = false;
  bool _listening = false;
  String _hudHint = '';
  Timer? _hintTimer;
  bool _leftPressed = false;
  bool _rightPressed = false;
  bool _midPressed = false;

  @override
  void initState() {
    super.initState();
    _animCtrl = AnimationController(
      vsync: this,
      duration: const Duration(milliseconds: 16),
    )..addListener(_tickEffects);
  }

  void _tickEffects() {
    final now = DateTime.now().millisecondsSinceEpoch;
    _trail.removeWhere((p) => now - p.createdAt > 240);
    _ripples.removeWhere((r) => now - r.createdAt > 420);
    if (_scrollRailGlow > 0) {
      _scrollRailGlow = math.max(0, _scrollRailGlow - 0.08);
    }
    if (_trail.isEmpty && _ripples.isEmpty && _scrollRailGlow <= 0 && _activeCursorPos == null) {
      _animCtrl.stop();
    }
    if (mounted) setState(() {});
  }

  void _ensureAnimating() {
    if (!_animCtrl.isAnimating) {
      _animCtrl.repeat();
    }
  }

  void _spawnRipple(Offset pos, Color color) {
    _ripples.add(_RippleEffect(pos, DateTime.now().millisecondsSinceEpoch, color));
    _ensureAnimating();
  }

  void _showHint(String msg) {
    _hintTimer?.cancel();
    setState(() => _hudHint = msg);
    _hintTimer = Timer(const Duration(milliseconds: 1200), () {
      if (mounted) setState(() => _hudHint = '');
    });
  }

  @override
  void dispose() {
    _longPressTimer?.cancel();
    _hintTimer?.cancel();
    _animCtrl.dispose();
    _typeController.dispose();
    super.dispose();
  }

  // --- Raw multi-touch trackpad handlers ---

  void _onPointerDown(PointerDownEvent event) {
    _activePointers[event.pointer] = event.localPosition;
    final now = DateTime.now().millisecondsSinceEpoch;

    if (_activePointers.length == 1) {
      _downPos = event.localPosition;
      _activeCursorPos = event.localPosition;
      _downTimestampMs = now;
      _movedBeyondTap = false;
      _isTwoFingerGesture = false;
      _longPressFired = false;

      _longPressTimer?.cancel();
      _longPressTimer = Timer(const Duration(milliseconds: 480), () {
        if (!_movedBeyondTap && _activePointers.length == 1 && !_isTwoFingerGesture) {
          _longPressFired = true;
          _doRightClick(event.localPosition);
        }
      });
    } else if (_activePointers.length == 2) {
      _longPressTimer?.cancel();
      _isTwoFingerGesture = true;
      _movedBeyondTap = true;
      final pts = _activePointers.values.toList();
      _prevPinchDist = (pts[0] - pts[1]).distance;
    } else if (_activePointers.length >= 3) {
      _longPressTimer?.cancel();
      _isThreeFingerGesture = true;
      _threeFingerFired = false;
      _threeFingerStart = event.localPosition;
    }

    _trail.add(_TouchTrailPoint(event.localPosition, now));
    _ensureAnimating();
  }

  void _onPointerMove(PointerMoveEvent event) {
    final prev = _activePointers[event.pointer];
    _activePointers[event.pointer] = event.localPosition;
    if (prev == null) return;

    final delta = event.localPosition - prev;
    final now = DateTime.now().millisecondsSinceEpoch;

    if (_activePointers.length >= 3 && _isThreeFingerGesture) {
      if (!_threeFingerFired && _threeFingerStart != null) {
        final diff = event.localPosition - _threeFingerStart!;
        if (diff.distance > 65) {
          _threeFingerFired = true;
          HapticFeedback.mediumImpact();
          if (diff.dy.abs() > diff.dx.abs()) {
            if (diff.dy < 0) {
              widget.client.sendAction('hotkey', {'keys': ['win', 'tab']});
              _showHint('3-Finger Up → Task View');
            } else {
              widget.client.sendAction('hotkey', {'keys': ['win', 'd']});
              _showHint('3-Finger Down → Desktop');
            }
          } else {
            widget.client.sendAction('hotkey', {'keys': ['alt', 'tab']});
            _showHint('3-Finger Swipe → Switch App');
          }
        }
      }
      return;
    }

    if (_activePointers.length == 1 && !_isTwoFingerGesture && !_isThreeFingerGesture) {
      _activeCursorPos = event.localPosition;
      if (_downPos != null && (event.localPosition - _downPos!).distance > 8) {
        _movedBeyondTap = true;
        _longPressTimer?.cancel();
      }
      _trail.add(_TouchTrailPoint(event.localPosition, now));
      if (_trail.length > 22) _trail.removeAt(0);
      _ensureAnimating();

      // Smooth pointer acceleration: slow moves = precision, fast flick = long sweep.
      final speed = delta.distance;
      final accelFactor = _acceleration ? (1.0 + math.min(speed / 16.0, 2.2)) : 1.0;
      _accumDx += delta.dx * _sensitivity * accelFactor;
      _accumDy += delta.dy * _sensitivity * accelFactor;

      final minInterval = widget.client.isBtConnected ? 18 : 26;
      if (now - _lastMoveSentMs >= minInterval) {
        final dx = _accumDx.round();
        final dy = _accumDy.round();
        if (dx != 0 || dy != 0) {
          widget.client.sendAction('move_cursor_rel', {'dx': dx, 'dy': dy});
          _accumDx -= dx;
          _accumDy -= dy;
          _lastMoveSentMs = now;
        }
      }
    } else if (_activePointers.length == 2) {
      // Check for pinch-to-zoom first (Ctrl + Plus/Minus)
      final pts = _activePointers.values.toList();
      final currDist = (pts[0] - pts[1]).distance;
      if (_prevPinchDist != null) {
        final pinchDelta = currDist - _prevPinchDist!;
        if (pinchDelta.abs() > 36 && now - _lastScrollSentMs >= 110) {
          widget.client.sendAction('hotkey', {'keys': ['ctrl', pinchDelta > 0 ? '=' : '-']});
          HapticFeedback.selectionClick();
          _showHint(pinchDelta > 0 ? 'Pinch Zoom In' : 'Pinch Zoom Out');
          _prevPinchDist = currDist;
          _lastScrollSentMs = now;
          return;
        }
      }

      // Average 2-finger vertical delta for smooth scroll
      _isTwoFingerGesture = true;
      _accumScroll += delta.dy / 2.0;
      if (now - _lastScrollSentMs >= 32 && _accumScroll.abs() >= 10) {
        final rawSteps = (_accumScroll / 10).truncate();
        if (rawSteps != 0) {
          final isUp = _naturalScroll ? rawSteps > 0 : rawSteps < 0;
          final amt = rawSteps.abs().clamp(1, 8);
          widget.client.sendAction('scroll', {
            'direction': isUp ? 'up' : 'down',
            'amount': amt,
          });
          HapticFeedback.selectionClick();
          _accumScroll -= rawSteps * 10;
          _lastScrollSentMs = now;
          _scrollRailGlow = 1.0;
          _ensureAnimating();
        }
      }
    }
  }

  void _onPointerUp(PointerUpEvent event) {
    final wasTwoFinger = _isTwoFingerGesture;
    final upPos = event.localPosition;
    _activePointers.remove(event.pointer);
    _longPressTimer?.cancel();

    final now = DateTime.now().millisecondsSinceEpoch;

    if (_activePointers.isEmpty) {
      _activeCursorPos = null;
      _prevPinchDist = null;
      _isThreeFingerGesture = false;
      _threeFingerStart = null;
      _threeFingerFired = false;
      _accumDx = 0;
      _accumDy = 0;
      _accumScroll = 0;

      // Tap detection
      if (!_longPressFired && (now - _downTimestampMs) < 260) {
        if (wasTwoFinger && !_movedBeyondTap) {
          _doRightClick(upPos);
        } else if (!wasTwoFinger && !_movedBeyondTap) {
          final isDoubleTap = _lastTapUpPos != null &&
              (now - _lastTapUpMs) < 280 &&
              (upPos - _lastTapUpPos!).distance < 34;
          if (isDoubleTap) {
            _doDoubleClick(upPos);
            _lastTapUpMs = 0;
            _lastTapUpPos = null;
            if (_doubleTapOpensKeyboard && !_liveKeyboardOpen) {
              _showHint('Live Keyboard Opened — Start Typing!');
              _openKeyboardSheet();
            }
          } else {
            _doLeftClick(upPos);
            _lastTapUpMs = now;
            _lastTapUpPos = upPos;
          }
        }
      }
      _isTwoFingerGesture = false;
    }
  }

  void _onPointerCancel(PointerCancelEvent event) {
    _activePointers.remove(event.pointer);
    _longPressTimer?.cancel();
    if (_activePointers.isEmpty) {
      _activeCursorPos = null;
      _isTwoFingerGesture = false;
    }
  }

  // --- Mouse Actions with haptics + ripples ---

  void _doLeftClick([Offset? pos]) {
    HapticFeedback.lightImpact();
    widget.client.sendAction('click', {'button': 'left', 'clicks': 1});
    if (pos != null) _spawnRipple(pos, const Color(0xFF22D3EE));
    _showHint('Left Click');
  }

  void _doDoubleClick([Offset? pos]) {
    HapticFeedback.mediumImpact();
    widget.client.sendAction('click', {'button': 'left', 'clicks': 2});
    if (pos != null) _spawnRipple(pos, const Color(0xFF34D399));
    _showHint('Double Click');
  }

  void _doRightClick([Offset? pos]) {
    HapticFeedback.mediumImpact();
    widget.client.sendAction('click', {'button': 'right', 'clicks': 1});
    if (pos != null) _spawnRipple(pos, const Color(0xFFF59E0B));
    _showHint('Right Click');
  }

  void _doMiddleClick() {
    HapticFeedback.lightImpact();
    widget.client.sendAction('click', {'button': 'middle', 'clicks': 1});
    _showHint('Middle Click');
  }

  void _toggleDragLock() {
    HapticFeedback.mediumImpact();
    setState(() => _dragLocked = !_dragLocked);
    widget.client.sendAction(_dragLocked ? 'mouse_down' : 'mouse_up', {'button': 'left'});
    _showHint(_dragLocked ? 'Drag Lock ON (Holding Left)' : 'Drag Lock OFF (Released)');
  }

  void _scrollRailStep(double dy) {
    _scrollRailAccum += dy;
    final now = DateTime.now().millisecondsSinceEpoch;
    _scrollRailGlow = 1.0;
    _ensureAnimating();
    if (now - _lastScrollSentMs >= 30 && _scrollRailAccum.abs() >= 10) {
      final rawSteps = (_scrollRailAccum / 10).truncate();
      if (rawSteps != 0) {
        final isUp = _naturalScroll ? rawSteps > 0 : rawSteps < 0;
        widget.client.sendAction('scroll', {
          'direction': isUp ? 'up' : 'down',
          'amount': rawSteps.abs().clamp(1, 10),
        });
        HapticFeedback.selectionClick();
        _scrollRailAccum -= rawSteps * 10;
        _lastScrollSentMs = now;
      }
    }
  }

  Future<void> _toggleMic() async {
    final voice = widget.voice;
    if (voice == null) return;
    if (_listening) {
      await voice.stopListening();
      if (mounted) setState(() => _listening = false);
      return;
    }
    HapticFeedback.mediumImpact();
    setState(() {
      _listening = true;
      _hudHint = 'Listening...';
    });
    final ok = await voice.startListening(
      onResult: (words, isFinal) {
        if (!mounted) return;
        setState(() => _hudHint = words.isEmpty ? 'Listening...' : '"$words"');
        if (isFinal && words.trim().isNotEmpty) {
          setState(() => _listening = false);
          widget.client.sendVoiceCommand(words.trim());
          _showHint('Sent: "$words"');
        }
      },
      onStatus: (s) {
        if (!mounted) return;
        setState(() => _listening = false);
        _showHint(s);
      },
    );
    if (!ok && mounted) setState(() => _listening = false);
  }

  void _onLiveTextChanged(String next) {
    if (!_liveTypingEnabled) {
      _prevLiveText = next;
      return;
    }
    int common = 0;
    final minLen = next.length < _prevLiveText.length ? next.length : _prevLiveText.length;
    while (common < minLen && next[common] == _prevLiveText[common]) {
      common++;
    }
    final deletes = _prevLiveText.length - common;
    for (int i = 0; i < deletes; i++) {
      widget.client.sendAction('press_key', {'key': 'backspace'});
    }
    if (next.length > common) {
      final added = next.substring(common);
      widget.client.sendAction('type_text', {'text': added, 'press_enter': false});
    }
    _prevLiveText = next;
  }

  Future<void> _typePhoneClipboard() async {
    HapticFeedback.lightImpact();
    final data = await Clipboard.getData(Clipboard.kTextPlain);
    final text = data?.text ?? '';
    if (text.isEmpty) {
      _showHint('Phone clipboard is empty');
      return;
    }
    await widget.client.sendAction('type_text', {'text': text, 'press_enter': false});
    _showHint('Typed ${text.length} chars from clipboard');
  }

  Future<void> _openKeyboardSheet() async {
    if (_liveKeyboardOpen) return;
    _liveKeyboardOpen = true;
    _prevLiveText = _typeController.text;
    HapticFeedback.selectionClick();
    await showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      backgroundColor: Colors.transparent,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setSheet) => Padding(
          padding: EdgeInsets.fromLTRB(
            10,
            0,
            10,
            MediaQuery.of(ctx).viewInsets.bottom + 10,
          ),
          child: GlassSurface(
            radius: 28,
            padding: const EdgeInsets.fromLTRB(14, 10, 14, 14),
            borderColor: Colors.white.withValues(alpha: 0.16),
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
                const SizedBox(height: 10),
                Row(
                  children: [
                    const Text(
                      'Live Keyboard',
                      style: TextStyle(fontSize: 16, fontWeight: FontWeight.w700, letterSpacing: -0.2),
                    ),
                    const SizedBox(width: 8),
                    GestureDetector(
                      onTap: () {
                        HapticFeedback.selectionClick();
                        setState(() => _liveTypingEnabled = !_liveTypingEnabled);
                        setSheet(() {});
                      },
                      child: Container(
                        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                        decoration: BoxDecoration(
                          color: _liveTypingEnabled
                              ? AppleColors.green.withValues(alpha: 0.2)
                              : AppleColors.surfaceElevated,
                          borderRadius: BorderRadius.circular(12),
                          border: Border.all(
                            color: _liveTypingEnabled ? AppleColors.green : AppleColors.hairline,
                          ),
                        ),
                        child: Text(
                          _liveTypingEnabled ? '● LIVE' : 'DRAFT',
                          style: TextStyle(
                            fontSize: 10,
                            fontWeight: FontWeight.w800,
                            color: _liveTypingEnabled ? AppleColors.green : Colors.white60,
                          ),
                        ),
                      ),
                    ),
                    const Spacer(),
                    IconButton(
                      visualDensity: VisualDensity.compact,
                      tooltip: 'Type phone clipboard on PC',
                      icon: const Icon(Icons.content_paste_go_rounded, size: 19, color: AppleColors.cyan),
                      onPressed: _typePhoneClipboard,
                    ),
                    IconButton(
                      visualDensity: VisualDensity.compact,
                      tooltip: 'Windows Search (Win+S)',
                      icon: const Icon(Icons.search_rounded, size: 19, color: AppleColors.cyan),
                      onPressed: () {
                        HapticFeedback.selectionClick();
                        widget.client.sendAction('hotkey', {'keys': ['win', 's']});
                      },
                    ),
                    IconButton(
                      visualDensity: VisualDensity.compact,
                      tooltip: 'Numpad & F1–F12',
                      icon: const Icon(Icons.dialpad_rounded, size: 19, color: Colors.white70),
                      onPressed: () {
                        Navigator.of(ctx).pop();
                        NumpadSheet.show(context, widget.client);
                      },
                    ),
                    IconButton(
                      visualDensity: VisualDensity.compact,
                      tooltip: 'Close',
                      icon: const Icon(Icons.close_rounded, size: 19, color: Colors.white70),
                      onPressed: () => Navigator.of(ctx).pop(),
                    ),
                  ],
                ),
                const SizedBox(height: 8),
                TextField(
                  controller: _typeController,
                  autofocus: true,
                  onChanged: _onLiveTextChanged,
                  onSubmitted: (_) {
                    if (!_liveTypingEnabled && _typeController.text.isNotEmpty) {
                      widget.client.sendAction('type_text', {'text': _typeController.text, 'press_enter': true});
                    } else {
                      widget.client.sendAction('press_key', {'key': 'enter'});
                    }
                    _typeController.clear();
                    _prevLiveText = '';
                  },
                  decoration: InputDecoration(
                    hintText: _liveTypingEnabled
                        ? 'Every key types LIVE straight onto your PC...'
                        : 'Type draft then tap Send...',
                    hintStyle: const TextStyle(color: Colors.white38, fontSize: 13),
                    filled: true,
                    fillColor: AppleColors.surface,
                    contentPadding: const EdgeInsets.symmetric(horizontal: 14, vertical: 12),
                    border: OutlineInputBorder(
                      borderRadius: BorderRadius.circular(14),
                      borderSide: const BorderSide(color: AppleColors.hairline),
                    ),
                  ),
                ),
                const SizedBox(height: 8),
                SizedBox(
                  height: 36,
                  child: ListView(
                    scrollDirection: Axis.horizontal,
                    children: [
                      _HotChip('Enter ↵', () => widget.client.sendAction('press_key', {'key': 'enter'})),
                      _HotChip('⌫ Back', () => widget.client.sendAction('press_key', {'key': 'backspace'})),
                      _HotChip('Esc', () => widget.client.sendAction('press_key', {'key': 'esc'})),
                      _HotChip('Tab', () => widget.client.sendAction('press_key', {'key': 'tab'})),
                      _HotChip('Space', () => widget.client.sendAction('press_key', {'key': 'space'})),
                      _HotChip('Win', () => widget.client.sendAction('press_key', {'key': 'win'})),
                      _HotChip('Alt+Tab', () => widget.client.sendAction('hotkey', {'keys': ['alt', 'tab']})),
                      _HotChip('Win+D', () => widget.client.sendAction('hotkey', {'keys': ['win', 'd']})),
                      _HotChip('Ctrl+A', () => widget.client.sendAction('hotkey', {'keys': ['ctrl', 'a']})),
                      _HotChip('Ctrl+C', () => widget.client.sendAction('hotkey', {'keys': ['ctrl', 'c']})),
                      _HotChip('Ctrl+V', () => widget.client.sendAction('hotkey', {'keys': ['ctrl', 'v']})),
                      _HotChip('Ctrl+Z', () => widget.client.sendAction('hotkey', {'keys': ['ctrl', 'z']})),
                      _HotChip('←', () => widget.client.sendAction('press_key', {'key': 'left'})),
                      _HotChip('↑', () => widget.client.sendAction('press_key', {'key': 'up'})),
                      _HotChip('↓', () => widget.client.sendAction('press_key', {'key': 'down'})),
                      _HotChip('→', () => widget.client.sendAction('press_key', {'key': 'right'})),
                    ].map((w) => Padding(padding: const EdgeInsets.only(right: 6), child: w)).toList(),
                  ),
                ),
                if (!_liveTypingEnabled) ...[
                  const SizedBox(height: 8),
                  Row(
                    children: [
                      Expanded(
                        child: OutlinedButton(
                          onPressed: () {
                            if (_typeController.text.isEmpty) return;
                            widget.client.sendAction('type_text', {'text': _typeController.text, 'press_enter': false});
                            _typeController.clear();
                            _prevLiveText = '';
                          },
                          child: const Text('Type'),
                        ),
                      ),
                      const SizedBox(width: 8),
                      Expanded(
                        child: FilledButton(
                          style: FilledButton.styleFrom(backgroundColor: AppleColors.blue),
                          onPressed: () {
                            if (_typeController.text.isEmpty) return;
                            widget.client.sendAction('type_text', {'text': _typeController.text, 'press_enter': true});
                            _typeController.clear();
                            _prevLiveText = '';
                          },
                          child: const Text('Type + Enter'),
                        ),
                      ),
                    ],
                  ),
                ],
              ],
            ),
          ),
        ),
      ),
    );
    _liveKeyboardOpen = false;
  }

  void _openSettingsSheet() {
    HapticFeedback.selectionClick();
    showModalBottomSheet<void>(
      context: context,
      backgroundColor: const Color(0xFF0B1120),
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(24)),
      ),
      builder: (_) => StatefulBuilder(
        builder: (ctx, setSheetState) => Padding(
          padding: const EdgeInsets.fromLTRB(20, 16, 20, 24),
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
              const SizedBox(height: 14),
              const Text('Trackpad Tuning', style: TextStyle(fontSize: 16, fontWeight: FontWeight.w700)),
              const SizedBox(height: 10),
              Text('Cursor Speed: ${_sensitivity.toStringAsFixed(1)}x', style: const TextStyle(color: Colors.white70)),
              Slider(
                value: _sensitivity,
                min: 0.6,
                max: 4.5,
                activeColor: const Color(0xFF22D3EE),
                onChanged: (v) {
                  setState(() => _sensitivity = v);
                  setSheetState(() {});
                },
              ),
              SwitchListTile(
                contentPadding: EdgeInsets.zero,
                title: const Text('Double-Tap Opens Live Keyboard'),
                subtitle: const Text('Double-tap a text/search box to type instantly', style: TextStyle(fontSize: 12, color: Colors.white54)),
                value: _doubleTapOpensKeyboard,
                onChanged: (v) {
                  setState(() => _doubleTapOpensKeyboard = v);
                  setSheetState(() {});
                },
              ),
              SwitchListTile(
                contentPadding: EdgeInsets.zero,
                title: const Text('Smart Acceleration'),
                subtitle: const Text('Slow for precision, fast flick sweeps screen', style: TextStyle(fontSize: 12, color: Colors.white54)),
                value: _acceleration,
                onChanged: (v) {
                  setState(() => _acceleration = v);
                  setSheetState(() {});
                },
              ),
              SwitchListTile(
                contentPadding: EdgeInsets.zero,
                title: const Text('Natural Scrolling'),
                subtitle: const Text('Invert scroll direction (Mac/phone style)', style: TextStyle(fontSize: 12, color: Colors.white54)),
                value: _naturalScroll,
                onChanged: (v) {
                  setState(() => _naturalScroll = v);
                  setSheetState(() {});
                },
              ),
            ],
          ),
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final c = widget.client;
    final connected = c.isAnyConnected;
    final step = c.stepPx;

    return Container(
      color: const Color(0xFF000000),
      child: SafeArea(
        bottom: widget.isFullscreen,
        child: Padding(
          padding: EdgeInsets.fromLTRB(10, 8, 10, widget.isFullscreen ? 10 : 88),
          child: Column(
            children: [
              // Floating Compact Top HUD
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
                decoration: BoxDecoration(
                  color: const Color(0xFF0F172A).withValues(alpha: 0.85),
                  borderRadius: BorderRadius.circular(18),
                  border: Border.all(color: Colors.white.withValues(alpha: 0.08)),
                ),
                child: Row(
                  children: [
                    Container(
                      width: 9,
                      height: 9,
                      decoration: BoxDecoration(
                        shape: BoxShape.circle,
                        color: connected
                            ? (c.isWifiConnected ? const Color(0xFF22D3EE) : const Color(0xFF10B981))
                            : const Color(0xFFF59E0B),
                        boxShadow: [
                          BoxShadow(
                            color: (connected ? const Color(0xFF10B981) : const Color(0xFFF59E0B))
                                .withValues(alpha: 0.7),
                            blurRadius: 8,
                          ),
                        ],
                      ),
                    ),
                    const SizedBox(width: 8),
                    Expanded(
                      child: Text(
                        _hudHint.isNotEmpty
                            ? _hudHint
                            : (connected ? c.activeDeviceName : 'Offline — Pair in Connect'),
                        style: TextStyle(
                          fontSize: 12,
                          fontWeight: FontWeight.w600,
                          color: _hudHint.isNotEmpty ? const Color(0xFF67E8F9) : Colors.white70,
                        ),
                        overflow: TextOverflow.ellipsis,
                      ),
                    ),
                    if (widget.voice != null)
                      _HudIconBtn(
                        icon: _listening ? Icons.graphic_eq : Icons.mic_rounded,
                        active: _listening,
                        activeColor: const Color(0xFFEF4444),
                        tooltip: 'Voice command',
                        onTap: _toggleMic,
                      ),
                    if (c.hid != null)
                      _HudIconBtn(
                        icon: Icons.screen_rotation_alt_rounded,
                        active: c.hid!.gyroEnabled,
                        activeColor: const Color(0xFF30D158),
                        tooltip: 'Gyro Air-Mouse',
                        onTap: () async {
                          HapticFeedback.mediumImpact();
                          final next = !c.hid!.gyroEnabled;
                          final ok = await c.hid!.setGyroEnabled(next);
                          if (!mounted) return;
                          _showHint(ok ? 'Gyro Air-Mouse ON — Move Phone!' : (next ? 'Gyro sensor unavailable' : 'Gyro Air-Mouse OFF'));
                        },
                      ),
                    _HudIconBtn(
                      icon: Icons.widgets_outlined,
                      tooltip: 'Media, Slides & Macros',
                      onTap: () => RemoteDeckSheet.show(context, c),
                    ),
                    _HudIconBtn(
                      icon: Icons.gamepad_outlined,
                      active: _showDpad,
                      tooltip: 'Turtle D-Pad',
                      onTap: () {
                        HapticFeedback.selectionClick();
                        setState(() => _showDpad = !_showDpad);
                      },
                    ),
                    _HudIconBtn(
                      icon: Icons.keyboard_alt_outlined,
                      tooltip: 'Keyboard & hotkeys',
                      onTap: _openKeyboardSheet,
                    ),
                    _HudIconBtn(
                      icon: Icons.tune_rounded,
                      tooltip: 'Trackpad speed & scroll',
                      onTap: _openSettingsSheet,
                    ),
                    if (widget.onToggleFullscreen != null)
                      _HudIconBtn(
                        icon: widget.isFullscreen ? Icons.close_fullscreen : Icons.open_in_full,
                        active: widget.isFullscreen,
                        tooltip: widget.isFullscreen ? 'Exit full screen' : 'Full screen',
                        onTap: () {
                          HapticFeedback.selectionClick();
                          widget.onToggleFullscreen!();
                        },
                      ),
                  ],
                ),
              ),
              const SizedBox(height: 8),

              // Main Full-Height Trackpad Surface + Right Precision Scroll Rail
              Expanded(
                child: Row(
                  children: [
                    // Trackpad Canvas
                    Expanded(
                      child: Stack(
                        children: [
                          Positioned.fill(
                            child: Listener(
                              behavior: HitTestBehavior.opaque,
                              onPointerDown: _onPointerDown,
                              onPointerMove: _onPointerMove,
                              onPointerUp: _onPointerUp,
                              onPointerCancel: _onPointerCancel,
                              child: ClipRRect(
                                borderRadius: BorderRadius.circular(26),
                                child: CustomPaint(
                                  painter: _TrackpadPainter(
                                    trail: _trail,
                                    ripples: _ripples,
                                    activePos: _activeCursorPos,
                                    dragLocked: _dragLocked,
                                    nowMs: DateTime.now().millisecondsSinceEpoch,
                                  ),
                                  child: Center(
                                    child: AnimatedOpacity(
                                      duration: const Duration(milliseconds: 220),
                                      opacity: _activePointers.isEmpty && !_showDpad ? 0.55 : 0.08,
                                      child: const Column(
                                        mainAxisSize: MainAxisSize.min,
                                        children: [
                                          Icon(Icons.mouse_outlined, size: 42, color: Color(0xFF38BDF8)),
                                          SizedBox(height: 10),
                                          Text(
                                            'GLIDE TO MOVE',
                                            style: TextStyle(
                                              letterSpacing: 3.2,
                                              fontSize: 12,
                                              fontWeight: FontWeight.w700,
                                              color: Colors.white70,
                                            ),
                                          ),
                                          SizedBox(height: 6),
                                          Text(
                                            'Tap = Click  •  2× Tap = Live Keyboard  •  Hold / 2-Finger Tap = Right\n2-Finger Scroll / Pinch Zoom  •  3-Finger Swipe = Win Gestures',
                                            textAlign: TextAlign.center,
                                            style: TextStyle(fontSize: 11, color: Colors.white54, height: 1.45),
                                          ),
                                        ],
                                      ),
                                    ),
                                  ),
                                ),
                              ),
                            ),
                          ),

                          // Drag-lock active pill banner
                          if (_dragLocked)
                            Positioned(
                              top: 12,
                              left: 0,
                              right: 0,
                              child: Center(
                                child: GestureDetector(
                                  onTap: _toggleDragLock,
                                  child: Container(
                                    padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 6),
                                    decoration: BoxDecoration(
                                      color: const Color(0xFF06B6D4).withValues(alpha: 0.25),
                                      borderRadius: BorderRadius.circular(20),
                                      border: Border.all(color: const Color(0xFF22D3EE)),
                                    ),
                                    child: const Row(
                                      mainAxisSize: MainAxisSize.min,
                                      children: [
                                        Icon(Icons.lock, size: 14, color: Color(0xFF67E8F9)),
                                        SizedBox(width: 6),
                                        Text(
                                          'DRAG LOCK ACTIVE — TAP TO RELEASE',
                                          style: TextStyle(
                                            fontSize: 10,
                                            fontWeight: FontWeight.w800,
                                            letterSpacing: 1,
                                            color: Color(0xFF67E8F9),
                                          ),
                                        ),
                                      ],
                                    ),
                                  ),
                                ),
                              ),
                            ),

                          // Optional Floating Turtle D-Pad Overlay
                          if (_showDpad)
                            Positioned(
                              bottom: 14,
                              left: 14,
                              child: Container(
                                padding: const EdgeInsets.all(8),
                                decoration: BoxDecoration(
                                  color: const Color(0xFF0B1120).withValues(alpha: 0.88),
                                  borderRadius: BorderRadius.circular(22),
                                  border: Border.all(color: const Color(0xFF22D3EE).withValues(alpha: 0.35)),
                                ),
                                child: Column(
                                  mainAxisSize: MainAxisSize.min,
                                  children: [
                                    _DpadBtn(Icons.keyboard_arrow_up, () {
                                      HapticFeedback.selectionClick();
                                      c.sendAction('move_cursor_rel', {'dx': 0, 'dy': -step});
                                    }),
                                    Row(
                                      mainAxisSize: MainAxisSize.min,
                                      children: [
                                        _DpadBtn(Icons.keyboard_arrow_left, () {
                                          HapticFeedback.selectionClick();
                                          c.sendAction('move_cursor_rel', {'dx': -step, 'dy': 0});
                                        }),
                                        const SizedBox(width: 4),
                                        _DpadBtn(
                                          Icons.ads_click,
                                          () => _doLeftClick(),
                                          color: const Color(0xFF0891B2),
                                        ),
                                        const SizedBox(width: 4),
                                        _DpadBtn(Icons.keyboard_arrow_right, () {
                                          HapticFeedback.selectionClick();
                                          c.sendAction('move_cursor_rel', {'dx': step, 'dy': 0});
                                        }),
                                      ],
                                    ),
                                    _DpadBtn(Icons.keyboard_arrow_down, () {
                                      HapticFeedback.selectionClick();
                                      c.sendAction('move_cursor_rel', {'dx': 0, 'dy': step});
                                    }),
                                  ],
                                ),
                              ),
                            ),
                        ],
                      ),
                    ),
                    const SizedBox(width: 8),

                    // Dedicated Right-Edge Precision Scroll Rail
                    GestureDetector(
                      onVerticalDragUpdate: (d) => _scrollRailStep(d.delta.dy),
                      child: AnimatedContainer(
                        duration: const Duration(milliseconds: 120),
                        width: 46,
                        decoration: BoxDecoration(
                          color: Color.lerp(
                            const Color(0xFF0F172A),
                            const Color(0xFF083344),
                            _scrollRailGlow,
                          ),
                          borderRadius: BorderRadius.circular(22),
                          border: Border.all(
                            color: Color.lerp(
                              Colors.white.withValues(alpha: 0.1),
                              const Color(0xFF22D3EE),
                              _scrollRailGlow,
                            )!,
                            width: _scrollRailGlow > 0.1 ? 1.5 : 1.0,
                          ),
                        ),
                        child: Column(
                          mainAxisAlignment: MainAxisAlignment.spaceBetween,
                          children: [
                            IconButton(
                              tooltip: 'Scroll Up',
                              padding: const EdgeInsets.only(top: 10),
                              icon: const Icon(Icons.keyboard_arrow_up, color: Color(0xFF67E8F9)),
                              onPressed: () {
                                HapticFeedback.selectionClick();
                                c.sendAction('scroll', {'direction': 'up', 'amount': 5});
                                _scrollRailGlow = 0.9;
                                _ensureAnimating();
                              },
                            ),
                            Expanded(
                              child: CustomPaint(
                                painter: _ScrollRailPainter(glow: _scrollRailGlow),
                                child: const Center(
                                  child: RotatedBox(
                                    quarterTurns: 3,
                                    child: Text(
                                      'SCROLL',
                                      style: TextStyle(
                                        fontSize: 9,
                                        letterSpacing: 3,
                                        fontWeight: FontWeight.w700,
                                        color: Colors.white38,
                                      ),
                                    ),
                                  ),
                                ),
                              ),
                            ),
                            IconButton(
                              tooltip: 'Scroll Down',
                              padding: const EdgeInsets.only(bottom: 10),
                              icon: const Icon(Icons.keyboard_arrow_down, color: Color(0xFF67E8F9)),
                              onPressed: () {
                                HapticFeedback.selectionClick();
                                c.sendAction('scroll', {'direction': 'down', 'amount': 5});
                                _scrollRailGlow = 0.9;
                                _ensureAnimating();
                              },
                            ),
                          ],
                        ),
                      ),
                    ),
                  ],
                ),
              ),
              const SizedBox(height: 8),

              // Pro Ergonomic Bottom Mouse Click Deck (Left / Mid+Double / Drag Lock / Right)
              SizedBox(
                height: 76,
                child: Row(
                  children: [
                    // LEFT CLICK
                    Expanded(
                      flex: 3,
                      child: _MouseDeckButton(
                        label: 'LEFT',
                        subLabel: 'CLICK',
                        pressed: _leftPressed || _dragLocked,
                        accent: const Color(0xFF22D3EE),
                        onPressChange: (p) => setState(() => _leftPressed = p),
                        onTap: () => _doLeftClick(),
                        onLongPress: _toggleDragLock,
                      ),
                    ),
                    const SizedBox(width: 8),

                    // CENTER STACK: Double Click + Middle/Drag Lock
                    Expanded(
                      flex: 2,
                      child: Column(
                        children: [
                          Expanded(
                            child: _CompactCenterBtn(
                              label: '2× CLICK',
                              icon: Icons.touch_app_rounded,
                              onTap: () => _doDoubleClick(),
                            ),
                          ),
                          const SizedBox(height: 6),
                          Expanded(
                            child: Row(
                              children: [
                                Expanded(
                                  child: _CompactCenterBtn(
                                    label: 'DRAG',
                                    icon: _dragLocked ? Icons.lock : Icons.lock_open,
                                    active: _dragLocked,
                                    onTap: _toggleDragLock,
                                  ),
                                ),
                                const SizedBox(width: 6),
                                Expanded(
                                  child: _CompactCenterBtn(
                                    label: 'MID',
                                    icon: Icons.circle_outlined,
                                    active: _midPressed,
                                    onTap: () {
                                      setState(() => _midPressed = true);
                                      _doMiddleClick();
                                      Future.delayed(const Duration(milliseconds: 120), () {
                                        if (mounted) setState(() => _midPressed = false);
                                      });
                                    },
                                  ),
                                ),
                              ],
                            ),
                          ),
                        ],
                      ),
                    ),
                    const SizedBox(width: 8),

                    // RIGHT CLICK
                    Expanded(
                      flex: 3,
                      child: _MouseDeckButton(
                        label: 'RIGHT',
                        subLabel: 'MENU',
                        pressed: _rightPressed,
                        accent: const Color(0xFFF59E0B),
                        onPressChange: (p) => setState(() => _rightPressed = p),
                        onTap: () => _doRightClick(),
                      ),
                    ),
                  ],
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

class _TrackpadPainter extends CustomPainter {
  _TrackpadPainter({
    required this.trail,
    required this.ripples,
    required this.activePos,
    required this.dragLocked,
    required this.nowMs,
  });

  final List<_TouchTrailPoint> trail;
  final List<_RippleEffect> ripples;
  final Offset? activePos;
  final bool dragLocked;
  final int nowMs;

  @override
  void paint(Canvas canvas, Size size) {
    final rect = Offset.zero & size;

    // Deep obsidian glass gradient
    final bg = Paint()
      ..shader = const RadialGradient(
        center: Alignment(0, -0.2),
        radius: 1.15,
        colors: [Color(0xFF101C34), Color(0xFF070D1B), Color(0xFF040812)],
      ).createShader(rect);
    canvas.drawRect(rect, bg);

    // Subtle precision dot-grid texture
    final dotPaint = Paint()..color = const Color(0xFF38BDF8).withValues(alpha: 0.09);
    const spacing = 28.0;
    for (double x = spacing / 2; x < size.width; x += spacing) {
      for (double y = spacing / 2; y < size.height; y += spacing) {
        canvas.drawCircle(Offset(x, y), 1.1, dotPaint);
      }
    }

    // Subtle inner border frame
    final borderPaint = Paint()
      ..style = PaintingStyle.stroke
      ..strokeWidth = dragLocked ? 2.2 : 1.2
      ..color = dragLocked
          ? const Color(0xFF22D3EE).withValues(alpha: 0.85)
          : Colors.white.withValues(alpha: 0.12);
    canvas.drawRRect(RRect.fromRectAndRadius(rect.deflate(0.8), const Radius.circular(26)), borderPaint);

    // Finger trail ribbon
    for (int i = 1; i < trail.length; i++) {
      final age = (nowMs - trail[i].createdAt) / 240.0;
      if (age >= 1.0) continue;
      final alpha = (1.0 - age).clamp(0.0, 1.0);
      final p = Paint()
        ..color = const Color(0xFF22D3EE).withValues(alpha: alpha * 0.55)
        ..strokeWidth = 3.5 * alpha + 1.0
        ..strokeCap = StrokeCap.round;
      canvas.drawLine(trail[i - 1].pos, trail[i].pos, p);
    }

    // Click ripples
    for (final r in ripples) {
      final t = ((nowMs - r.createdAt) / 420.0).clamp(0.0, 1.0);
      final radius = 14.0 + t * 56.0;
      final p = Paint()
        ..style = PaintingStyle.stroke
        ..strokeWidth = (1.0 - t) * 3.5
        ..color = r.color.withValues(alpha: (1.0 - t) * 0.85);
      canvas.drawCircle(r.pos, radius, p);
    }

    // Active ambient finger glow
    if (activePos != null) {
      final glow = Paint()
        ..shader = RadialGradient(
          colors: [
            const Color(0xFF22D3EE).withValues(alpha: 0.35),
            const Color(0xFF22D3EE).withValues(alpha: 0.0),
          ],
        ).createShader(Rect.fromCircle(center: activePos!, radius: 52));
      canvas.drawCircle(activePos!, 52, glow);
      canvas.drawCircle(activePos!, 6, Paint()..color = const Color(0xFF67E8F9).withValues(alpha: 0.9));
    }
  }

  @override
  bool shouldRepaint(covariant _TrackpadPainter oldDelegate) => true;
}

class _ScrollRailPainter extends CustomPainter {
  _ScrollRailPainter({required this.glow});
  final double glow;

  @override
  void paint(Canvas canvas, Size size) {
    final paint = Paint()
      ..strokeWidth = 1.6
      ..strokeCap = StrokeCap.round;
    const step = 18.0;
    for (double y = 12; y < size.height - 12; y += step) {
      final distFromCenter = ((y - size.height / 2).abs() / (size.height / 2)).clamp(0.0, 1.0);
      paint.color = Color.lerp(
        Colors.white.withValues(alpha: 0.14 * (1 - distFromCenter * 0.5)),
        const Color(0xFF22D3EE).withValues(alpha: 0.65),
        glow,
      )!;
      final halfW = distFromCenter < 0.25 ? 10.0 : 6.0;
      canvas.drawLine(
        Offset(size.width / 2 - halfW, y),
        Offset(size.width / 2 + halfW, y),
        paint,
      );
    }
  }

  @override
  bool shouldRepaint(covariant _ScrollRailPainter oldDelegate) => oldDelegate.glow != glow;
}

class _MouseDeckButton extends StatelessWidget {
  const _MouseDeckButton({
    required this.label,
    required this.subLabel,
    required this.pressed,
    required this.accent,
    required this.onPressChange,
    required this.onTap,
    this.onLongPress,
  });

  final String label;
  final String subLabel;
  final bool pressed;
  final Color accent;
  final ValueChanged<bool> onPressChange;
  final VoidCallback onTap;
  final VoidCallback? onLongPress;

  @override
  Widget build(BuildContext context) {
    return GestureDetector(
      onTapDown: (_) => onPressChange(true),
      onTapUp: (_) {
        onPressChange(false);
        onTap();
      },
      onTapCancel: () => onPressChange(false),
      onLongPress: onLongPress,
      child: AnimatedContainer(
        duration: const Duration(milliseconds: 90),
        decoration: BoxDecoration(
          gradient: LinearGradient(
            colors: pressed
                ? [accent.withValues(alpha: 0.35), const Color(0xFF0F172A)]
                : [const Color(0xFF131D31), const Color(0xFF0B1222)],
            begin: Alignment.topCenter,
            end: Alignment.bottomCenter,
          ),
          borderRadius: BorderRadius.circular(20),
          border: Border.all(
            color: pressed ? accent : Colors.white.withValues(alpha: 0.14),
            width: pressed ? 1.8 : 1.0,
          ),
          boxShadow: pressed
              ? [BoxShadow(color: accent.withValues(alpha: 0.35), blurRadius: 14)]
              : null,
        ),
        child: Center(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Text(
                label,
                style: TextStyle(
                  fontSize: 15,
                  fontWeight: FontWeight.w800,
                  letterSpacing: 1.8,
                  color: pressed ? Colors.white : Colors.white.withValues(alpha: 0.9),
                ),
              ),
              Text(
                subLabel,
                style: TextStyle(
                  fontSize: 9,
                  letterSpacing: 1.6,
                  fontWeight: FontWeight.w600,
                  color: pressed ? accent : Colors.white38,
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

class _CompactCenterBtn extends StatelessWidget {
  const _CompactCenterBtn({
    required this.label,
    required this.icon,
    required this.onTap,
    this.active = false,
  });

  final String label;
  final IconData icon;
  final VoidCallback onTap;
  final bool active;

  @override
  Widget build(BuildContext context) {
    return Material(
      color: active ? const Color(0xFF0891B2).withValues(alpha: 0.35) : const Color(0xFF111A2E),
      borderRadius: BorderRadius.circular(12),
      child: InkWell(
        borderRadius: BorderRadius.circular(12),
        onTap: onTap,
        child: Container(
          decoration: BoxDecoration(
            borderRadius: BorderRadius.circular(12),
            border: Border.all(
              color: active ? const Color(0xFF22D3EE) : Colors.white.withValues(alpha: 0.1),
            ),
          ),
          child: Center(
            child: FittedBox(
              fit: BoxFit.scaleDown,
              child: Padding(
                padding: const EdgeInsets.symmetric(horizontal: 6),
                child: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Icon(icon, size: 13, color: active ? const Color(0xFF67E8F9) : Colors.white70),
                    const SizedBox(width: 4),
                    Text(
                      label,
                      style: TextStyle(
                        fontSize: 10,
                        fontWeight: FontWeight.w700,
                        color: active ? const Color(0xFF67E8F9) : Colors.white70,
                      ),
                    ),
                  ],
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

class _HudIconBtn extends StatelessWidget {
  const _HudIconBtn({
    required this.icon,
    required this.tooltip,
    required this.onTap,
    this.active = false,
    this.activeColor = const Color(0xFF22D3EE),
  });

  final IconData icon;
  final String tooltip;
  final VoidCallback onTap;
  final bool active;
  final Color activeColor;

  @override
  Widget build(BuildContext context) {
    return IconButton(
      visualDensity: VisualDensity.compact,
      tooltip: tooltip,
      onPressed: onTap,
      icon: Icon(
        icon,
        size: 19,
        color: active ? activeColor : Colors.white70,
      ),
    );
  }
}

class _DpadBtn extends StatelessWidget {
  const _DpadBtn(this.icon, this.onTap, {this.color = const Color(0xFF1E293B)});
  final IconData icon;
  final VoidCallback onTap;
  final Color color;

  @override
  Widget build(BuildContext context) {
    return Material(
      color: color,
      shape: const CircleBorder(),
      child: InkWell(
        customBorder: const CircleBorder(),
        onTap: onTap,
        child: Padding(
          padding: const EdgeInsets.all(10),
          child: Icon(icon, size: 20, color: Colors.white),
        ),
      ),
    );
  }
}

class _HotChip extends StatelessWidget {
  const _HotChip(this.label, this.onTap);
  final String label;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return ActionChip(
      label: Text(label, style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w600)),
      backgroundColor: const Color(0xFF111827),
      side: const BorderSide(color: Color(0xFF1E293B)),
      onPressed: () {
        HapticFeedback.selectionClick();
        onTap();
      },
    );
  }
}
