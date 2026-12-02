import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';
import 'package:audioplayers/audioplayers.dart';
import 'package:flutter/material.dart';
import 'package:record/record.dart';
import '../../core/api_client.dart';
import '../../core/theme.dart';
import '../emergency/emergency_screen.dart';

class VoiceChatScreen extends StatefulWidget {
  const VoiceChatScreen({super.key});

  @override
  State<VoiceChatScreen> createState() => _VoiceChatScreenState();
}

class _VoiceChatScreenState extends State<VoiceChatScreen> with SingleTickerProviderStateMixin {
  final AudioRecorder _audioRecorder = AudioRecorder();
  final AudioPlayer _audioPlayer = AudioPlayer();
  final TextEditingController _textController = TextEditingController();

  bool _isPointerHeld = false;
  bool _isRecording = false;
  bool _isLoading = false;
  bool _isPlayingAudio = false;
  bool _showTypeBar = false;

  DateTime? _recordingStartedAt;
  String? _sessionId;
  String _statusText = 'কথা বলতে বোতামটি চেপে ধরুন';
  String _transcriptText = '';
  String _replyText = '';
  String _citations = '';
  List<String> _suggestions = const [
    'পিরিয়ডের স্বাভাবিক চক্র কত দিনের হয়?',
    'পিরিয়ডের ব্যথা কমানোর উপায় বলো',
    'গর্ভকালীন যত্ন কেমন হবে?',
  ];

  late final AnimationController _waveController;
  StreamSubscription<PlayerState>? _playerStateSub;

  @override
  void initState() {
    super.initState();
    _sessionId = 'mob_${DateTime.now().millisecondsSinceEpoch}';
    _waveController = AnimationController(
      vsync: this,
      duration: const Duration(milliseconds: 1100),
    );
    _playerStateSub = _audioPlayer.onPlayerStateChanged.listen((state) {
      if (!mounted) return;
      setState(() {
        _isPlayingAudio = state == PlayerState.playing;
      });
    });
  }

  @override
  void dispose() {
    _playerStateSub?.cancel();
    _audioPlayer.dispose();
    _audioRecorder.dispose();
    _textController.dispose();
    _waveController.dispose();
    super.dispose();
  }

  void _syncWaveAnimation() {
    if (_isRecording || _isLoading) {
      if (!_waveController.isAnimating) {
        _waveController.repeat(reverse: true);
      }
    } else {
      _waveController.stop();
      _waveController.reset();
    }
  }

  Future<void> _startHoldRecording() async {
    if (_isLoading || _isRecording) return;
    _isPointerHeld = true;

    try {
      await _audioPlayer.stop();
      final hasPerm = await _audioRecorder.hasPermission();
      if (!_isPointerHeld) {
        if (!hasPerm && mounted) {
          setState(() => _statusText = 'মাইক্রোফোনের অনুমতি দিন');
        }
        return;
      }
      if (!hasPerm) {
        if (mounted) {
          setState(() => _statusText = 'মাইক্রোফোনের অনুমতি প্রয়োজন');
          ScaffoldMessenger.of(context).showSnackBar(
            const SnackBar(content: Text('ভয়েস ইনপুটের জন্য মাইক্রোফোনের অনুমতি দিন।')),
          );
        }
        return;
      }

      final filePath = '${Directory.systemTemp.path}/shoi_voice_${DateTime.now().millisecondsSinceEpoch}.wav';
      const config = RecordConfig(
        encoder: AudioEncoder.wav,
        sampleRate: 16000,
        numChannels: 1,
      );
      await _audioRecorder.start(config, path: filePath);

      if (!_isPointerHeld) {
        final earlyPath = await _audioRecorder.stop();
        _deleteTempFile(earlyPath);
        if (mounted) {
          setState(() {
            _isRecording = false;
            _statusText = 'আরেকটু সময় চেপে ধরে কথা বলুন';
            _syncWaveAnimation();
          });
        }
        return;
      }

      if (mounted) {
        setState(() {
          _isRecording = true;
          _recordingStartedAt = DateTime.now();
          _statusText = 'শুনছি... কথা শেষে বোতাম ছাড়ুন';
          _syncWaveAnimation();
        });
      }
    } catch (_) {
      _isPointerHeld = false;
      if (mounted) {
        setState(() {
          _isRecording = false;
          _statusText = 'রেকর্ডিং শুরু করা যায়নি, আবার চেষ্টা করুন';
          _syncWaveAnimation();
        });
      }
    }
  }

  Future<void> _stopAndSendRecording() async {
    _isPointerHeld = false;
    if (!_isRecording) return;

    final elapsedMs = _recordingStartedAt != null
        ? DateTime.now().difference(_recordingStartedAt!).inMilliseconds
        : 0;
    String? recordedPath;

    try {
      recordedPath = await _audioRecorder.stop();
    } catch (_) {
      recordedPath = null;
    }

    if (mounted) {
      setState(() {
        _isRecording = false;
        _syncWaveAnimation();
      });
    }

    if (elapsedMs < 350 || recordedPath == null || recordedPath.isEmpty) {
      _deleteTempFile(recordedPath);
      if (mounted) {
        setState(() => _statusText = 'আরেকটু সময় চেপে ধরে কথা বলুন');
      }
      return;
    }

    await _sendVoiceRequest(audioFilePath: recordedPath);
  }

