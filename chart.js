/* Hand-drawn canvas chart (no CDN). A slightly wobbly stroke, paper-like. */
(function (global) {
  function jitter(pts, amt) {
    const out = [];
    for (let i = 0; i < pts.length; i++) {
      const [x, y] = pts[i];
      const n = (Math.sin(i * 1.7) + Math.cos(i * 0.9)) * amt;
      out.push([x, y + n]);
    }
    return out;
  }
  function walk(ctx, pts) {
    if (pts.length < 2) return;
    ctx.beginPath();
    ctx.moveTo(pts[0][0], pts[0][1]);
    for (let i = 1; i < pts.length; i++) {
      const p0 = pts[i - 1];
      const p1 = pts[i];
      const mx = (p0[0] + p1[0]) / 2;
      const my = (p0[1] + p1[1]) / 2;
      ctx.quadraticCurveTo(p0[0], p0[1], mx, my);
    }
    const last = pts[pts.length - 1];
    ctx.lineTo(last[0], last[1]);
  }
  function draw(canvas, series, opts) {
    const ctx = canvas.getContext("2d");
    const dpr = window.devicePixelRatio || 1;
    const w = canvas.clientWidth || 300;
    const h = canvas.clientHeight || 140;
    canvas.width = Math.floor(w * dpr);
    canvas.height = Math.floor(h * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    const values = (series || []).map((p) => Number(p.v));
    if (!values.length) {
      ctx.fillStyle = "#636366";
      ctx.font = "13px -apple-system, system-ui, sans-serif";
      ctx.fillText("No chart yet", 12, h / 2);
      return;
    }
    const pad = 12;
    let min = Math.min(...values);
    let max = Math.max(...values);
    if (max === min) {
      const padV = Math.max(1, Math.abs(max) * 0.05);
      min -= padV;
      max += padV;
    }
    const span = max - min;
    const pts = values.map((v, i) => {
      const x = pad + (i / Math.max(values.length - 1, 1)) * (w - pad * 2);
      const y = pad + (1 - (v - min) / span) * (h - pad * 2);
      return [x, y];
    });
    const wobble = jitter(pts, 0.8);
    // grid
    ctx.strokeStyle = "rgba(255,255,255,0.06)";
    ctx.lineWidth = 1;
    for (let i = 0; i < 3; i++) {
      const y = pad + ((i + 1) / 4) * (h - pad * 2);
      ctx.beginPath();
      ctx.moveTo(pad, y);
      ctx.lineTo(w - pad, y);
      ctx.stroke();
    }
    // shadow stroke
    ctx.strokeStyle = "rgba(200,242,122,0.25)";
    ctx.lineWidth = 5;
    ctx.lineJoin = "round";
    ctx.lineCap = "round";
    walk(ctx, wobble.map(([x, y]) => [x + 0.6, y + 0.8]));
    ctx.stroke();
    ctx.strokeStyle = "#c8f27a";
    ctx.lineWidth = 2.2;
    walk(ctx, wobble);
    ctx.stroke();
    const last = wobble[wobble.length - 1];
    ctx.fillStyle = "#c8f27a";
    ctx.beginPath();
    ctx.arc(last[0], last[1], 3.2, 0, Math.PI * 2);
    ctx.fill();
  }
  global.DeskChart = { draw };
})(window);
