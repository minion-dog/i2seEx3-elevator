// Background music for the live page, made in code with the Web Audio API: no sound files, nothing
// to license (D69). Three styles to pick from, or off. Nothing plays before the visitor picks a style
// or taps the page, as browsers ask.
//
// Use: const music = new Music(); music.play("lounge"); music.play("off");

// ---------------------------------------------------------------------------
// CONSTANTS
// ---------------------------------------------------------------------------

export const STYLES = ["off", "lounge", "chip", "night"];   // the order in the menu
const MASTER_GAIN = 0.8;       // about -29 dBFS on average: it plays behind the page, not over it
const LOOK_AHEAD_S = 0.35;     // notes are scheduled this far ahead, so a busy frame never cuts the music
const TICK_MS = 120;           // how often the scheduler wakes up, milliseconds
const STORE_KEY = "ex3.music"; // the visitor's last choice, in this browser only

// Each style: tempo, the chords (MIDI note numbers, root first) and the sound of each part.
const TRACKS = {
    // The classic elevator bossa: major-seventh chords, a soft electric piano, a walking bass.
    lounge: {
        bpm: 104,
        chords: [[48, 52, 55, 59], [45, 48, 52, 55], [50, 53, 57, 60], [43, 47, 50, 53]],
        lead: "sine", pad: "triangle", bass: "triangle", swing: 0.12, hats: 0.03,
        melody: [76, -1, 74, 72, -1, 71, 72, -1, 69, -1, 67, 69, 71, -1, -1, -1],
    },
    // 8-bit: square waves, fast arpeggios, like an old game.
    chip: {
        bpm: 140,
        chords: [[45, 52, 57, 60], [41, 48, 53, 57], [48, 55, 60, 64], [43, 50, 55, 59]],
        lead: "square", pad: "square", bass: "square", swing: 0, hats: 0.025,
        melody: [69, 72, 76, 72, 74, 72, 69, -1, 67, 69, 72, 69, 71, -1, 67, -1],
    },
    // Night: slow, a warm pad and a quiet pluck, to match the night look.
    night: {
        bpm: 72,
        chords: [[45, 52, 55, 60], [41, 48, 52, 57], [43, 50, 53, 59], [40, 47, 52, 55]],
        lead: "sine", pad: "sine", bass: "sine", swing: 0, hats: 0,
        melody: [72, -1, -1, 71, -1, 67, -1, -1, 69, -1, -1, 64, -1, -1, -1, -1],
    },
};

// ---------------------------------------------------------------------------
// PUBLIC
// ---------------------------------------------------------------------------

/** Plays one style of background music at a time. */
export class Music
{
    constructor()
    {
        this.style = "off";
        this.ctx = null;
        this.timer = 0;
    }

    /** Returns the style the visitor chose last time in this browser, or "off". */
    static saved()
    {
        try
        {
            const s = localStorage.getItem(STORE_KEY);
            return STYLES.includes(s) ? s : "off";
        }
        catch
        {
            return "off";
        }
    }

    /** Starts a style, or stops the music for "off". style: one of STYLES. Call it from a tap or a pick. */
    play(style)
    {
        this.stop();
        this.style = style;
        try
        {
            localStorage.setItem(STORE_KEY, style);
        }
        catch
        {
            // a private window: the choice is simply not remembered
        }
        if (style === "off" || !TRACKS[style])
        {
            return;
        }
        if (!this.ctx)
        {
            this.ctx = new AudioContext();
            this.out = this.ctx.createGain();
            this.out.gain.value = MASTER_GAIN;
            this.out.connect(this.ctx.destination);
        }
        this.ctx.resume();
        this.track = TRACKS[style];
        this.step = 0;
        this.next = this.ctx.currentTime + 0.1;
        this.timer = setInterval(() => this.schedule(), TICK_MS);
    }

    /** Stops the music at once. */
    stop()
    {
        clearInterval(this.timer);
        this.timer = 0;
        if (this.ctx)
        {
            this.out.gain.cancelScheduledValues(this.ctx.currentTime);
            const old = this.out;
            old.gain.setTargetAtTime(0, this.ctx.currentTime, 0.05);
            setTimeout(() => old.disconnect(), 300);
            this.out = this.ctx.createGain();
            this.out.gain.value = MASTER_GAIN;
            this.out.connect(this.ctx.destination);
        }
    }

    // -----------------------------------------------------------------------
    // HELPERS
    // -----------------------------------------------------------------------

    /** Schedules every eighth note that starts before the look-ahead runs out. */
    schedule()
    {
        const tr = this.track;
        const eighth = 30 / tr.bpm;
        while (this.next < this.ctx.currentTime + LOOK_AHEAD_S)
        {
            const s = this.step;
            const chord = tr.chords[Math.floor(s / 8) % tr.chords.length];
            const at = this.next + (s % 2 === 1 ? tr.swing * eighth : 0);
            if (s % 8 === 0)
            {
                for (const n of chord.slice(1))
                {
                    this.note(n, at, eighth * 7.5, tr.pad, 0.05);
                }
            }
            if (s % 4 === 0 || (tr === TRACKS.lounge && s % 8 === 3))
            {
                this.note(chord[0] - 12 + (s % 8 === 4 ? 7 : 0), at, eighth * 1.6, tr.bass, 0.22);
            }
            if (tr === TRACKS.chip)
            {
                this.note(chord[s % chord.length] + 12, at, eighth * 0.8, "square", 0.04);
            }
            const m = tr.melody[s % tr.melody.length];
            if (m > 0 && Math.floor(s / 16) % 2 === 1)
            {
                this.note(m, at, eighth * 1.8, tr.lead, 0.09);
            }
            if (tr.hats > 0 && s % 2 === 1)
            {
                this.hat(at, tr.hats);
            }
            this.next += eighth;
            this.step = s + 1;
        }
    }

    /** Plays one note. midi: note number. at, len: seconds. wave: oscillator type. level: its loudness. */
    note(midi, at, len, wave, level)
    {
        const osc = this.ctx.createOscillator();
        const env = this.ctx.createGain();
        osc.type = wave;
        osc.frequency.value = 440 * 2 ** ((midi - 69) / 12);
        env.gain.setValueAtTime(0, at);
        env.gain.linearRampToValueAtTime(level, at + 0.02);
        env.gain.exponentialRampToValueAtTime(0.0008, at + len);
        osc.connect(env).connect(this.out);
        osc.start(at);
        osc.stop(at + len + 0.05);
    }

    /** Plays a short brush of noise, the hi-hat. at: seconds. level: its loudness. */
    hat(at, level)
    {
        const len = 0.05;
        const buf = this.ctx.createBuffer(1, Math.floor(this.ctx.sampleRate * len), this.ctx.sampleRate);
        const data = buf.getChannelData(0);
        for (let i = 0; i < data.length; i++)
        {
            data[i] = (Math.random() * 2 - 1) * (1 - i / data.length);
        }
        const src = this.ctx.createBufferSource();
        const hp = this.ctx.createBiquadFilter();
        const env = this.ctx.createGain();
        hp.type = "highpass";
        hp.frequency.value = 6000;
        env.gain.value = level;
        src.buffer = buf;
        src.connect(hp).connect(env).connect(this.out);
        src.start(at);
    }
}
