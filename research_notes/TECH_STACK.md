# OpenAlbedo Engineering Architecture & Tech Stack
Status: Production Baseline
Target: Enterprise-Grade Open Source Climate Platform

================================================================================
1. CORE COMPUTING & GEOSPATIAL VECTOR PROCESSING
================================================================================
- Runtime: Python 3.13+
- Array & Physics Engine: NumPy, SciPy (vectorized 2D spatial convolution)
- JIT Acceleration: Numba (C-speed ray tracing for Cook-Torrance BRDF)
- Geometry Engine: Shapely, PyGEOS (high-speed polygon erosion & Pole of Inaccessibility)
- Vector Data Formats: Apache Parquet / GeoParquet via PyArrow & GeoPandas (100x faster than GeoJSON)
- Raster Formats: Rasterio, GDAL (Cloud-Optimized GeoTIFF / COG)

================================================================================
2. DEEP LEARNING & COMPUTER VISION (NVIDIA ACCELERATED)
================================================================================
- Framework: PyTorch 2.x (CUDA accelerated)
- Backbones:
  - MobileNetV3-Small: High-throughput batch inference across 100k+ building footprints
  - ResNet-18: Deep residual hierarchical texture extraction
- Deployment: ONNX Runtime exportable for edge and server GPU acceleration

================================================================================
3. SATELLITE INGESTION & DATA ACCESS
================================================================================
- Satellite Sources: Copernicus Sentinel-2 L2A (10 m / 20 m BOA via STAC & Earth Engine)
- High-Resolution Basemaps: ESRI World Imagery (30-50 cm via async tile streams)
- Building Polygons: Overture Maps Global Buildings
- 2.5D Building Heights: Google Open Buildings 2.5D & GlobalBuildingAtlas LoD1

================================================================================
4. BACKEND & API ARCHITECTURE
================================================================================
- Framework: FastAPI (Async, ASGI)
- Data Validation: Pydantic v2 (Rust-backed high-speed validation)
- Server: Uvicorn
- Concurrency: Asyncio + ThreadPoolExecutor for CPU-heavy spatial raster operations

================================================================================
5. 3D WEB VISUALIZATION & INTERACTIVE DASHBOARD
================================================================================
- WebGL / WebGPU Engine: Deck.gl & MapLibre GL JS
- Capability: 60 FPS GPU-accelerated rendering of 128,421 extruded 3D building polygons
- Client: Modern zero-bloat dashboard with real-time physical simulation sliders

================================================================================
6. CODE QUALITY, TESTING & DEPLOYMENT
================================================================================
- Test Suite: Pytest (enforcing physics benchmarks against Bhubaneswar field data)
- Static Typing: Mypy (strict type hints across all modules)
- Linter / Formatter: Ruff (matching Google & Big Tech standards)
- Packaging: Docker multi-stage container
