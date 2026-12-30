/* Sam - an original illustrated AI interviewer, drawn in SVG and animated in the
 * browser. No video, no vendor, no per-minute cost.
 *
 * Movement is driven by what is actually happening in the conversation:
 *   - lips follow the interviewer's real audio (loudness picks how far the mouth
 *     opens, the high/low balance of the sound picks wide "ee" vs round "oh")
 *   - natural blinking, a slight raise of the brows and a tiny nod on emphasis
 *   - looks up-and-away for a beat while "thinking", and gives small attentive
 *     nods while the candidate is talking
 * Deliberately restrained: when idle it only blinks. Honors reduced-motion.
 *
 * Usage:  const sam = new InterviewerAvatar(element);
 *         sam.useAnalyser(analyserNode);   // an AnalyserNode on the voice, or null
 *         sam.setState('idle' | 'listening' | 'thinking' | 'speaking');
 */
(function () {
  const SKIN = "#e9bd9a", SKIN_SHADE = "#d4a07a", HAIR = "#2a211c", SUIT = "#26314a",
        SUIT_DARK = "#1c2538", SHIRT = "#f5f7fb", TIE = "#4f46e5", LIP = "#c47468";

  const eye = (id, cx) => `
    <clipPath id="sam-clip-${id}"><ellipse cx="${cx}" cy="85" rx="7.4" ry="5.3"/></clipPath>
    <ellipse cx="${cx}" cy="85" rx="7.4" ry="5.3" fill="#fff"/>
    <g clip-path="url(#sam-clip-${id})">
      <g id="sam-iris-${id}">
        <circle cx="${cx}" cy="85" r="3.7" fill="#4b392b"/>
        <circle cx="${cx}" cy="85" r="1.7" fill="#120d0a"/>
        <circle cx="${cx + 1.2}" cy="83.6" r=".9" fill="#fff" opacity=".9"/>
      </g>
      <rect id="sam-lid-${id}" x="${cx - 8}" y="0" width="16" height="10.8" fill="${SKIN}" transform="translate(0 79.7) scale(1 0)"/>
    </g>
    <path d="M${cx - 8.4} 79 Q${cx} 74.8 ${cx + 8.4} 79" fill="none" stroke="${SKIN_SHADE}" stroke-width="1" opacity=".55"/>
    <line id="sam-lash-${id}" x1="${cx - 6.6}" x2="${cx + 6.6}" y1="79.8" y2="79.8" stroke="#3a2a22" stroke-width="1.1" stroke-linecap="round" opacity="0"/>`;

  const SVG = `
<svg viewBox="26 18 148 148" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="Sam, the AI interviewer" style="width:100%;height:100%;display:block">
  <defs>
    <linearGradient id="sam-bg" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="#eceaff"/><stop offset="1" stop-color="#dcd9fb"/>
    </linearGradient>
    <clipPath id="sam-mouth-clip"><path id="sam-mouth-clip-path" d=""/></clipPath>
  </defs>
  <rect width="200" height="200" fill="url(#sam-bg)"/>

  <!-- shoulders / suit -->
  <path d="M10 204 C14 166 50 150 80 142 L120 142 C150 150 186 166 190 204 Z" fill="${SUIT}"/>
  <path d="M80 142 L100 182 L64 160 Z" fill="${SUIT_DARK}"/>
  <path d="M120 142 L100 182 L136 160 Z" fill="${SUIT_DARK}"/>
  <path d="M80 142 L100 176 L120 142 L112 140 L100 154 L88 140 Z" fill="${SHIRT}"/>
  <path d="M95.5 152 L104.5 152 L107 160 L93 160 Z" fill="${TIE}"/>
  <path d="M93.5 160 L106.5 160 L109 190 L100 198 L91 190 Z" fill="${TIE}"/>

  <!-- neck -->
  <path d="M87 112 L113 112 L114 146 Q100 156 86 146 Z" fill="${SKIN_SHADE}"/>
  <path d="M87 112 L113 112 L113 132 Q100 142 87 132 Z" fill="${SKIN}" opacity=".35"/>

  <g id="sam-head">
    <!-- ears -->
    <ellipse cx="62.5" cy="92" rx="5.6" ry="9.5" fill="${SKIN_SHADE}"/>
    <ellipse cx="137.5" cy="92" rx="5.6" ry="9.5" fill="${SKIN_SHADE}"/>
    <!-- face -->
    <path d="M64 84 C64 52 80 38 100 38 C120 38 136 52 136 84 C136 112 120 134 100 134 C80 134 64 112 64 84 Z" fill="${SKIN}"/>
    <!-- soft jaw / cheek shading -->
    <path d="M66 96 C70 120 84 133 100 133 C116 133 130 120 134 96 C130 116 116 128 100 128 C84 128 70 116 66 96 Z" fill="${SKIN_SHADE}" opacity=".35"/>
    <circle cx="76" cy="104" r="7" fill="#e58f7e" opacity=".16"/>
    <circle cx="124" cy="104" r="7" fill="#e58f7e" opacity=".16"/>

    ${eye("l", 87)}
    ${eye("r", 113)}

    <!-- brows -->
    <g id="sam-brow-l"><path d="M76 73 Q86 66.5 96 71.5" fill="none" stroke="${HAIR}" stroke-width="3.3" stroke-linecap="round"/></g>
    <g id="sam-brow-r"><path d="M104 71.5 Q114 66.5 124 73" fill="none" stroke="${HAIR}" stroke-width="3.3" stroke-linecap="round"/></g>

    <!-- nose -->
    <path d="M100 86 Q96.5 100 98 105 Q100 107.5 104 105.5" fill="none" stroke="${SKIN_SHADE}" stroke-width="1.6" stroke-linecap="round" opacity=".9"/>
    <ellipse cx="96.6" cy="106" rx="2" ry="1.1" fill="${SKIN_SHADE}" opacity=".5"/>
    <ellipse cx="103.6" cy="106" rx="2" ry="1.1" fill="${SKIN_SHADE}" opacity=".5"/>

    <!-- mouth -->
    <g id="sam-mouth">
      <path id="sam-mouth-shape" d="" fill="#4a1f1f" stroke="${LIP}" stroke-width="2.3" stroke-linejoin="round"/>
      <g clip-path="url(#sam-mouth-clip)">
        <rect id="sam-teeth" x="88" y="110" width="24" height="4" fill="#fbf6f1" opacity="0"/>
        <ellipse id="sam-tongue" cx="100" cy="123" rx="6" ry="3.2" fill="#d77a74" opacity="0"/>
      </g>
    </g>

    <!-- hair (side part, swept) -->
    <path d="M60 90 C51 52 72 25 102 25 C132 25 151 50 140 90 C139 73 131 60 119 53 C105 63 84 62 70 71 C65 76 62 82 60 90 Z" fill="${HAIR}"/>
    <path d="M78 36 C92 29 114 29 126 38 C112 34 94 35 78 42 Z" fill="#4a3b32" opacity=".7"/>
  </g>
</svg>`;

  const LEVEL_FULL = 0.22;   // waveform RMS that opens the mouth fully (speech peaks ~0.1-0.25)
  const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
  const lerp = (a, b, t) => a + (b - a) * t;
  const ease = (cur, target, dt, tau) => cur + (target - cur) * (1 - Math.exp(-dt / tau));
  const rand = (a, b) => a + Math.random() * (b - a);

  class InterviewerAvatar {
    constructor(root) {
      this.root = root;
      root.innerHTML = SVG;
      const q = (id) => root.querySelector("#" + id);
      this.el = {
        head: q("sam-head"), mouthShape: q("sam-mouth-shape"), clipPath: q("sam-mouth-clip-path"),
        teeth: q("sam-teeth"), tongue: q("sam-tongue"), browL: q("sam-brow-l"), browR: q("sam-brow-r"),
        irisL: q("sam-iris-l"), irisR: q("sam-iris-r"), lidL: q("sam-lid-l"), lidR: q("sam-lid-r"),
        lashL: q("sam-lash-l"), lashR: q("sam-lash-r"),
      };
      this.reduced = !!(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
      this.state = "idle";
      this.analyser = null; this.freq = null;
      this.manual = null;                       // {level, hr} - used by tests only
      this.open = 0; this.wf = 1; this.prevLevel = 0; this.bob = 0;
      this.tx = 0; this.ty = 0; this.ang = 0;
      this.gx = 0; this.gy = 0; this.gtx = 0; this.gty = 0; this.nextSaccade = 0.8; this.glanceUntil = 0;
      this.browL = 0; this.browR = 0;
      this.blinkT = -1; this.nextBlink = rand(1.5, 3.5);
      this.nodStart = -9; this.nextNod = rand(1.6, 3.2);
      this.t = 0; this.last = null; this.stopped = false;
      this.draw(0, 1, 0);
      this._tick = this._tick.bind(this);
      this.raf = requestAnimationFrame(this._tick);
    }

    setState(s) { this.state = s; }
    useAnalyser(node) {
      this.analyser = node || null;
      this.freq = node ? new Uint8Array(node.frequencyBinCount) : null;
    }
    destroy() { this.stopped = true; cancelAnimationFrame(this.raf); }

    // Loudness (0..1) and the share of energy in the high band (0..1) of the voice.
    _audio() {
      if (this.manual) return this.manual;
      if (!this.analyser) return { level: 0, hr: 0.4 };
      const an = this.analyser;
      // Loudness: RMS of the waveform (frequency-bin averages badly under-read speech).
      if (!this.wave || this.wave.length !== an.fftSize) this.wave = new Float32Array(an.fftSize);
      an.getFloatTimeDomainData(this.wave);
      let sum = 0;
      for (let i = 0; i < this.wave.length; i++) sum += this.wave[i] * this.wave[i];
      const rms = Math.sqrt(sum / this.wave.length);
      // Colour of the sound: share of energy in the high band, to choose wide "ee/s" vs round "oh".
      an.getByteFrequencyData(this.freq);
      const n = this.freq.length, hzPerBin = (an.context.sampleRate / 2) / n;
      const bin = (hz) => Math.min(n - 1, Math.round(hz / hzPerBin));
      const avg = (a, b) => { let s = 0, c = 0; for (let i = a; i <= b; i++) { s += this.freq[i]; c++; } return c ? s / c : 0; };
      const low = avg(bin(150), bin(1000)), high = avg(bin(2000), bin(6000));
      return { level: clamp((rms - 0.012) / (LEVEL_FULL - 0.012), 0, 1), hr: high / (low + high + 1e-6) };
    }

    _tick(now) {
      if (this.stopped) return;
      this.raf = requestAnimationFrame(this._tick);   // schedule first so one bad frame can't stop the loop
      const ts = now / 1000;
      const dt = this.last == null ? 0.016 : clamp(ts - this.last, 0.001, 0.05);
      this.last = ts; this.t += dt;
      const t = this.t, st = this.state, rm = this.reduced ? 0 : 1;

      // ── mouth: follows the real audio ──
      const a = this._audio();
      const speaking = st === "speaking" || (this.manual && a.level > 0);
      const target = speaking ? Math.pow(a.level, 0.85) : 0;
      this.open = ease(this.open, target, dt, target > this.open ? 0.035 : 0.085);
      const wfTarget = clamp(1 + (a.hr - 0.38) * 0.9, 0.82, 1.28);
      this.wf = ease(this.wf, speaking ? wfTarget : 1, dt, 0.07);
      const onset = a.level - this.prevLevel; this.prevLevel = a.level;
      if (speaking && onset > 0.22) this.bob = 1;
      this.bob = ease(this.bob, 0, dt, 0.18);

      // ── head ──
      let ang = 0, tx = 0, ty = 0;
      if (st === "speaking") {
        const k = 0.35 + this.open * 0.65;
        ang = (Math.sin(t * 1.3) * 0.9 + Math.sin(t * 2.3 + 1) * 0.45) * k;
        tx = Math.sin(t * 0.9 + 2) * 0.7 * k;
        ty = this.bob * 1.3;
      } else if (st === "listening") {
        if (t > this.nextNod) { this.nodStart = t; this.nextNod = t + rand(2.4, 4.6); }
        const p = (t - this.nodStart) / 0.7;
        if (p >= 0 && p <= 1) { ty = Math.sin(Math.PI * p) * 1.7; ang = Math.sin(Math.PI * p) * 0.6; }
      } else if (st === "thinking") {
        ang = -1.6; tx = -0.6;
      }
      this.ang = ease(this.ang, ang * rm, dt, 0.12);
      this.tx = ease(this.tx, tx * rm, dt, 0.12);
      this.ty = ease(this.ty, ty * rm, dt, 0.08);

      // ── gaze ──
      if (st === "thinking") { this.gtx = -2.4; this.gty = -1.7; }
      else if (t > this.nextSaccade) {
        this.gtx = rand(-1.1, 1.1); this.gty = rand(-0.5, 0.5);
        if (st === "speaking" && Math.random() < 0.22) { this.gtx = rand(-2.4, 2.4); this.gty = rand(-0.2, 1.0); this.glanceUntil = t + 0.7; }
        this.nextSaccade = t + (this.glanceUntil > t ? 0.7 : rand(0.9, 2.6));
      }
      this.gx = ease(this.gx, this.gtx, dt, 0.07); this.gy = ease(this.gy, this.gty, dt, 0.07);

      // ── brows ──
      let bl = 0, br = 0;
      if (st === "speaking") { bl = br = -this.open * 1.4 - this.bob * 0.8; }
      else if (st === "listening") { bl = br = -0.9; }
      else if (st === "thinking") { bl = -1.8; br = -0.6; }
      this.browL = ease(this.browL, bl, dt, 0.12); this.browR = ease(this.browR, br, dt, 0.12);

      // ── blink ──
      let lid = 0;
      if (this.blinkT < 0 && t > this.nextBlink) this.blinkT = 0;
      if (this.blinkT >= 0) {
        this.blinkT += dt;
        const p = this.blinkT / 0.17;
        if (p >= 1) {
          this.blinkT = -1;
          this.nextBlink = t + (Math.random() < 0.12 ? 0.22 : rand(2.6, 5.6) * (st === "thinking" ? 0.6 : 1));
        } else lid = p < 0.38 ? p / 0.38 : 1 - (p - 0.38) / 0.62;
      }

      this.draw(lid, this.wf, this.open);
    }

    draw(lid, wf, open) {
      const E = this.el, st = this.state;
      E.head.setAttribute("transform", `translate(${this.tx.toFixed(2)} ${this.ty.toFixed(2)}) rotate(${this.ang.toFixed(2)} 100 134)`);
      E.irisL.setAttribute("transform", `translate(${this.gx.toFixed(2)} ${this.gy.toFixed(2)})`);
      E.irisR.setAttribute("transform", `translate(${this.gx.toFixed(2)} ${this.gy.toFixed(2)})`);
      E.browL.setAttribute("transform", `translate(0 ${this.browL.toFixed(2)})`);
      E.browR.setAttribute("transform", `translate(0 ${this.browR.toFixed(2)})`);
      const lidT = `translate(0 79.7) scale(1 ${lid.toFixed(3)})`;
      E.lidL.setAttribute("transform", lidT); E.lidR.setAttribute("transform", lidT);
      const ly = (79.7 + 10.8 * lid).toFixed(2), lo = (Math.min(1, lid * 3) * 0.85).toFixed(2);
      for (const l of [E.lashL, E.lashR]) { l.setAttribute("y1", ly); l.setAttribute("y2", ly); l.setAttribute("opacity", lo); }

      // mouth: half-width, opening, corner lift
      const cx = 100, cy = 117;
      const smile = st === "speaking" ? 0.9 - open * 0.5 : 1.5;
      const w = (6.6 + open * 1.2) * wf, h = open * 9.5;
      const up = 1.0 + h * 0.18, down = 1.3 + h * 0.8;
      const d = `M${cx - w} ${cy - smile} Q${cx} ${cy - smile - 2 * up} ${cx + w} ${cy - smile} ` +
                `Q${cx} ${cy - smile + 2 * down} ${cx - w} ${cy - smile} Z`;
      E.mouthShape.setAttribute("d", d); E.clipPath.setAttribute("d", d);
      E.teeth.setAttribute("y", (cy - smile - up * 1.0).toFixed(2));
      E.teeth.setAttribute("opacity", h > 2.2 ? "1" : "0");
      E.tongue.setAttribute("cy", (cy - smile + down * 1.2).toFixed(2));
      E.tongue.setAttribute("opacity", h > 5 ? "0.95" : "0");
    }
  }
  window.InterviewerAvatar = InterviewerAvatar;
})();
