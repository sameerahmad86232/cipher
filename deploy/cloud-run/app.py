import hmac, json, os, subprocess
from pathlib import Path
import numpy as np
import onnxruntime as ort
from flask import Flask, request, abort

app = Flask(__name__)
app.config['MAX_CONTENT_LENGTH'] = 3 * 1024**2
secret = os.environ['CIPHER_KEY']
if len(secret) < 32:
    raise RuntimeError('Set a strong CIPHER_KEY')
root = Path('/model')
window = np.fromfile(root/'c3.bin', '<f4')
mel = np.fromfile(root/'c4.bin', '<f4').reshape(257,80)
vocab = json.loads((root/'ks.json').read_text())
opts = ort.SessionOptions()
opts.intra_op_num_threads = 2
models = {p.stem: ort.InferenceSession(str(p), opts, providers=['CPUExecutionProvider'])
          for p in root.glob('*.onnx')}
encoder = models['encoder.ks.fp16']

def features(x):
    x[1:] -= np.float32(.97)*x[:-1]
    frames = np.lib.stride_tricks.sliding_window_view(np.pad(x,256,mode='reflect'),512)[::160]
    power = np.abs(np.fft.rfft(frames*np.pad(window,56),axis=-1))**2
    y = np.log(power.astype('f') @ mel + np.float32(2**-24))
    z = y-y.mean(0)
    z /= np.sqrt(np.maximum((z*z).sum(0)/(len(y)-1),2**-24))+1e-5
    return np.ascontiguousarray(z.T[None],dtype='f')

def joint(name,x):
    return models['joint_'+name].run(['output'],{'input':x})[0]

def decode(x):
    f = features(x)
    enc = encoder.run(['outputs'],dict(audio_signal=f,length=np.array([f.shape[-1]],np.int64)))[0]
    h = c = np.zeros((2,1,640),'f')
    last, pred, words = 256, None, []
    for frame in joint('enc',enc.transpose(0,2,1))[0]:
        for _ in range(10):
            if pred is None:
                g, nh, nc = models['rnnt_decoder'].run(['outputs','states','162'],{
                    'targets':np.array([[last]],np.int32),'target_length':np.array([1],np.int32),
                    'states.1':h,'onnx::Slice_3':c})
                pred = joint('pred',g.transpose(0,2,1))
            token = int(joint('post_net_ks',joint('pre_net',frame+pred)).argmax())
            if token == 256:
                break
            words.append(vocab[token])
            last,h,c,pred = token,nh,nc,None
    return ''.join(words).replace('▁',' ').strip()

@app.get('/health')
def health():
    return {'ready':True}

@app.post('/asr')
def transcribe():
    if not hmac.compare_digest(request.headers.get('Authorization','').encode(),('Bearer '+secret).encode()):
        abort(401)
    try:
        pcm = subprocess.run(['ffmpeg','-nostdin','-v','error','-protocol_whitelist','pipe',
            '-i','pipe:0','-t','30.1','-ar','16000','-ac','1','-f','f32le','pipe:1'],
            input=request.get_data(cache=False),stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
            timeout=20,check=True).stdout
    except subprocess.SubprocessError:
        abort(400)
    x = np.frombuffer(pcm,'<f4').copy()
    if not 1600 <= x.size <= 480000 or not np.isfinite(x).all():
        abort(400)
    return {'text':decode(x)},200,{'Cache-Control':'no-store'}
