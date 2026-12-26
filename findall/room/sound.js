// The gallery is silent until the visitor opts in. Every sound is made locally.
(() => {
  'use strict';

  const between = (lo, hi) => lo + Math.random() * (hi - lo);
  let enabled = false, room;

  function openRoom() {
    const Audio = window.AudioContext || window.webkitAudioContext;
    if (!Audio) return null;
    const ctx = new Audio();
    const gain = (volume, target) => {
      const node = ctx.createGain();
      node.gain.value = volume;
      node.connect(target);
      return node;
    };
    const master = gain(0, ctx.destination);
    const main = gain(0.83, master);
    const verb = ctx.createConvolver();
    verb.connect(gain(0.25, master));
    const rate = ctx.sampleRate;
    const impulse = ctx.createBuffer(2, Math.ceil(rate * 1.65), rate);
    const noise = ctx.createBuffer(1, rate * 4, rate);
    const white = noise.getChannelData(0);
    for (let i = 0; i < white.length; i++) white[i] = Math.random() * 2 - 1;

    // Short wood reflections, then a darker stereo tail up in the vaulted ceiling.
    for (let ch = 0; ch < 2; ch++) {
      const data = impulse.getChannelData(ch);
      let low = 0;
      for (let i = Math.round(rate * .026); i < data.length; i++) {
        low += (between(-1, 1) - low) * .22;
        data[i] = low * Math.exp(-i * 4.4 / rate);
      }
      for (const t of [.019, .031, .052, .081]) {
        data[Math.round(rate * (t + between(-.002, .002)))] += 4 * Math.exp(-t * 12);
      }
    }
    verb.buffer = impulse;

    const playing = new Set();
    function start(source, at, duration, offset) {
      playing.add(source);
      source.onended = () => playing.delete(source);
      if (offset === undefined) source.start(at);
      else source.start(at, offset);
      if (duration) source.stop(at + duration);
    }

    function voice(position, send = .46) {
      const pan = ctx.createStereoPanner();
      pan.pan.value = position;
      pan.connect(main);
      pan.connect(gain(send, verb));
      return pan;
    }

    function envelope(out, t, peak, attack, length) {
      const env = gain(0, out);
      env.gain.setValueAtTime(0, t);
      env.gain.linearRampToValueAtTime(peak, t + attack);
      env.gain.exponentialRampToValueAtTime(peak * .001, t + length);
      env.gain.linearRampToValueAtTime(0, t + length + .005);
      return env;
    }

    function tone(out, at, hz, level, length, attack = .004, endHz = hz) {
      const string = ctx.createOscillator();
      string.frequency.setValueAtTime(hz, at);
      if (hz !== endHz) string.frequency.exponentialRampToValueAtTime(endHz, at + length * .56);
      string.connect(envelope(out, at, level, attack, length));
      start(string, at, length + .01);
    }

    function rustle(out, at, hz, level, length, attack = .005, q = .85, endHz = hz) {
      const band = ctx.createBiquadFilter();
      band.type = 'bandpass';
      band.frequency.setValueAtTime(hz, at);
      band.frequency.exponentialRampToValueAtTime(endHz, at + length);
      band.Q.value = q;
      const src = ctx.createBufferSource();
      src.buffer = noise;
      src.connect(band);
      band.connect(envelope(out, at, level, attack, length));
      start(src, at, length + .01, between(0, 1));
    }

    // Felt hammer, slightly stretched partials and a quiet second string.
    function piano(at, midi, volume, pan) {
      const out = voice(pan, 1.5);
      const f = 440 * 2 ** ((midi - 69) / 12);
      const tail = 4.8 * (300 / f) ** .32;
      rustle(out, at, 690, volume * .25, .09, .006);
      tone(out, at, f, volume * .71, tail, .012);
      tone(out, at + .003, f * 1.0012, volume * .32, tail * .87, .013);
      tone(out, at, f * 2.001, volume * .39, tail * .63, .007);
      tone(out, at, f * 3.004, volume * .13, tail * .45);
      tone(out, at, f * 4.009, volume * .033, tail * .29);
    }

    function birds(at) {
      const out = voice(between(-.88, -.47), 1.6);
      const pitch = between(2150, 2780);
      const count = Math.floor(between(2, 5));
      for (let i = 0; i < count; i++) {
        const f = pitch * between(.9, 1.09);
        const t = at + i * .185 + between(0, .034);
        const level = between(.002, .0035);
        tone(out, t, f, level, .145, .047, f * 1.23);
        tone(out, t + .06, f * 1.215, level * .69, .122, .011, f * .83);
        rustle(out, t, f, level * .66, .19, .04, 4);
      }
    }

    function pad(out, at, level) {
      const f = between(132, 172);
      tone(out, at, f, level * .47, .115, .009, f * .58);
      rustle(out, at, 240, level * 1.8, .16, .011);
      rustle(out, at + .013, between(940, 1260), level * .26, .107);
    }

    function paper(out, at, volume) {
      rustle(out, at, 840, volume * .74, .42, .14, 1.2, 2450);
      rustle(out, at + .123, 2280, volume * .6, .29, .037, 1.5, 680);
      for (let i = 0; i < 6; i++) {
        rustle(out, at + between(.11, .29), between(1220, 3440), volume * .34, between(.04, .1));
      }
    }

    function purr(out, at) {
      // Throat pulses in two breaths, with air in the upper harmonics.
      const clip = ctx.createBuffer(1, Math.ceil(2.3 * rate), rate);
      const data = clip.getChannelData(0);
      let phase = 0, air = 0;
      for (let i = 0; i < data.length; i++) {
        const t = i / rate;
        phase += 2 * Math.PI * (25 + 1.6 * Math.sin(2.76 * t) + between(-1.1, 1.1)) / rate;
        const breath = (.23 + .77 * Math.abs(Math.sin(2.73 * t))) * Math.sin(Math.PI * t / 2.3);
        const pulse = ((1 + Math.cos(phase)) / 2) ** 3;
        air += .037 * (white[i] - air);
        data[i] = breath * (.14 * Math.sin(phase * 3) + .1 * Math.sin(phase * 4.02)
          + .06 * Math.sin(phase * 6) + air * .85) * (.22 + pulse);
      }
      const src = ctx.createBufferSource();
      src.buffer = clip;
      src.connect(gain(.42, out));
      start(src, at, 2.3);
    }

    let side = 1;
    const effects = {
      step(t) { pad(voice((side *= -1) * .08), t, between(.044, .059)); },
      jump(t) {
        const out = voice(.11);
        pad(out, t, .084);
        rustle(out, t + .031, 510, .078, .37, .08, .7, 1320);
      },
      tap(t) {
        const out = voice(.35);
        tone(out, t, 327, .061, .137, .002, 276);
        tone(out, t, 631, .017, .078);
        rustle(out, t, 1250, .084, .085, .002);
        rustle(out, t + .02, 530, .056, .24, .017);
      },
      scratch(t){
        rustle(voice(-.06,.17),t,1650,.039,.097,.015,.62,890);
      },
      land(t){
        const out=voice(0,.35);
        pad(out,t,.078);pad(out,t+.072,.053);
        tone(out,t,113,.062,.22,.006,74);
      },
      purr(t) { purr(voice(0, .12), t); },
      paper(t) { paper(voice(0), t, .082); },
      found(t) {
        piano(t, 55, .052, -.23);
        piano(t + .055, 62, .048, .04);
        piano(t + .29, 71, .04, .18);
      },
    };

    const phrases = [[59, 62, 69], [55, 62, 64, 71], [50, 57, 66], [52, 59, 67, 62]];
    let timer, suspendTimer, phrase = 0, nextPiano, nextBird;
    function ambience() {
      const now = ctx.currentTime;
      if (now + .5 >= nextPiano) {
        let t = Math.max(now, nextPiano);
        for (const note of phrases[phrase]) {
          piano(t, note, between(.018, .031), (note - 60) / 46);
          t += between(.36, 1.34);
        }
        phrase = (phrase + 1) % phrases.length;
        nextPiano = t + between(9, 16);
      }
      if (now + .5 >= nextBird) {
        birds(Math.max(now, nextBird));
        nextBird = now + between(18, 38);
      }
      timer = setTimeout(ambience, 350);
    }

    function switchRoom(on) {
      clearTimeout(suspendTimer);
      clearTimeout(timer);
      const now = ctx.currentTime;
      master.gain.cancelScheduledValues(now);
      master.gain.setTargetAtTime(on ? 1 : 0, now, on ? .045 : .014);
      if (!on) {
        for (const source of playing) source.stop(now + .08);
        playing.clear();
        suspendTimer = setTimeout(() => ctx.suspend().catch(() => {}), 100);
        return;
      }

      ctx.resume().catch(() => {});
      const air = ctx.createBufferSource();
      air.buffer = noise;
      air.loop = true;
      const filter = ctx.createBiquadFilter();
      filter.frequency.value = 490;
      filter.Q.value = .35;
      air.connect(filter);
      filter.connect(gain(.024, main));
      start(air, now);
      nextPiano = now + .2;
      nextBird = now + between(3, 9);
      ambience();
    }

    return {
      switchRoom,
      play(name) {
        if (Object.prototype.hasOwnProperty.call(effects, name)) effects[name](ctx.currentTime + .009);
      },
    };
  }

  window.librarySound = {
    enable(value) {
      if (!!value === enabled) return enabled;
      if (!room && value) {
        try { room = openRoom(); } catch { return false; }
        if (!room) return false;
      }
      enabled = !!value;
      room.switchRoom(enabled && !document.hidden);
      return enabled;
    },
    play(name) {
      if (enabled && !document.hidden) room.play(name);
    },
  };

  document.addEventListener('visibilitychange', () => {
    if (enabled) room.switchRoom(!document.hidden);
  });
})();
