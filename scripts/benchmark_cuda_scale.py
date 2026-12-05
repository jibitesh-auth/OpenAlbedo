"""
OpenAlbedo CUDA / Parallel Physics Planetary-Scale Benchmark.

Measures CRIMS, Cook-Torrance BRDF, and 3D Canyon Ray Tracing throughput
across 1,000, 10,000, and 100,000 buildings.

Usage:
    python scripts/benchmark_cuda_scale.py
"""

from __future__ import annotations

import numpy as np
from openalbedo.cuda import get_cuda_accelerator


def run_benchmark() -> None:
    acc = get_cuda_accelerator()
    telemetry = acc.get_telemetry()
    print("=== OpenAlbedo Hardware Telemetry ===")
    for k, v in telemetry.to_dict().items():
        print(f"  {k}: {v}")

    # Warmup JIT / CUDA context
    _ = acc.batch_crims(
        np.array([0.2]), np.array([50.0]), np.array([0.85]),
        np.array([40.0]), np.array([3.0]), np.array([3.0]),
    )
    _ = acc.batch_canyon_bounces(np.array([0.5]), np.array([0.2]), np.array([0.3]))
    _ = acc.batch_cook_torrance(
        np.array([0.8]), np.array([0.15]), np.array([0.65]),
        np.array([0.9]), np.array([0.9]), np.array([0.99]), np.array([0.99]),
    )

    _ = acc.batch_crims_24h_transient(np.array([0.2]), np.array([3.2]))

    print("\n=== Planetary-Scale Physics Throughput ===")
    for n in (1_000, 10_000, 100_000):
        alb = np.full(n, 0.20)
        u_mat = np.full(n, 50.0)
        svf = np.full(n, 0.85)
        roof = np.full(n, 40.0)
        h = np.full(n, 3.0)
        ach = np.full(n, 3.0)

        r_crims = acc.batch_crims(alb, u_mat, svf, roof, h, ach)
        r_24h = acc.batch_crims_24h_transient(alb, u_mat)
        r_canyon = acc.batch_canyon_bounces(svf, alb, np.full(n, 0.25))
        r_glint = acc.batch_cook_torrance(
            np.full(n, 0.75), np.full(n, 0.15), np.full(n, 0.65),
            np.full(n, 0.92), np.full(n, 0.95), np.full(n, 0.98), np.full(n, 0.98),
        )
        print(
            f"  N={n:>7,}: CRIMS={r_crims['elapsed_ms']:>6.2f} ms | "
            f"24hRC={r_24h['elapsed_ms']:>6.2f} ms | "
            f"Canyon={r_canyon['elapsed_ms']:>6.2f} ms | "
            f"Glint={r_glint['elapsed_ms']:>6.2f} ms [{r_crims['backend']}]"
        )


if __name__ == "__main__":
    run_benchmark()
