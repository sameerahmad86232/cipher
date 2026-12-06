import argparse, collections, csv, hashlib, io, json, random, re, unicodedata, wave, statistics, array
from pathlib import Path
import pyarrow.parquet as pq
p=Path(__file__).resolve().parent
out=p/'pilot-200'
wavs=out/'wavs'
wavs.mkdir(parents=True,exist_ok=True)
source=p/'Kashmiri-train-00000.parquet'
pool=collections.defaultdict(list); seen=set(); rejects=collections.Counter(); raw=0
for batch in pq.ParquetFile(source).iter_batches(batch_size=12,columns=['filename','text','language','gender','style','duration','audio']):
 for r in batch.to_pylist():
    raw+=1
    if r['language']!='Kashmiri' or r['gender']!='Female' or not r['filename'].startswith('KAS_F_'): rejects['not the selected speaker']+=1;continue
    if r['style'] not in ('WIKI','CONV','PROPER NOUN'): rejects['expressive style excluded']+=1;continue
    txt=r['text']; key=' '.join(unicodedata.normalize('NFC',txt).split())
    if not 1.2<=float(r['duration'])<=15 or not any('ARABIC LETTER' in unicodedata.name(c,'') for c in txt) or sum(c.isalpha() for c in txt)<8 or re.search(r'[\[\]{}]',txt):rejects['text or duration filter']+=1;continue
    if key in seen: rejects['duplicate transcript']+=1;continue
    b=r['audio']['bytes']
    try:
      with wave.open(io.BytesIO(b),'rb') as w:
        hz,ch,n,depth=w.getframerate(),w.getnchannels(),w.getnframes(),w.getsampwidth()
        samples=w.readframes(n)
    except (wave.Error, TypeError, EOFError): rejects['cannot decode WAV']+=1;continue
    if (hz,ch,depth)!=(48000,1,2) or len(samples)!=n*2 or abs(n/hz-float(r['duration']))>.08:
      rejects['wrong format or duration mismatch']+=1;continue
    vals=array.array('h');vals.frombytes(samples)
    if not vals: rejects['empty PCM']+=1;continue
    lo,hi=min(vals),max(vals); peak=max(abs(lo),abs(hi)); clipped=vals.count(-32768)+vals.count(32767)
    if peak<500 or clipped>max(4,int(n*.00025)): rejects['near silent or clipping']+=1;continue
    seen.add(key); r.update(seconds=round(n/hz,4),sample_rate=hz,peak_pcm16=peak,clipped_samples=clipped); pool[r['style']].append(r)
rng=random.Random(6188)
for rows in pool.values(): rng.shuffle(rows)
selected=[]
for style, goal,eval_n in [('WIKI',113,11),('CONV',52,5),('PROPER NOUN',35,4)]:
 assert len(pool[style])>=goal,(style,len(pool[style]))
 selected.extend((r,'held_out' if i<eval_n else 'pilot') for i,r in enumerate(pool[style][:goal]))
assert len(selected)==200
outrows=[]
for r,split in selected:
 name=r['filename']
 assert re.fullmatch(r'[A-Z0-9_]+',name)
 path=wavs/(name+'.wav');data=r['audio']['bytes'];path.write_bytes(data)
 outrows.append(dict(id=name,file='wavs/'+name+'.wav',speaker='Rasa Kashmiri female',style=r['style'],seconds=r['seconds'],sample_rate_hz=r['sample_rate'],peak_pcm16=r['peak_pcm16'],clipped_samples=r['clipped_samples'],split=split,transcript=r['text'],audio_sha256=hashlib.sha256(data).hexdigest(),alignment_review='pending native listening'))
with (out/'manifest.csv').open('w',encoding='utf-8-sig',newline='') as f:
 w=csv.DictWriter(f,fieldnames=list(outrows[0]));w.writeheader();w.writerows(outrows)
assert len({r['audio_sha256'] for r in outrows})==200
report=dict(source='https://huggingface.co/datasets/ai4bharat/Rasa',source_shard='Kashmiri/train-00000-of-00039.parquet',license='CC BY 4.0',license_url='https://creativecommons.org/licenses/by/4.0/',source_rows=raw,speaker='Kashmiri female',selected=200,eligible_by_style={k:len(v) for k,v in pool.items()},counts_by_split=dict(collections.Counter(r['split'] for r in outrows)),minutes=round(sum(r['seconds'] for r in outrows)/60,2),rejects=dict(rejects),notes='No waveform modification. Exact transcripts kept. Technical checks only; audio-to-text alignment still needs native review.')
(out/'REPORT.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(report,ensure_ascii=False))
