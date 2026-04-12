# stream/

Video + audio HLS streaming pipeline.

- `libcamera-vid` for Pi Camera V2 capture
- `ffmpeg` for encoding + HLS segmenting
- Streams written to tmpfs (`/run/shm/babycall/`) to avoid SD card wear

## Key decisions (from OpenBabyMonitor research)

- Use `libcamera-vid` piped to ffmpeg (not `picam` which is unmaintained/legacy)
- HLS segments: 1 second, playlist size 3, `delete_segments` + no cache for low latency
- AAC audio (not MP3) for better HLS compatibility and efficiency
- Audio capture for detection runs separately from the stream
