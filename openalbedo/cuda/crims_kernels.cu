/*
 * OpenAlbedo CUDA C++ Physics Kernels (crims_kernels.cu)
 *
 * Massively parallel NVIDIA GPU implementation of:
 *   1. CRIMS (Coupled Rooftop-to-Indoor Microclimate Simulator) batch thermodynamics
 *   2. Cook-Torrance Microfacet Specular BRDF glint inversion
 *   3. 3D Urban Street Canyon multi-bounce radiative ray tracing
 *
 * Designed for planetary-scale urban heat digital twins (100k - 10M+ buildings)
 * and NVIDIA Earth-2 / Omniverse real-time streaming.
 *
 * Compile to shared library:
 *   Linux:   nvcc -O3 --use_fast_math -shared -Xcompiler -fPIC crims_kernels.cu -o libcrims_cuda.so
 *   Windows: nvcc -O3 --use_fast_math -shared crims_kernels.cu -o crims_cuda.dll
 */

#include <cuda_runtime.h>
#include <math.h>

#ifdef _WIN32
#define EXPORT_API __declspec(dllexport)
#else
#define EXPORT_API
#endif

__device__ __forceinline__ double dev_clamp(double x, double lo, double hi) {
    return fmin(hi, fmax(lo, x));
}

__device__ __forceinline__ double dev_arden_buck_esat(double t_c) {
    double denom = 257.14 + t_c;
    if (fabs(denom) < 1e-4) {
        denom = (denom >= 0.0) ? 1e-4 : -1e-4;
    }
    double exponent = (18.678 - (t_c / 234.5)) * (t_c / denom);
    return 0.61121 * exp(dev_clamp(exponent, -50.0, 50.0));
}

__device__ __forceinline__ double dev_stull_wet_bulb(double t_c, double rh_pct) {
    double rh = dev_clamp(rh_pct, 0.0, 100.0);
    double term1 = t_c * atan(0.151977 * sqrt(rh + 8.313659));
    double term2 = atan(t_c + rh);
    double term3 = -atan(rh - 1.676331);
    double term4 = 0.00391838 * pow(rh, 1.5) * atan(0.023101 * rh);
    double twb = term1 + term2 + term3 + term4 - 4.686035;
    return fmin(t_c, twb);
}

// Exact psychrometric wet-bulb (ASHRAE Fundamentals 2017 ch. 1 eq. 33), sea level.
// Safeguarded Newton from the Stull estimate, bracketed in [-60 C, T]; same algorithm
// as openalbedo.core.crims.calc_psychrometric_wet_bulb. Stull alone reads 0.5-1.2 C high
// above 50 C dry-bulb, which is where indoor air under hot roofs sits.
__device__ __forceinline__ double dev_wb_residual(double tw, double t_c, double w) {
    const double p = 101.325;
    double es_w = dev_arden_buck_esat(tw);
    double ws = 0.621945 * es_w / fmax(1e-6, p - es_w);
    return ((2501.0 - 2.326 * tw) * ws - 1.006 * (t_c - tw)) / (2501.0 + 1.86 * t_c - 4.186 * tw) - w;
}

__device__ double dev_wet_bulb(double t_c, double rh_pct) {
    const double p = 101.325;
    double rh = dev_clamp(rh_pct, 0.0, 100.0);
    if (rh >= 100.0) return t_c;
    double e = (rh / 100.0) * dev_arden_buck_esat(t_c);
    if (e >= p) return t_c;
    double w = 0.621945 * e / (p - e);
    double lo = -60.0, hi = t_c;
    double tw = dev_clamp(dev_stull_wet_bulb(t_c, fmax(1.0, rh)), lo, hi);
    for (int it = 0; it < 40; ++it) {
        double f = dev_wb_residual(tw, t_c, w);
        if (f > 0.0) hi = tw; else lo = tw;
        double d = (dev_wb_residual(tw + 1e-4, t_c, w) - f) / 1e-4;
        double nxt = (d > 0.0) ? (tw - f / d) : 0.5 * (lo + hi);
        if (!(nxt >= lo && nxt <= hi)) nxt = 0.5 * (lo + hi);
        if (fabs(nxt - tw) < 1e-9) { tw = nxt; break; }
        tw = nxt;
    }
    return fmin(t_c, tw);
}

