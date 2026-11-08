"""Render AI audio contracts into separate music/effects stems.

Music is rendered by the installed FluidSynth CLI from a generated MIDI file.
Effects are rendered as a separate PCM stem. Pedalboard is used when installed
for light mastering; it is deliberately optional so an unavailable DSP wheel
does not make story generation fail.
"""
from __future__ import annotations

import math
import os
import random
import struct
import subprocess
import tempfile
import wave
from array import array
from pathlib import Path

RATE = 44100
SOUNDFONT = Path('/usr/share/sounds/sf2/FluidR3_GM.sf2')
if not SOUNDFONT.exists():
    SOUNDFONT = Path('/usr/share/sounds/sf2/default-GM.sf2')


def _vlq(value):
    value = max(0, int(value))
    out = [value & 0x7f]
    value >>= 7
    while value:
        out.append((value & 0x7f) | 0x80)
        value >>= 7
    return bytes(reversed(out))


def _midi(notes, duration):
    ppq, tempo = 480, 500000
    events = [(0, 0, b'\xff\x51\x03' + tempo.to_bytes(3, 'big'))]
    for note in notes:
        start = max(0, min(duration, float(note['time'])))
        end = max(start + .02, min(duration, start + float(note['duration'])))
        # MIDI pitch approximation; AI frequency remains in the contract.
        pitch = max(0, min(127, round(69 + 12 * math.log2(float(note['frequency']) / 440))))
        velocity = max(1, min(110, round(float(note.get('volume', .04)) / .15 * 110)))
        events.append((round(start * ppq * 2), 1, bytes((0x90, pitch, velocity))))
        events.append((round(end * ppq * 2), 0, bytes((0x80, pitch, 0))))
    events.sort(key=lambda x: (x[0], x[1]))
    track = bytearray()
    last = 0
    for tick, _, data in events:
        track += _vlq(tick - last) + data
        last = tick
    track += b'\x00\xff\x2f\x00'
    return b'MThd' + struct.pack('>IHHH', 6, 0, 1, ppq * 2) + b'MTrk' + struct.pack('>I', len(track)) + track


def _master(path):
    """Apply a conservative master chain through Pedalboard when available."""
    try:
        from pedalboard import Pedalboard, Gain, Compressor  # type: ignore
        from pedalboard.io import AudioFile  # type: ignore
        tmp = str(path) + '.master.wav'
        with AudioFile(str(path)) as f:
            audio = f.read(f.frames)
            rate = f.samplerate
        board = Pedalboard([Gain(-2.0), Compressor(threshold_db=-18, ratio=2.0)])
        processed = board(audio, rate)
        with AudioFile(tmp, 'w', samplerate=rate, num_channels=processed.shape[0]) as f:
            f.write(processed)
        os.replace(tmp, path)
        return 'pedalboard'
    except Exception:
        return 'none'


def render_music(notes, duration, out):
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='story-midi-') as td:
        midi = Path(td) / 'music.mid'
        midi.write_bytes(_midi(notes, duration))
        if not SOUNDFONT.exists():
            raise RuntimeError('FluidSynth soundfont не найден')
        cmd = ['fluidsynth', '-ni', '-g', '0.7', str(SOUNDFONT), str(midi), '-F', str(out), '-r', str(RATE)]
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=120)
    return _master(out)


def render_effects(effects, duration, out):
    if any('layers' in effect for effect in effects):
        return render_designed_effects(effects, duration, out)
    frames = max(1, round(duration * RATE))
    samples = array('f', [0.0]) * frames
    for effect in effects:
        start = max(0, round(float(effect['time']) * RATE))
        length = max(1, round(float(effect['duration']) * RATE))
        amp = min(1.0, max(0.0, float(effect.get('volume', 1)))) * .22
        seed = int(effect.get('id', 1))
        rng = random.Random(seed)
        for i in range(min(length, frames - start)):
            t = i / RATE
            env = math.exp(-5 * i / length)
            if effect['type'] in ('wind', 'step', 'hit'):
                value = (rng.random() * 2 - 1) * env
            else:
                freq = 880 if effect['type'] == 'bell' else 240
                value = math.sin(2 * math.pi * freq * t) * env
            samples[start + i] += value * amp
    with wave.open(str(out), 'wb') as f:
        f.setnchannels(1); f.setsampwidth(2); f.setframerate(RATE)
        for start in range(0, frames, RATE):
            f.writeframes(b''.join(struct.pack('<h', max(-32767, min(32767, round(x * 32767)))) for x in samples[start:start + RATE]))
    return _master(out)


def render_designed_effects(effects, duration, out):
    return render_browser_effects(effects, duration, out)


