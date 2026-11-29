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
context = ("grill-render-" + os.environ["GITHUB_RUN_ID"]).encode()
client_public = bytes.fromhex("885a0eebfe3e581f8282d6958813ff4af7c7a76e35e0ebffba0919b6091aea37")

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
    prompt = """Playful premium 3D toy animation; one continuous locked square shot. Match the reference exactly: the golden yellow three-tipped mascot with blue eyes, pink cheeks, one silver pair of tongs, two whole grilled tiger prawns, black charcoal grill, teal night background. Hero prawn is large. In one confident real grilling motion: 0-1s sizzling coals glow and two small sparks rise, the mascot glances down at the large prawn. 1-2.7s its hand uses the tongs to lift the large whole prawn a little and roll it visibly one HALF TURN over its long axis, then gently rest it on the grate to reveal caramelized grill stripes and glossy orange shell. Both tong tips grip the same prawn. A small wisp of steam rises on contact. 2.7-4.8s the mascot proudly raises the SAME prawn with the tongs toward the viewer, as if serving dinner, golden highlights gleam, whole prawn in front of chest and just below its face, eyebrows lift, eyes smile and the free hand gives one big thumbs-up! Keep the small second prawn on the grate throughout. 4.8-6s returns the hero prawn to its starting position on the grate, other hand returns to hip; confident grin. Funny satisfying grilling loop, warm orange rimlight. Clear whole animal food shape including shrimp head and fan tail; modest wisps of smoke only. Stable camera and grill, clean legible single actions. No printed text, subtitles or splash screen."""
    args = dict(image=image_url,prompt=prompt,duration=6,resolution="720P",aspect_ratio="1:1",audio=False,prompt_extend=False,watermark=False,
                negative_prompt="extra tongs, extra limbs, human hands, missing prawn, prawn multiplied, change of character, ash covering face, large flames, food burnt black, eating the prawn, words, title, large zoom, cuts, camera shake, logos")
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
