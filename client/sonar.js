(() => {
  const button = document.querySelector('#toggle');
  const pingButton = document.querySelector('#ping');
  const status = document.querySelector('#status');
  const tx = document.querySelector('#tx');
  const rx = document.querySelector('#rx');
  const message = document.querySelector('#message');
  const serverStatus = document.querySelector('#serverStatus');
  const micLevel = document.querySelector('#micLevel');
  const frequencySlider = document.querySelector('#frequency');
  const frequencyValue = document.querySelector('#frequencyValue');
  const scanMode = document.querySelector('#scanMode');
  let context, stream, source, rxFilter, analyser, processor, oscillator, gain, active = false;
  let posting = false;
  let lastRms = 0, pingUntil = 0, pingBaseline = 0, pingPeak = 0;
  const mode = () => document.querySelector('input[name="mode"]:checked').value;
  const carrier = () => Number(frequencySlider.value);

  async function setScanMode(value) {
    try {
      const response = await fetch('/api/config', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({filterMode:value})});
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || `HTTP ${response.status}`);
      serverStatus.textContent = `Terhubung ke Server: OK · ${value === 'multi_echo' ? 'Multi-Echo Sonar' : 'Multi-Source Radar'}`;
      serverStatus.className = 'server-status ok';
    } catch (error) {
      serverStatus.textContent = `Terhubung ke Server: ERROR — ${error.message}`;
      serverStatus.className = 'server-status error';
    }
  }

  scanMode.addEventListener('change', () => setScanMode(scanMode.value));

  frequencySlider.addEventListener('input', () => {
    frequencyValue.textContent = `${carrier()} Hz`;
    if (active && oscillator) {
      if (mode() === 'cw') oscillator.frequency.setTargetAtTime(carrier(), context.currentTime, 0.025);
      if (rxFilter) { rxFilter.frequency.setTargetAtTime(carrier(), context.currentTime, 0.025); rxFilter.Q.setValueAtTime(carrier() / 3000, context.currentTime); }
    }
  });

  async function sendFrame(samples, spectrum) {
    if (posting) return;
    posting = true;
    const payload = { mode: mode(), carrierHz: carrier(), filterBandwidthHz: 1500, sampleRate: context.sampleRate, samples: Array.from(samples), spectrum: Array.from(spectrum), fftSampleRate: context.sampleRate };
    try {
      const response = await fetch('/api/audio_frame', { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify(payload) });
      const result = await response.json();
      if (!response.ok) {
        throw new Error(`HTTP ${response.status}${result.error ? `: ${result.error}` : ''}`);
      }
      if (result.filterMode && document.activeElement !== scanMode) scanMode.value = result.filterMode;
      serverStatus.textContent = 'Terhubung ke Server: OK';
      serverStatus.className = 'server-status ok';
    } catch (error) {
      serverStatus.textContent = `Terhubung ke Server: ERROR — ${error.message || 'gagal mengirim data'}`;
      serverStatus.className = 'server-status error';
    } finally { posting = false; }
  }

  function startTone() {
    oscillator = context.createOscillator();
    gain = context.createGain();
    gain.gain.value = 0;
    oscillator.type = 'sine';
    oscillator.frequency.value = carrier();
    oscillator.connect(gain).connect(context.destination);
    oscillator.start();
    if (mode() === 'cw') gain.gain.setTargetAtTime(0.12, context.currentTime, 0.025);
    if (mode() === 'chirp') {
      let t = context.currentTime + 0.03;
      const schedule = () => {
        if (!active || mode() !== 'chirp') return;
        const now = context.currentTime;
        const topFrequency = Math.min(20000, carrier() + 4000);
        while (t < now + 0.5) {
          gain.gain.setValueAtTime(0, t);
          gain.gain.linearRampToValueAtTime(0.12, t + 0.004);
          oscillator.frequency.setValueAtTime(carrier(), t);
          oscillator.frequency.linearRampToValueAtTime(topFrequency, t + 0.075);
          oscillator.frequency.setValueAtTime(carrier(), t + 0.1);
          gain.gain.setValueAtTime(0, t + 0.078);
          t += 0.1;
        }
        setTimeout(schedule, 180);
      };
      schedule();
    }
  }

  async function start() {
    try {
      context = new (window.AudioContext || window.webkitAudioContext)({latencyHint:'interactive'});
      await context.resume();
      stream = await navigator.mediaDevices.getUserMedia({audio:{channelCount:1,echoCancellation:false,noiseSuppression:false,autoGainControl:false},video:false});
      source = context.createMediaStreamSource(stream);
      rxFilter = context.createBiquadFilter(); rxFilter.type = 'bandpass'; rxFilter.frequency.value = carrier(); rxFilter.Q.value = carrier() / 3000;
      analyser = context.createAnalyser(); analyser.fftSize = 2048; analyser.smoothingTimeConstant = 0.15;
      processor = context.createScriptProcessor(4096, 1, 1);
      const silent = context.createGain(); silent.gain.value = 0;
      source.connect(rxFilter); rxFilter.connect(analyser);
      // Keep the raw microphone path for the 1 kHz ping check; the server applies
      // the ultrasonic bandpass to every frame before doing radar calculations.
      source.connect(processor); processor.connect(silent).connect(context.destination);
      processor.onaudioprocess = event => {
        if (!active) return;
        const samples = new Float32Array(event.inputBuffer.getChannelData(0));
        let sum = 0, peak = 0;
        for (const sample of samples) { sum += sample * sample; peak = Math.max(peak, Math.abs(sample)); }
        lastRms = Math.sqrt(sum / samples.length);
        const dbfs = 20 * Math.log10(Math.max(lastRms, 1e-8));
        micLevel.textContent = `Mikrofon: ${dbfs.toFixed(1)} dBFS · peak ${peak.toFixed(4)}`;
        if (performance.now() < pingUntil) pingPeak = Math.max(pingPeak, lastRms);
        const bins = new Float32Array(analyser.frequencyBinCount);
        analyser.getFloatFrequencyData(bins);
        const normalized = bins.map(v => Number.isFinite(v) ? Math.max(0, Math.min(1, (v + 100) / 80)) : 0);
        sendFrame(samples, normalized);
      };
      active = true; startTone();
      status.textContent = 'SONAR AKTIF'; status.classList.add('on');
      button.textContent = 'HENTIKAN SONAR'; button.classList.add('stop');
      tx.classList.add('active'); rx.classList.add('active');
      tx.innerHTML = 'TX <i></i> AKTIF'; rx.innerHTML = 'RX <i></i> AKTIF';
      message.textContent = `${mode() === 'cw' ? 'CW' : 'Chirp'} aktif · carrier ${carrier()} Hz.`;
    } catch (error) {
      active = false;
      const errorMessage = error.name === 'NotAllowedError' ? 'Izin mikrofon ditolak. Izinkan mikrofon lalu coba lagi.' : `Gagal memulai audio: ${error.message}`;
      if (context) await stop();
      message.textContent = errorMessage;
    }
  }

  function playPing() {
    if (!active || !context) return;
    pingBaseline = lastRms; pingPeak = 0; pingUntil = performance.now() + 850;
    const testOsc = context.createOscillator();
    const testGain = context.createGain();
    const now = context.currentTime;
    testOsc.type = 'sine'; testOsc.frequency.value = 1000;
    testGain.gain.setValueAtTime(0, now);
    testGain.gain.linearRampToValueAtTime(0.18, now + 0.025);
    testGain.gain.setValueAtTime(0.18, now + 0.48);
    testGain.gain.linearRampToValueAtTime(0, now + 0.53);
    testOsc.connect(testGain).connect(context.destination);
    testOsc.start(now); testOsc.stop(now + 0.55);
    message.textContent = 'Memutar ping 1000 Hz · mengukur respons mikrofon…';
    setTimeout(() => {
      if (!active) return;
      const detected = pingPeak > Math.max(0.002, pingBaseline * 1.3);
      message.textContent = detected
        ? `Ping 1000 Hz tertangkap mikrofon (peak RMS ${pingPeak.toFixed(4)}).`
        : `Ping diputar, tetapi respons mikrofon lemah (RMS ${pingPeak.toFixed(4)}). Dekatkan speaker ke mikrofon dan cek volume/izin.`;
    }, 900);
  }

  async function stop() {
    active = false; pingUntil = 0;
    try { processor && (processor.onaudioprocess = null); oscillator && oscillator.stop(); } catch (_) {}
    if (stream) stream.getTracks().forEach(track => track.stop());
    if (context && context.state !== 'closed') await context.close();
    context = stream = source = rxFilter = analyser = processor = oscillator = gain = null;
    status.textContent = 'STANDBY'; status.classList.remove('on');
    button.textContent = 'MULAI SONAR'; button.classList.remove('stop');
    tx.classList.remove('active'); rx.classList.remove('active');
    tx.innerHTML = 'TX <i></i> OFF'; rx.innerHTML = 'RX <i></i> OFF';
    message.textContent = 'Sonar dihentikan.';
  }

  button.addEventListener('click', () => active ? stop() : start());
  pingButton.addEventListener('click', async () => {
    if (!active) await start();
    if (active) playPing();
  });
  document.querySelectorAll('input[name="mode"]').forEach(input => input.addEventListener('change', () => {
    if (active) { stop().then(start); }
    else message.textContent = input.value === 'cw' ? `Mode CW · carrier ${carrier()} Hz.` : `Mode Chirp · sapuan mulai ${carrier()} Hz.`;
  }));
})();