def render_browser_effects(effects, duration, out):
    """Use the exact preview Web Audio engine offline, never realtime recording."""
    import base64
    from playwright.sync_api import sync_playwright
    script = Path(__file__).resolve().parent.parent / 'web' / 'sound-synth.js'
    with wave.open(str(out), 'wb') as output:
        output.setnchannels(2)
        output.setsampwidth(2)
        output.setframerate(RATE)
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, args=['--disable-dev-shm-usage'])
            try:
                page = browser.new_page()
                page.expose_function('writePCM', lambda data: output.writeframes(base64.b64decode(data)))
                page.add_script_tag(content=script.read_text(encoding='utf-8'))
                page.evaluate('''async ({effects,duration,rate})=>{
                  const ctx=new OfflineAudioContext(2,Math.ceil(duration*rate),rate);
                  for(const effect of effects){
                    const buffer=await StudioSoundSynth.render(effect,rate);
                    const node=ctx.createBufferSource();node.buffer=buffer;node.connect(ctx.destination);node.start(effect.time);
                  }
                  const buffer=await ctx.startRendering(),left=buffer.getChannelData(0),right=buffer.getChannelData(1);
                  for(let at=0;at<buffer.length;at+=16384){
                    const count=Math.min(16384,buffer.length-at),bytes=new Uint8Array(count*4),view=new DataView(bytes.buffer);
                    for(let i=0;i<count;i++)for(let c=0;c<2;c++)view.setInt16(i*4+c*2,Math.round(Math.max(-1,Math.min(1,(c?right:left)[at+i]))*32767),true);
                    await writePCM(btoa(String.fromCharCode(...bytes)));
                  }
                }''', {'effects': effects, 'duration': duration, 'rate': RATE})
            finally:
                browser.close()
    return 'web-audio-v1'


def _legacy_designed_effects(effects, duration, out):
    import numpy as np
    import soundfile as sf
    mix = np.zeros((round(duration * RATE), 2), dtype=np.float32)
    for effect in effects:
        rng = np.random.default_rng(int(effect.get('id', 1)))
        for layer in effect.get('layers', []):
            start = round((effect['time'] + layer.get('offset', 0)) * RATE)
            length = min(round(layer.get('duration', effect['duration']) * RATE), len(mix) - start)
            if length <= 0:
                continue
            t = np.arange(length, dtype=np.float32) / RATE
            frequency = np.linspace(layer.get('frequency', 220), layer.get('endFrequency', layer.get('frequency',220)), length)
            phase = np.cumsum(frequency) * (2 * np.pi / RATE)
            source = layer['source']
            signal = rng.uniform(-1,1,length) if source == 'noise' else np.sin(phase)
            if source == 'triangle':
                signal = 2 / np.pi * np.arcsin(signal)
            elif source == 'sawtooth':
                signal = (phase / np.pi) % 2 - 1
            # Frequency-domain lowpass avoids a slow Python per-sample filter.
            spectrum = np.fft.rfft(signal)
            bins = np.fft.rfftfreq(length, 1 / RATE)
            spectrum *= 1 / (1 + (bins / layer.get('lowpass',12000)) ** 6)
            signal = np.fft.irfft(spectrum, n=length)
            envelope = np.minimum(1, t / layer.get('attack', .01)) * np.minimum(1, (length / RATE - t) / layer.get('release', .2))
            modulation = 1 - layer.get('modDepth',0) * .5 * (1 + np.sin(2*np.pi*layer.get('modRate',0)*t))
            signal *= envelope * modulation * layer.get('gain',.2) * effect.get('volume',1) * .5
            echo = layer.get('echo',0)
            delay = round(layer.get('echoDelay',.12) * RATE)
            dry = signal.copy()
            for repeat in range(1,4):
                shift = delay * repeat
                if shift < length:
                    signal[shift:] += dry[:-shift] * echo ** repeat
            pan = layer.get('pan',0)
            mix[start:start+length,0] += signal * math.sqrt((1-pan)/2)
            mix[start:start+length,1] += signal * math.sqrt((1+pan)/2)
    sf.write(str(out), np.tanh(mix), RATE, subtype='PCM_16')
    return 'layered-stereo-dsp'


def render_project(project, root, story_id, part, job_id):
    folder = Path(root) / 'server' / 'generated_audio' / str(story_id) / str(part) / job_id
    folder.mkdir(parents=True, exist_ok=True)
    duration = float(project['duration'])
    stems = {'effectsUrl': None, 'effectsEngine': None}
    effects = folder / 'effects.wav'
    stems['effectsEngine'] = render_effects(project.get('effects', []), duration, effects)
    stems['effectsUrl'] = f'/api/stories/{story_id}/audio-files/{story_id}/{part}/{job_id}/effects.wav'
    for variant in project.get('variants', []):
        name = ''.join(c if c.isalnum() else '_' for c in variant['id']) + '.wav'
        path = folder / name
        variant['audioEngine'] = render_music(variant['notes'], duration, path)
        variant['audioUrl'] = f'/api/stories/{story_id}/audio-files/{story_id}/{part}/{job_id}/{name}'
    project['stems'] = stems
    project['renderJob'] = job_id
    return project
