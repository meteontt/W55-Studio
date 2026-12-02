# W55 hardware and processing research — December 2026

## Verified findings

- W55 service manual, level 2, schematic page 4-5: IC002 ICX629EQP-13 CCD, IC001 CXA3691EN-T9 buffer. https://www.lost-manuals.com/pdf/sony--dsc-w55--service--ID11622.pdf
- W35 service manual lists the same two chips: https://manualzz.com/doc/24327054/sony-dsc-w35-digital-camera-service-manual
- Sony launch material names Real Imaging Processor and Clear RAW for W35/W55; W80 uses BIONZ, so do not equate its JPEG processing with W55. https://www.dpreview.com/articles/8288727755/sonyw55w35s700s650/ ; https://www.sony.com.hk/press/pdf/20070301_02e.pdf
- Sony ICX629 family technical publication: 1.86 µm pitch, 3112x2328 effective pixels, 3072x2304 recommended recorded output, five-field readout, improved dark-current behavior. Document describes related family package variants, not a complete datasheet for EQP-13. https://static6.arrow.com/aropdfconversion/d2293a19e64ed9e4cbe81c69baac36eefec871f1/icx629.pdf
- Sony Spring 2007 guide describes Clear RAW NR before demosaicing: https://www.manualowl.com/m/Sony/DSC-W80%2FW/Manual/64765?page=16
- W55 service adjustment archive mentions a shared W35/W55 AWB adjustment executable, a potential source of factory color calibration information. Executables not obtained or run. https://www.eserviceinfo.com/downloadsm/43277/SONY_DSC-W55.html

## Related research, not verified as W55 firmware

- Sony patent filed August 2006, edge-aware same-color photosite filtering and weighted frequency-preserving output: https://patents.google.com/patent/US20090033773A1/en
- Sony patent with September 2006 priority on sensor noise processing: https://patents.google.com/patent/US7825964B2/en
- Sony-PMCA-RE: https://github.com/ma1co/sony-pmca-re — genuine reverse engineering project; no verified W55 implementation or compatibility found.
- ExifTool Sony MakerNote documentation: https://exiftool.org/TagNames/Sony.html — may help identify shooting modes, not a pipeline source.

## Useful independent tests

- W35: https://www.imaging-resource.com/cameras/sony-dsc-w35-review/ and https://www.reviewed.com/cameras/content/sony-cyber-shot-dsc-w35-digital-camera-review — resolution, oversharpening, distortion, ISO, color and dynamic range. Original W35 JPEG test page was not accessible during this research.
- W55: https://www.imaging-resource.com/cameras/sony-dsc-w55-review/ and https://www.photoreview.com.au/reviews/other-cameras/sony-cyber-shot-dsc-w55/ — low-contrast detail loss, restrained edge enhancement, color and noise.

Cross-camera validation should examine channel-specific noise, spatial spectrum, tail distribution, clipping and slanted-edge response. Shared hardware does not establish identical processing. Input JPEGs cannot be inverted to original scene RAW. No verified public complete W55 firmware implementation was identified.


## W35 independent test and reference photographs

The archived Imaging Resource W35 overview is a preview-only review with no linked Test Shots section: https://old.imaging-resource.com/PRODS/W35/W35A.HTM . A published full Imaging Resource W35 ISO series has not been established. Reviewed's separate lab review reports ISO 100 resolution of 1573/1548 line widths per picture height with 2.6% horizontal oversharpening and 6.8% vertical undersharpening, and roughly seven stops at the lowest ISO with a decline at higher sensitivity. These are W35 test measurements, not directly transferable W55 calibration coefficients: https://www.reviewed.com/cameras/content/sony-cyber-shot-dsc-w35-digital-camera-review . Full-size viewer images were not verified. The museum review explicitly describes resized examples, unsuitable for original-pixel noise calibration.

W35 reference JPEGs from Wikimedia Commons, identified by file-page EXIF. The hosted files were not independently byte-verified against the local validation copies:

