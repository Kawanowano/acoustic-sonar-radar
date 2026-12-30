# Wireless Acoustic Sonar & Proximity Radar

Sistem radar akustik nirkabel berbasis pemrosesan sinyal digital (DSP) menggunakan smartphone Android sebagai transceiver dan Laptop / PC sebagai pemroses FFT serta layar radar waktu nyata.

## Bahasa Indonesia
- **Single-Dot Dynamic Proximity:** Melacak 1 titik dominan secara mulus berdasarkan intensitas pantulan/suara di atas batas bisikan (+7 dB SNR) dengan zona jarak **Hijau** (91–150 cm / Jauh), **Kuning** (46–90 cm / Sedang), dan **Merah** (15–45 cm / Dekat).
- **Doppler Shift & Kalibrasi Noise Floor:** Menghitung arah gerakan (`MENDEKAT`, `MENJAUH`, `DIAM`) dan menyaring kebisingan latar belakang secara otomatis.
- **Cara Menjalankan:** Jalankan `python server/sonar_server.py` di Laptop / PC, buka `https://localhost:8080/radar`, lalu buka alamat IP lokal di Chrome HP dan tekan **Start Sonar**.

## English Version
- **Single-Dot Dynamic Proximity:** Smoothly tracks the dominant acoustic reflection/source above whisper level (+7 dB SNR) across **Green** (91–150 cm / Far), **Yellow** (46–90 cm / Medium), and **Red** (15–45 cm / Near) distance zones.
- **Doppler Shift & Baseline Calibration:** Detects motion states (`APPROACHING`, `RECEDING`, `STATIONARY`) while filtering ambient room noise.
- **Quick Start:** Run `python server/sonar_server.py` on your Laptop / PC, open `https://localhost:8080/radar`, and connect your smartphone Chrome browser to the printed local HTTPS URL.