__global__ void crims_batch_kernel(
    int n,
    const double* __restrict__ albedo,
    const double* __restrict__ u_mat,
    const double* __restrict__ svf,
    const double* __restrict__ a_roof,
    const double* __restrict__ height,
    const double* __restrict__ ach,
    double t_amb,
    double rh_amb,
    double i_solar,
    double cos_theta_z,
    double* __restrict__ out_pi_ms,
    double* __restrict__ out_t_in,
    double* __restrict__ out_rh_in,
    double* __restrict__ out_t_wb_in,
    double* __restrict__ out_delta_t_wb_in
) {
    int idx = blockIdx.x * blockDim.x + threadIdx.x;
    if (idx >= n) return;

    double alb = dev_clamp(albedo[idx], 0.0, 1.0);
    double umat = fmax(0.01, u_mat[idx]);
    double s = dev_clamp(svf[idx], 0.0, 1.0);
    double roof = fmax(1.0, a_roof[idx]);
    double h = fmax(2.0, height[idx]);
    double air_ach = fmax(0.0, ach[idx]);

    // 1. Exterior & Assembly Conductance
    double h_eff_ext = 10.5 + s * 5.2;
    double r_total = (1.0 / h_eff_ext) + (1.0 / umat) + (1.0 / 8.29);
    double u_assembly = (r_total > 0.0) ? (1.0 / r_total) : 0.0;

    // 2. Envelope & Ventilation Loss (standardized wall/floor coupling)
    double a_wall = 4.0 * sqrt(roof) * h;
    double g_env = (a_wall * 2.4 + roof * 1.2) / roof;
    double g_vent = h * (air_ach / 3600.0) * 1200.0;
    double g_loss = g_env + g_vent;

    // 3. Mishra-Singh Similitude Admittance (Pi_MS)
    double denom = g_loss + u_assembly;
    double pi_ms = (denom > 0.0) ? dev_clamp(u_assembly / denom, 0.0, 1.0) : 0.0;

    // 4. Indoor Dry-Bulb Temperature
    double q_abs = (1.0 - alb) * fmax(0.0, i_solar) * dev_clamp(cos_theta_z, 0.0, 1.0);
    double delta_t_solar = q_abs / h_eff_ext;
    double t_in = t_amb + pi_ms * delta_t_solar;

    // 5. Psychrometric Vapor Equilibrium & Exact Wet-Bulb
    double safe_rh_amb = dev_clamp(rh_amb, 1.0, 100.0);
    double e_sat_amb = dev_arden_buck_esat(t_amb);
    double e_sat_in = dev_arden_buck_esat(t_in);
    double rh_in = (e_sat_in > 0.0) ? dev_clamp(safe_rh_amb * (e_sat_amb / e_sat_in), 1.0, 100.0) : safe_rh_amb;

    double t_wb_amb = dev_wet_bulb(t_amb, safe_rh_amb);
    double t_wb_in = dev_wet_bulb(t_in, rh_in);

    out_pi_ms[idx] = pi_ms;
    out_t_in[idx] = t_in;
    out_rh_in[idx] = rh_in;
    out_t_wb_in[idx] = t_wb_in;
    out_delta_t_wb_in[idx] = t_wb_in - t_wb_amb;
}

