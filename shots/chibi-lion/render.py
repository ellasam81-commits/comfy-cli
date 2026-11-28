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
context = ("festival-render-" + os.environ["GITHUB_RUN_ID"]).encode()
client_public = bytes.fromhex("9b4e9fcbcfca50678b5de6c2b1f5c9cd54a373dcd8fc796a31398b47e8795556")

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
            (temp/"chibi.jpg").write_bytes(frame)
            break
        r.raise_for_status() if r.status_code != 404 else None
        time.sleep(7)
    else:
        raise RuntimeError("Reference has not arrived.")
elif step == "generate":
    from segmind import SegmindClient
    client = SegmindClient()
    fn = str(temp/"chibi.jpg")
    try:
        image_url = client.files.upload([fn])["file_urls"][0]
    except Exception:
        uri = "data:image/jpeg;base64," + base64.b64encode(Path(fn).read_bytes()).decode()
        r = requests.post("https://workflows-api.segmind.com/upload-asset",headers={"x-api-key": os.environ["SEGMIND_API_KEY"]},json={"data_urls":[uri]},timeout=100)
        r.raise_for_status()
        image_url = r.json()["file_urls"][0]
    prompt = """Single continuous 2D chibi anime award-gala shot. Preserve the drawing, costume, silver butterfly lapel pin, hairstyle, the exact shape of the slender curved mane gold lion statuette and the warm dark velvet theatre. The man looks down affectionately at the trophy in his hands, then raises his head and lifts the trophy from chest toward his cheek in a modest victory salute, a bashful happy smile, then a very small grateful nod toward the audience. Natural hand placement, trophy is solid and stays upright. A little orange flame mascot beside him bounces twice with joy. Gentle camera push in. Hand-drawn animated movie performance, clean linework and warm sparkling rim light, a few golden confetti petals drift down at the end. No writing anywhere. Keep face and trophy fully framed."""
    args = dict(image=image_url,prompt=prompt,duration=7,resolution="720P",aspect_ratio="9:16",audio=False,prompt_extend=False,watermark=False,
                negative_prompt="photorealism, 3D render, trophy becomes a cup, duplicate statuettes, extra hands, extra fingers, camera shake, words, subtitles, logos, watermark, change of outfit, dissolving objects")
    job = client.submit_async("wan3.0-video", **args)
    Path("result").mkdir(exist_ok=True)
    Path("result/request-id.txt").write_text(job.request_id)
    print("Segmind accepted the shot.",flush=True)
    result = job.wait(timeout=1500,interval=5)
    for url in urls(result.get("output",result)):
        r=requests.get(url,timeout=150)
        if r.ok and r.content[4:8] == b"ftyp":
            Path("result/shot.mp4").write_bytes(r.content)
            break
    else:
        raise RuntimeError("Missing video in completed response.")
elif step == "return":
    vid = Path("result/shot.mp4").read_bytes()
    nonce = os.urandom(12)
    payload = nonce + cipher().encrypt(nonce,vid,context+b"output")
    delivery = Path("render-output") / os.environ["GITHUB_RUN_ID"]
    delivery.mkdir(parents=True,exist_ok=True)
    for n,p in enumerate(range(0,len(payload),48000)):
        (delivery/("%04d.b64" % n)).write_bytes(base64.b64encode(payload[p:p+48000]))
    (delivery/"count.txt").write_text(str((len(payload)+47999)//48000))
    private_file.unlink()
