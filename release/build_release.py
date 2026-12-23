"""Assemble release/CropMonitor_v0.2: plugin zip (with wheel and admin boundaries), wheel, example config, styles, guides if present.
Never includes db/agricontract_monitor.gpkg (contracts, sensitive)."""
import os, shutil, subprocess, zipfile, re, sys
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
plug = os.path.join(root, "qgis_plugin", "cropmonitor_qgis")
out = os.path.join(root, "release", "CropMonitor_v0.2")
os.makedirs(out, exist_ok=True)
meta = open(os.path.join(plug, "metadata.txt"), encoding="utf-8").read()
ver = re.search(r"^version=(.+)$", meta, re.M).group(1).strip()
# wheel: always built from src here, so the engine inside the plugin can never be older than the code (0.8.11 to 0.8.13 shipped an old one)
wheels = os.path.join(root, "release", "wheels")
subprocess.run([sys.executable, "-m", "pip", "wheel", root, "--no-deps", "-q", "-w", wheels], check=True)
new = "cropmonitor-" + re.search(r'^version = "(.+)"$', open(os.path.join(root, "pyproject.toml"), encoding="utf-8").read(), re.M).group(1) + "-py3-none-any.whl"
for d in (wheels, os.path.join(plug, "wheels")):
    for f in os.listdir(d) if os.path.isdir(d) else []:
        if f.endswith(".whl") and f != new:          # kept, only moved out of the way
            os.makedirs(os.path.join(root, "release", "wheels_old"), exist_ok=True)
            os.replace(os.path.join(d, f), os.path.join(root, "release", "wheels_old", f))
with zipfile.ZipFile(os.path.join(wheels, new)) as z:     # the build folder of pip can hold stale files: compare what is inside with src
    stale = [n for n in z.namelist() if n.startswith("cropmonitor/") and n.endswith(".py")
             and z.read(n).replace(b"\r\n", b"\n") != open(os.path.join(root, "src", n), "rb").read().replace(b"\r\n", b"\n")]
if stale:
    sys.exit(f"the wheel differs from src, nothing built: {stale}")
wh = sorted(f for f in os.listdir(os.path.join(root, "release", "wheels")) if f.endswith(".whl"))
os.makedirs(os.path.join(plug, "wheels"), exist_ok=True)
for f in os.listdir(os.path.join(plug, "wheels")):
    if f.endswith(".whl") and f != wh[-1]:
        print("NOTE: old wheel in plugin, remove by hand:", f)
shutil.copy2(os.path.join(root, "release", "wheels", wh[-1]), os.path.join(plug, "wheels", wh[-1]))
zp = os.path.join(out, f"cropmonitor_qgis_{ver}.zip")
with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as z:
    for d, _, fs in os.walk(plug):
        if "__pycache__" in d:
            continue
        for f in fs:
            full = os.path.join(d, f)
            z.write(full, os.path.join("cropmonitor_qgis", os.path.relpath(full, plug)))
    # the web dashboard travels inside the plugin (code and its local page only: no tests, no data)
    dash = os.path.join(root, "dashboard")
    for d, dirs, fs in os.walk(dash):
        dirs[:] = [x for x in dirs if x not in ("__pycache__", "tests")]
        for f in fs:
            if not f.endswith((".md", ".pyc")):
                full = os.path.join(d, f)
                z.write(full, os.path.join("cropmonitor_qgis", "dashboard_app", "dashboard", os.path.relpath(full, dash)))
shutil.copy2(os.path.join(root, "release", "wheels", wh[-1]), os.path.join(out, wh[-1]))
shutil.copy2(os.path.join(root, "Anbar_admin.gpkg"), os.path.join(out, "Anbar_admin_boundaries.gpkg"))
print("built", zp, os.path.getsize(zp) // 1024, "KB")
