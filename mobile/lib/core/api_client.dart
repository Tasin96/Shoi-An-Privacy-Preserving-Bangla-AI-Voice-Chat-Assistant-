import 'dart:convert';
import 'package:http/http.dart' as http;
import 'package:flutter_secure_storage/flutter_secure_storage.dart';

class ShoiApiClient {
  static const String baseUrl = 'http://10.0.2.2:8000'; // Android emulator localhost or VPS URL
  static const _storage = FlutterSecureStorage();
  static const Duration _requestTimeout = Duration(seconds: 20);
  static const Duration _voiceTimeout = Duration(seconds: 30);

  static Future<String?> getToken() async {
    return await _storage.read(key: 'shoi_jwt_token');
  }

  static Future<void> setToken(String token) async {
    await _storage.write(key: 'shoi_jwt_token', value: token);
  }

  static Future<void> clearAuth() async {
    await _storage.deleteAll();
  }

  static Future<Map<String, String>> _getHeaders({bool includeJsonContentType = true}) async {
    final token = await getToken();
    return {
      if (includeJsonContentType) 'Content-Type': 'application/json',
      if (token != null) 'Authorization': 'Bearer $token',
    };
  }

  static Future<http.Response> get(String endpoint) async {
    final headers = await _getHeaders();
    return await http.get(Uri.parse('$baseUrl$endpoint'), headers: headers).timeout(_requestTimeout);
  }

  static Future<http.Response> post(String endpoint, Map<String, dynamic> body) async {
    final headers = await _getHeaders();
    return await http.post(
      Uri.parse('$baseUrl$endpoint'),
      headers: headers,
      body: jsonEncode(body),
    ).timeout(_requestTimeout);
  }

  static Future<http.Response> put(String endpoint, Map<String, dynamic> body) async {
    final headers = await _getHeaders();
    return await http.put(
      Uri.parse('$baseUrl$endpoint'),
      headers: headers,
      body: jsonEncode(body),
    ).timeout(_requestTimeout);
  }

  static Future<http.Response> delete(String endpoint) async {
    final headers = await _getHeaders();
    return await http.delete(Uri.parse('$baseUrl$endpoint'), headers: headers).timeout(_requestTimeout);
  }

  static Future<http.Response> postMultipartVoice(
    String endpoint, {
    String? audioFilePath,
    String? directTranscript,
    String? sessionId,
  }) async {
    final request = http.MultipartRequest('POST', Uri.parse('$baseUrl$endpoint'));
    final headers = await _getHeaders(includeJsonContentType: false);
    if (sessionId != null && sessionId.isNotEmpty) {
      headers['X-Session-Id'] = sessionId;
    }
    request.headers.addAll(headers);

    if (audioFilePath != null && audioFilePath.isNotEmpty) {
      request.files.add(await http.MultipartFile.fromPath('audio_file', audioFilePath));
    }
    if (directTranscript != null && directTranscript.isNotEmpty) {
      request.fields['direct_transcript'] = directTranscript;
    }
    if (sessionId != null && sessionId.isNotEmpty) {
      request.fields['session_id'] = sessionId;
    }

    final streamed = await request.send().timeout(_voiceTimeout);
    return await http.Response.fromStream(streamed).timeout(_voiceTimeout);
  }
}
