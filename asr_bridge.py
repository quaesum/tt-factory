"""Local CPU transcription and word timing using faster-whisper."""
import json
import sys


def transcribe(c, model=None):
    if model is None:
        from faster_whisper import WhisperModel
        model = WhisperModel(c['model'], device='cpu', compute_type='int8', cpu_threads=2, download_root=c['cache'])
    segments, _ = model.transcribe(c['audio'], language=c['language'], word_timestamps=True,
                                  vad_filter=False, condition_on_previous_text=False, beam_size=5)
    words, items = [], []
    for s in segments:
        items.append({'start': s.start, 'end': s.end, 'text': s.text})
        words.extend({'word': w.word.strip(), 'start': w.start, 'end': w.end} for w in s.words or [])
    return {'text': ' '.join(s['text'].strip() for s in items), 'words': words, 'segments': items}


if __name__ == '__main__':
    try:
        print(json.dumps(transcribe(json.load(sys.stdin)), ensure_ascii=False))
    except Exception as exc:
        print(str(exc)[:700], file=sys.stderr)
        sys.exit(1)