- ISO 100, Ganjnameh: https://upload.wikimedia.org/wikipedia/commons/2/27/Ganjnameh.JPG ; attribution/license https://commons.wikimedia.org/wiki/File:Ganjnameh.JPG
- ISO 200, train interior: https://upload.wikimedia.org/wikipedia/commons/3/30/Toneri_Liner_series300_inside_2.jpg ; https://commons.wikimedia.org/wiki/File:Toneri_Liner_series300_inside_2.jpg
- ISO 200, cat: https://upload.wikimedia.org/wikipedia/commons/c/c9/Cat_on_wall.JPG ; https://commons.wikimedia.org/wiki/File:Cat_on_wall.JPG
- ISO 400, vehicle: https://upload.wikimedia.org/wikipedia/commons/e/e9/Carro_lanza_agua_Carabineros_de_Chile.JPG ; https://commons.wikimedia.org/wiki/File:Carro_lanza_agua_Carabineros_de_Chile.JPG
- ISO 800, theatre: https://upload.wikimedia.org/wikipedia/commons/e/ea/Pekin_przedstawienie_tradycjnego_teatru_chinskiego_7.JPG ; https://commons.wikimedia.org/wiki/File:Pekin_przedstawienie_tradycjnego_teatru_chinskiego_7.JPG
- ISO 1000, cave (2M): https://upload.wikimedia.org/wikipedia/commons/8/82/Dzitnup_07.JPG ; https://commons.wikimedia.org/wiki/File:Dzitnup_07.JPG
- ISO 1000, statue: https://upload.wikimedia.org/wikipedia/commons/6/6e/Estatua_Arturo_Alessandri.JPG ; https://commons.wikimedia.org/wiki/File:Estatua_Arturo_Alessandri.JPG (original URL listed, web image itself inaccessible; EXIF sharpness Soft).

Use these as separate cross-camera validation, not assumed-identical firmware output. Check EXIF, dimensions, quantization and editing history before using them for calibration. Preserve attribution and licensing if distributing any reference; no reference photographs are shipped in W55 Studio.

## Sensor readout and channel-dependent noise

