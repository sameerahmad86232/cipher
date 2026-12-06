"""Download the referenced ASR model directly from its publisher, never upload audio."""
from pathlib import Path
from urllib.request import urlretrieve
rev='24f6c4a77b80b3d551a808f2ed9a951f5a8420f1'
root=Path(__file__).resolve().parent/'model'
root.mkdir(exist_ok=True)
base=f'https://huggingface.co/Aazu34/kashmiri-asr-ctc/resolve/{rev}'
for name in ('inference.py','asr_config.json','hann_window.f32','mel_filterbank.f32','kashmiri_tokenizer_pieces.json','kashmiri_asr_ctc.int8.onnx'):
    path=root/name
    if not path.exists():
        temp=path.with_suffix(path.suffix+'.part')
        print('Downloading',name,flush=True)
        urlretrieve(f'{base}/{name}',temp)
        temp.replace(path)
(root/'revision').write_text(rev+'\n')
