from pathlib import Path
import csv,json,os,random,sys,time
import hydra
from hydra.utils import instantiate
import torch
from lightning import seed_everything
here=Path(__file__).resolve().parent
upstream=here/'Bolbosh'
data=here/'rasa-matcha-pilot'
run=here/'long-v1'
run.mkdir(exist_ok=True)
os.environ['PROJECT_ROOT']=str(upstream)
sys.path.insert(0,str(upstream))
os.chdir(data)
from matcha.data.text_mel_datamodule import TextMelBatchCollate,TextMelDataset
seed_everything(6188)
torch.set_num_threads(4)
device=torch.device('cuda' if torch.cuda.is_available() else 'cpu')
with hydra.initialize_config_dir(config_dir=str(upstream/'configs'), version_base='1.3'):
    cfg=hydra.compose(config_name='train',overrides=['data=rasa','run_name=rasa_long_v1','test=false','model.out_size=192'])
with (data/'manifest.csv').open(encoding='utf-8-sig') as f: manifest=list(csv.DictReader(f))
files=[data/(x+'.txt') for x in ('train','validation','test')]
sets=[{l.split('|',1)[0] for l in file.read_text().splitlines()} for file in files]
assert [len(s) for s in sets]==[160,20,20] and len(set.union(*sets))==200
train,dev=[TextMelDataset(f,1,['basic_cleaners'],data_parameters=dict(cfg.data.data_statistics),seed=6188) for f in files[:2]]
model=instantiate(cfg.model).to(device)
opt=model.hparams.optimizer(params=model.parameters())
collate=TextMelBatchCollate(1)
rng=random.Random(6188)
total=400
start=time.monotonic()
step=0
history=[]
last_loss=None
def report(status):
    obj=dict(status=status,device=str(device),steps_completed=step,steps_planned=total,train_clips=len(train),dev_clips=len(dev),test_clips_excluded=20,elapsed_s=round(time.monotonic()-start,1),last_train_loss=last_loss,dev_checkpoints=history)
    tmp=run/'progress.tmp'; tmp.write_text(json.dumps(obj,indent=2)); tmp.replace(run/'progress.json')
    print(json.dumps(obj),flush=True)
def loss(dataset, ids):
    x=collate([dataset.get_datapoint(dataset.filepaths_and_text[i]) for i in ids])
    return sum(model(*(x[k].to(device) for k in ('x','x_lengths','y','y_lengths')),out_size=192)[:3])
def check():
    saved=random.getstate()
    model.eval()
    try:
        with torch.no_grad(),torch.random.fork_rng(devices=[0] if device.type=='cuda' else []):
            random.seed(42); torch.manual_seed(42)
            return sum(float(loss(dev, range(i,i+4))) for i in range(0,len(dev),4))/5
    finally:
        random.setstate(saved); model.train()
def checkpoint():
    v=check()
    assert torch.isfinite(torch.tensor(v)), 'Nonfinite dev loss'
    history.append({'step':step,'dev_loss':round(v,6)})
    ckpt={'state_dict':model.state_dict(),'optimizer':opt.state_dict(),'hyper_parameters':dict(model.hparams),'step':step,'data_split':'160 train, 20 dev, 20 test unused','dev_loss':v}
    path=run/'checkpoint.partial'
    torch.save(ckpt,path); path.replace(run/'latest.pt')
    if history[-1]['dev_loss']==min(h['dev_loss'] for h in history):
        path=run/'best.partial'
        torch.save(ckpt,path); path.replace(run/'best.pt')
try:
    if '--resume' in sys.argv:
        previous=json.loads((run/'progress.json').read_text())
        saved=torch.load(run/'latest.pt',map_location=device,weights_only=False)
        step=int(saved['step'])
        assert 0 < step < total
        model.load_state_dict(saved['state_dict'], strict=True)
        opt.load_state_dict(saved['optimizer'])
        history.extend(h for h in previous['dev_checkpoints'] if h['step'] <= step)
        if not history or history[-1]['step']!=step:
            history.append({'step':step,'dev_loss':round(float(saved['dev_loss']),6)})
        random.seed(6188+step); torch.manual_seed(6188+step)
        del saved
        print(f'Resumed model and optimizer at step {step}',flush=True)
    else:
        report('starting')
        history.append({'step':0,'dev_loss':round(check(),6)})
    report('running')
    schedule_step=0
    for epoch in range(10):
        order=list(range(len(train))); rng.shuffle(order)
        for i in range(0,len(order),4):
            schedule_step+=1
            if schedule_step <= step: continue
            opt.zero_grad(set_to_none=True)
            v=loss(train, order[i:i+4]); assert torch.isfinite(v), 'Nonfinite training loss'
            v.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 5., error_if_nonfinite=True)
            opt.step()
            step+=1; last_loss=round(float(v.detach()),6)
            if step in (1,5) or step%10==0: report('running')
            if step%10==0: checkpoint(); report('running')
    assert step==total
    report('complete')
except BaseException:
    report('failed')
    raise
