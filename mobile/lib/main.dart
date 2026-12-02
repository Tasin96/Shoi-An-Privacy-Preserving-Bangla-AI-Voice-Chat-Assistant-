import 'package:flutter/material.dart';
import 'package:flutter_localizations/flutter_localizations.dart';
import 'core/api_client.dart';
import 'core/theme.dart';
import 'features/onboarding/onboarding_screen.dart';
import 'features/voice_chat/voice_chat_screen.dart';
import 'features/period_tracker/period_tracker_screen.dart';
import 'features/mood_tracker/mood_tracker_screen.dart';
import 'features/pcos_check/pcos_check_screen.dart';
import 'features/pregnancy/pregnancy_screen.dart';
import 'features/settings/settings_screen.dart';

void main() {
  WidgetsFlutterBinding.ensureInitialized();
  runApp(const ShoiApp());
}

class ShoiApp extends StatelessWidget {
  const ShoiApp({super.key});

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'Shoi (সই)',
      debugShowCheckedModeBanner: false,
      theme: ShoiTheme.lightTheme,
      localizationsDelegates: const [
        GlobalMaterialLocalizations.delegate,
        GlobalWidgetsLocalizations.delegate,
        GlobalCupertinoLocalizations.delegate,
      ],
      supportedLocales: const [
        Locale('bn', 'BD'),
        Locale('en', 'US'),
      ],
      home: const _AuthGate(),
    );
  }
}

class _AuthGate extends StatefulWidget {
  const _AuthGate();

  @override
  State<_AuthGate> createState() => _AuthGateState();
}

class _AuthGateState extends State<_AuthGate> {
  late final Future<bool> _authCheckFuture;

  @override
  void initState() {
    super.initState();
    _authCheckFuture = _hasValidSession();
  }

  Future<bool> _hasValidSession() async {
    final token = await ShoiApiClient.getToken();
    if (token == null || token.isEmpty) return false;
    try {
      final res = await ShoiApiClient.get('/auth/me');
      if (res.statusCode == 401 || res.statusCode == 403) {
        await ShoiApiClient.clearAuth();
        return false;
      }
      return true;
    } catch (_) {
      // Keep locally stored token usable if backend is temporarily unreachable
      return true;
    }
  }

  @override
  Widget build(BuildContext context) {
    return FutureBuilder<bool>(
      future: _authCheckFuture,
      builder: (context, snapshot) {
        if (snapshot.connectionState != ConnectionState.done) {
          return const Scaffold(
            body: Center(
              child: CircularProgressIndicator(color: ShoiTheme.primaryColor),
            ),
          );
        }
        if (snapshot.data == true) {
          return const MainNavigationHolder();
        }
        return const OnboardingScreen();
      },
    );
  }
}

class MainNavigationHolder extends StatefulWidget {
  const MainNavigationHolder({super.key});

  @override
  State<MainNavigationHolder> createState() => _MainNavigationHolderState();
}

class _MainNavigationHolderState extends State<MainNavigationHolder> {
  int _currentIndex = 0;

  final List<Widget> _screens = const [
    VoiceChatScreen(),
    PeriodTrackerScreen(),
    MoodTrackerScreen(),
    PcosCheckScreen(),
    PregnancyScreen(),
    SettingsScreen(),
  ];

  void _switchTab(int index) {
    if (!mounted || index < 0 || index >= _screens.length) return;
    setState(() => _currentIndex = index);
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      body: IndexedStack(
        index: _currentIndex,
        children: _screens,
      ),
      bottomNavigationBar: BottomNavigationBar(
        currentIndex: _currentIndex,
        onTap: _switchTab,
        type: BottomNavigationBarType.fixed,
        selectedItemColor: ShoiTheme.primaryColor,
        unselectedItemColor: Colors.grey,
        selectedLabelStyle: const TextStyle(fontWeight: FontWeight.bold, fontSize: 12),
        unselectedLabelStyle: const TextStyle(fontSize: 11),
        items: const [
          BottomNavigationBarItem(icon: Icon(Icons.mic), label: 'কণ্ঠ'),
          BottomNavigationBarItem(icon: Icon(Icons.water_drop), label: 'মাসিক'),
          BottomNavigationBarItem(icon: Icon(Icons.sentiment_satisfied_alt), label: 'মেজাজ'),
          BottomNavigationBarItem(icon: Icon(Icons.health_and_safety), label: 'পিসিওএস'),
          BottomNavigationBarItem(icon: Icon(Icons.pregnant_woman), label: 'গর্ভকাল'),
          BottomNavigationBarItem(icon: Icon(Icons.settings), label: 'সেটিংস'),
        ],
      ),
    );
  }
}
