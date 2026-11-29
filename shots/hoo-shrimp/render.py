import base64
import json
import os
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
context = ("shrimp-render-" + os.environ["GITHUB_RUN_ID"]).encode()
client_public = bytes.fromhex("3e26f90e6763d6e5a5628e1e635a843d4d310b23db0fa1ed4081dcba7454ee69")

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
            (temp/"starter.jpg").write_bytes(frame)
            break
        r.raise_for_status() if r.status_code != 404 else None
        time.sleep(7)
    else:
        raise RuntimeError("Reference has not arrived.")
elif step == "generate":
    from segmind import SegmindClient
    client = SegmindClient()
    fn = str(temp/"starter.jpg")
    try:
        image_url = client.files.upload([fn])["file_urls"][0]
    except Exception:
        uri = "data:image/jpeg;base64," + base64.b64encode(Path(fn).read_bytes()).decode()
        r = requests.post("https://workflows-api.segmind.com/upload-asset",headers={"x-api-key": os.environ["SEGMIND_API_KEY"]},json={"data_urls":[uri]},timeout=100)
        r.raise_for_status()
        image_url = r.json()["file_urls"][0]
    prompt = """A six second seamless looping animated 3D vinyl toy reaction GIF, one continuous static straight-on shot at the table, faithfully matching this starting frame. Only one yellow mascot with three flame tips, two big blue eyes, eyelashes and rosy cheeks, no clothing. Maintain its exact reference identity and the two hands. 0-1s: its eyebrows scowl, cheeks puff in funny indignation, eyes focus on the prawn pinched between BOTH hands. 1-2.4s: it tugs its hands apart horizontally and visibly PULLS the orange trailing shell and tail OFF the cooked prawn. Show the separate orange EMPTY tail shell in the hand at screen left, and a distinct plump C-shaped cream-and-pink PEELED SHRIMP in its hand at screen right. A satisfying quick spring apart, short readable pause. 2.4-4.0s: screen-left hand drops the empty orange shell onto the left side of the dish while the screen-right hand raises ONLY the peeled white shrimp to its open little mouth and pops the shrimp fully INSIDE in one bite. That hand comes away EMPTY, mouth closes. 4.0-5.1s: two clear squashy chews with alternating cheek puffs, eyelids relax into a smug pleased smile. 5.1-6s: reaches to plate for a fresh orange shrimp, shoots it a comically grumpy look, returning to the starting grip. All movements are expressive and smoothly eased. Locked camera, same simple teal background, same red table and white dish, animation studio comedy timing. Keep the mouth, hands, removed shell and food visible. No letters or subtitles."""
    args = dict(image=image_url,prompt=prompt,duration=6,resolution="720P",aspect_ratio="1:1",audio=False,prompt_extend=False,watermark=False,
                negative_prompt="extra arms, human hands, eating the orange shell, shrimp stuck on lips after chewing, missing mouth, more than one character, text, cuts, camera shake, zoom, written words, watermark, logos")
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
