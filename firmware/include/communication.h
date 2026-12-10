/*
 * GRAINSAFE — communication.h
 * ---------------------------------------------------------------------------
 * Wi-Fi link + HTTP POST JSON to the Flask backend.
 *
 * The link is strictly optional for safety: if the network or the laptop is
 * gone, sensor acquisition, reliability assessment, risk rules and fan safety
 * continue locally. Upload failures are counted and retried next cycle with
 * fresh data; values are never invented to fill a gap.
 * ---------------------------------------------------------------------------
 */
#ifndef GRAINSAFE_COMMUNICATION_H
#define GRAINSAFE_COMMUNICATION_H

#include <Arduino.h>
#include <WiFi.h>
#include <Preferences.h>

#include "config.h"
#include "fan_controller.h"
#include "reliability.h"
#include "risk_engine.h"
#include "sensor_manager.h"

class CommunicationManager {
 public:
  void begin();
  void update(const SensorSnapshot& snap, const ReliabilityReport& reliability,
              const RiskReport& risk, FanController& fan, uint32_t now_ms);

  bool wifi_connected() const { return WiFi.status() == WL_CONNECTED; }
  bool backend_reachable() const { return last_post_ok_; }
  uint32_t uploads_ok() const { return uploads_ok_; }
  uint32_t uploads_failed() const { return uploads_failed_; }
  const String& last_error() const { return last_error_; }
  int last_status_code() const { return last_status_code_; }

 private:
  bool last_post_ok_ = false;
  bool posted_once_ = false;
  uint32_t uploads_ok_ = 0;
  uint32_t uploads_failed_ = 0;
  uint32_t last_upload_ms_ = 0;
  uint32_t last_command_poll_ms_ = 0;
  uint32_t last_wifi_attempt_ms_ = 0;
  int last_status_code_ = 0;
  String last_error_ = "no attempt yet";
  String pending_ack_id_;
  String pending_ack_status_;
  String pending_ack_reason_;
  String last_command_id_;
  Preferences command_prefs_;

  void connect_wifi(uint32_t now_ms);
  bool post_payload(const SensorSnapshot& snap, const ReliabilityReport& reliability,
                    const RiskReport& risk, const FanStatus& fan, uint32_t now_ms);
  String build_payload(const SensorSnapshot& snap,
                       const ReliabilityReport& reliability, const RiskReport& risk,
                       const FanStatus& fan, uint32_t now_ms);
  void poll_fan_command(FanController& fan, uint32_t now_ms);
};

#endif /* GRAINSAFE_COMMUNICATION_H */
