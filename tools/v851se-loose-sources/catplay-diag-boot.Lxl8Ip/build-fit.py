"""Build this diagnostics FIT using the verified L3b builder and toolchain."""
import importlib.util
from pathlib import Path
import shutil
import sys

source = Path(sys.argv[1]).resolve()
dest = Path(__file__).resolve().parent
out = dest / "out"
out.mkdir(exist_ok=True)
shutil.copyfile(source / "out/busybox", out / "busybox")
shutil.copyfile(source / "l3b_init.c", dest / "l3b_init.c")
sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location("l3b_diag_pack", source / "build_l3b_fit.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
module.SCRATCH = dest
report = module.build(out)
print(f"{report['fit_bytes']} bytes, SHA-256 {report['fit_sha256']}")
