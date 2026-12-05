"""
Build helper for compiling OpenAlbedo's CUDA C++ kernels (crims_kernels.cu).

Usage:
    python -m openalbedo.cuda.build_cuda
"""

import platform
import shutil
import subprocess
from pathlib import Path


def build_cuda_library() -> Path | None:
    """Compile crims_kernels.cu to a platform shared library if nvcc is available."""
    nvcc = shutil.which("nvcc")
    if not nvcc:
        print("nvcc not found in PATH; OpenAlbedo will use Numba/PyTorch/NumPy fallback.")
        return None

    cuda_dir = Path(__file__).resolve().parent
    src = cuda_dir / "crims_kernels.cu"
    is_win = platform.system().lower() == "windows"
    out = cuda_dir / ("crims_cuda.dll" if is_win else "libcrims_cuda.so")

    cmd = [nvcc, "-O3", "--use_fast_math", "-shared"]
    if not is_win:
        cmd.extend(["-Xcompiler", "-fPIC"])
    cmd.extend([str(src), "-o", str(out)])

    print(f"Compiling CUDA kernels: {' '.join(cmd)}")
    subprocess.run(cmd, check=True)
    print(f"Built CUDA library: {out}")
    return out


if __name__ == "__main__":
    build_cuda_library()
