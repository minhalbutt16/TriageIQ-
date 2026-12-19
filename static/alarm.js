(function () {
  let audioCtx = null;
  let sirenTimer = null;
  let isHighTone = true;

  function ensureContext() {
    const AudioContextClass = window.AudioContext || window.webkitAudioContext;
    if (!AudioContextClass) return null;
    if (!audioCtx) audioCtx = new AudioContextClass();
    if (audioCtx.state === "suspended") {
      audioCtx.resume().catch(() => {});
    }
    return audioCtx;
  }

  function playTone(freq, durationMs) {
    const ctx = ensureContext();
    if (!ctx) return;
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = "triangle";
    osc.frequency.setValueAtTime(freq, ctx.currentTime);
    gain.gain.setValueAtTime(0.22, ctx.currentTime);
    gain.gain.exponentialRampToValueAtTime(0.01, ctx.currentTime + durationMs / 1000);
    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.start();
    osc.stop(ctx.currentTime + durationMs / 1000);
  }

  window.TriageAlarm = {
    unlock() {
      ensureContext();
      if ("Notification" in window && Notification.permission === "default") {
        Notification.requestPermission().catch(() => {});
      }
    },
    startSiren() {
      this.stopSiren();
      ensureContext();
      const pulse = () => {
        playTone(isHighTone ? 880 : 660, 380);
        isHighTone = !isHighTone;
        if (navigator.vibrate) {
          navigator.vibrate([350, 150, 350]);
        }
      };
      pulse();
      sirenTimer = setInterval(pulse, 500);
    },
    stopSiren() {
      if (sirenTimer) {
        clearInterval(sirenTimer);
        sirenTimer = null;
      }
      if (navigator.vibrate) navigator.vibrate(0);
    },
    testAlarm() {
      this.unlock();
      this.startSiren();
      setTimeout(() => this.stopSiren(), 1800);
    },
    notify(title, body) {
      if (!("Notification" in window) || Notification.permission !== "granted") return;
      if (navigator.serviceWorker && navigator.serviceWorker.controller) {
        navigator.serviceWorker.ready.then((reg) => {
          reg.showNotification(title, {
            body,
            icon: "/static/icon-192.png",
            vibrate: [400, 200, 400],
            tag: "triageiq-emergency-alert",
            renotify: true,
          });
        }).catch(() => {});
      } else {
        new Notification(title, { body, icon: "/static/icon-192.png" });
      }
    },
  };

  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  }
})();
