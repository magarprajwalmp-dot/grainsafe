/*
 * GRAINSAFE — secrets.example.h
 * ---------------------------------------------------------------------------
 * Copy this file to firmware/secrets.h and fill in your own values.
 *
 *   cp firmware/secrets.example.h firmware/secrets.h
 *
 * firmware/secrets.h is listed in .gitignore and must never be committed.
 * Never hard-code a Wi-Fi password in config.h or in the .ino sketch.
 * ---------------------------------------------------------------------------
 */
#ifndef GRAINSAFE_SECRETS_H
#define GRAINSAFE_SECRETS_H

/* 2.4 GHz Wi-Fi only — the ESP32 has no 5 GHz radio. */
#define WIFI_SSID     "YOUR_WIFI_SSID"
#define WIFI_PASSWORD "YOUR_WIFI_PASSWORD"

/* IPv4 address of the laptop running the Flask backend on the SAME network.
 * macOS:   ipconfig getifaddr en0
 * Linux:   hostname -I
 * Windows: ipconfig  (look at "IPv4 Address" of the active adapter)
 * The ESP32 cannot resolve "localhost".                                    */
#define BACKEND_HOST "192.168.1.100"
#define BACKEND_PORT 5000
/* Must match GRAINSAFE_DEVICE_TOKEN in the backend environment. */
#define GRAINSAFE_DEVICE_TOKEN "CHANGE_ME_TO_A_LONG_RANDOM_SECRET"

#endif /* GRAINSAFE_SECRETS_H */
