# detection/

Cry detection ML pipeline.

- Training: PyTorch on Mac (M-series), export to TFLite
- Inference: TFLite + XNNPACK on Pi 4
- Audio capture: separate from stream via ALSA

## Key decisions (from OpenBabyMonitor research)

- Input features: log mel spectrograms, 64 mel bands, 8kHz, 125-3600Hz
- 3 classes: cry, babble/laugh, ambient
- Temporal smoothing: N-of-M consecutive positives before alerting
- Simple loudness threshold as no-ML fallback
- Training data: Google AudioSet