- Sony W55 level-3 service manual, schematic page 4-5 and parts page 5-9 (PDF pp. 8 and 19), identifies IC101 CXD3188AGG-T6 camera DSP and IC301 VSP00M21ZWDR CCD signal processor/timing generator. https://www.electronica-pt.com/media/kunena/attachments/62/sony-cybershot-DSC-W55.pdf . Independently checked page 5-9 image. A repair-parts database instead lists W55 CXD3199GG and W35 CXD3188AGG / VSP00M20, so board revisions or catalog errors are possible; use the Sony service documentation as primary and do not assume W35 and W55 front-end/firmware identity. https://www.photo-parts.com.ua/parts/dbphp.php?part=35
- Comparative industrial CCD module: Jenoptik IM 7.1 color CCD imaging module, using Sony ICX629, 3072x2304, 12-bit digitization, 32 MHz pixel clock, 1–16x analog gain, typical 4 LSB RMS readout noise, 60 dB dynamic range. Datasheet reference 01/7935-601-99-4-0909-en. https://www.samwoosc.co.kr/pdf/JENOPTIK%20optical/IM_CCD-Color_en.pdf#page=2 . Indexed specification table was available, direct PDF access returned HTTP 406. These are specifications of the complete Jenoptik imaging module, not raw noise of W55, and not electrons; 4/4095 of digital full scale at unspecified measurement conditions. These specifications were not used as numerical camera calibration coefficients.
- ICX629 family Sony technical publication reports 170 mV typical green sensitivity, 420 mV minimum frame-readout saturation signal, approximately 10% reduction in dark current from moving heat-producing circuitry off-chip; related package variants, not EQP-13-specific noise spectrum. https://static6.arrow.com/aropdfconversion/d2293a19e64ed9e4cbe81c69baac36eefec871f1/icx629.pdf . Indexed content available; the full PDF was not verified. Do not equate volts with electrons or infer high-ISO JPEG noise from these values.
- W80/W85 and W110/W115 service documents also list ICX629EQP-13. These are possible comparative sensor references, but their processing is not established to match W55. https://documents.cdn.ifixit.com/CASIx6dpkVOpVnXO.pdf#page=29 ; https://manuals.plus/m/6d194ccc57de6303fcefbc73ac1714e8943cc88f332cd2bcffe0a3bf0602d7e2 . W70 service manual lists VSP00M21ZWDR with CXD3199GG-T6; useful hardware lead, not direct calibration. https://www.manualslib.com/manual/1075388/Sony-Dsc-W70.html?page=20
- Seybold et al. (2014), Noise characteristics of a single sensor camera in digital color image processing. https://library.imaging.org/cic/articles/22/1/art00008 ; full paper https://library.imaging.org/admin/apis/public/api/ist/website/downloadArticle/cic/22/1/art00008 . Figure 3/Table 1 illustrate how different demosaicing algorithms introduce different spatial correlations; WB and color transformations alter channel noise. Study uses ARRI CMOS and simulations; mechanism relevant, numerical matrix not Sony CCD calibration.
- Foi et al. (2008), Practical Poissonian-Gaussian noise modeling and fitting for single-image raw-data, DOI 10.1109/TIP.2008.2001399. https://pubmed.ncbi.nlm.nih.gov/18784024/ . Supports signal-dependent photon plus read-noise model and clipping; does not identify W55 sensor parameters from JPEGs.
- Sony-assigned published patent US20060012808A1: CCD signal offset correction, WB by illuminant/filter sensitivity, gamma correction. https://patents.google.com/patent/US20060012808A1/en . Sony US20080079827A1 describes CDS, gain control, white-balance multiplication/interpolation and random-noise processing. https://uspto.report/patent/app/20080079827 . These describe possible architectures, not verified W55 firmware.
- General CCD analog-front-end explanation: https://www.analog.com/en/resources/analog-dialogue/articles/integrated-solutions-for-ccd-signal-processing.html . Both CCD and readout electronics contribute noise; CDS and clamping reduce selected components before conversion. Exact VSP00M21 datasheet, W55 gain/readout noise vs ISO curve and W55 firmware/algorithm coefficients not located. OpenMemories primarily documents later BIONZ architecture: https://openmemories.readthedocs.io/hardware.html ; no verified W55 compatibility.

Implication: retain separate models for input capture noise and processed residual texture; avoid treating processed JPEG noise as unprocessed CCD data. Channel-dependent shadow noise and clipping are supported in principle; the channel-dependent correction is empirically calibrated rather than firmware-derived. Best next independent data would be repeated uniform exposure frames, dark frames at different exposure times/ISO and a multi-illuminant gray/color chart, preferably on the W55; industrial RAW captures could constrain sensor noise separately from Sony NR, if accessible. Do not change global noise or other ISO settings merely from another camera's specification.


## Dynamic-range evidence

- W35 lab chart: approximately seven exposure values at lowest ISO, six at ISO 200 and another decline between ISO 400 and 800. https://www.reviewed.com/cameras/content/sony-cyber-shot-dsc-w35-digital-camera-review.htm
- Imatest distinguishes scene-referenced SNR thresholds from raw sensor DR. https://www.imatest.com/imaging/dynamic-range/ ; https://docs.imatest.com/docs/dynamic
- W55 high-contrast portrait tests and indoor ISO series: https://old.imaging-resource.com/PRODS/W55/W55PICS.HTM ; https://www.imaging-resource.com/cameras/sony-dsc-w55-review/image/341245/?section=exposure
- Original exposure and contrast series could support future calibration. Existing still-life series constrains relative ISO tone but not absolute scene dynamic range. No fixed 60 dB target, no changes to EV or HDR curves solely from sensor-family specifications.