  Future<void> _sendVoiceRequest({String? audioFilePath, String? directTranscript}) async {
    if (!mounted) return;
    setState(() {
      _isLoading = true;
      _statusText = 'সই ভাবছে... একটু অপেক্ষা করুন';
      _syncWaveAnimation();
    });

    try {
      final res = await ShoiApiClient.postMultipartVoice(
        '/voice',
        audioFilePath: audioFilePath,
        directTranscript: directTranscript,
        sessionId: _sessionId,
      );
      if (!mounted) return;

      if (res.statusCode == 200) {
        final data = jsonDecode(utf8.decode(res.bodyBytes)) as Map<String, dynamic>;
        await _handleVoiceResponse(data);
      } else {
        setState(() => _statusText = 'উত্তর পাওয়া যায়নি (${res.statusCode}), আবার চেষ্টা করুন');
      }
    } catch (_) {
      if (mounted) {
        setState(() => _statusText = 'ইন্টারনেট বা সার্ভার সংযোগ চেক করুন');
      }
    } finally {
      _deleteTempFile(audioFilePath);
      if (mounted) {
        setState(() {
          _isLoading = false;
          _syncWaveAnimation();
        });
      }
    }
  }

  Future<void> _handleVoiceResponse(Map<String, dynamic> data) async {
    final citList = data['citations'] as List?;
    final sugList = data['suggestions'] as List?;
    final audioB64 = data['audio_base64'] as String?;
    final returnedSession = data['session_id'] as String?;

    if (returnedSession != null && returnedSession.isNotEmpty) {
      _sessionId = returnedSession;
    }

    setState(() {
      _transcriptText = (data['transcript'] as String?) ?? '';
      _replyText = (data['reply_text'] as String?) ?? '';
      _citations = (citList != null && citList.isNotEmpty) ? citList.join(', ') : '';
      if (sugList != null && sugList.isNotEmpty) {
        _suggestions = sugList.map((e) => e.toString()).toList();
      }
      _statusText = 'কথা বলতে বোতামটি চেপে ধরুন';
    });

    if (audioB64 != null && audioB64.isNotEmpty) {
      try {
        final Uint8List bytes = Uint8List.fromList(base64Decode(audioB64));
        await _audioPlayer.stop();
        await _audioPlayer.play(BytesSource(bytes));
      } catch (_) {}
    }

    if (!mounted) return;

    final isEmergencyPayload = data['emergency_payload'] is Map && data['emergency_payload']['is_emergency'] == true;
    if (data['risk_level'] == 'high' || isEmergencyPayload) {
      Navigator.push(
        context,
        MaterialPageRoute(builder: (_) => const EmergencyScreen()),
      );
    }
  }

  void _deleteTempFile(String? path) {
    if (path == null || path.isEmpty) return;
    try {
      final f = File(path);
      if (f.existsSync()) {
        f.deleteSync();
      }
    } catch (_) {}
  }

