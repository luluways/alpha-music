# -*- coding: utf-8 -*-
"""Generate narration MP3s + manifest.json from the NARR script embedded in index.html."""
import re, io, os, json, asyncio, hashlib, subprocess, sys
import edge_tts

ROOT = r"C:\Users\璐\alpha-music"
OUT = os.path.join(ROOT, "voice")
FFPROBE = r"C:\Program Files\WindowsApps\NousResearchInc.HermesAgent_2026.8397.2045.0_x64__sznbd6dv1j3v4\app\resources\agent-payload\tools\ffmpeg-9.0.1-win32-x64\bin\ffprobe.exe"
VOICE = "zh-CN-XiaoxiaoNeural"
RATE = "-4%"
os.makedirs(OUT, exist_ok=True)

html = io.open(os.path.join(ROOT, "index.html"), encoding="utf-8").read()
m = re.search(r"/\*NARR_START\*/\s*var NARR\s*=\s*(\[.*?\])\s*;\s*/\*NARR_END\*/", html, re.S)
segs = json.loads(m.group(1))
print("segments:", len(segs), "chars:", sum(len(s["text"]) for s in segs))

SENT_SPLIT = re.compile(r"(?<=[。！？；])")

def sentences(text):
    parts = [p for p in SENT_SPLIT.split(text) if p.strip()]
    out, pos = [], 0
    for p in parts:
        i = text.find(p, pos)
        out.append({"text": p, "char": i})
        pos = i + len(p)
    return out

def mp3_duration(path):
    # edge-tts 输出为 CBR 48kbps/24kHz/mono MP3：时长 = 大小*8/48000（已与 ffprobe 核对一致）
    try: return os.path.getsize(path) * 8 / 48000.0
    except Exception: return 0.0

async def gen(seg):
    text = seg["text"]
    h = hashlib.sha1((VOICE + RATE + text).encode("utf-8")).hexdigest()[:12]
    mp3 = os.path.join(OUT, seg["id"] + ".mp3")
    meta = os.path.join(OUT, seg["id"] + ".json")
    if os.path.exists(mp3) and os.path.exists(meta) and json.load(io.open(meta, encoding="utf-8")).get("hash") == h:
        return json.load(io.open(meta, encoding="utf-8"))
    last_err = None
    for attempt in range(4):
        try:
            audio, words, sents_raw = bytearray(), [], []
            comm = edge_tts.Communicate(text, VOICE, rate=RATE)
            async for chunk in comm.stream():
                if chunk["type"] == "audio":
                    audio += chunk["data"]
                elif chunk["type"] == "SentenceBoundary":
                    sents_raw.append((chunk["offset"] / 1e7, chunk["text"]))
                elif chunk["type"] == "WordBoundary":
                    words.append((chunk["offset"] / 1e7, chunk["text"]))
            if not audio: raise RuntimeError("empty audio")
            io.open(mp3, "wb").write(audio)
            if sents_raw:
                # 服务端直接给出每句的起始时间（最准确）
                sents = [{"text": t.strip(), "char": 0, "start": round(off, 3)} for off, t in sents_raw if t.strip()]
            else:
                # 回退：把词边界对齐到字符偏移，推导句首时间
                p, aligned = 0, []
                for t, w in words:
                    w2 = w.strip()
                    if not w2: continue
                    i = text.find(w2, p)
                    if i < 0:
                        i = text.find(w2[0], p)
                    if i < 0: continue
                    aligned.append((i, t)); p = i + len(w2)
                sents = sentences(text)
                for s in sents:
                    st = None
                    for i, t in aligned:
                        if i >= s["char"] - 1: st = t; break
                    if st is None: st = aligned[-1][1] if aligned else 0.0
                    s["start"] = round(st, 3)
            data = {"hash": h, "id": seg["id"], "duration": round(mp3_duration(mp3), 3),
                    "sentences": [{"text": s["text"], "start": s["start"]} for s in sents]}
            json.dump(data, io.open(meta, "w", encoding="utf-8"), ensure_ascii=False)
            print("  generated", seg["id"], f"{data['duration']:.1f}s", len(sents), "sentences")
            return data
        except Exception as e:
            last_err = e
            await asyncio.sleep(2 + attempt * 3)
    raise RuntimeError(f"{seg['id']} failed: {last_err}")

async def main():
    sem = asyncio.Semaphore(4)
    async def guarded(s):
        async with sem: return await gen(s)
    results = await asyncio.gather(*[guarded(s) for s in segs])
    manifest = {"voice": VOICE, "rate": RATE, "segments": [{"id": s["id"], "duration": r["duration"], "sentences": r["sentences"]} for s, r in zip(segs, results)]}
    json.dump(manifest, io.open(os.path.join(OUT, "manifest.json"), "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    total = sum(r["duration"] for r in results)
    print(f"DONE: {len(results)} segments, total {total/60:.1f} min")

asyncio.run(main())
