# Acoustic Sonar & Doppler Radar

Transceiver web untuk browser Android dan dashboard DSP pada laptop Linux. Server memakai Python standard library untuk HTTPS/HTTP dan `numpy` untuk FFT.

## Menjalankan server

```bash
cd /home/Kawanowanoks/Projects/acoustic-sonar
python3 -m pip install numpy scipy
python3 server/sonar_server.py
```

Server bind ke `0.0.0.0:8080` dan membuat `cert.pem` serta `key.pem` self-signed dengan OpenSSL saat keduanya belum ada. Alamat IP LAN laptop dicetak di terminal, misalnya `https://192.168.1.20:8080/`.

## Menghubungkan lewat Wi-Fi / hotspot

Sambungkan HP dan laptop ke jaringan Wi-Fi atau hotspot yang sama. Buka URL HTTPS IP yang dicetak server di Chrome Android. Karena sertifikat dibuat lokal dan self-signed, Chrome menampilkan peringatan sertifikat; buka opsi **Advanced/Lanjutan** lalu lanjutkan ke alamat tersebut. Setelah halaman terbuka, tekan **Mulai Sonar** dan izinkan akses mikrofon.

Jika jaringan mengaktifkan client isolation, HP tidak dapat mengakses laptop. Pastikan firewall laptop mengizinkan koneksi masuk TCP port 8080.

## Menghubungkan lewat USB

Dengan USB debugging aktif, jalankan:

```bash
adb reverse tcp:8080 tcp:8080
```

Buka `https://localhost:8080/` di HP. Dashboard radar laptop tersedia di `https://localhost:8080/radar` (atau IP LAN laptop diikuti `/radar`).

Gunakan slider carrier 12–20 kHz (default 16 kHz) untuk menyesuaikan respons speaker/mikrofon. Tombol **Test Ping (1000 Hz)** memutar nada uji dan membandingkan respons mikrofon yang tertangkap. Pilih CW untuk indikasi Doppler, atau Chirp untuk pulsa sapuan carrier hingga maksimal +4 kHz. Pilih **Multi-Echo Sonar** untuk memindai carrier ±1,5 kHz atau **Multi-Source Acoustic Radar** untuk spektrum 300–19.000 Hz. Setelah memilih mode dan carrier, tekan **Kalibrasi Ruang Kosong / Noise Floor** di dashboard; mode/carrier yang berbeda perlu dikalibrasi terpisah. Dashboard menampilkan indikator paket, RMS dBFS, amplitudo puncak, dan maksimal empat target signifikan.

## Catatan pengukuran

Frontend meminta `echoCancellation`, `noiseSuppression`, dan `autoGainControl` bernilai false, tetapi dukungan dan respons frekuensi tetap bergantung pada hardware, browser, serta pemrosesan audio Android. Nada 18.5–20 kHz mungkin tidak diputar atau ditangkap dengan baik pada sebagian perangkat.

Estimasi jarak bersifat relatif dan berbasis perubahan energi pantulan setelah kalibrasi. Pengukuran jarak akustik absolut memerlukan referensi transmit/receive yang tersinkron dan kalibrasi perangkat/ruang; angka dashboard bukan instrumen ukur presisi. Status Doppler merupakan perkiraan dari puncak spektrum dekat 18.5 kHz.