__global__ void cook_torrance_batch_kernel(
    int n,
    const double* __restrict__ alpha_base,
    const double* __restrict__ roughness_m,
    const double* __restrict__ ks,
    const double* __restrict__ n_dot_l,
    const double* __restrict__ n_dot_v,
    const double* __restrict__ n_dot_h,
    const double* __restrict__ v_dot_h,
    double refractive_n,
    double threshold,
    double min_albedo,
    double* __restrict__ out_alpha_surface,
    double* __restrict__ out_i_spec
) {
    int idx = blockIdx.x * blockDim.x + threadIdx.x;
    if (idx >= n) return;

    double base = dev_clamp(alpha_base[idx], 0.0, 1.0);
    double m = fmax(1e-3, roughness_m[idx]);
    double k_s = dev_clamp(ks[idx], 0.0, 1.0);
    double ndl = n_dot_l[idx];
    double ndv = n_dot_v[idx];

    if (ndl <= 1e-6 || ndv <= 1e-6) {
        out_i_spec[idx] = 0.0;
        out_alpha_surface[idx] = base;
        return;
    }

    double cos_a = dev_clamp(n_dot_h[idx], 1e-6, 1.0);
    double vdh = dev_clamp(v_dot_h[idx], 1e-6, 1.0);
    double sin_a = sqrt(fmax(0.0, 1.0 - cos_a * cos_a));
    double tan_a = sin_a / cos_a;
    double m_sq = m * m;
    double d_exp = -(tan_a * tan_a) / m_sq;
    double denom_d = 3.141592653589793 * m_sq * (cos_a * cos_a * cos_a * cos_a);
    double d_val = (denom_d <= 1e-12 || d_exp < -700.0) ? 0.0 : (exp(d_exp) / denom_d);

    double f0 = pow((refractive_n - 1.0) / (refractive_n + 1.0), 2.0);
    double f_val = f0 + (1.0 - f0) * pow(1.0 - vdh, 5.0);

    double g1 = (2.0 * cos_a * ndv) / vdh;
    double g2 = (2.0 * cos_a * ndl) / vdh;
    double g_val = fmin(1.0, fmin(fmax(0.0, g1), fmax(0.0, g2)));

    double f_spec = (d_val * f_val * g_val) / (4.0 * ndl * ndv);
    double i_spec = k_s * f_spec * ndl;

    out_i_spec[idx] = i_spec;
    out_alpha_surface[idx] = (i_spec > threshold) ? fmax(min_albedo, base - i_spec) : base;
}

__global__ void canyon_bounces_batch_kernel(
    int n,
    const double* __restrict__ svf,
    const double* __restrict__ roof_albedo,
    const double* __restrict__ wall_albedo,
    double i_solar,
    int max_bounces,
    double* __restrict__ out_escaped,
    double* __restrict__ out_trapped
) {
    int idx = blockIdx.x * blockDim.x + threadIdx.x;
    if (idx >= n) return;

    double s = dev_clamp(svf[idx], 0.0, 1.0);
    double r_alb = dev_clamp(roof_albedo[idx], 0.0, 1.0);
    double w_alb = dev_clamp(wall_albedo[idx], 0.0, 1.0);
    double solar = fmax(0.0, i_solar);

    double q_escaped = solar * r_alb;
    double current_flux = solar * (1.0 - s) * w_alb;

    int bounces = max(1, max_bounces);
    for (int b = 0; b < bounces; ++b) {
        q_escaped += current_flux * w_alb * s;
        current_flux = current_flux * w_alb * (1.0 - s);
    }

    out_escaped[idx] = q_escaped;
    out_trapped[idx] = current_flux;
}

