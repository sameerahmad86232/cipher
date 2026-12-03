#!/usr/bin/env python3
"""Fine-tune the Apache KATHE short-vowel tagger on licensed Kashmiri prose.

Run in a Kaggle GPU notebook after cloning the upstream Apache-2.0 source:
  python scripts/finetune-kashmiri-diacritic-restorer.py \\
    --upstream /kaggle/working/kathe_2026 \\
    --corpus training-data/indic-wikipedia-kashmiri/articles.jsonl \\
    --checkpoint /kaggle/working/r11b_dense.pt \\
    --out /kaggle/working/kashmiri-restorer

Output weights include only the project license-tagged CC BY-SA 4.0 Kashmiri
Wikipedia subset and the Apache-2.0 parent checkpoint. Keep the data/model
attribution and share-alike terms with any redistributed fine-tuned weights.
"""
from __future__ import annotations
import argparse, collections, hashlib, json, random, sys
from pathlib import Path

import torch
from torch.nn.utils.rnn import pad_sequence


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--upstream', type=Path, required=True)
    ap.add_argument('--corpus', type=Path, required=True)
    ap.add_argument('--checkpoint', type=Path, required=True)
    ap.add_argument('--out', type=Path, required=True)
    ap.add_argument('--epochs', type=int, default=2)
    ap.add_argument('--batch-size', type=int, default=32)
    ap.add_argument('--lr', type=float, default=1e-5)
    ap.add_argument('--seed', type=int, default=42)
    args = ap.parse_args()

    src = args.upstream / 'src'
    sys.path.insert(0, str(src))
    from restore.chartag import (CharTagger, ModelConfig, Vocab, PAD, IGNORE,
                                 encode, chunk, save_checkpoint, strip_key)

    random.seed(args.seed); torch.manual_seed(args.seed)
    device = 'cuda' if torch.cuda.is_available() else 'cpu'
    print('device:', device)
    baseline_blob = torch.load(args.checkpoint, map_location='cpu', weights_only=True)
    cfg = ModelConfig(**baseline_blob['config'])
    vocab = Vocab.from_json(baseline_blob['vocab'])

    # Split by article ID before chunking; exact stripped duplicates are removed
    # so the same sentence cannot leak across train and validation.
    rows = [json.loads(line) for line in args.corpus.read_text(encoding='utf-8').splitlines() if line.strip()]
    seen = set(); unique = []
    for row in rows:
        text = row.get('text', '').strip()
        key = strip_key(text)
        if not key or key in seen: continue
        seen.add(key); unique.append((str(row.get('pageId') or row.get('title') or len(unique)), text))
    unique.sort(key=lambda x: hashlib.sha256((str(args.seed) + x[0]).encode()).hexdigest())
    n_dev = max(1, round(len(unique) * .12))
    dev_rows, train_rows = unique[:n_dev], unique[n_dev:]

    def encode_rows(items):
        result=[]
        for tag, text in items:
            for piece, _ in chunk(text, cfg.max_len):
                base, labels = encode(piece)
                if base and len(base) == len(labels): result.append((base, labels, tag))
        return result
    train, dev = encode_rows(train_rows), encode_rows(dev_rows)
    print(f'articles train/dev={len(train_rows)}/{len(dev_rows)}; chunks={len(train)}/{len(dev)}')
    if len(train) < 20 or not dev: raise RuntimeError('Insufficient non-empty fine-tuning data')

    def batches(examples, shuffle):
        order=list(range(len(examples)))
        if shuffle: random.shuffle(order)
        for i in range(0,len(order),args.batch_size):
            xs=[examples[j] for j in order[i:i+args.batch_size]]
            ids=[torch.tensor(vocab.encode(x),dtype=torch.long) for x,_,_ in xs]
            ys=[torch.tensor(y,dtype=torch.long) for _,y,_ in xs]
            yield pad_sequence(ids,batch_first=True,padding_value=PAD), pad_sequence(ys,batch_first=True,padding_value=IGNORE)

    def score(model, examples):
        model.eval(); counts=[[0,0,0] for _ in range(4)]
        with torch.inference_mode():
            for ids, gold in batches(examples,False):
                pred=model(ids.to(device)).argmax(-1).cpu(); mask=gold.ne(IGNORE)
                for mark in range(1,4):
                    p=pred.eq(mark)&mask; g=gold.eq(mark)&mask
                    counts[mark][0]+=int((p&g).sum()); counts[mark][1]+=int(p.sum()); counts[mark][2]+=int(g.sum())
        out={}
        for mark,name in enumerate(('none','kasra','damma','fatha')):
            if mark==0: continue
            tp,pp,gg=counts[mark]; p=tp/pp if pp else 0; r=tp/gg if gg else 0
            out[name]={'precision':round(p,4),'recall':round(r,4),'f1':round(2*p*r/(p+r),4) if p+r else 0,'predicted':pp,'gold':gg}
        tp=sum(x[0] for x in counts[1:]); pp=sum(x[1] for x in counts[1:]); gg=sum(x[2] for x in counts[1:]); p=tp/pp if pp else 0; r=tp/gg if gg else 0
        out['micro']={'precision':round(p,4),'recall':round(r,4),'f1':round(2*p*r/(p+r),4) if p+r else 0,'predicted':pp,'gold':gg}
        return out

    model=CharTagger(cfg); model.load_state_dict(baseline_blob['state_dict']); model.to(device)
    baseline=score(model,dev); print('baseline held-out:',json.dumps(baseline,ensure_ascii=False))
    opt=torch.optim.AdamW(model.parameters(),lr=args.lr,weight_decay=.01,betas=(.9,.98))
    lossf=torch.nn.CrossEntropyLoss(ignore_index=IGNORE)
    best=baseline['micro']['f1']; best_state={k:v.detach().cpu().clone() for k,v in model.state_dict().items()}; history=[]
    for epoch in range(1,args.epochs+1):
        model.train(); losses=[]
        for ids,ys in batches(train,True):
            ids,ys=ids.to(device),ys.to(device); opt.zero_grad(set_to_none=True)
            loss=lossf(model(ids).reshape(-1,4),ys.reshape(-1)); loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(),1.0); opt.step(); losses.append(float(loss.detach()))
        metrics=score(model,dev); history.append({'epoch':epoch,'loss':sum(losses)/max(1,len(losses)),'metrics':metrics})
        print(f"epoch {epoch}: loss={history[-1]['loss']:.4f} heldout={metrics['micro']}")
        if metrics['micro']['f1'] > best:
            best=metrics['micro']['f1']; best_state={k:v.detach().cpu().clone() for k,v in model.state_dict().items()}
    model.load_state_dict(best_state); model.eval()
    args.out.mkdir(parents=True,exist_ok=True)
    meta={**baseline_blob.get('meta',{}),'fine_tune':{'seed':args.seed,'epochs':args.epochs,'learning_rate':args.lr,'training_articles':len(train_rows),'heldout_articles':len(dev_rows),'corpus_license':'CC BY-SA 4.0','corpus_source':'Cipher filtered Indic Wikipedia Kashmiri subset','base_checkpoint':'Aju360/kathe-r11-restorer r11b_dense.pt','base_checkpoint_sha256':hashlib.sha256(args.checkpoint.read_bytes()).hexdigest(),'upstream_code_commit':'6e290e922454439c0d0e8132070fa87cd355260f','baseline_heldout':baseline,'history':history,'selected_checkpoint':'best held-out micro-F1; domain-specific validation only'}}
    checkpoint=args.out/'restorer_finetuned.pt'; save_checkpoint(checkpoint,model,vocab,meta)
    (args.out/'report.json').write_text(json.dumps(meta,ensure_ascii=False,indent=2),encoding='utf-8')
    (args.out/'vocab.json').write_text(json.dumps(vocab.to_json(),ensure_ascii=False),encoding='utf-8')
    print('saved:',checkpoint)

if __name__=='__main__': main()
