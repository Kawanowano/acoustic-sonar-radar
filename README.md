# Wireless Multi-Target Acoustic Sonar & Doppler Radar

Sistem radar akustik nirkabel berbasis pemrosesan sinyal digital (DSP) yang mengubah speaker dan mikrofon smartphone Android menjadi *transceiver* gelombang suara, sementara **Laptop / PC** (`Python` + `NumPy` + `SciPy`) bertindak sebagai mesin komputasi FFT dan layar visualisasi radar waktu nyata (*real-time*).

---

## Bahasa Indonesia

### Fitur Utama
- **Zero-Hardware Engineering:** 100% berjalan menggunakan perangkat yang sudah dimiliki (Smartphone Android & Laptop / PC) tanpa sensor ultrasonik tambahan.
- **Wireless Self-Signed HTTPS:** Otomatis membuat sertifikat SSL lokal agar Google Chrome HP mengizinkan akses mikrofon mentah (`getUserMedia`) melalui Wi-Fi atau Hotspot Pribadi.
- **SNR & Doppler Shift Detection:** Menggunakan kalibrasi *baseline noise floor* berbasis *Signal-to-Noise Ratio* (SNR) dan *Exponential Moving Average* (EMA) untuk mendeteksi gerakan (`MENDEKAT`, `MENJAUH`, `DIAM`) serta mengestimasi jarak pantulan secara halus.
- **Multi-Target & Harmonic Suppression:** Mendeteksi banyak sumber suara atau gema pantulan sekaligus (`scipy.signal.find_peaks`) dan menyaring kelipatan harmonik agar satu sumber suara tidak terpecah menjadi banyak titik palsu.

### Persiapan & Cara Menjalankan
1. **Laptop / PC (Linux / macOS / WSL):**
   ```bash
   git clone https://github.com
   cd acoustic-sonar-radar
   python server/sonar_server.py
   ```
   *(Pastikan `python`, `numpy`, `scipy`, dan `openssl` sudah terpasang. Jika firewall Linux aktif, buka port dengan `sudo firewall-cmd --add-port=8080/tcp`.)*
2. **Menghubungkan Smartphone Android:**
   - Hubungkan Laptop / PC dan HP ke jaringan Wi-Fi atau **Hotspot Pribadi** yang sama.
   - Buka `https://localhost:8080/radar` di browser Laptop / PC.
   - Buka alamat IP lokal yang tertera di terminal (contoh: `https://10.200.x.x:8080/`) pada Google Chrome HP, lalu pilih **Advanced > Proceed** untuk melewati peringatan sertifikat lokal.
   - Naikkan volume media HP ke ~80%, arahkan sisi bawah HP ke ruang terbuka, tekan **Start Sonar**, lalu klik **Kalibrasi Ruang Kosong / Noise Floor** di layar radar.

---

## English Version

### Project Overview
A zero-hardware wireless **Multi-Target Acoustic Sonar & Doppler Radar** transforming an Android smartphone's built-in speaker and microphone into an active acoustic transceiver, while a **Laptop / PC** (`Python`, `NumPy`, `SciPy`) serves as the real-time FFT Digital Signal Processing (DSP) engine and submarine-style radar display.

### Key Features
- **Zero External Hardware:** Operates entirely on an existing Android smartphone and Laptop / PC.
- **Encrypted Local Telemetry:** Auto-generates self-signed SSL certificates so mobile Chrome grants raw microphone access (`getUserMedia`) over local Wi-Fi or Personal Hotspot.
- **SNR Distance & Doppler Tracking:** Applies Signal-to-Noise Ratio (SNR) baseline calibration and Exponential Moving Average (EMA) smoothing to classify target motion (`APPROACHING`, `RECEDING`, `STATIONARY`) and stabilize target blips.
- **Multi-Target & Harmonic Suppression:** Uses `scipy.signal.find_peaks` with harmonic overtone filtering so distinct sound sources or echoes map cleanly onto the radar display.

### Quick Start
1. **Run Server on Laptop / PC:**
   ```bash
   git clone https://github.com
   cd acoustic-sonar-radar
   python server/sonar_server.py
   ```
2. **Connect Smartphone:**
   - Connect both devices to the same Wi-Fi or **Personal Hotspot**.
   - Open `https://localhost:8080/radar` on your Laptop / PC browser.
   - Open the `https://192.168.x.x:8080/` URL printed in the terminal on Android Chrome, accept the self-signed certificate warning, set media volume to ~80%, and tap **Start Sonar**.
   - Keep the area clear and click **Kalibrasi Ruang Kosong / Noise Floor** on the radar dashboard.

### Catatan Pemetaan 360 Derajat (360-Degree Mapping Note)
- **ID:** Mikrofon menangkap suara 360 derajat (omnidirectional), namun sudut posisi di layar radar dipetakan dari distribusi frekuensi (spectral mapping), bukan arah fisik multi-mikrofon.
- **EN:** The smartphone mic captures audio omnidirectionally (360 degrees), while radar azimuth angles are mapped from frequency distribution rather than physical multi-mic beamforming.