  void _submitTypedQuery() {
    final text = _textController.text.trim();
    if (text.isEmpty || _isLoading) return;
    _textController.clear();
    _sendVoiceRequest(directTranscript: text);
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: const Row(
          children: [
            Text('🌸 সই (Shoi)'),
            SizedBox(width: 8),
            Text('🔒 সম্পূর্ণ নিরাপদ', style: TextStyle(fontSize: 12, color: Colors.grey)),
          ],
        ),
        actions: [
          IconButton(
            tooltip: 'লিখে জিজ্ঞাসা করুন',
            icon: Icon(_showTypeBar ? Icons.keyboard_hide : Icons.keyboard, color: ShoiTheme.primaryDark),
            onPressed: () => setState(() => _showTypeBar = !_showTypeBar),
          ),
          IconButton(
            icon: const Icon(Icons.emergency, color: ShoiTheme.emergencyColor),
            onPressed: () => Navigator.push(
              context,
              MaterialPageRoute(builder: (_) => const EmergencyScreen()),
            ),
          )
        ],
      ),
      body: SafeArea(
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 20),
          child: Column(
            children: [
              const SizedBox(height: 16),
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 8),
                decoration: BoxDecoration(
                  color: _isRecording ? Colors.red.shade50 : ShoiTheme.primaryLight,
                  borderRadius: BorderRadius.circular(20),
                ),
                child: Text(
                  _statusText,
                  style: TextStyle(
                    color: _isRecording ? ShoiTheme.emergencyColor : ShoiTheme.primaryDark,
                    fontWeight: FontWeight.bold,
                  ),
                ),
              ),
              if (_showTypeBar) ...[
                const SizedBox(height: 12),
                Row(
                  children: [
                    Expanded(
                      child: TextField(
                        controller: _textController,
                        textInputAction: TextInputAction.send,
                        onSubmitted: (_) => _submitTypedQuery(),
                        decoration: InputDecoration(
                          hintText: 'আপনার স্বাস্থ্য প্রশ্নটি লিখুন...',
                          isDense: true,
                          border: OutlineInputBorder(borderRadius: BorderRadius.circular(14)),
                        ),
                      ),
                    ),
                    const SizedBox(width: 8),
                    IconButton.filled(
                      onPressed: _isLoading ? null : _submitTypedQuery,
                      icon: const Icon(Icons.send),
                    ),
                  ],
                ),
              ],
              const Spacer(),
              // Hold-to-Talk Microphone Button
              Center(
                child: Listener(
                  onPointerDown: (_) => _startHoldRecording(),
                  onPointerUp: (_) => _stopAndSendRecording(),
                  onPointerCancel: (_) => _stopAndSendRecording(),
                  child: Stack(
                    alignment: Alignment.center,
                    children: [
                      if (_isRecording || _isLoading)
                        ScaleTransition(
                          scale: Tween(begin: 1.0, end: 1.32).animate(_waveController),
                          child: Container(
                            width: 145,
                            height: 145,
                            decoration: BoxDecoration(
                              shape: BoxShape.circle,
                              color: (_isRecording ? ShoiTheme.emergencyColor : ShoiTheme.primaryColor).withOpacity(0.22),
                            ),
                          ),
                        ),
                      AnimatedContainer(
                        duration: const Duration(milliseconds: 180),
                        width: _isRecording ? 132 : 120,
                        height: _isRecording ? 132 : 120,
                        decoration: BoxDecoration(
                          shape: BoxShape.circle,
                          gradient: LinearGradient(
                            colors: _isRecording
                                ? [const Color(0xFFE53935), const Color(0xFFB71C1C)]
                                : [ShoiTheme.primaryColor, ShoiTheme.primaryDark],
                          ),
                          boxShadow: [
                            BoxShadow(
                              color: (_isRecording ? Colors.red : ShoiTheme.primaryColor).withOpacity(0.35),
                              blurRadius: 20,
                              offset: const Offset(0, 8),
                            )
                          ],
                        ),
                        child: Icon(
                          _isRecording ? Icons.graphic_eq : Icons.mic,
                          size: 55,
                          color: Colors.white,
                        ),
                      ),
                    ],
                  ),
                ),
              ),
              const SizedBox(height: 14),
              Text(
                _isRecording ? 'বলুন... ছাড়লেই উত্তর পাবেন' : 'কথা বলতে বোতামটি চেপে ধরুন, ছাড়লেই উত্তর পাবেন',
                textAlign: TextAlign.center,
                style: const TextStyle(color: Colors.grey, fontSize: 13),
              ),
              const SizedBox(height: 12),
              if (_suggestions.isNotEmpty && _replyText.isEmpty)
                Wrap(
                  spacing: 8,
                  runSpacing: 6,
                  alignment: WrapAlignment.center,
                  children: _suggestions
                      .take(3)
                      .map((chip) => ActionChip(
                            label: Text(chip, style: const TextStyle(fontSize: 12)),
                            onPressed: _isLoading ? null : () => _sendVoiceRequest(directTranscript: chip),
                          ))
                      .toList(),
                ),
              const Spacer(),

              // Transcript & Voice Response Card
              if (_replyText.isNotEmpty)
                Flexible(
                  child: SingleChildScrollView(
                    child: Card(
                      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(16)),
                      color: const Color(0xFFFFF9FA),
                      child: Padding(
                        padding: const EdgeInsets.all(16),
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Row(
                              children: [
                                const Text('🌸 সই-এর উত্তর', style: TextStyle(fontWeight: FontWeight.bold, color: ShoiTheme.primaryDark)),
                                const Spacer(),
                                Icon(
                                  _isPlayingAudio ? Icons.graphic_eq : Icons.volume_up,
                                  size: 18,
                                  color: ShoiTheme.primaryColor,
                                ),
                              ],
                            ),
                            if (_transcriptText.isNotEmpty) ...[
                              const SizedBox(height: 6),
                              Text('আপনি: "$_transcriptText"', style: const TextStyle(fontSize: 12, color: Colors.black54)),
                            ],
                            const SizedBox(height: 8),
                            Text(_replyText, style: const TextStyle(fontSize: 15, height: 1.4)),
                            if (_citations.isNotEmpty) ...[
                              const SizedBox(height: 8),
                              Text('সূত্র: $_citations', style: const TextStyle(fontSize: 12, color: Colors.grey)),
                            ]
                          ],
                        ),
                      ),
                    ),
                  ),
                ),

              const SizedBox(height: 16),
            ],
          ),
        ),
      ),
    );
  }
}
