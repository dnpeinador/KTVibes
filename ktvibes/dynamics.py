"""The voice's compressor, de-esser and limiter (dynamics.c): building them, and running them outside PipeWire."""
import ctypes
import hashlib
from pathlib import Path
import shutil
import subprocess

SOURCE = Path(__file__).with_name("dynamics.c")
LABELS = ("compressor", "deesser", "limiter")

def build(folder: Path) -> Path | None:
    """Compile the plugins into `folder`; None without a C compiler, and the voice then goes without them."""
    compiler = next(filter(None, map(shutil.which, ("cc", "gcc", "clang"))), None)
    if compiler is None:
        return None
    digest = hashlib.sha256(SOURCE.read_bytes()).hexdigest()[:12]
    out = Path(folder, f"ktvibes-dynamics-{digest}.so")
    if not out.exists():
        try:
            subprocess.run([compiler, "-O2", "-shared", "-fPIC", "-o", str(out), str(SOURCE), "-lm"],
                           check=True, capture_output=True, timeout=120)
        except (OSError, subprocess.SubprocessError):
            return None
    return out

class _Descriptor(ctypes.Structure):
    _fields_ = [("id", ctypes.c_ulong), ("label", ctypes.c_char_p), ("properties", ctypes.c_int), ("name", ctypes.c_char_p),
                ("maker", ctypes.c_char_p), ("copyright", ctypes.c_char_p), ("port_count", ctypes.c_ulong),
                ("ports", ctypes.POINTER(ctypes.c_int)), ("port_names", ctypes.POINTER(ctypes.c_char_p)), ("hints", ctypes.c_void_p),
                ("data", ctypes.c_void_p),
                ("instantiate", ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong)),
                ("connect_port", ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p)),
                ("activate", ctypes.CFUNCTYPE(None, ctypes.c_void_p)), ("run", ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_ulong)),
                ("run_adding", ctypes.c_void_p), ("set_run_adding_gain", ctypes.c_void_p), ("deactivate", ctypes.c_void_p),
                ("cleanup", ctypes.CFUNCTYPE(None, ctypes.c_void_p))]

class Plugin:
    """One plugin run the way PipeWire runs it, block by block: for tests and the benchmark."""
    def __init__(self, library: Path, label: str, controls: dict, rate=48000):
        import numpy as np
        lib = ctypes.CDLL(str(library))
        lib.ladspa_descriptor.restype = ctypes.POINTER(_Descriptor)
        self.d = next(lib.ladspa_descriptor(i).contents for i in range(len(LABELS)) if lib.ladspa_descriptor(i).contents.label.decode() == label)
        self.lib, self.np = lib, np
        self.names = [self.d.port_names[i].decode() for i in range(self.d.port_count)]
        self.kinds = [self.d.ports[i] for i in range(self.d.port_count)]
        self.controls = {n: np.zeros(1, "float32") for n, k in zip(self.names, self.kinds) if k & 4}
        for name, value in controls.items():
            self.controls[name][0] = value
        self.handle = self.d.instantiate(ctypes.addressof(self.d), rate)
        for i, name in enumerate(self.names):
            if name in self.controls:
                self.d.connect_port(self.handle, i, self.controls[name].ctypes.data)
        self.d.activate(self.handle)
        self.most = 0.0

    def __del__(self):
        if getattr(self, "handle", None):
            self.d.cleanup(self.handle)

    def __call__(self, *channels, block=128):
        """Process whole signals in PipeWire-sized blocks (float32); returns the output channels."""
        np = self.np
        ins = [np.ascontiguousarray(c, "float32") for c in channels]
        outs = [np.zeros_like(ins[0]) for _ in ins]
        audio = [i for i, k in enumerate(self.kinds) if k & 8]
        sources, sinks = [i for i in audio if self.kinds[i] & 1], [i for i in audio if self.kinds[i] & 2]
        for start in range(0, len(ins[0]), block):
            n = min(block, len(ins[0]) - start)
            for port, signal in [*zip(sources, ins), *zip(sinks, outs)]:
                self.d.connect_port(self.handle, port, signal[start:].ctypes.data)
            self.d.run(self.handle, n)
            self.most = max(self.most, float(self.controls["Reduction"][0]))
        return outs[0] if len(outs) == 1 else outs
