import 'package:material_ui/material_ui.dart';

import 'screens/home_shell.dart';
import 'theme/apple_theme.dart';

void main() {
  WidgetsFlutterBinding.ensureInitialized();
  runApp(const VoicePcControlApp());
}

class VoicePcControlApp extends StatelessWidget {
  const VoicePcControlApp({super.key});

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'Voice PC Control',
      debugShowCheckedModeBanner: false,
      theme: buildAppleDarkTheme(),
      home: const HomeShell(),
    );
  }
}
