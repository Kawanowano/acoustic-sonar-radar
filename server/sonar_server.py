#!/usr/bin/env python3
"""Small HTTP receiver and live acoustic radar dashboard."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import json
import math
import ipaddress
import os
import shutil
import socket
import ssl
import subprocess
import threading
import time

try:
    import numpy as np
    from scipy.signal import find_peaks
except ImportError as exc:
    raise SystemExit("DSP memerlukan NumPy dan SciPy: python3 -m pip install numpy scipy") from exc

ROOT = Path(__file__).resolve().parent.parent
CLIENT = ROOT / "client"
LOCK = threading.Lock()
STATE = {
    "connected": False, "mode": "cw", "status": "DIAM", "distance_cm": None,
    "spectrum": [], "sample_rate": 48000, "updated": 0, "level": 0,
    "level_dbfs": -160.0, "peak": 0.0, "packet_id": 0,
    "noise_floor": None, "shift_hz": 0.0, "doppler_shift": 0.0,
    "shift_raw_hz": 0.0, "peak_freq_hz": None,
    "carrier_hz": 16000, "carrier_offset_hz": 0.0,
    "filter_mode": "multi_echo", "targets": [],
    "baseline_carrier_hz": None, "baseline_filter_mode": None, "baseline_shift_hz": 0.0,
    "baseline_spectrum": None, "baseline_db": None, "baseline_freqs": [],
    "spectrum_history": [], "target_last_seen": {}, "snr_db": 0.0,
    "scan_freqs": [], "scan_amplitudes": [], "delta_energy": 0.0,
}

MULTI_ECHO_BANDWIDTH_HZ = 1200.0
DOPPLER_THRESHOLD_HZ = 0.06
EMA_ALPHA = 0.25
MAX_TARGETS = 3
TARGET_MIN_SPACING_HZ = 1000.0
TARGET_EMA_ALPHA = 0.25
HARMONIC_TOLERANCE = 0.10

def json_safe(value):
    """Convert NumPy containers/scalars to JSON-native values recursively."""
    if isinstance(value, np.ndarray):
        return [json_safe(item) for item in value.tolist()]
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, dict):
        return {str(key): json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(item) for item in value]
    return value

def local_ipv4():
    """Return the IPv4 address the OS would use on the current LAN."""
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        # UDP connect selects a route/source address without sending a packet.
        probe.connect(("192.0.2.1", 80))
        address = probe.getsockname()[0]
        if not address.startswith("127."):
            return address
    except OSError:
        pass
    finally:
        probe.close()
    for result in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
        address = result[4][0]
        try:
            if ipaddress.ip_address(address).is_private and not address.startswith("127."):
                return address
        except ValueError:
            continue
    return "127.0.0.1"

def ensure_certificate(address):
    cert_path = ROOT / "cert.pem"
    key_path = ROOT / "key.pem"
    if cert_path.exists() and key_path.exists():
        return cert_path, key_path
    openssl = shutil.which("openssl")
    if not openssl:
        raise SystemExit("OpenSSL tidak ditemukan. Pasang openssl, lalu jalankan server lagi.")
    # The IP SAN is required by current browsers when the phone connects by LAN IP.
    command = [openssl, "req", "-x509", "-newkey", "rsa:2048", "-sha256", "-nodes",
               "-keyout", str(key_path), "-out", str(cert_path), "-days", "3650",
               "-subj", f"/CN={address}", "-addext", f"subjectAltName=IP:{address},DNS:localhost,IP:127.0.0.1"]
    try:
        subprocess.run(command, check=True, capture_output=True, text=True)
        os.chmod(key_path, 0o600)
        print(f"Sertifikat self-signed dibuat: {cert_path}")
    except (OSError, subprocess.CalledProcessError) as exc:
        cert_path.unlink(missing_ok=True)
        key_path.unlink(missing_ok=True)
        detail = exc.stderr.strip() if isinstance(exc, subprocess.CalledProcessError) else str(exc)
        raise SystemExit(f"Gagal membuat sertifikat HTTPS dengan OpenSSL: {detail}") from exc
    return cert_path, key_path

def process_frame(body):
    samples = np.asarray(body.get("samples", []), dtype=np.float32).reshape(-1)
    sr = int(body.get("sampleRate", 48000))
    mode = str(body.get("mode", "cw"))
    carrier_hz = int(body.get("carrierHz", 16000))
    if samples.size < 128 or samples.size > 16384 or sr < 8000 or sr > 192000:
        raise ValueError("Frame audio tidak valid")
    if carrier_hz < 12000 or carrier_hz > 20000:
        raise ValueError("Carrier harus berada di antara 12000 dan 20000 Hz")
    if mode not in ("cw", "chirp"):
        raise ValueError("Mode harus cw atau chirp")
    samples = np.nan_to_num(samples)

    with LOCK:
        filter_mode = STATE["filter_mode"]
        baseline_freqs = STATE["baseline_freqs"]
        baseline_spectrum = STATE["baseline_spectrum"]
        baseline_db_profile = STATE["baseline_db"]
        baseline_mode = STATE["baseline_filter_mode"]
        baseline_carrier = STATE["baseline_carrier_hz"]
        previous_targets = list(STATE["targets"])
        previous_target_seen = dict(STATE["target_last_seen"])
        previous_snr = float(STATE["snr_db"])
        previous_shift = float(STATE["shift_hz"]) if STATE["carrier_hz"] == carrier_hz else 0.0
        previous_peak_freq = STATE["peak_freq_hz"]
        baseline_shift = float(STATE["baseline_shift_hz"])
        history_carrier_hz = int(STATE["carrier_hz"])

    nyquist = sr / 2.0
    if filter_mode == "multi_echo":
        scan_low = max(300.0, carrier_hz - MULTI_ECHO_BANDWIDTH_HZ)
        scan_high = min(19000.0, nyquist, carrier_hz + MULTI_ECHO_BANDWIDTH_HZ)
    else:
        scan_low = 300.0
        scan_high = min(19000.0, nyquist)

    window = np.hanning(samples.size).astype(np.float32)
    fft_freqs = np.fft.rfftfreq(samples.size, 1.0 / sr)
    fft_amplitude = np.abs(np.fft.rfft(samples * window)) * (2.0 / max(float(np.sum(window)), 1.0))
    scan_mask = (fft_freqs >= scan_low) & (fft_freqs <= scan_high)
    scan_freqs = fft_freqs[scan_mask]
    scan_amplitudes = fft_amplitude[scan_mask]

    # Empty-room calibration is interpolated onto this frame's FFT grid.
    baseline_valid = (baseline_spectrum is not None and len(baseline_freqs) > 1
                      and baseline_mode == filter_mode
                      and (filter_mode != "multi_echo" or baseline_carrier == carrier_hz))
    if baseline_valid and scan_freqs.size > 0:
        baseline_curve = np.interp(scan_freqs, baseline_freqs, baseline_spectrum,
                                   left=baseline_spectrum[0], right=baseline_spectrum[-1])
        baseline_db_curve = np.interp(scan_freqs, baseline_freqs, baseline_db_profile,
                                      left=baseline_db_profile[0], right=baseline_db_profile[-1])
        residual = np.maximum(scan_amplitudes - baseline_curve, 0.0)
    else:
        baseline_curve = np.zeros(scan_amplitudes.size, dtype=np.float64)
        baseline_db_curve = np.full(scan_amplitudes.size, -200.0)
        residual = scan_amplitudes.copy()

    is_multi_echo = filter_mode == "multi_echo"
    snr_threshold_db = 2.5 if is_multi_echo else 9.0
    prominence_threshold_db = 0.0
    max_targets = 2 if is_multi_echo else MAX_TARGETS
    min_peak_spacing_hz = 250.0 if is_multi_echo else 1.0
    noise_floor = 1e-7
    peak_indices = np.asarray([], dtype=int)
    peak_prominences = {}
    if residual.size > 0:
        median = float(np.median(residual))
        mad = float(np.median(np.abs(residual - median)))
        noise_floor = max(median + 4.0 * max(mad, 1e-9), median * 2.5, 1e-7)
        # Apply per-bin SNR and prominence below; a broadband threshold here
        # would hide valid mode-specific candidates when the baseline varies.
        height_threshold = 1e-7
        peak_prominence_floor = 1e-7
        bin_hz = sr / samples.size
        min_peak_distance = max(1, int(math.ceil(min_peak_spacing_hz / bin_hz)))
        if baseline_valid:
            peak_indices, properties = find_peaks(residual, height=height_threshold,
                                                   prominence=peak_prominence_floor,
                                                   distance=min_peak_distance)
            peak_prominences = {int(idx): float(prominence)
                                for idx, prominence in zip(peak_indices, properties.get("prominences", []))}

    if peak_indices.size > 0 and baseline_valid:
        filtered_indices = []
        for idx in peak_indices:
            idx = int(idx)
            amp = max(float(scan_amplitudes[idx]), 1e-10)
            snr_db = 20.0 * math.log10(amp) - float(baseline_db_curve[idx])
            prominence = peak_prominences.get(idx, 0.0)
            local_floor = max(amp - prominence, float(baseline_curve[idx]), 1e-10)
            prominence_db = 20.0 * math.log10(amp / local_floor)
            if snr_db >= snr_threshold_db and prominence_db >= prominence_threshold_db:
                filtered_indices.append(idx)
        peak_indices = np.asarray(filtered_indices, dtype=int)

    # Rank by baseline-relative SNR, then merge nearby peaks and harmonics.
    ranked_peaks = sorted(
        (int(idx) for idx in peak_indices),
        key=lambda idx: 20.0 * math.log10(max(float(scan_amplitudes[idx]), 1e-10)) -
                        float(baseline_db_curve[idx]), reverse=True)
    accepted_peaks = []
    for peak_idx in ranked_peaks:
        freq = float(scan_freqs[peak_idx])
        clustered_with_existing = False
        for stronger_idx in accepted_peaks:
            stronger_freq = float(scan_freqs[stronger_idx])
            if not is_multi_echo and abs(freq - stronger_freq) < 1800.0:
                clustered_with_existing = True
                break
            lower_freq, higher_freq = sorted((freq, stronger_freq))
            for harmonic in (2, 3, 4, 5, 6):
                expected = lower_freq * harmonic
                if abs(higher_freq - expected) <= expected * HARMONIC_TOLERANCE:
                    clustered_with_existing = True
                    break
            if clustered_with_existing:
                break
        if not clustered_with_existing:
            accepted_peaks.append(peak_idx)
        if len(accepted_peaks) >= max_targets:
            break
    peak_indices = np.asarray(accepted_peaks, dtype=int)
    targets = []
    seen_at = time.time()
    used_ids = set()
    matched_previous_ids = set()
    for index, peak_idx in enumerate(peak_indices, start=1):
        freq = float(scan_freqs[peak_idx])
        amp = float(scan_amplitudes[peak_idx])
        snr_db = 20.0 * math.log10(max(amp, 1e-10)) - float(baseline_db_curve[peak_idx])
        if snr_db < snr_threshold_db:
            continue
        amplitude_db = snr_db
        raw_distance = 150.0 - 135.0 * min(1.0, max(0.0, (snr_db - snr_threshold_db) /
                                                      (35.0 - snr_threshold_db)))
        distance = raw_distance
        old = min((target for target in previous_targets if target.get("id") not in matched_previous_ids),
                  key=lambda target: abs(float(target.get("freq", freq)) - freq), default=None)
        if old is not None and abs(float(old.get("freq", freq)) - freq) > TARGET_MIN_SPACING_HZ:
            old = None
        if old is not None:
            matched_previous_ids.add(old["id"])
        if old is not None and old.get("distance_cm") is not None:
            distance = TARGET_EMA_ALPHA * raw_distance + (1.0 - TARGET_EMA_ALPHA) * float(old["distance_cm"])
        angle = (360.0 * (freq - scan_low) / max(scan_high - scan_low, 1.0)) % 360.0
        if old is not None:
            old_angle = float(old.get("angle_deg", angle)) % 360.0
            angle_delta = (angle - old_angle + 180.0) % 360.0 - 180.0
            angle = (old_angle + TARGET_EMA_ALPHA * angle_delta) % 360.0
        target_id = f"T{index}"
        while target_id in used_ids:
            target_id = f"T{index + len(used_ids)}"
        used_ids.add(target_id)
        targets.append({"id": target_id, "freq": round(freq, 1),
                        "amplitude": round(amplitude_db, 1),
                        "distance_cm": int(round(min(150.0, max(15.0, distance)))),
                        "angle_deg": round(angle, 1)})

    current_ids = {target["id"] for target in targets}
    for old in previous_targets:
        old_id = old.get("id")
        if (old_id not in current_ids and old_id not in matched_previous_ids
                and seen_at - previous_target_seen.get(old_id, 0.0) <= 0.6):
            targets.append(old)
            current_ids.add(old_id)
    target_last_seen = {target["id"]: seen_at for target in targets if target["id"] in used_ids}
    target_last_seen.update({target["id"]: previous_target_seen[target["id"]]
                             for target in targets if target["id"] not in used_ids
                             and target["id"] in previous_target_seen})
    strongest_snr = max((float(target["amplitude"]) for target in targets
                         if target["id"] in used_ids), default=0.0)
    nearest_distance = min((target["distance_cm"] for target in targets), default=None)

    shift_raw = 0.0
    motion = "DIAM"
    shift = 0.0
    strongest_freq = None
    fresh_targets = [target for target in targets if target["id"] in used_ids]
    if fresh_targets:
        strongest_target = max(fresh_targets, key=lambda target: target["amplitude"])
        strongest_freq = float(strongest_target["freq"])
    elif scan_freqs.size > 0:
        strongest_idx = int(np.argmax(scan_amplitudes))
        strongest_freq = float(scan_freqs[strongest_idx])
    if strongest_freq is not None and scan_freqs.size > 0:
        strongest_idx = int(np.argmin(np.abs(scan_freqs - strongest_freq)))
        fractional_bin = 0.0
        if 0 < strongest_idx < scan_amplitudes.size - 1:
            peak_logs = np.log(np.maximum(scan_amplitudes[strongest_idx - 1:strongest_idx + 2], 1e-12))
            denominator = float(peak_logs[0] - 2.0 * peak_logs[1] + peak_logs[2])
            if abs(denominator) > 1e-12:
                fractional_bin = float(np.clip(0.5 * (peak_logs[0] - peak_logs[2]) / denominator, -1.0, 1.0))
        strongest_freq = float(scan_freqs[strongest_idx] + fractional_bin * (sr / samples.size))
        if filter_mode == "multi_echo":
            shift_raw = strongest_freq - carrier_hz - baseline_shift
        elif previous_peak_freq is not None:
            shift_raw = strongest_freq - float(previous_peak_freq)
        shift = EMA_ALPHA * shift_raw + (1.0 - EMA_ALPHA) * previous_shift
        snr_delta = strongest_snr - previous_snr
        if targets and (snr_delta > 2.5 or shift > DOPPLER_THRESHOLD_HZ):
            motion = "MENDEKAT"
        elif targets and (snr_delta < -2.5 or shift < -DOPPLER_THRESHOLD_HZ):
            motion = "MENJAUH"

    rms = float(np.sqrt(np.mean(samples * samples)))
    peak_amp = float(np.max(np.abs(samples)))
    level_dbfs = 20.0 * math.log10(max(rms, 1e-8))
    grid = np.linspace(scan_low, scan_high, 256)
    display = np.interp(grid, scan_freqs, scan_amplitudes, left=0.0, right=0.0) if scan_freqs.size else np.zeros(256)
    display_peak = float(np.max(display)) if display.size else 0.0
    spectrum = [float(value) for value in (display / display_peak).tolist()] if display_peak > 0 else [0.0] * 256
    with LOCK:
        if STATE["filter_mode"] != filter_mode:
            return
        STATE.update(connected=True, mode=mode, carrier_hz=carrier_hz,
                     targets=targets, target_last_seen=target_last_seen,
                     snr_db=round(strongest_snr, 1), distance_cm=nearest_distance, spectrum=spectrum,
                     doppler_shift=round(shift, 2), peak_freq_hz=strongest_freq,
                     scan_freqs=[float(value) for value in scan_freqs.tolist()],
                     scan_amplitudes=[float(value) for value in scan_amplitudes.tolist()],
                     sample_rate=sr, updated=time.time(), level=rms,
                     level_dbfs=round(level_dbfs, 1), peak=round(peak_amp, 5),
                     packet_id=STATE["packet_id"] + 1, shift_hz=round(shift, 2),
                     shift_raw_hz=round(shift_raw, 2), carrier_offset_hz=round(shift_raw, 2),
                     delta_energy=float(np.sum(residual)), noise_floor=float(noise_floor))
        history = STATE["spectrum_history"] if history_carrier_hz == carrier_hz else []
        history.append(([float(value) for value in scan_freqs.tolist()],
                        [float(value) for value in scan_amplitudes.tolist()]))
        STATE["spectrum_history"] = history[-10:]
RADAR = r'''<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Acoustic Sonar Radar</title><style>
*{box-sizing:border-box}body{margin:0;background:#04120f;color:#a5ffd4;font:15px ui-monospace,monospace}header{padding:18px 24px;border-bottom:1px solid #175a40;display:flex;justify-content:space-between;align-items:center}h1{font-size:20px;letter-spacing:2px;margin:0;color:#58ffae}.tag{color:#56a981}.layout{display:grid;grid-template-columns:minmax(320px,1.25fr) minmax(300px,1fr);gap:16px;padding:16px}.panel{background:#071a16;border:1px solid #175a40;border-radius:8px;padding:16px;box-shadow:0 0 25px #00ff6b0b}.panel h2{font-size:13px;letter-spacing:1.5px;margin:0 0 14px;color:#70dba9}.radar{height:min(58vh,520px);min-height:320px;display:grid;place-items:center;position:relative;overflow:hidden}.radar canvas{width:min(100%,520px);height:100%}.readouts{display:grid;grid-template-columns:1fr 1fr;gap:12px}.value{font-size:28px;color:#fff;margin-top:8px}.small{font-size:12px;color:#68ab8a}.bar{height:14px;border:1px solid #267654;background:#0a221a;margin:14px 0;position:relative}.bar span{display:block;height:100%;width:0;background:#33fa8a;transition:width .2s}.spectrum{height:180px;width:100%;display:block;background:#04100d;border:1px solid #174833}.button{background:#0a2c20;border:1px solid #33bb78;color:#9afac8;padding:10px 14px;cursor:pointer;border-radius:4px}.button:hover{background:#124b33}.status{font-weight:bold;color:#54ffa8}.target-count{color:#5dffab;font-size:12px;letter-spacing:1px;margin:0 0 10px}.scan-control{display:flex;flex-direction:column;gap:6px;margin:6px 0 14px;color:#68ab8a;font-size:10px;letter-spacing:1px}.scan-control select{background:#061812;color:#a5ffd4;border:1px solid #1b6542;border-radius:4px;padding:8px;font:11px ui-monospace,monospace}.diag{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin:14px 0}.diagbox{border:1px solid #174833;background:#04130f;padding:10px;border-radius:4px}.diaglabel{font-size:10px;color:#68ab8a;letter-spacing:1px}.diagvalue{font-size:17px;color:#e2fff0;margin-top:5px}.packet{display:flex;align-items:center;gap:8px;color:#72b996;font-size:12px}.packet-dot{width:9px;height:9px;border-radius:50%;background:#375447}.packet.received .packet-dot{background:#4dff9f;box-shadow:0 0 12px #4dff9f;animation:packetflash .5s ease-out}@keyframes packetflash{0%{transform:scale(.7);opacity:.4}45%{transform:scale(1.7);opacity:1}100%{transform:scale(1);opacity:1}}@media(max-width:760px){.layout{grid-template-columns:1fr}.radar{height:340px}}
</style></head><body><header><h1>◉ ACOUSTIC SONAR / DOPPLER</h1><span class="tag" id="link">MENUNGGU TRANSMITTER</span></header><main class="layout"><section class="panel"><h2>LIVE FULL 360° PPI RADAR · 15–150 CM</h2><div class="target-count" id="targetCount">ACTIVE TARGETS: 0</div><div class="packet" id="packet"><span class="packet-dot"></span><span>Live Data Packet Received: menunggu data</span></div><div class="diag"><div class="diagbox"><div class="diaglabel">MIC RMS LEVEL</div><div class="diagvalue" id="dbfs">— dBFS</div></div><div class="diagbox"><div class="diaglabel">RAW PEAK AMPLITUDE</div><div class="diagvalue" id="peak">—</div></div></div><div class="small" id="echo">Baseline belum dikalibrasi</div><div class="radar"><canvas id="radar"></canvas></div><div class="bar"><span id="bar"></span></div><div class="small">Jarak relatif: <b id="distance">—</b> &nbsp; | &nbsp; Mode: <b id="mode">—</b></div></section><section><div class="panel"><h2>GERAKAN / DOPPLER</h2><div class="scan-control"><label for="filterMode">MODE FILTER</label><select id="filterMode"><option value="multi_echo">Multi-Echo Sonar · carrier ±1200 Hz</option><option value="multi_source">Multi-Source Acoustic Radar · 300–19000 Hz</option></select></div><div class="readouts"><div><div class="small">STATUS</div><div class="value status" id="motion">DIAM</div></div><div><div class="small">SHIFT</div><div class="value" id="shift">0 Hz</div></div></div><p class="small">CW carrier pilihan · status dihitung dari puncak spektrum penerimaan.</p><button class="button" id="cal">Kalibrasi Ruang Kosong / Noise Floor</button><span class="small" id="calmsg"></span></div><div class="panel" style="margin-top:16px"><h2>SPEKTRUM AUDIO REAL-TIME</h2><canvas id="spectrum" class="spectrum"></canvas></div><div class="panel" style="margin-top:16px"><span class="small">HIJAU · Diam &nbsp; MERAH · Mendekat &nbsp; KUNING/ORANYE · Menjauh</span></div></section></main><script>
const $=id=>document.getElementById(id), c=$('radar'), g=c.getContext('2d');let trail=new Map();function draw(targets=[],motion='DIAM'){let r=c.getBoundingClientRect(),w=r.width,h=r.height;if(!w||!h)return;if(c.width!==w*devicePixelRatio||c.height!==h*devicePixelRatio){c.width=w*devicePixelRatio;c.height=h*devicePixelRatio}g.setTransform(devicePixelRatio,0,0,devicePixelRatio,0,0);g.clearRect(0,0,w,h);let x=w/2,y=h/2,R=Math.min(w,h)*.405,now=Date.now();g.strokeStyle='#155638';g.lineWidth=1;for(let cm=30;cm<=150;cm+=30){let rr=R*cm/150;g.beginPath();g.arc(x,y,rr,0,Math.PI*2);g.stroke();g.fillStyle='#4c9c72';g.font='10px monospace';g.fillText(cm+'cm',x+5,y-rr+12)}g.strokeStyle='#28724c';g.beginPath();g.moveTo(x-R,y);g.lineTo(x+R,y);g.moveTo(x,y-R);g.lineTo(x,y+R);g.stroke();g.fillStyle='#77c99a';g.font='11px monospace';g.textAlign='center';g.fillText('0°',x,y-R-7);g.textAlign='left';g.fillText('90°',x+R+5,y+4);g.textAlign='center';g.fillText('180°',x,y+R+16);g.textAlign='right';g.fillText('270°',x-R-5,y+4);g.textAlign='left';let sweep=(now/1800*Math.PI*2-Math.PI/2)%(Math.PI*2),trailStart=sweep-.48,ex=x+R*Math.cos(sweep),ey=y+R*Math.sin(sweep),gr=g.createLinearGradient(x,y,ex,ey);gr.addColorStop(0,'#00ff8877');gr.addColorStop(1,'#00ff8800');g.fillStyle=gr;g.beginPath();g.moveTo(x,y);g.arc(x,y,R,trailStart,sweep);g.closePath();g.fill();g.strokeStyle='#29ff9c';g.lineWidth=1.5;g.beginPath();g.moveTo(x,y);g.lineTo(ex,ey);g.stroke();for(const t of targets)trail.set(t.id,{target:t,seen:now,lastSweep:trail.get(t.id)?.lastSweep||0});for(const [id,item] of trail){if(now-item.seen>150){trail.delete(id);continue}let angle=((Number(item.target.angle_deg)||0)%360+360)%360,theta=(angle-90)*Math.PI/180,diff=Math.abs(Math.atan2(Math.sin(sweep-theta),Math.cos(sweep-theta)));if(diff<.075)item.lastSweep=now;let glow=item.lastSweep?Math.exp(-(now-item.lastSweep)/650):0,alpha=item.seen===now?Math.max(.55,glow):glow;if(alpha<.04)continue;let dist=Number(item.target.distance_cm),rad=R*Math.max(.08,Math.min(1,dist/150)),px=x+rad*Math.cos(theta),py=y+rad*Math.sin(theta),col=motion==='MENDEKAT'?'#ff3745':motion==='MENJAUH'?'#ffb347':'#54ffac';g.globalAlpha=alpha;g.fillStyle=col;g.shadowColor=col;g.shadowBlur=12+glow*10;g.beginPath();g.arc(px,py,4+glow*2,0,Math.PI*2);g.fill();g.shadowBlur=0;g.font='10px monospace';g.fillStyle='#c9ffe2';g.fillText(id+' · '+dist+'cm',px+7,py-5);g.globalAlpha=1}}
function spec(a){let s=$('spectrum'),q=s.getContext('2d'),r=s.getBoundingClientRect();s.width=r.width*devicePixelRatio;s.height=r.height*devicePixelRatio;q.setTransform(devicePixelRatio,0,0,devicePixelRatio,0,0);q.clearRect(0,0,r.width,r.height);q.strokeStyle='#2aff91';q.lineWidth=2;q.beginPath();a.forEach((v,i)=>{let xx=i*r.width/Math.max(a.length-1,1), yy=r.height*(1-v*.92);i?q.lineTo(xx,yy):q.moveTo(xx,yy)});q.stroke();q.strokeStyle='#164731';for(let i=1;i<4;i++){q.beginPath();q.moveTo(0,r.height*i/4);q.lineTo(r.width,r.height*i/4);q.stroke()}}
$('filterMode').addEventListener('change',async()=>{try{let r=await fetch('/api/config',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({filterMode:$('filterMode').value})});if(!r.ok)throw new Error((await r.json()).error||`HTTP ${r.status}`)}catch(e){$('calmsg').textContent='Mode gagal diubah: '+e.message}});let lastPacket=0;async function poll(){try{let d=await(await fetch('/api/state')).json(),on=d.connected&&Date.now()/1000-d.updated<2;$('link').textContent=on?'TRANSMITTER TERHUBUNG':'MENUNGGU TRANSMITTER';$('link').style.color=on?'#55ffa8':'#ffbd54';if(document.activeElement!==$('filterMode'))$('filterMode').value=d.filter_mode||'multi_echo';if(d.packet_id&&d.packet_id!==lastPacket){lastPacket=d.packet_id;let p=$('packet');p.classList.remove('received');void p.offsetWidth;p.classList.add('received');p.querySelector('span:last-child').textContent='Live Data Packet Received: #' + d.packet_id;$('dbfs').textContent=Number(d.level_dbfs).toFixed(1)+' dBFS';$('peak').textContent=Number(d.peak).toFixed(5)+' FS'}$('motion').textContent=d.status;$('motion').style.color=d.status==='MENDEKAT'?'#ff3745':d.status==='MENJAUH'?'#ffb347':'#54ffa8';let dopplerShift=Number(d.doppler_shift??d.shift_hz??0);$('shift').textContent=(dopplerShift>0?'+':'')+dopplerShift.toFixed(2)+' Hz';$('mode').textContent=d.mode==='chirp'?'CHIRP':'CW';let targets=d.targets||[],dist=d.distance_cm;$('targetCount').textContent='ACTIVE TARGETS: '+targets.length;$('distance').textContent=dist==null?'—':dist+' cm';$('echo').textContent=!d.baseline_ready?'Baseline belum dikalibrasi':(d.baseline_filter_mode!==d.filter_mode||(d.filter_mode==='multi_echo'&&d.baseline_carrier_hz!==d.carrier_hz))?'Mode/carrier berubah · kalibrasi ulang':'Baseline aktif · SNR '+Number(d.snr_db||0).toFixed(1)+' dB';let pct=dist==null?0:Math.max(0,Math.min(100,(150-dist)/135*100));$('bar').style.width=pct+'%';$('bar').style.background=dist<30?'#ff3745':dist<80?'#ffd447':'#38ff8c';spec(d.spectrum||[]);draw(targets,d.status)}catch(e){}setTimeout(poll,120)}poll();$('cal').onclick=async()=>{try{let r=await fetch('/api/calibrate',{method:'POST'}),data=await r.json();$('calmsg').textContent=data.message||data.error||`HTTP ${r.status}`}catch(e){$('calmsg').textContent='Kalibrasi gagal: '+e.message}setTimeout(()=>$('calmsg').textContent='',4000)};window.onresize=()=>draw([]);
</script></body></html>'''

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass
    def _send(self, status, data, content_type="application/json; charset=utf-8"):
        raw = data.encode() if isinstance(data, str) else data
        self.send_response(status); self.send_header("Content-Type", content_type)
        self.send_header("Access-Control-Allow-Origin", "*"); self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type"); self.send_header("Content-Length", str(len(raw)))
        self.end_headers(); self.wfile.write(raw)
    def do_OPTIONS(self): self._send(204, b"")
    def do_GET(self):
        if self.path == "/api/state":
            with LOCK:
                snapshot = dict(STATE)
                snapshot["baseline_ready"] = STATE["baseline_spectrum"] is not None
                for key in ("baseline_spectrum", "baseline_db", "baseline_freqs", "scan_freqs", "scan_amplitudes", "spectrum_history", "target_last_seen"):
                    snapshot.pop(key, None)
            self._send(200, json.dumps(json_safe(snapshot), allow_nan=False)); return
        if self.path == "/radar": self._send(200, RADAR, "text/html; charset=utf-8"); return
        if self.path in ("/", "/index.html", "/style.css", "/sonar.js"):
            name = "index.html" if self.path in ("/", "/index.html") else self.path.lstrip("/")
            types = {"index.html":"text/html; charset=utf-8", "style.css":"text/css; charset=utf-8", "sonar.js":"text/javascript; charset=utf-8"}
            try: self._send(200, (CLIENT / name).read_bytes(), types[name])
            except OSError: self._send(404, "Not found", "text/plain")
            return
        self._send(404, "Not found", "text/plain")
    def do_POST(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length < 0 or length > 2_000_000: raise ValueError("Ukuran frame tidak valid")
            if self.path == "/api/calibrate":
                if length:
                    self.rfile.read(length)
                with LOCK:
                    history = STATE["spectrum_history"]
                    profile_freqs = STATE["scan_freqs"]
                    if len(history) == 0 or len(profile_freqs) == 0:
                        self._send(400, json.dumps({"ok":False,"error":"Belum ada frame audio dari HP untuk dikalibrasi."})); return
                    powers = [np.square(np.interp(profile_freqs, freqs, amplitudes,
                                                  left=amplitudes[0], right=amplitudes[-1]))
                              for freqs, amplitudes in history if len(freqs) and len(amplitudes)]
                    profile = np.sqrt(np.mean(np.asarray(powers), axis=0))
                    baseline_db = 20.0 * np.log10(np.maximum(profile, 1e-10))
                    STATE["baseline_spectrum"] = list(profile)
                    STATE["baseline_db"] = list(baseline_db)
                    STATE["baseline_freqs"] = list(profile_freqs)
                    STATE["baseline_carrier_hz"] = int(STATE["carrier_hz"])
                    STATE["baseline_filter_mode"] = STATE["filter_mode"]
                    STATE["baseline_shift_hz"] = float(STATE["carrier_offset_hz"]) if STATE["mode"] == "cw" else 0.0
                    STATE["noise_floor"] = float(STATE["level"])
                    STATE["shift_hz"] = 0.0
                    STATE["doppler_shift"] = 0.0
                    STATE["peak_freq_hz"] = None
                    STATE["snr_db"] = 0.0
                    STATE["status"] = "DIAM"
                    STATE["distance_cm"] = None
                    STATE["targets"] = []
                    STATE["target_last_seen"] = {}
                    floor = STATE["noise_floor"]
                message = f"Baseline spektrum ruang kosong tersimpan ({floor:.5f} RMS)."
                self._send(200, json.dumps(json_safe({"ok":True,"message":message}), allow_nan=False)); return
            if length <= 0: raise ValueError("Ukuran frame tidak valid")
            data = json.loads(self.rfile.read(length))
            if self.path == "/api/config":
                filter_mode = str(data.get("filterMode", ""))
                if filter_mode not in ("multi_echo", "multi_source"):
                    raise ValueError("filterMode harus multi_echo atau multi_source")
                with LOCK:
                    STATE["filter_mode"] = filter_mode
                    STATE["targets"] = []
                    STATE["distance_cm"] = None
                    STATE["scan_freqs"] = []
                    STATE["scan_amplitudes"] = []
                    STATE["spectrum_history"] = []
                    STATE["peak_freq_hz"] = None
                    STATE["doppler_shift"] = 0.0
                    STATE["shift_hz"] = 0.0
                    STATE["snr_db"] = 0.0
                    STATE["status"] = "DIAM"
                self._send(200, json.dumps({"ok":True,"filterMode":filter_mode})); return
            if self.path == "/api/audio_frame":
                process_frame(data)
                with LOCK: current_filter_mode = STATE["filter_mode"]
                self._send(200, json.dumps({"ok":True,"filterMode":current_filter_mode})); return
            self._send(404, '{"error":"not found"}')
        except (ValueError, TypeError, json.JSONDecodeError) as exc: self._send(400, json.dumps(json_safe({"error":str(exc)}), allow_nan=False))

if __name__ == "__main__":
    ip = local_ipv4()
    cert, key = ensure_certificate(ip)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(certfile=str(cert), keyfile=str(key))
    server = ThreadingHTTPServer(("0.0.0.0", 8080), Handler)
    server.socket = tls.wrap_socket(server.socket, server_side=True)
    print("Acoustic Sonar HTTPS aktif pada 0.0.0.0:8080")
    print(f"Buka di HP: https://{ip}:8080/")
    print(f"Radar laptop: https://localhost:8080/radar")
    print("Sertifikat self-signed: konfirmasi peringatan sertifikat di Chrome untuk melanjutkan.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nServer dihentikan.")
        server.server_close()
