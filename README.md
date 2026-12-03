# W55 Studio 1.1

A photo processor that approximates the distinctive CCD rendering and in-camera JPEG processing of the Sony Cyber-shot DSC-W55 and DSC-W35.

W55 Studio is an independent, reference-calibrated Windows desktop application. The DSC-W55 is the primary calibration target, with DSC-W35 photographs providing supplementary reference evidence. It is not Sony firmware, nor is it affiliated with or endorsed by Sony.

## Before and after

![Original photo on the left and W55 Studio output on the right, with matching enlarged head detail crops](assets/showcase.jpg)

Original photograph by [Bob Brewer on Unsplash](https://unsplash.com/photos/brown-monkey-sitting-on-gray-concrete-floor-during-daytime-daC7ji1EMHM), under the [Unsplash License](https://unsplash.com/license). The upper panels show the original photograph and the W55 Studio result; the lower panels show matching detail crops enlarged approximately 2.15× using Lanczos-3. The showcase is a JPEG comparison, not a sensor measurement.

## Features

- Adjustable simulation of optics, highlight glow, exposure, dynamic range, color, sensor noise, noise reduction and sharpening.
- Reference-guided ISO 100–1000 rendering and measured W55 JPEG quantization tables.
- Optional local CLIP scene detection, with a built-in fallback.
- Input crop with mouse-wheel zoom and drag positioning; locked output aspect ratio.
- Adaptive Lanczos-3 photographic resampling and optional export upscaling (off at startup).
- Synchronized before/after comparison, pure Lanczos-3 viewport previews and batch export.
- CPU-only processing. No cloud photo uploads or generative image reconstruction.

## Installation (Windows)

### 1. Install Python (only once)

If you already have working 64-bit Python 3.12 or 3.13, skip this step.

1. Open the Windows Start menu, type `cmd`, and open **Command Prompt**.
2. Copy and paste the following command, then press Enter:

   ```cmd
   winget install --id Python.Python.3.12 --exact --source winget --architecture x64
   ```

3. Follow any installation prompts. When installation finishes, close Command Prompt and open a new one.
4. Check that Python is installed:

   ```cmd
   py -3.12 --version
   ```

   It should display a Python 3.12 version number.

If `winget` is unavailable, install or update [App Installer](https://apps.microsoft.com/detail/9nblggh4nns1) from Microsoft Store, or use the [official Python downloads for Windows](https://www.python.org/downloads/windows/). For manual installation, choose the 64-bit Windows installer for Python 3.12 or 3.13, tick **Add Python to PATH**, and leave the Python launcher and pip enabled.

### 2. Download and extract W55 Studio

- Download the ZIP from **Code → Download ZIP** on GitHub, or use a packaged release if available.
- Right-click the ZIP and choose **Extract All...**. Choose a dedicated, writable folder (for example, `Documents\W55 Studio`). Do not run the program directly from inside the ZIP.

### 3. Start the program

- Open the extracted folder and double-click **`Start_W55_Studio.bat`** (Windows may hide the `.bat` extension).
- Keep the command window open. On the first launch, the script creates a local Python environment, installs the required packages and attempts to download the optional CLIP scene detection model. An internet connection and a few GB of free disk space are recommended for setup.
- The W55 Studio window opens automatically when setup finishes. If optional AI setup fails, the program opens without AI; the AI checkbox is disabled until a successful setup.

### 4. Convert a photo

Click **Open photo(s)...** or drag photo files onto the preview area, and let automatic analysis finish. Verify the selected Scene and ISO, adjust settings if desired, then click **Save converted photo(s)...**.

You can open or drop replacement photos even while analysis or preview rendering is in progress. The previous job stops at a safe processing checkpoint; its results are discarded. Drag-and-drop uses the small optional tkinterdnd2 package installed by the launcher. If installation fails, Open photo(s) still works.

For subsequent launches, simply double-click the same BAT file. Existing healthy dependencies and model files are reused. Photos are processed locally. No Git, CUDA, manual pip commands or separate AI installation are needed.

A typical completed installation is approximately 1.4 GB (actual size varies). Keep `.venv` and `ai_model` when replacing the program files with a newer release.

### Troubleshooting

- **Python not found:** follow step 1, close any old command windows, then reopen the BAT file. Check with `py -3.12 --version` (or `py -3.13 --version`). If using the manual installer, enable PATH and the Python launcher.
- **AI unavailable:** check the internet connection and relaunch to retry. The program can still convert photos without AI, using image statistics and available capture metadata.
- **Optional AI or photo-format installation problems:** open Command Prompt in the extracted folder (type `cmd` in File Explorer's address bar and press Enter), then run `Start_W55_Studio.bat --repair`. The saved AI preference is retained.

See [the full user guide](README.txt) for output settings, processing order and limitations.

## Getting the best results

The automatic settings are intended to work well for most photographs, but not every image will produce a convincing camera-like result with the defaults. Source lighting, prior editing, sharpening, noise and image quality can all affect the result. If a photo does not look right, adjust the settings manually: check the selected Scene and ISO first, then fine-tune exposure, Input de-sharpen, noise reduction, color and other controls using the before/after preview. Automatic detection is a starting point, not a guarantee of accuracy.

## Input color and precision

Supported SDR inputs are normalized to sRGB before cropping, analysis or simulation. Ordinary 8-bit photographs retain the original 1.0 Pillow ICC conversion (explicit Perceptual intent), so standard JPEG rendering is not changed by a new fractional ICC path. Supported higher-depth PNG, TIFF, RAW and selected SDR AVIF/HEIF inputs retain native samples through float32 processing. Output remains 8-bit. Invalid profiles are rejected rather than silently interpreted as sRGB. Optional native decoders and the high-precision ICC backend are installed by the launcher; use `--repair` if needed. Perceptual intent does not guarantee gamut compression, and this is not universal HDR color management. See [CHANGELOG.md](CHANGELOG.md) for technical details.

Display-only previews use pure Lanczos-3 without the extra Gaussian prefilter. The original sensor and output resampling are unchanged. The original 1.0 camera model, LUTs, grain and processing order are preserved. See [CHANGELOG.md](CHANGELOG.md).

## Processing approach

The selected input crop (if used) is applied before source analysis and de-sharpening. The input is then resized to the proportional sensor grid (approximately 7.08 megapixels), processed using the camera simulation, and resized to the requested export dimensions. Fine and Standard JPEG modes use reference-guided quantization. The original photograph is not overwritten by this pipeline.

## Accuracy and limitations

This is a photographic approximation rather than a reconstruction of Sony's proprietary firmware. The original sensor response, internal processing and adaptive JPEG table selection are not fully known. Some settings are inferred from JPEG reference images; adaptive Standard selection is estimated. Scene detection can misclassify images. Synthetic flash is not simulated. The W35 has not been independently calibrated to the same extent as the W55. Native Windows installation and actual CLIP inference have not been independently retested for this release.

## Documentation

- [Full user guide](README.txt)
- [Calibration methods and development results](CALIBRATION_NOTES.md)
- [Research notes](RESEARCH_NOTES.md)
- [Third-party acknowledgements](THIRD_PARTY_NOTICES.md)
- [Change log](CHANGELOG.md)

Dependencies and optional model weights are installed separately. No calibration reference photographs, model weights, user preferences or local environments are bundled. The attributed demonstration image above is included separately.

## License

W55 Studio’s original program code is licensed under the [GNU General Public License, version 3 only (GPL-3.0-only)](LICENSE), to the extent that the project authors hold the necessary rights. Copyright (C) 2026 W55 Studio contributors. You may use, modify and redistribute the software, including commercially, subject to the GPL. Distributed modified versions must comply with the GPL, including its corresponding-source requirements. The software is provided without warranty.

The GPL applies to the project’s own software, not to Sony firmware or branding, the demonstration photograph, independently licensed dependencies and model weights, or photographs processed by the application merely because they were processed by it. Third-party materials retain their own applicable terms; see [third-party acknowledgements](THIRD_PARTY_NOTICES.md). W55 Studio is an independent, reference-guided approximation, not Sony software, and is not affiliated with or endorsed by Sony.
