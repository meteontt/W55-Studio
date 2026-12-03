W55 Studio 1.1

Independent photo processor approximating the CCD rendering and JPEG processing of the Sony Cyber-shot DSC-W55 and DSC-W35. The W55 is the primary reference; W35 validation is supplementary. This is not a reconstruction of Sony firmware or an official Sony product.

Installation (Windows)
1. Install Python (only once). Skip this step if you already have working 64-bit Python 3.12 or 3.13.
   - Open Start, type cmd, and open Command Prompt.
   - Paste this command and press Enter:
     winget install --id Python.Python.3.12 --exact --source winget --architecture x64
   - Follow any installation prompts. When finished, close Command Prompt and open a new one.
   - Run py -3.12 --version to verify the installation. It should show Python 3.12.
   - If winget is unavailable, install or update App Installer from Microsoft Store, or visit https://www.python.org/downloads/windows/ and choose the 64-bit Windows installer for Python 3.12 or 3.13. For manual installation, tick "Add Python to PATH" and leave the Python launcher and pip enabled.
2. Download the source ZIP using Code > Download ZIP on GitHub, or use a packaged release if available. Right-click it, select "Extract All...", and extract into a dedicated writable folder, for example Documents\W55 Studio. Do not run the program from inside the ZIP.
3. Open the extracted folder and double-click Start_W55_Studio.bat. Windows may hide the .bat extension. Keep the command window open. First launch automatically creates the local Python environment, installs required packages and attempts to download the optional CLIP model. An internet connection and a few GB of free disk space are recommended during setup. The window opens when setup finishes; if optional AI setup fails, W55 Studio opens without AI.
4. Click Open photo(s), select a photo, wait for automatic analysis to finish, verify Scene and ISO, adjust the settings if needed, and click Save converted photo(s).

On later launches, double-click the same BAT file. Healthy installed dependencies and complete model files are reused. No Git, CUDA or manual pip installation is required. Photo processing is local. Typical completed installation size is approximately 1.4 GB; actual size varies.

Troubleshooting
- Python not found: follow step 1, close old command windows, then run the BAT again. In a new Command Prompt, try py -3.12 --version (or py -3.13 --version).
- AI unavailable: check your connection and relaunch to retry. You can still process photos without AI.
- To repair optional AI or photo-format setup: open the extracted folder in File Explorer, type cmd in its address bar, press Enter, and run Start_W55_Studio.bat --repair.

Updating an existing installation
Copy new program files into the existing folder (accept file replacements). Keep .venv, ai_model, preferences.json and any w55_calibration.json. Alternatively, use a clean folder and move those existing dependency/model folders into it. Launch using Start_W55_Studio.bat.

Output and preview
- Default export filename: photo_W55 Studio 1.1.jpg. Batch duplicates receive a numbered suffix starting at (1).
- Output size selects a camera preset. Output framing offers Crop, Stretch, or Preserve aspect ratio. Adjust crop is available for Crop mode. The original comparison image uses the matching input crop in Crop mode; Stretch and Preserve use the full original.
- Preserve aspect ratio retains the whole image within the selected camera preset's pixel budget. Allow upscaling is off by default; enabling it permits output above the source dimensions at the selected preset. The 7M native budget is 3072 x 2304 pixels (7,077,888). In Crop mode the original input pixels are cropped first, then filtering and noise are applied on the proportional sensor grid before final resizing.
- Match original preview size (on by default) in the preview toolbar matches the display footprints while preserving aspect ratios. Turn it off for a common pixel scale; 100% then shows native pixel scale. Zoom and comparison controls do not change output pixels.
- The preview encodes the full-size output JPEG and decodes it for display. A matching JPEG export reuses the encoded bytes. PNG export uses the uncompressed filtered image instead.
- P.Quality, Output size, Output framing and AI scene detection are saved in preferences.json beside w55_studio.py. Allow upscaling is session-only and starts off each launch. These remain editable during Auto. Changing output preferences refreshes the preview; changing AI triggers fresh analysis. Other photographic controls remain locked until the matching Auto preview is displayed. All subsequent batch images receive fresh analysis; the first uses its displayed settings and output preferences are retained for the batch.
- You can open or drop replacement photos even while analysis or preview rendering is in progress. The previous job stops at a safe processing checkpoint; its results are discarded. Drag-and-drop uses the small optional tkinterdnd2 package installed by the launcher. If installation fails, Open photo(s) still works.
- Mouse wheel scrolls the sidebar only when needed and zooms the image previews, without changing adjustment values. Click to switch toggles comparison images; dragging pans. Side-by-side double-click resets zoom.

Input color and precision
- Normalize supported SDR colors to sRGB before analysis and simulation. Ordinary 8-bit images retain the original Perceptual ICC conversion. Supported higher-depth inputs retain native sample precision in float32; JPEG/PNG output remains 8-bit.
- Optional high-depth decoding and ICC components are installed by the launcher. Invalid ICC profiles and known unsupported HDR transfers produce an error. Real RAW/HEIF and native Windows operation need testing. See CHANGELOG.md in the GitHub repository for technical details.
- Original color LUTs, camera effects, noise calibration and simulation order are unchanged. See CHANGELOG.md in the GitHub repository for the 1.1 changes.

