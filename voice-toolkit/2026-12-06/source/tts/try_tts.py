from pathlib import Path
import csv,json,os,sys,wave
import hydra
from hydra.utils import instantiate
import torch
here=Path(__file__).resolve().parent
upstream=here/'Bolbosh'
data=here/'rasa-matcha-pilot'
run=here/'long-v1'
os.environ['PROJECT_ROOT']=str(upstream)
sys.path.insert(0,str(upstream))
from matcha.hifigan.config import v1
from matcha.hifigan.env import AttrDict
from matcha.hifigan.models import Generator
from matcha.text import text_to_sequence
from matcha.utils.utils import intersperse
torch.set_num_threads(3)
torch.manual_seed(4810)
assert json.loads((run/'progress.json').read_text())['status']=='complete'
with hydra.initialize_config_dir(config_dir=str(upstream/'configs'),version_base='1.3'):
    cfg=hydra.compose(config_name='train',overrides=['data=rasa','run_name=rasa_long_v1','test=false','model.out_size=192'])
model=instantiate(cfg.model).eval()
check=torch.load(run/'latest.pt',map_location='cpu',weights_only=False)
model.load_state_dict(check['state_dict'],strict=True)
vocoder=Generator(AttrDict(v1)).eval()
vocoder.load_state_dict(torch.load(run/'hifigan.pt',map_location='cpu',weights_only=True)['generator'])
vocoder.remove_weight_norm()
ids=['KAS_F_CONV_00108','KAS_F_CONV_00420','KAS_F_WIKI_00148']
rows={Path(line.split('|',1)[0]).stem:line.split('|',1)[1] for line in (data/'test.txt').read_text().splitlines()}
before_train={line.split('|',1)[1] for fname in ['train.txt','validation.txt'] for line in (data/fname).read_text().splitlines()}
review=[]
with torch.inference_mode():
    for id in ids:
        sentence=rows[id]
        assert sentence not in before_train
        seq,_=text_to_sequence(sentence,['basic_cleaners'])
        x=torch.tensor([intersperse(seq,0)],dtype=torch.long)
        mel=model.synthesise(x,torch.tensor([x.size(1)]),n_timesteps=12,temperature=0.667)['mel']
        assert torch.isfinite(mel).all()
        y=vocoder(mel).squeeze()
        assert y.dim()==1 and torch.isfinite(y).all() and y.numel()>4096
        metrics=dict(id=id,text=sentence,seconds=round(y.numel()/22050,2),rms=float(y.square().mean().sqrt()),peak=float(y.abs().max()),reference=str(data/'wavs'/f'{id}.wav'))
        with wave.open(str(run/f'{id}-generated.wav'),'wb') as f:
            f.setparams((1,2,22050,0,'NONE','not compressed'))
            f.writeframes((y.clamp(-1,1)*32767).to(torch.int16).numpy().astype('<i2').tobytes())
        review.append(metrics)
print(json.dumps(dict(checkpoint_step=check['step'],held_out_outputs=review),ensure_ascii=False,indent=2),flush=True)
