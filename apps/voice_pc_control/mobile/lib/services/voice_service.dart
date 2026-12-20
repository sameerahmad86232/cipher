import 'package:speech_to_text/speech_recognition_result.dart';
import 'package:speech_to_text/speech_to_text.dart';

/// Wraps Android's native SpeechRecognizer (works offline & online without HTTPS issues).
class VoiceService {
  final SpeechToText _speech = SpeechToText();
  bool _initialized = false;

  bool get isListening => _speech.isListening;
  bool get isAvailable => _initialized;

  Future<bool> init() async {
    if (_initialized) return true;
    try {
      _initialized = await _speech.initialize(
        onError: (_) {},
        onStatus: (_) {},
      );
    } catch (_) {
      _initialized = false;
    }
    return _initialized;
  }

  Future<bool> startListening({
    required void Function(String words, bool isFinal) onResult,
    required void Function(String status) onStatus,
    String localeId = 'en_US',
  }) async {
    final ready = await init();
    if (!ready) {
      onStatus('Microphone permission or Speech service unavailable');
      return false;
    }
    await _speech.listen(
      onResult: (SpeechRecognitionResult result) {
        onResult(result.recognizedWords, result.finalResult);
      },
      listenOptions: SpeechListenOptions(
        localeId: localeId,
        listenFor: const Duration(seconds: 25),
        pauseFor: const Duration(seconds: 2),
        partialResults: true,
        cancelOnError: true,
        listenMode: ListenMode.confirmation,
      ),
    );
    return true;
  }

  Future<void> stopListening() async {
    if (_speech.isListening) {
      await _speech.stop();
    }
  }
}
