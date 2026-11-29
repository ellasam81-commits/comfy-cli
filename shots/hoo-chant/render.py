import base64
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import requests
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

temp = Path(os.environ["RUNNER_TEMP"])
private_file = temp / "festival-render.key"
context = ("chant-render-" + os.environ["GITHUB_RUN_ID"]).encode()
client_public = bytes.fromhex("df65d2b665a9dd82c538dc1242358e6284dd8349b257ba910b955787c84d3c2c")

def cipher():
    private = X25519PrivateKey.from_private_bytes(private_file.read_bytes())
    shared = private.exchange(X25519PublicKey.from_public_bytes(client_public))
    key = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=context).derive(shared)
    return AESGCM(key)

def urls(v):
    if isinstance(v, str) and v.startswith("https://"):
        yield v
    elif isinstance(v, dict):
        for item in v.values():
            yield from urls(item)
    elif isinstance(v, list):
        for item in v:
            yield from urls(item)

step = sys.argv[1]
if step == "open":
    k = X25519PrivateKey.generate()
    private_file.touch(mode=0o600)
    private_file.write_bytes(k.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption()))
    public = k.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    with open(os.environ["GITHUB_OUTPUT"], "a") as f:
        print("public=" + public.hex(), file=f)
    (temp / "receiver.txt").write_text("One-time animation reference receiver.")
elif step == "receive":
    url = "https://api.github.com/repos/" + os.environ["GITHUB_REPOSITORY"] + "/contents/render-input/" + os.environ["GITHUB_RUN_ID"] + ".b64"
    for i in range(100):
        r = requests.get(url, params={"ref":os.environ["GITHUB_REF_NAME"]}, headers={"Authorization":"Bearer "+os.environ["GITHUB_TOKEN"], "Accept":"application/vnd.github.raw+json"},timeout=20)
        if r.status_code == 200:
            data = base64.b64decode(r.content)
            frame = cipher().decrypt(data[:12],data[12:],context+b"input")
            scene = json.loads(frame)
            (temp/"starter.jpg").write_bytes(base64.b64decode(scene.pop("image")))
            (temp/"scene.json").write_text(json.dumps(scene))
            break
        r.raise_for_status() if r.status_code != 404 else None
        time.sleep(7)
    else:
        raise RuntimeError("Reference has not arrived.")
elif step == "generate":
    from segmind import SegmindClient
    client = SegmindClient()
    scene = json.loads((temp/"scene.json").read_text())
    output_dir = Path("result")
    output_dir.mkdir(exist_ok=True)

    def upload(path, mime):
        try:
            return client.files.upload([str(path)])["file_urls"][0]
        except Exception:
            uri = "data:" + mime + ";base64," + base64.b64encode(path.read_bytes()).decode()
            r = requests.post("https://workflows-api.segmind.com/upload-asset",headers={"x-api-key":os.environ["SEGMIND_API_KEY"]},json={"data_urls":[uri]},timeout=100)
            r.raise_for_status()
            return r.json()["file_urls"][0]

    image_url = upload(temp/"starter.jpg", "image/jpeg")
    guide_path=Path("previous-chant")/"voice.mp3"
    guide_url=upload(guide_path,"audio/mpeg")
    (output_dir/"voice.mp3").write_bytes(guide_path.read_bytes())
    args=dict(reference_images=[image_url],prompt="Use the supplied image as the complete character, prop and set reference. Match its square composition and preserve the red shoe and paper shrimp. Speech and mouth timing follow the provided audio exactly. First utterance at 0.38-0.85s, second at 1.92-2.38s, last at 3.49-4.35s. "+scene["prompt"],duration=6,resolution="720P",aspect_ratio="1:1",audio=True,prompt_extend=False,watermark=False,
              negative_prompt="extra arms, hidden mouth, lips still while speaking, off-screen narrator, gibberish, repeated line, extra speech, music over voice, another character, human figure, text or captions, zoom, changing props")
    if guide_url:
        args["audio_url"]=guide_url
    shot=client.submit_async("wan3.0-video",**args)
    (output_dir/"shot-id.txt").write_text(shot.request_id)
    print("Animation accepted.",flush=True)
    try:
        result=shot.wait(timeout=1500,interval=5)
    except Exception as e:
        detail=str(e).lower()
        if not any(t in detail for t in ("cannot be combined", "not supported", "mutually exclusive")):
            raise
        args.pop("audio_url",None)
        args.pop("reference_images",None)
        args["image"]=image_url
        job2=client.submit_async("wan3.0-video",**args)
        (output_dir/"native-id.txt").write_text(job2.request_id)
        result=job2.wait(timeout=1500,interval=5)
    for url in urls(result.get("output",result)):
        r=requests.get(url,timeout=120)
        if r.ok and r.content[4:8]==b"ftyp":
            (output_dir/"shot.mp4").write_bytes(r.content)
            break
    else:
        raise RuntimeError("Completed job did not return a video.")
