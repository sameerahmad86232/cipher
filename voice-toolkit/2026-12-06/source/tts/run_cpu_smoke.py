from pathlib import Path
import csv, hashlib, json, math, os, random, sys, unicodedata
import hydra
from hydra.utils import instantiate
import torch
from lightning import seed_everything
here=Path(__file__).resolve().parent
upstream=here/'Bolbosh'
data=here/'rasa-matcha-pilot'
sys.path.insert(0,str(upstream))
os.environ['PROJECT_ROOT']=str(upstream)
os.chdir(data)
from matcha.data.text_mel_datamodule import TextMelBatchCollate,TextMelDataset
from matcha.text import text_to_sequence
from matcha.text.symbols import symbols
seed_everything(6188)
torch.set_num_threads(4)
# Keep documented Rasa mel settings and vocabulary; test examples are never loaded for fitting.
with hydra.initialize_config_dir(config_dir=str(upstream/'configs'), version_base='1.3'):
 cfg=hydra.compose(config_name='train',overrides=['data=rasa','run_name=rasa_cpu_smoke','test=false','model.out_size=128'])
with (data/'manifest.csv').open(encoding='utf-8-sig') as f: manifest=list(csv.DictReader(f))
sym=set(symbols)
audit={}
for r in manifest:
 ids,clean=text_to_sequence(r['training_text'], ['basic_cleaners'])
 omitted=[c for c in clean if c not in sym]
 audit[r['id']]={'n_tokens':len(ids),'unsupported_chars':sorted(set(omitted))}
 assert ids,r['id']
(data/'symbol-audit.json').write_text(json.dumps(audit,ensure_ascii=False,indent=2))
ds=TextMelDataset(data/'train.txt',1,['basic_cleaners'],data_parameters=dict(cfg.data.data_statistics),seed=6188)
dv=TextMelDataset(data/'validation.txt',1,['basic_cleaners'],data_parameters=dict(cfg.data.data_statistics),seed=6189)
model=instantiate(cfg.model)
opt=model.hparams.optimizer(params=model.parameters())
def forward(d,i):
 batch=TextMelBatchCollate(1)([d.get_datapoint(d.filepaths_and_text[i])])
 return model(batch['x'],batch['x_lengths'],batch['y'],batch['y_lengths'],out_size=128)
def measure():
 model.eval()
 with torch.no_grad():
  return sum(float(sum(forward(dv,i)[:3])) for i in range(3))/3
before=measure(); losses=[]
model.train()
for i in range(4):
 opt.zero_grad(set_to_none=True)
 v=sum(forward(ds,i)[:3]); assert torch.isfinite(v); v.backward()
 torch.nn.utils.clip_grad_norm_(model.parameters(),5.)
 opt.step(); losses.append(float(v.detach()))
 print('CPU scratch smoke step',i+1,'loss',losses[-1],flush=True)
after=measure()
report=dict(test_used=False,train_total=len(ds),validation_total=len(dv),smoke_optimizer_steps=len(losses),
   train_losses=losses,validation_smoke_loss_before=before,validation_smoke_loss_after=after,
   status='CPU smoke only; not intelligibility or a production checkpoint')
(data/'smoke.json').write_text(json.dumps(report,indent=2))
torch.save({'state_dict':model.state_dict(),'hyper_parameters':dict(model.hparams)},data/'smoke-only.pt')
print(json.dumps(report),flush=True)
