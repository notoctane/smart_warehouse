#!/bin/sh
set -eu
mkdir -p /mosquitto/auth
mosquitto_passwd -b -c /mosquitto/auth/passwords backend "$MQTT_BACKEND_PASSWORD"
mosquitto_passwd -b /mosquitto/auth/passwords shelf-01 "$MQTT_SHELF01_PASSWORD"
mosquitto_passwd -b /mosquitto/auth/passwords shelf-02 "$MQTT_SHELF02_PASSWORD"
mosquitto_passwd -b /mosquitto/auth/passwords shelf-03 "$MQTT_SHELF03_PASSWORD"
chown -R mosquitto:mosquitto /mosquitto/auth /mosquitto/data
chmod 600 /mosquitto/auth/passwords
exec mosquitto -c /mosquitto/config/mosquitto.conf