Photographic processing
- Automatic input de-sharpening checks edge halos and excess fine-scale detail; the estimate can still miss or overestimate sharpening. Skin tone protection uses a color mask, not face detection. Input de-sharpening operates at original resolution; the selected input (cropped if applicable) is then resampled to the proportional sensor grid. HDR rollback, exposure, optics, dynamic range, highlight spill, noise, NR, compact texture, color, skin, contrast and legacy sharpening precede final resizing and JPEG encoding.
- Contrast 0 is the calibrated default (equivalent to a -0.5 adjustment on the original contrast curve). Negative settings open shadows and soften highlights; positive settings increase contrast. The symmetric -2 to +2 range applies an underlying -2.5 to +1.5 adjustment. +0.5 bypasses the contrast adjustment. HDR rollback, Midtone EV and Dynamic range loss remain individually adjustable and interact in the capture/render pipeline. ISO 1000 Dynamic range loss includes a small reference-guided upper-midtone correction.
- The Flash-like scene profile recognizes photos already taken with flash; no synthetic flash or red-eye effects are applied. The fixed wide optical profile is used with independently adjustable Corner softness and Edge fringing.
- Cached intermediate stages are reused for downstream-only changes. P.Quality changes bypass the filter pipeline when the current frame is valid and reuse cached encoded/decoded variants when available. Caching trades RAM for speed (up to roughly 405 MiB of filter intermediates at 7M, plus JPEG and comparison caches). A running render must finish before the next update; stale results are not displayed.

JPEG output
- Fine selects adaptively among ten measured Sony DSC-W55 Fine quantization table pairs, derived from 30 horizontal 4:2:2 photos (the 31st portrait has a transposed measured table). Standard selects stronger estimated tables; the fixed bundled-standard CLI option uses a measured Standard table. Selection uses samples of output pixels and soft compression targets; output file sizes vary. Sony's original table-selection algorithm remains unknown.
- Baseline 8-bit JPEG, 4:2:2 sampling, sRGB ICC profile, Huffman coding, basic Exif 2.21 tags and Software identification: W55 Studio 1.1. This is not a complete native Sony Exif/DCF reconstruction; exact original chroma siting is not verified.
- CLI: --p-quality Fine or Standard selects the adaptive presets. --jpeg-reference bundled and bundled-standard select the fixed tables. Run python w55_studio.py --help for options.

CPU installation
- PyTorch 2.9.1 CPU / torchvision 0.24.1 CPU are pinned. The launcher installs CPU wheels; CUDA and NVIDIA drivers are not required.
- Optional CLIP scene detection is enabled by default when available, with saved preferences retained. The built-in statistical fallback uses image statistics and available capture metadata. The bundled ISO noise shape is refined using measured reference JPEGs; custom noise-gain calibrations retain the legacy noise shape. Run Start_W55_Studio.bat --repair if optional photo readers or model installation need repair.
- If optional AI setup fails, the program opens without AI and greys out AI scene detection. Automatic settings use image statistics and capture metadata instead. Relaunch to retry, or run Start_W55_Studio.bat --repair. Your saved AI preference is retained.
- Native Windows operation is not verified by the Linux regression tests.

Cropping and resampling
- Choose Output framing > Crop, then Adjust crop. Scroll the mouse wheel to zoom (1–16× relative to the largest crop), drag to reposition, and choose Use crop. Reset crop restores centered maximum framing; Cancel leaves the existing crop unchanged. The crop is always derived from the untouched original pixels at the selected output aspect ratio, with automatic portrait orientation. Changing output resolution within the same aspect ratio preserves framing; changing aspect ratio recalculates the crop around the requested center and zoom. Each new import resets framing position/zoom; batch crop uses the same relative center/zoom after confirmation. The crop editor always has access to the full original. CLI supports --crop-view X Y ZOOM (normalized center, 1–16 zoom); legacy --crop-position remains supported.
- Sensor and export resizing use the original Lanczos-3 with adaptive Gaussian prefiltering on reducing axes only. Display previews use pure Lanczos-3 without the additional Gaussian pass. Unchanged dimensions are not resampled. This balances detail retention and alias suppression, with some possible ringing. Internal analysis and optical-map resizes retain their purpose-specific filters.
- Normal click-to-switch comparisons display the exact unprocessed input crop in Crop mode, matching the converted view’s screen footprint and normalized zoom/pan coordinates. Stretch comparison keeps each image’s aspect ratio and shared focal-point behavior. Matched-size side-by-side previews also share normalized geometry.
- The bundled ISO 800 and 1000 NR calibration uses a narrower second Gaussian smoothing band to better match surviving grain in real reference photos. See CALIBRATION_NOTES.md in the GitHub repository for measurements and limitations.

LICENSE
-------
W55 Studio original program code: GPL-3.0-only (see LICENSE).
Copyright (C) 2026 W55 Studio contributors. Provided without warranty.
Third-party components and the demonstration photograph retain their own licenses.
The GPL does not apply to a photograph simply because it was processed by W55 Studio.
