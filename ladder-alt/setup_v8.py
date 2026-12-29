import os, json, tarfile, shutil, hashlib
S = "/root/.sage"
tmp = "/tmp/ladder-v8"
os.makedirs(tmp, exist_ok=True)
with tarfile.open("next-wave/bases/v8_curriculum.tgz") as tf:
    tf.extractall(tmp, filter="data")
src = os.path.join(tmp, "v8_out")
store = os.path.join(S, "cs1")
cpath = os.path.join(S, "curriculum.json")
c = json.load(open(cpath))
cs = c["cs1"]
store = cs.get("store") or store
old = os.path.join(store, "versions", cs.get("version") or open(os.path.join(store, "CURRENT")).read().strip())
dst = os.path.join(store, "versions", "v8")
shutil.copytree(src, dst, dirs_exist_ok=True)
shutil.copytree(os.path.join(old, "code"), os.path.join(dst, "code"), dirs_exist_ok=True, symlinks=True)
shutil.copytree("next-wave/code", os.path.join(dst, "code"), dirs_exist_ok=True)
h = hashlib.sha1(open(os.path.join(dst, "nodes.json"), "rb").read()).hexdigest()
if h != "e4c9f2c544ad812a966b4843a08a20a3a960a4b9":
    raise SystemExit("unexpected v8 curriculum: " + h)
cs.update(version="v8", nodes_sha1=h)
json.dump(c, open(cpath, "w"))
open(os.path.join(store, "CURRENT"), "w").write("v8")
print("offline runner loaded v8", h)
