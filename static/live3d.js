(function () {
  function initBackground3D(canvasId = "triageBg3D") {
    let canvas = document.getElementById(canvasId);
    if (!canvas) {
      canvas = document.createElement("canvas");
      canvas.id = canvasId;
      canvas.className = "bg-3d-canvas";
      document.body.prepend(canvas);
    }
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    let w = (canvas.width = window.innerWidth);
    let h = (canvas.height = window.innerHeight);
    let mouseX = 0;
    let mouseY = 0;

    window.addEventListener("resize", () => {
      w = canvas.width = window.innerWidth;
      h = canvas.height = window.innerHeight;
    });
    window.addEventListener("mousemove", (e) => {
      mouseX = (e.clientX / Math.max(1, w) - 0.5) * 0.7;
      mouseY = (e.clientY / Math.max(1, h) - 0.5) * 0.7;
    });

    const N = 110;
    const pts = Array.from({ length: N }, (_, i) => {
      const phi = Math.acos(1 - (2 * (i + 0.5)) / N);
      const theta = Math.PI * (1 + Math.sqrt(5)) * i;
      const r = 240 + (i % 5) * 38;
      return {
        x: r * Math.sin(phi) * Math.cos(theta),
        y: r * Math.sin(phi) * Math.sin(theta),
        z: r * Math.cos(phi),
        c: i % 3 === 0 ? "#38bdf8" : i % 3 === 1 ? "#8b5cf6" : "#2dd4bf",
        s: 1.4 + (i % 3) * 0.7,
      };
    });

    let angle = 0;
    function frame() {
      angle += 0.0028;
      ctx.clearRect(0, 0, w, h);

      // Ambient cosmic glows
      const g1 = ctx.createRadialGradient(w * 0.18, h * 0.18, 20, w * 0.18, h * 0.18, w * 0.45);
      g1.addColorStop(0, "rgba(37, 99, 235, 0.14)");
      g1.addColorStop(1, "rgba(7, 11, 20, 0)");
      ctx.fillStyle = g1;
      ctx.fillRect(0, 0, w, h);

      const g2 = ctx.createRadialGradient(w * 0.85, h * 0.8, 20, w * 0.85, h * 0.8, w * 0.45);
      g2.addColorStop(0, "rgba(139, 92, 246, 0.12)");
      g2.addColorStop(1, "rgba(7, 11, 20, 0)");
      ctx.fillStyle = g2;
      ctx.fillRect(0, 0, w, h);

      const cosY = Math.cos(angle + mouseX * 0.35);
      const sinY = Math.sin(angle + mouseX * 0.35);
      const cosX = Math.cos(0.32 + mouseY * 0.25);
      const sinX = Math.sin(0.32 + mouseY * 0.25);

      const projected = [];
      for (const p of pts) {
        const x1 = p.x * cosY - p.z * sinY;
        const z1 = p.z * cosY + p.x * sinY;
        const y2 = p.y * cosX - z1 * sinX;
        const z2 = z1 * cosX + p.y * sinX;
        const depth = 650 / (650 + z2);
        const sx = w * 0.5 + x1 * depth * 1.35;
        const sy = h * 0.48 + y2 * depth * 1.15;
        projected.push({ sx, sy, depth, c: p.c, s: p.s });
      }

      // Subtle neural constellation lines for nearby foreground nodes
      ctx.lineWidth = 0.65;
      for (let i = 0; i < projected.length; i += 2) {
        const a = projected[i];
        if (a.depth < 0.72) continue;
        for (let j = i + 2; j < Math.min(i + 10, projected.length); j += 2) {
          const b = projected[j];
          const dx = a.sx - b.sx;
          const dy = a.sy - b.sy;
          if (dx * dx + dy * dy < 14000) {
            ctx.strokeStyle = "rgba(56, 189, 248, 0.08)";
            ctx.beginPath();
            ctx.moveTo(a.sx, a.sy);
            ctx.lineTo(b.sx, b.sy);
            ctx.stroke();
          }
        }
      }

      for (const p of projected) {
        const alpha = Math.max(0.15, Math.min(0.85, (p.depth - 0.55) * 1.15));
        ctx.globalAlpha = alpha;
        ctx.fillStyle = p.c;
        ctx.beginPath();
        ctx.arc(p.sx, p.sy, Math.max(0.8, p.s * p.depth), 0, Math.PI * 2);
        ctx.fill();
      }
      ctx.globalAlpha = 1;
      requestAnimationFrame(frame);
    }
    requestAnimationFrame(frame);
  }

  function mount3DOrb(canvasEl, opts = {}) {
    if (!canvasEl) return;
    const ctx = canvasEl.getContext("2d");
    const colorA = opts.colorA || "#38bdf8";
    const colorB = opts.colorB || "#6366f1";
    const ringColor = opts.ringColor || "#2dd4bf";
    const size = opts.size || 130;
    canvasEl.width = size * 2;
    canvasEl.height = size * 2;
    const cx = size;
    const cy = size;
    const radius = size * 0.52;

    const verts = [];
    const latSteps = 7;
    const lonSteps = 12;
    for (let i = 0; i <= latSteps; i++) {
      const lat = (Math.PI * i) / latSteps - Math.PI / 2;
      for (let j = 0; j < lonSteps; j++) {
        const lon = (2 * Math.PI * j) / lonSteps;
        const ripple = 1 + 0.14 * Math.sin(lat * 4) * Math.cos(lon * 3);
        verts.push({
          x: radius * ripple * Math.cos(lat) * Math.cos(lon),
          y: radius * ripple * Math.sin(lat),
          z: radius * ripple * Math.cos(lat) * Math.sin(lon),
        });
      }
    }

    let t = Math.random() * 6;
    function draw() {
      t += 0.022;
      ctx.clearRect(0, 0, canvasEl.width, canvasEl.height);

      // Core 3D specular sphere body
      const grad = ctx.createRadialGradient(cx - radius * 0.35, cy - radius * 0.35, radius * 0.1, cx, cy, radius * 1.1);
      grad.addColorStop(0, "#ffffff");
      grad.addColorStop(0.22, colorA);
      grad.addColorStop(0.7, colorB);
      grad.addColorStop(1, "rgba(7, 11, 20, 0.92)");
      ctx.save();
      ctx.shadowColor = colorA;
      ctx.shadowBlur = 24;
      ctx.fillStyle = grad;
      ctx.beginPath();
      ctx.arc(cx, cy, radius * 0.86, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();

      // Rotating 3D sculpted mesh dots & orbital rings
      const cosY = Math.cos(t);
      const sinY = Math.sin(t);
      const cosX = Math.cos(0.42 + Math.sin(t * 0.5) * 0.15);
      const sinX = Math.sin(0.42 + Math.sin(t * 0.5) * 0.15);

      for (const v of verts) {
        const x1 = v.x * cosY - v.z * sinY;
        const z1 = v.z * cosY + v.x * sinY;
        const y2 = v.y * cosX - z1 * sinX;
        const z2 = z1 * cosX + v.y * sinX;
        if (z2 < -radius * 0.15) continue;
        const scale = 280 / (280 - z2);
        const px = cx + x1 * scale * 0.92;
        const py = cy + y2 * scale * 0.92;
        ctx.fillStyle = z2 > 0 ? "rgba(255,255,255,0.65)" : "rgba(56,189,248,0.22)";
        ctx.beginPath();
        ctx.arc(px, py, z2 > 0 ? 2.1 : 1.2, 0, Math.PI * 2);
        ctx.fill();
      }

      // Two tilted glowing 3D orbital rings
      for (let rIdx = 0; rIdx < 2; rIdx++) {
        ctx.save();
        ctx.translate(cx, cy);
        ctx.rotate((rIdx === 0 ? 0.5 : -0.55) + Math.sin(t * 0.6) * 0.12);
        ctx.scale(1, 0.34);
        ctx.strokeStyle = rIdx === 0 ? ringColor : colorA;
        ctx.lineWidth = 3;
        ctx.globalAlpha = 0.72;
        ctx.beginPath();
        ctx.arc(0, 0, radius * 1.24, 0, Math.PI * 2);
        ctx.stroke();
        ctx.restore();
      }
      requestAnimationFrame(draw);
    }
    requestAnimationFrame(draw);
  }

  function drawNeonWaveChart(canvasEl, labels, seriesList) {
    if (!canvasEl) return;
    const dpr = window.devicePixelRatio || 1;
    const width = canvasEl.clientWidth || 540;
    const height = canvasEl.clientHeight || 220;
    canvasEl.width = width * dpr;
    canvasEl.height = height * dpr;
    const ctx = canvasEl.getContext("2d");
    ctx.scale(dpr, dpr);

    const padL = 36, padR = 18, padT = 20, padB = 30;
    const plotW = Math.max(40, width - padL - padR);
    const plotH = Math.max(40, height - padT - padB);
    const allVals = seriesList.flatMap(s => s.values);
    const maxV = Math.max(4, ...allVals);

    // Subtle horizontal grid
    ctx.strokeStyle = "rgba(148, 163, 184, 0.12)";
    ctx.lineWidth = 1;
    ctx.fillStyle = "#64748b";
    ctx.font = "11px Inter, sans-serif";
    for (let g = 0; g <= 4; g++) {
      const y = padT + (plotH * g) / 4;
      const val = Math.round(maxV * (1 - g / 4));
      ctx.beginPath();
      ctx.moveTo(padL, y);
      ctx.lineTo(width - padR, y);
      ctx.stroke();
      ctx.fillText(String(val), 6, y + 4);
    }

    // X labels
    const n = Math.max(1, labels.length);
    labels.forEach((lbl, idx) => {
      const x = padL + (plotW * idx) / Math.max(1, n - 1);
      ctx.fillStyle = "#94a3b8";
      ctx.fillText(lbl, Math.max(padL, x - 14), height - 8);
    });

    // Draw smooth glowing spline per series
    seriesList.forEach((s) => {
      const pts = s.values.map((v, idx) => ({
        x: padL + (plotW * idx) / Math.max(1, s.values.length - 1),
        y: padT + plotH * (1 - v / maxV),
        v,
      }));
      if (!pts.length) return;

      // Area gradient fill
      const areaGrad = ctx.createLinearGradient(0, padT, 0, padT + plotH);
      areaGrad.addColorStop(0, s.fill || "rgba(56, 189, 248, 0.26)");
      areaGrad.addColorStop(1, "rgba(15, 23, 42, 0)");

      ctx.beginPath();
      ctx.moveTo(pts[0].x, padT + plotH);
      ctx.lineTo(pts[0].x, pts[0].y);
      for (let i = 0; i < pts.length - 1; i++) {
        const mx = (pts[i].x + pts[i + 1].x) / 2;
        const my = (pts[i].y + pts[i + 1].y) / 2;
        ctx.quadraticCurveTo(pts[i].x, pts[i].y, mx, my);
      }
      const last = pts[pts.length - 1];
      ctx.lineTo(last.x, last.y);
      ctx.lineTo(last.x, padT + plotH);
      ctx.closePath();
      ctx.fillStyle = areaGrad;
      ctx.fill();

      // Neon glowing line
      ctx.save();
      ctx.shadowColor = s.color;
      ctx.shadowBlur = 12;
      ctx.strokeStyle = s.color;
      ctx.lineWidth = 3;
      ctx.beginPath();
      ctx.moveTo(pts[0].x, pts[0].y);
      for (let i = 0; i < pts.length - 1; i++) {
        const mx = (pts[i].x + pts[i + 1].x) / 2;
        const my = (pts[i].y + pts[i + 1].y) / 2;
        ctx.quadraticCurveTo(pts[i].x, pts[i].y, mx, my);
      }
      ctx.lineTo(last.x, last.y);
      ctx.stroke();
      ctx.restore();

      // Glowing peak dot
      const peak = pts.reduce((a, b) => (b.v > a.v ? b : a), pts[0]);
      ctx.fillStyle = "#ffffff";
      ctx.beginPath();
      ctx.arc(peak.x, peak.y, 4.5, 0, Math.PI * 2);
      ctx.fill();
    });
  }

  function init3DTilt() {
    if (window.matchMedia && window.matchMedia("(pointer: coarse)").matches) return;
    document.querySelectorAll(".card, .kpi-card, .orb-card-3d, .hero-3d-frame").forEach((el) => {
      if (el.dataset.tiltBound || el.closest(".modal-card")) return;
      el.dataset.tiltBound = "1";
      el.addEventListener("mousemove", (e) => {
        const r = el.getBoundingClientRect();
        const px = (e.clientX - r.left) / r.width - 0.5;
        const py = (e.clientY - r.top) / r.height - 0.5;
        el.style.transform = `perspective(1000px) rotateX(${(-py * 4).toFixed(2)}deg) rotateY(${(px * 4).toFixed(2)}deg) translateY(-2px)`;
      });
      el.addEventListener("mouseleave", () => {
        el.style.transform = "";
      });
    });
  }

  window.Triage3D = { initBackground3D, mount3DOrb, drawNeonWaveChart, init3DTilt };
  document.addEventListener("DOMContentLoaded", () => {
    initBackground3D();
    init3DTilt();
  });
})();
