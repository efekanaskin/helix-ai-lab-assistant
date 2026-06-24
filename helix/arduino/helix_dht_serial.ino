/*
 * HELIX — DHT22 on Arduino Uno/Nano, UART to Raspberry Pi
 *
 * Libraries (Arduino IDE → Library Manager):
 *   - "DHT sensor library" by Adafruit
 *   - "Adafruit Unified Sensor" (dependency)
 *
 * DHT22 wiring (on Arduino):
 *   VCC  → 5V
 *   GND  → GND
 *   DATA → D4
 */*

#include <DHT.h>

const uint8_t DHT_PIN = 4;
const uint8_t DHT_TYPE = DHT22;

DHT dht(DHT_PIN, DHT_TYPE);

void setup() {
  Serial.begin(9600);
  delay(800);
  dht.begin();
  Serial.println(F("HELIX_DHT_READY"));
}

void loop() {
  float t = dht.readTemperature();
  float h = dht.readHumidity();

  if (!isnan(t) && !isnan(h)) {
    Serial.print(F("TEMP:"));
    Serial.print(t, 1);
    Serial.print(F(",HUM:"));
    Serial.println(h, 1);
  } else {
    Serial.println(F("ERR:DHT_READ_FAIL"));
  }

  delay(2000);
}
