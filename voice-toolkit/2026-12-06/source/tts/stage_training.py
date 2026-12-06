import collections,concurrent.futures,csv,json,random,subprocess,unicodedata,wave
from pathlib import Path
p=Path(__file__).resolve().parent
src=p/'pilot-200'
dst=p/'rasa-matcha-pilot'
(dst/'wavs').mkdir(parents=True,exist_ok=True)
with (src/'manifest.csv').open(encoding='utf-8-sig',newline='') as f: rows=list(csv.DictReader(f))
approved={'KAS_F_CONV_00108','KAS_F_CONV_00420','KAS_F_WIKI_00148'}
assert approved<={r['id'] for r in rows}
seed=random.Random(6188)
candidates=[r for r in rows if r['split']=='pilot']
val={r['id'] for r in seed.sample(candidates,20)}
def stage(r):
    r=dict(r);n=r['id']
    r['alignment_review']='owner confirmed preview matches transcript' if n in approved else 'pending native listening'
    r['split']='test' if r['split']=='held_out' else 'validation' if n in val else 'train'
    r['file']='wavs/'+n+'.wav'
    # Preserve the source transcript; only canonical composition and whitespace cleanup for model input.
    r['training_text']=' '.join(unicodedata.normalize('NFC',r['transcript']).split())
    assert '|' not in r['training_text']
    subprocess.run(['ffmpeg','-nostdin','-v','error','-y','-i',str(src/r['file']),'-ar','22050','-ac','1','-c:a','pcm_s16le',str(dst/r['file'])],check=True)
    with wave.open(str(dst/r['file']),'rb') as w: assert w.getframerate()==22050 and w.getnchannels()==1 and w.getsampwidth()==2
    return r
with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool: final=list(pool.map(stage,rows))
for s in ('train','validation','test'):
   (dst/f'{s}.txt').write_text(''.join(r['file']+'|'+r['training_text']+'\n' for r in final if r['split']==s),encoding='utf8')
with (dst/'manifest.csv').open('w',encoding='utf-8-sig',newline='') as f:
 w=csv.DictWriter(f,fieldnames=final[0]);w.writeheader();w.writerows(final)
counts=collections.Counter(r['split'] for r in final)
assert counts=={'train':160,'validation':20,'test':20}
assert len({r['training_text'] for r in final})==200
assert sum(r['alignment_review'].startswith('owner confirmed') for r in final)==3
(dst/'README.txt').write_text('AI4Bharat Rasa, https://huggingface.co/datasets/ai4bharat/Rasa, CC BY 4.0 https://creativecommons.org/licenses/by/4.0/\nFemale Kashmiri clips; 48 kHz source resampled to 22,050 Hz mono PCM to match Bolbosh. Source transcript retained in manifest. 3 owner-matched preview clips are in the test set; all other clip transcriptions are source-provided, not owner-reviewed. Do not train on test.txt.\n',encoding='utf8')
print(dict(counts), 'minutes',round(sum(float(r['seconds']) for r in final)/60,2))
