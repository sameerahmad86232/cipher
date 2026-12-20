import 'dart:async';
import 'dart:convert';
import 'dart:io';

import '../models/agent_models.dart';

/// Discovers running Voice PC Control agents over the phone's Wi-Fi hotspot subnet.
class DiscoveryService {
  static const int discoveryPort = 8766;
  static const String requestPayload = 'VOICE_PC_DISCOVER_V1';

  Future<List<DiscoveredLaptop>> scan({
    Duration timeout = const Duration(milliseconds: 1800),
  }) async {
    final found = <String, DiscoveredLaptop>{};
    RawDatagramSocket? socket;
    try {
      socket = await RawDatagramSocket.bind(InternetAddress.anyIPv4, 0);
      socket.broadcastEnabled = true;

      final sub = socket.listen((event) {
        if (event != RawSocketEvent.read) return;
        final dg = socket?.receive();
        if (dg == null) return;
        try {
          final json = jsonDecode(utf8.decode(dg.data));
          if (json is Map<String, dynamic>) {
            final laptop = DiscoveredLaptop.fromJson(json);
            if (laptop != null) {
              found['${laptop.ip}:${laptop.port}'] = laptop;
            }
          }
        } catch (_) {
          // Ignore unrelated LAN broadcasts.
        }
      });

      final targets = await _buildBroadcastTargets();
      final bytes = utf8.encode(requestPayload);
      for (final target in targets) {
        try {
          socket.send(bytes, target, discoveryPort);
        } catch (_) {
          // Some interfaces reject broadcast packets.
        }
      }

      await Future<void>.delayed(timeout);
      await sub.cancel();
    } catch (_) {
      // Gracefully return any devices found (or empty list for manual/QR fallback).
    } finally {
      socket?.close();
    }
    return found.values.toList();
  }

  Future<List<InternetAddress>> _buildBroadcastTargets() async {
    final addresses = <String>{
      '255.255.255.255',
      '192.168.43.255', // Android hotspot classic
      '192.168.137.255', // Windows hotspot
      '172.20.10.15', // iOS hotspot
    };
    try {
      final interfaces = await NetworkInterface.list(
        type: InternetAddressType.IPv4,
        includeLoopback: false,
      );
      for (final iface in interfaces) {
        for (final addr in iface.addresses) {
          final parts = addr.address.split('.');
          if (parts.length == 4) {
            addresses.add('${parts[0]}.${parts[1]}.${parts[2]}.255');
          }
        }
      }
    } catch (_) {
      // Keep default broadcast addresses.
    }
    return addresses
        .map(InternetAddress.tryParse)
        .whereType<InternetAddress>()
        .toList();
  }
}
