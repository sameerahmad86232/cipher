#!/usr/bin/env python3
"""Local Kashmiri STT prototype. Only the local ONNX CPU provider is used."""
import argparse, csv, json, os, re, subprocess, sys, unicodedata as ud
from pathlib import Path
from time import perf_counter
os.environ.setdefault('OMP_NUM_THREADS','2')
os.environ.setdefault('OPENBLAS_NUM_THREADS','2')
import numpy as np
here=Path(__file__).resolve().parent
sys.path.insert(0,str(here/'model'))
from inference import KashmiriASR
def decode(p,clear):
    cmd=['ffmpeg','-nostdin','-v','error','-i',str(p)]
    if clear: cmd+=['-af','highpass=f=70,afftdn=nr=7:nf=-50:tn=0']
    return np.frombuffer(subprocess.check_output(cmd+['-ac','1','-ar','16000','-f','f32le','-']),dtype='<f4')
def run(engine,audio):
    vals=[]
    while audio.size>1600:
        if audio.size<=160000:
            vals.append(engine.transcribe(audio));break
        pos=min(range(128000,160000,320),key=lambda i:float(np.mean(audio[i-320:i+320]**2)))
        vals.append(engine.transcribe(audio[:pos]))
        audio=audio[pos:]
    return ' '.join(v for v in vals if v)
def norm(s,strip_marks=False):
    swaps=str.maketrans({'ي':'ی','ك':'ک','ى':'ی','ۀ':'ہ','ہ':'ہ','ـ':'','\u200c':'','\u200d':''})
    s=ud.normalize('NFC',s).translate(swaps)
    return ' '.join(''.join((' ' if ud.category(c)[0] in 'PSZ' else c) for c in s if ud.category(c)[0]!='C' and not (strip_marks and ud.category(c)[0]=='M')).split())
def dist(a,b):
    row=list(range(len(b)+1))
    for i,x in enumerate(a,1):
        nxt=[i]
        for j,y in enumerate(b,1):nxt.append(min(row[j]+1,nxt[-1]+1,row[j-1]+(x!=y)))
        row=nxt
    return row[-1]
def audit(engine,ds):
    start=perf_counter()
    with (ds/'Manifest.tsv').open(encoding='utf-8') as f: rows=list(csv.DictReader(f,delimiter='\t'))
    output=[]
    for i,row in enumerate(rows):
        ref=norm(row['expected_text'],True)
        raw=run(engine,decode(ds/row['raw'],False))
        clean=run(engine,decode(ds/row['audio'],False))
        er0=dist(ref,norm(raw,True));er1=dist(ref,norm(clean,True))
        word_ref=ref.split()
        output.append(dict(line_id=row['line_id'],take=row['take'],split=row['split'],expected_text=row['expected_text'],recognized_on_clean_audio=clean,recognized_on_raw_audio=raw,base_letter_edits_on_clean=er1,base_letter_edits_on_raw=er0,base_letter_count=len(ref),word_edit_clean=dist(word_ref,norm(clean,True).split()),words=len(word_ref),review_priority='check_before_training' if er1/max(1,len(ref))>=.33 else 'closer_match_still_unverified'))
        if (i+1)%10==0: print(f'Scored {i+1}/100 clips',flush=True)
    with (ds/'STT-Review.tsv').open('w',encoding='utf-8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=output[0].keys(),delimiter='\t');w.writeheader();w.writerows(output)
    def scores(x):
        lc=sum(r['base_letter_count'] for r in x)
        return dict(lines=len(x),rough_cer_raw=round(sum(r['base_letter_edits_on_raw'] for r in x)/lc,4),rough_cer_clean=round(sum(r['base_letter_edits_on_clean'] for r in x)/lc,4),rough_wer_clean=round(sum(r['word_edit_clean'] for r in x)/sum(r['words'] for r in x),4),exact_normalized_clean=sum(r['base_letter_edits_on_clean']==0 for r in x),priority_checks=sum(r['review_priority']=='check_before_training' for r in x))
    report=dict(model='Aazu34/kashmiri-asr-ctc',revision=(here/'model/revision').read_text().strip(),evaluation='matched against reading prompts, not verified transcripts; ignores vowel marks in metrics, keeps original marks in text',all=scores(output),held_out_take_group=scores([r for r in output if r['split']=='held_out_pilot']),elapsed_s=round(perf_counter()-start,2))
    (ds/'STT-Evaluation.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
    print(json.dumps(report,ensure_ascii=False),flush=True)
parser=argparse.ArgumentParser()
parser.add_argument('audio',nargs='?')
parser.add_argument('--audit',action='store_true')
parser.add_argument('--denoise',action='store_true',help='Apply gentle filtering; off by default')
args=parser.parse_args()
if not args.audit and not args.audio:parser.error('supply audio or --audit')
engine=KashmiriASR(here/'model')
if args.audit:audit(engine,here/'dataset')
else:print(run(engine,decode(Path(args.audio),args.denoise)))
