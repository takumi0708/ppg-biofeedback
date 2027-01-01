// KKHMF / PulseSensor 型アナログセンサー: Signal→A0, VCC→5V, GND→GND
// Arduino Uno R3. 200 Hz, 115200 baud, CSV: sample_index,adc
const uint32_t PERIOD_US = 5000;
uint32_t nextSample, sequence = 0;
void setup() {
  Serial.begin(115200);
  nextSample = micros();
}
void loop() {
  uint32_t now = micros();
  if ((int32_t)(now - nextSample) >= 0) {
    uint32_t skipped = (now - nextSample) / PERIOD_US;
    sequence += skipped;
    nextSample += (skipped + 1) * PERIOD_US;
    int value = analogRead(A0);
    Serial.print(sequence++);
    Serial.print(',');
    Serial.println(value);
  }
}
