from pathlib import Path
import csv,json,os,sys,wave
import hydra
from hydra.utils import instantiate
import torch
here=Path(__file__).resolve().parent
upstream=here/'Bolbosh'
data=here/'rasa-matcha-pilot'
run=here/'pretrained'
os.environ['PROJECT_ROOT']=str(upstream)
sys.path.insert(0,str(upstream))
from matcha.hifigan.config import v1
from matcha.hifigan.env import AttrDict
from matcha.hifigan.models import Generator
from matcha.text import text_to_sequence
from matcha.utils.utils import intersperse
torch.set_num_threads(3)
torch.manual_seed(4810)
from matcha.models.matcha_tts import MatchaTTS
model=MatchaTTS.load_from_checkpoint(run/'model.ckpt',map_location='cpu').eval()
assert model.n_spks>423
vocoder=Generator(AttrDict(v1)).eval()
vocoder.load_state_dict(torch.load(run/'hifigan.pt',map_location='cpu',weights_only=True)['generator'])
vocoder.remove_weight_norm()
ids=['sun-shining']
rows={'sun-shining':'آفتاب چُھ چمکان۔'}
before_train=set()
review=[]
with torch.inference_mode():
    for id in ids:
        sentence=rows[id]
        assert sentence not in before_train
        seq,_=text_to_sequence(sentence.replace('۔','').strip(),['basic_cleaners'])
        x=torch.tensor([intersperse(seq,0)],dtype=torch.long)
        mel=model.synthesise(x,torch.tensor([x.size(1)]),n_timesteps=50,temperature=0.667,spks=torch.tensor([423]))['mel']
        assert torch.isfinite(mel).all()
        y=vocoder(mel).squeeze()
        assert y.dim()==1 and torch.isfinite(y).all() and y.numel()>4096
        metrics=dict(id=id,text=sentence,seconds=round(y.numel()/22050,2),rms=float(y.square().mean().sqrt()),peak=float(y.abs().max()),reference=str(data/'wavs'/f'{id}.wav'))
        with wave.open(str(run/f'{id}-generated.wav'),'wb') as f:
            f.setparams((1,2,22050,0,'NONE','not compressed'))
            f.writeframes((y.clamp(-1,1)*32767).to(torch.int16).numpy().astype('<i2').tobytes())
        review.append(metrics)
print(json.dumps(dict(speaker=423,held_out_outputs=review),ensure_ascii=False,indent=2),flush=True)
