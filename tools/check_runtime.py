"""Exercise the live HTTP voice API for every character and validate saved audio."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import json
from pathlib import Path
import urllib.request
import numpy as np
import soundfile as sf

ROOT = Path(__file__).resolve().parents[1]
BASE = 'http://127.0.0.1:7871'

def check(ident):
    prefix = f'{BASE}/c/{ident}/api'
    with urllib.request.urlopen(prefix+'/chat?wait=0',timeout=10) as response:
        chat=json.load(response)
    line=next(e['lines'][0] for e in chat['events'] if e['mode']=='talk' and e.get('lines'))
    with urllib.request.urlopen(prefix+'/voice/'+line['key'],timeout=350) as response:
        data=response.read()
    samples,rate=sf.read(io.BytesIO(data),dtype='float32')
    assert rate==48000 and samples.size and np.isfinite(samples).all() and np.any(samples), ident
    result={'character':ident,'key':line['key'],'sample_rate':rate,'seconds':round(len(samples)/rate,3),
            'peak':round(float(np.abs(samples).max()),6),'rms':round(float(np.sqrt(np.mean(samples**2))),6),
            'sha256':hashlib.sha256(data).hexdigest()}
    print(json.dumps(result),flush=True)
    return result

def main():
    ids=['claude','deepseek','gemini','gpt','grok']
    with ThreadPoolExecutor(max_workers=5) as pool:
        results=list(pool.map(check,ids))
    assert len({item['sha256'] for item in results})==len(ids)
    folder=ROOT/'validation'
    folder.mkdir(exist_ok=True)
    (folder/'runtime.json').write_text(json.dumps({'voice_http':results,'human_listening':'pending'},indent=2),encoding='utf-8')

if __name__=='__main__':
    main()