extern "C" {

EXPORT_API int launch_crims_batch(
    int n,
    const double* h_albedo,
    const double* h_u_mat,
    const double* h_svf,
    const double* h_a_roof,
    const double* h_height,
    const double* h_ach,
    double t_amb,
    double rh_amb,
    double i_solar,
    double cos_theta_z,
    double* h_out_pi_ms,
    double* h_out_t_in,
    double* h_out_rh_in,
    double* h_out_t_wb_in,
    double* h_out_delta_t_wb_in
) {
    if (n <= 0) return 0;
    size_t bytes = (size_t)n * sizeof(double);

    double *d_alb = nullptr, *d_u = nullptr, *d_svf = nullptr, *d_roof = nullptr, *d_h = nullptr, *d_ach = nullptr;
    double *d_pi = nullptr, *d_tin = nullptr, *d_rh = nullptr, *d_twb = nullptr, *d_dtwb = nullptr;

    if (cudaMalloc(&d_alb, bytes) != cudaSuccess ||
        cudaMalloc(&d_u, bytes) != cudaSuccess ||
        cudaMalloc(&d_svf, bytes) != cudaSuccess ||
        cudaMalloc(&d_roof, bytes) != cudaSuccess ||
        cudaMalloc(&d_h, bytes) != cudaSuccess ||
        cudaMalloc(&d_ach, bytes) != cudaSuccess ||
        cudaMalloc(&d_pi, bytes) != cudaSuccess ||
        cudaMalloc(&d_tin, bytes) != cudaSuccess ||
        cudaMalloc(&d_rh, bytes) != cudaSuccess ||
        cudaMalloc(&d_twb, bytes) != cudaSuccess ||
        cudaMalloc(&d_dtwb, bytes) != cudaSuccess) {
        cudaFree(d_alb); cudaFree(d_u); cudaFree(d_svf); cudaFree(d_roof); cudaFree(d_h); cudaFree(d_ach);
        cudaFree(d_pi); cudaFree(d_tin); cudaFree(d_rh); cudaFree(d_twb); cudaFree(d_dtwb);
        return -1;
    }

    if (cudaMemcpy(d_alb, h_albedo, bytes, cudaMemcpyHostToDevice) != cudaSuccess ||
        cudaMemcpy(d_u, h_u_mat, bytes, cudaMemcpyHostToDevice) != cudaSuccess ||
        cudaMemcpy(d_svf, h_svf, bytes, cudaMemcpyHostToDevice) != cudaSuccess ||
        cudaMemcpy(d_roof, h_a_roof, bytes, cudaMemcpyHostToDevice) != cudaSuccess ||
        cudaMemcpy(d_h, h_height, bytes, cudaMemcpyHostToDevice) != cudaSuccess ||
        cudaMemcpy(d_ach, h_ach, bytes, cudaMemcpyHostToDevice) != cudaSuccess) {
        cudaFree(d_alb); cudaFree(d_u); cudaFree(d_svf); cudaFree(d_roof); cudaFree(d_h); cudaFree(d_ach);
        cudaFree(d_pi); cudaFree(d_tin); cudaFree(d_rh); cudaFree(d_twb); cudaFree(d_dtwb);
        return -2;
    }

    int block = 256;
    int grid = (n + block - 1) / block;
    crims_batch_kernel<<<grid, block>>>(
        n, d_alb, d_u, d_svf, d_roof, d_h, d_ach,
        t_amb, rh_amb, i_solar, cos_theta_z,
        d_pi, d_tin, d_rh, d_twb, d_dtwb
    );
    if (cudaGetLastError() != cudaSuccess || cudaDeviceSynchronize() != cudaSuccess) {
        cudaFree(d_alb); cudaFree(d_u); cudaFree(d_svf); cudaFree(d_roof); cudaFree(d_h); cudaFree(d_ach);
        cudaFree(d_pi); cudaFree(d_tin); cudaFree(d_rh); cudaFree(d_twb); cudaFree(d_dtwb);
        return -3;
    }

    if (cudaMemcpy(h_out_pi_ms, d_pi, bytes, cudaMemcpyDeviceToHost) != cudaSuccess ||
        cudaMemcpy(h_out_t_in, d_tin, bytes, cudaMemcpyDeviceToHost) != cudaSuccess ||
        cudaMemcpy(h_out_rh_in, d_rh, bytes, cudaMemcpyDeviceToHost) != cudaSuccess ||
        cudaMemcpy(h_out_t_wb_in, d_twb, bytes, cudaMemcpyDeviceToHost) != cudaSuccess ||
        cudaMemcpy(h_out_delta_t_wb_in, d_dtwb, bytes, cudaMemcpyDeviceToHost) != cudaSuccess) {
        cudaFree(d_alb); cudaFree(d_u); cudaFree(d_svf); cudaFree(d_roof); cudaFree(d_h); cudaFree(d_ach);
        cudaFree(d_pi); cudaFree(d_tin); cudaFree(d_rh); cudaFree(d_twb); cudaFree(d_dtwb);
        return -2;
    }

    cudaFree(d_alb); cudaFree(d_u); cudaFree(d_svf); cudaFree(d_roof); cudaFree(d_h); cudaFree(d_ach);
    cudaFree(d_pi); cudaFree(d_tin); cudaFree(d_rh); cudaFree(d_twb); cudaFree(d_dtwb);
    return 0;
}

EXPORT_API int launch_cook_torrance_batch(
    int n,
    const double* h_alpha_base,
    const double* h_roughness_m,
    const double* h_ks,
    const double* h_n_dot_l,
    const double* h_n_dot_v,
    const double* h_n_dot_h,
    const double* h_v_dot_h,
    double refractive_n,
    double threshold,
    double min_albedo,
    double* h_out_alpha_surface,
    double* h_out_i_spec
) {
    if (n <= 0) return 0;
    size_t bytes = (size_t)n * sizeof(double);
    double *d_base = nullptr, *d_m = nullptr, *d_ks = nullptr;
    double *d_ndl = nullptr, *d_ndv = nullptr, *d_ndh = nullptr, *d_vdh = nullptr;
    double *d_out_a = nullptr, *d_out_s = nullptr;

    if (cudaMalloc(&d_base, bytes) != cudaSuccess ||
        cudaMalloc(&d_m, bytes) != cudaSuccess ||
        cudaMalloc(&d_ks, bytes) != cudaSuccess ||
        cudaMalloc(&d_ndl, bytes) != cudaSuccess ||
        cudaMalloc(&d_ndv, bytes) != cudaSuccess ||
        cudaMalloc(&d_ndh, bytes) != cudaSuccess ||
        cudaMalloc(&d_vdh, bytes) != cudaSuccess ||
        cudaMalloc(&d_out_a, bytes) != cudaSuccess ||
        cudaMalloc(&d_out_s, bytes) != cudaSuccess) {
        cudaFree(d_base); cudaFree(d_m); cudaFree(d_ks);
        cudaFree(d_ndl); cudaFree(d_ndv); cudaFree(d_ndh); cudaFree(d_vdh);
        cudaFree(d_out_a); cudaFree(d_out_s);
        return -1;
    }

    if (cudaMemcpy(d_base, h_alpha_base, bytes, cudaMemcpyHostToDevice) != cudaSuccess ||
        cudaMemcpy(d_m, h_roughness_m, bytes, cudaMemcpyHostToDevice) != cudaSuccess ||
        cudaMemcpy(d_ks, h_ks, bytes, cudaMemcpyHostToDevice) != cudaSuccess ||
        cudaMemcpy(d_ndl, h_n_dot_l, bytes, cudaMemcpyHostToDevice) != cudaSuccess ||
        cudaMemcpy(d_ndv, h_n_dot_v, bytes, cudaMemcpyHostToDevice) != cudaSuccess ||
        cudaMemcpy(d_ndh, h_n_dot_h, bytes, cudaMemcpyHostToDevice) != cudaSuccess ||
        cudaMemcpy(d_vdh, h_v_dot_h, bytes, cudaMemcpyHostToDevice) != cudaSuccess) {
        cudaFree(d_base); cudaFree(d_m); cudaFree(d_ks);
        cudaFree(d_ndl); cudaFree(d_ndv); cudaFree(d_ndh); cudaFree(d_vdh);
        cudaFree(d_out_a); cudaFree(d_out_s);
        return -2;
    }

    int block = 256;
    int grid = (n + block - 1) / block;
    cook_torrance_batch_kernel<<<grid, block>>>(
        n, d_base, d_m, d_ks, d_ndl, d_ndv, d_ndh, d_vdh,
        refractive_n, threshold, min_albedo, d_out_a, d_out_s
    );
    if (cudaGetLastError() != cudaSuccess || cudaDeviceSynchronize() != cudaSuccess) {
        cudaFree(d_base); cudaFree(d_m); cudaFree(d_ks);
        cudaFree(d_ndl); cudaFree(d_ndv); cudaFree(d_ndh); cudaFree(d_vdh);
        cudaFree(d_out_a); cudaFree(d_out_s);
        return -3;
    }

    if (cudaMemcpy(h_out_alpha_surface, d_out_a, bytes, cudaMemcpyDeviceToHost) != cudaSuccess ||
        cudaMemcpy(h_out_i_spec, d_out_s, bytes, cudaMemcpyDeviceToHost) != cudaSuccess) {
        cudaFree(d_base); cudaFree(d_m); cudaFree(d_ks);
        cudaFree(d_ndl); cudaFree(d_ndv); cudaFree(d_ndh); cudaFree(d_vdh);
        cudaFree(d_out_a); cudaFree(d_out_s);
        return -2;
    }

    cudaFree(d_base); cudaFree(d_m); cudaFree(d_ks);
    cudaFree(d_ndl); cudaFree(d_ndv); cudaFree(d_ndh); cudaFree(d_vdh);
    cudaFree(d_out_a); cudaFree(d_out_s);
    return 0;
}

EXPORT_API int launch_canyon_bounces_batch(
    int n,
    const double* h_svf,
    const double* h_roof_albedo,
    const double* h_wall_albedo,
    double i_solar,
    int max_bounces,
    double* h_out_escaped,
    double* h_out_trapped
) {
    if (n <= 0) return 0;
    size_t bytes = (size_t)n * sizeof(double);
    double *d_svf = nullptr, *d_ra = nullptr, *d_wa = nullptr, *d_esc = nullptr, *d_trap = nullptr;

    if (cudaMalloc(&d_svf, bytes) != cudaSuccess ||
        cudaMalloc(&d_ra, bytes) != cudaSuccess ||
        cudaMalloc(&d_wa, bytes) != cudaSuccess ||
        cudaMalloc(&d_esc, bytes) != cudaSuccess ||
        cudaMalloc(&d_trap, bytes) != cudaSuccess) {
        cudaFree(d_svf); cudaFree(d_ra); cudaFree(d_wa);
        cudaFree(d_esc); cudaFree(d_trap);
        return -1;
    }

    if (cudaMemcpy(d_svf, h_svf, bytes, cudaMemcpyHostToDevice) != cudaSuccess ||
        cudaMemcpy(d_ra, h_roof_albedo, bytes, cudaMemcpyHostToDevice) != cudaSuccess ||
        cudaMemcpy(d_wa, h_wall_albedo, bytes, cudaMemcpyHostToDevice) != cudaSuccess) {
        cudaFree(d_svf); cudaFree(d_ra); cudaFree(d_wa);
        cudaFree(d_esc); cudaFree(d_trap);
        return -2;
    }

    int block = 256;
    int grid = (n + block - 1) / block;
    canyon_bounces_batch_kernel<<<grid, block>>>(
        n, d_svf, d_ra, d_wa, i_solar, max_bounces, d_esc, d_trap
    );
    if (cudaGetLastError() != cudaSuccess || cudaDeviceSynchronize() != cudaSuccess) {
        cudaFree(d_svf); cudaFree(d_ra); cudaFree(d_wa);
        cudaFree(d_esc); cudaFree(d_trap);
        return -3;
    }

    if (cudaMemcpy(h_out_escaped, d_esc, bytes, cudaMemcpyDeviceToHost) != cudaSuccess ||
        cudaMemcpy(h_out_trapped, d_trap, bytes, cudaMemcpyDeviceToHost) != cudaSuccess) {
        cudaFree(d_svf); cudaFree(d_ra); cudaFree(d_wa);
        cudaFree(d_esc); cudaFree(d_trap);
        return -2;
    }

    cudaFree(d_svf); cudaFree(d_ra); cudaFree(d_wa);
    cudaFree(d_esc); cudaFree(d_trap);
    return 0;
}

__global__ void crims_24h_transient_batch_kernel(
    int n,
    const double* __restrict__ albedo,
    const double* __restrict__ u_mat,
    double t_amb_peak,
    double rh_amb_peak,
    double i_solar_peak,
    double ach_day,
    double ach_night,
    double c_thermal_mass,
    double* __restrict__ out_t_in_peak,
    double* __restrict__ out_t_wb_peak,
    double* __restrict__ out_t_wb_11pm,
    double* __restrict__ out_nocturnal_exceedance
) {
    int idx = blockIdx.x * blockDim.x + threadIdx.x;
    if (idx >= n) return;

    double alb = dev_clamp(albedo[idx], 0.0, 1.0);
    double umat = fmax(0.01, u_mat[idx]);
    double t_in_cur = fmax(24.0, t_amb_peak - 10.0);
    double peak_tin = -1e9;
    double peak_twb = -1e9;
    double twb_11pm = 0.0;
    double rh_11pm = rh_amb_peak;

    const double pi = 3.141592653589793;
    const double h_eff_ext = 15.7;
    const double r_total = (1.0 / h_eff_ext) + (1.0 / umat) + (1.0 / 8.29);
    const double u_assembly = (r_total > 0.0) ? (1.0 / r_total) : 0.0;
    const double a_roof = 20.0;
    const double height = 2.6;
    const double g_env = (46.8 * 2.4 + a_roof * 1.2) / a_roof;

    for (int hour = 0; hour < 24; ++hour) {
        double solar_flux = 0.0;
        double ach = ach_night;
        if (hour >= 6 && hour <= 18) {
            solar_flux = i_solar_peak * fmax(0.0, sin(pi * (hour - 6) / 12.0));
            ach = ach_day;
        }
        double t_amb_h = t_amb_peak - 10.0 * (0.5 - 0.5 * cos(pi * (hour - 14) / 12.0));
        double rh_amb_h = dev_clamp(rh_amb_peak + 15.0 * (1.0 - solar_flux / fmax(1.0, i_solar_peak)), 30.0, 90.0);
        if (hour == 23) rh_11pm = rh_amb_h;

        double g_vent = height * (fmax(0.0, ach) / 3600.0) * 1200.0;
        double g_loss = g_env + g_vent;
        double pi_ms = (g_loss + u_assembly > 0.0) ? dev_clamp(u_assembly / (g_loss + u_assembly), 0.0, 1.0) : 0.0;
        double cos_z = (solar_flux > 0.0) ? 0.95 : 0.0;
        double t_in_ss = t_amb_h + pi_ms * (((1.0 - alb) * solar_flux * cos_z) / h_eff_ext);

        double r_eff = 1.0 / fmax(1e-3, g_loss + u_assembly);
        double tau_sec = fmax(600.0, fmax(1000.0, c_thermal_mass) * r_eff);
        double alpha_step = 1.0 - exp(-3600.0 / tau_sec);
        t_in_cur = t_in_cur + alpha_step * (t_in_ss - t_in_cur);

        double e_amb = dev_arden_buck_esat(t_amb_h);
        double e_in = dev_arden_buck_esat(t_in_cur);
        double rh_in = (e_in > 0.0) ? dev_clamp(rh_amb_h * (e_amb / e_in), 1.0, 100.0) : rh_amb_h;
        double twb_in = dev_wet_bulb(t_in_cur, rh_in);

        if (t_in_cur > peak_tin) peak_tin = t_in_cur;
        if (twb_in > peak_twb) peak_twb = twb_in;
        if (hour == 23) twb_11pm = twb_in;
    }

    double t_amb_11pm = t_amb_peak - 10.0 * (0.5 - 0.5 * cos(pi * (23 - 14) / 12.0));
    double twb_amb_11pm = dev_wet_bulb(t_amb_11pm, rh_11pm);

    out_t_in_peak[idx] = peak_tin;
    out_t_wb_peak[idx] = peak_twb;
    out_t_wb_11pm[idx] = twb_11pm;
    out_nocturnal_exceedance[idx] = fmax(0.0, twb_11pm - twb_amb_11pm);
}

EXPORT_API int launch_crims_24h_batch(
    int n,
    const double* h_albedo,
    const double* h_u_mat,
    double t_amb_peak,
    double rh_amb_peak,
    double i_solar_peak,
    double ach_day,
    double ach_night,
    double c_thermal_mass,
    double* h_out_t_in_peak,
    double* h_out_t_wb_peak,
    double* h_out_t_wb_11pm,
    double* h_out_nocturnal_exceedance
) {
    if (n <= 0) return 0;
    size_t bytes = (size_t)n * sizeof(double);
    double *d_alb = nullptr, *d_u = nullptr;
    double *d_tin_p = nullptr, *d_twb_p = nullptr, *d_twb_11 = nullptr, *d_exc = nullptr;

    if (cudaMalloc(&d_alb, bytes) != cudaSuccess ||
        cudaMalloc(&d_u, bytes) != cudaSuccess ||
        cudaMalloc(&d_tin_p, bytes) != cudaSuccess ||
        cudaMalloc(&d_twb_p, bytes) != cudaSuccess ||
        cudaMalloc(&d_twb_11, bytes) != cudaSuccess ||
        cudaMalloc(&d_exc, bytes) != cudaSuccess) {
        cudaFree(d_alb); cudaFree(d_u);
        cudaFree(d_tin_p); cudaFree(d_twb_p); cudaFree(d_twb_11); cudaFree(d_exc);
        return -1;
    }

    if (cudaMemcpy(d_alb, h_albedo, bytes, cudaMemcpyHostToDevice) != cudaSuccess ||
        cudaMemcpy(d_u, h_u_mat, bytes, cudaMemcpyHostToDevice) != cudaSuccess) {
        cudaFree(d_alb); cudaFree(d_u);
        cudaFree(d_tin_p); cudaFree(d_twb_p); cudaFree(d_twb_11); cudaFree(d_exc);
        return -2;
    }

    int block = 256;
    int grid = (n + block - 1) / block;
    crims_24h_transient_batch_kernel<<<grid, block>>>(
        n, d_alb, d_u, t_amb_peak, rh_amb_peak, i_solar_peak,
        ach_day, ach_night, c_thermal_mass,
        d_tin_p, d_twb_p, d_twb_11, d_exc
    );
    if (cudaGetLastError() != cudaSuccess || cudaDeviceSynchronize() != cudaSuccess) {
        cudaFree(d_alb); cudaFree(d_u);
        cudaFree(d_tin_p); cudaFree(d_twb_p); cudaFree(d_twb_11); cudaFree(d_exc);
        return -3;
    }

    if (cudaMemcpy(h_out_t_in_peak, d_tin_p, bytes, cudaMemcpyDeviceToHost) != cudaSuccess ||
        cudaMemcpy(h_out_t_wb_peak, d_twb_p, bytes, cudaMemcpyDeviceToHost) != cudaSuccess ||
        cudaMemcpy(h_out_t_wb_11pm, d_twb_11, bytes, cudaMemcpyDeviceToHost) != cudaSuccess ||
        cudaMemcpy(h_out_nocturnal_exceedance, d_exc, bytes, cudaMemcpyDeviceToHost) != cudaSuccess) {
        cudaFree(d_alb); cudaFree(d_u);
        cudaFree(d_tin_p); cudaFree(d_twb_p); cudaFree(d_twb_11); cudaFree(d_exc);
        return -2;
    }

    cudaFree(d_alb); cudaFree(d_u);
    cudaFree(d_tin_p); cudaFree(d_twb_p); cudaFree(d_twb_11); cudaFree(d_exc);
    return 0;
}

}  // extern "C"
