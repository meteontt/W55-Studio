# Third-party acknowledgements

The project’s own program code is licensed under GPL-3.0-only (see LICENSE). This does not relicense third-party components, model weights, reference materials or the demonstration photograph.

W55 Studio is an independent project. Sony and Cyber-shot are used to identify the camera being emulated; no affiliation or endorsement is implied.

The following upstream components are installed separately by the launcher or its setup scripts. Consult the license and notices distributed with each installed version; this file is an attribution and source directory, not a replacement for their licenses.

| Component | Upstream project |
| --- | --- |
| Python / Tkinter | https://www.python.org/ |
| TkinterDnD2 (optional drag-and-drop) | https://github.com/Eliav2/tkinterdnd2 |
| NumPy | https://github.com/numpy/numpy |
| Pillow | https://github.com/python-pillow/Pillow |
| OpenCV and Python wheels | https://github.com/opencv/opencv ; https://github.com/opencv/opencv-python |
| PyTorch and torchvision | https://github.com/pytorch/pytorch ; https://github.com/pytorch/vision |
| CLIP (OpenAI) | https://github.com/openai/CLIP |
| CLIP ViT-B/32 model | https://huggingface.co/openai/clip-vit-base-patch32 (revision `3d74acf`) |
| Transformers | https://github.com/huggingface/transformers |
| huggingface_hub | https://github.com/huggingface/huggingface_hub |
| Safetensors | https://github.com/huggingface/safetensors |
| Optional pillow-heif | https://pypi.org/project/pillow-heif/ |
| Optional pillow-jxl-plugin | https://pypi.org/project/pillow-jxl-plugin/ |
| Optional rawpy / LibRaw | https://github.com/letmaik/rawpy ; https://www.libraw.org/ |
| Optional tifffile | https://github.com/cgohlke/tifffile |
| Optional imagecodecs / LittleCMS | https://github.com/cgohlke/imagecodecs ; https://www.littlecms.com/ |

CLIP source code is published by OpenAI under the MIT license. Consult the model card and applicable model terms separately; the weights are not redistributed here. Dependencies retain their respective licenses.

Calibration profiles contain numeric measurements and estimates derived from W55 reference images. The original photographs are not included. Calibration methodology and limitations are documented in CALIBRATION_NOTES.md and RESEARCH_NOTES.md in the GitHub repository. Reference-source provenance and any applicable rights should be reviewed before public distribution. Imaging Resource's Sony DSC-W55 review is one reference source: https://www.imaging-resource.com/cameras/sony-dsc-w55-review/ .


## Demonstration photograph

The repository demonstration image `assets/showcase.jpg` incorporates a photograph by Bob Brewer ([original on Unsplash](https://unsplash.com/photos/brown-monkey-sitting-on-gray-concrete-floor-during-daytime-daC7ji1EMHM)), available under the [Unsplash License](https://unsplash.com/license). The comparison includes a W55 Studio processed version and matching detail crops; the photograph remains subject to its own license, separate from the software.
