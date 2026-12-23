"""python -m dashboard.prepare [dashboard.json]   (from the project folder, inside the CropMonitor environment)"""
import os
import sys

from .build import load_config, prepare


def main():
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    default = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "dashboard.json")
    cfg = load_config(sys.argv[1] if len(sys.argv) > 1 else default)
    m = prepare(cfg)
    bad = [c for c in m["area_check"] if not c["ok"]]
    print("totals:", m["totals"])
    print(f"data written to {cfg['data_dir']}")
    if bad:
        print("AREA CHECK FAILED:")
        for c in bad:
            print("  ", c)
        sys.exit(1)
    print(f"area check: {len(m['area_check'])} class totals match the engine's areas.csv")


if __name__ == "__main__":
    main()
