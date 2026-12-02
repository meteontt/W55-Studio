These notes document selected calibration refinements and tests performed on an existing, previously calibrated version of W55 Studio. They do not cover the full development history. Reported improvements are relative to the respective previous builds.

# W55 Studio 1.0 — calibration methods and development results

The sections below preserve historical experiments and measurements, including methods that were later superseded. The labels r3–r19 identify internal experiment stages, not public releases. The active 1.0 implementation uses adaptive Lanczos-3, input-only cropping, synchronized comparison, and the final high-ISO NR refinement. These results are limited exploratory comparisons, not proof of exact camera emulation. See the README for current behavior.

## Initial calibration experiment

- Refined the generated noise shape at nominal ISO 100, 200, 400, 800 and 1000. Fine luminance grain is reduced, a bounded correlated luminance component is added, and correlated shadow chroma is adjusted by ISO. Existing signal-dependent gain curves, effective ISO mapping, noise-reduction algorithm and pipeline order are preserved. No new dependency or GUI control is required. Existing custom noise-gain calibrations retain the legacy noise shape.
- The fixed `--jpeg-reference bundled-standard` option now uses the exact quantization table pair and 4:2:2 sampling from W55hMULTI3072N.jpg. The adaptive Fine/Standard GUI options are unchanged: the single Standard reference does not establish a more accurate adaptive selection rule.
- No changes to color LUTs, optical model, source de-sharpening, output resizing, skin tone, exposure, contrast, AI setup or launcher.

## Validation

References: five original DSC-W55 still-life JPEGs (ISO 100/200/400/800/1000) and six ISO 100 resolution/quality chart JPEGs from the Imaging Resource DSC-W55 test series. All identify the camera as DSC-W55 in EXIF. No calibration reference pixels are included.

For each ISO, 14 neutral chart/background patches were sampled. Seven alternating patches were used to fit three bounded noise-shape coefficients, and seven other patches were held out. The model was tested on synthetic flat fields at matched rendered color levels, with native-pixel-scale noise/NR/texture, the existing Tungsten color LUT, default contrast, sharpening and the respective reference's JPEG quantization/sampling. A different random seed was used for holdout tests. The metric is mean absolute log ratio of predicted and observed RMS, with a 0.15 RGB-code-value stabilizer, across fine luma (pixel minus Gaussian 0.9), mid luma (Gaussian 0.9 minus subsequent Gaussian 2.5), and correlated chroma (Gaussian 1 minus Gaussian 5 on R-Y and B-Y). Lower is better.

| Held-out ISO | Baseline error | Updated error | Reduction |
| --- | ---: | ---: | ---: |
| 100 | 0.364 | 0.144 | 60% |
| 200 | 0.262 | 0.199 | 24% |
| 400 | 0.340 | 0.206 | 39% |
| 800 | 0.195 | 0.103 | 47% |
| 1000 | 0.233 | 0.138 | 41% |
| Mean | 0.279 | 0.158 | 43% |

Across ISO settings, fine-luma error fell 63%, mid-luma error 60%, chroma error 20%. Not every individual metric or patch improved (e.g. mid-luma at ISO 200). The independent resolution chart scene improved the combined metric at all six tested resolution/quality settings; no further resolution-specific processing was justified. These are limited flat-field statistics, not an overall camera-accuracy percentage. The references are processed JPEGs rather than RAW or paired clean source images; exact sensor statistics, fine-detail response and generalization to real photos remain uncertain.

## Regression checks performed

- Python syntax compilation; deterministic seeded noise at all five ISOs, seed variation, exact zero-noise bypass, exact legacy behavior without the new profile, and unchanged color LUTs for all scenes.
- Custom noise calibration compatibility; fixed Standard JPEG tables match the reference exactly; adaptive Fine and Standard selection unchanged on all 11 reference thumbnails; JPEG encoding/decoding and 4:2:2 sampling.
- End-to-end native 7M CPU render, all seven output dimensions, ISO switch, cached versus uncached image equality, and cached JPEG export.
- Linux virtual-display GUI startup smoke test with unavailable AI: AI checkbox correctly disabled, no Tk callback errors. Optional drag-and-drop package and actual CLIP model were not installed in the test environment. Native Windows launch, drag-and-drop, and AI-enabled operation remain untested.

The following sections document successive calibration experiments. Later experiments supersede earlier implementation choices where noted.


## Addendum — real-photo high-ISO validation

- Additional validation used five intact real-world DSC-W55 JPEGs, plus three edited PNG derivatives as qualitative-only examples. The intact JPEGs preserved camera-authored JPEG compression and DSC-W55 EXIF identity, but ISO 1000 was inferred from the reference-set provenance rather than directly read from embedded EXIF in this environment.
- On these real high-noise photos, both the baseline and the first calibrated build under-predicted chroma noise. The first calibrated build reduced chroma noise too much at the nominal ISO 1000 setting.
- A narrow follow-up adjustment increased only the ISO 1000 `chroma_factor` in `noise_shape` from 0.65 to 1.05. This improved agreement with the real-world reference photos while remaining more conservative than stronger settings that began to overshoot the archived ISO 1000 laboratory still-life.
- No other ISO settings or processing stages were changed in this follow-up build.


## Addendum r3 — mixed ISO references and lossless crops

- Nested EXIF confirms all five original JPEGs in the earlier high-ISO archive are ISO 1000. The three lossless PNG derivatives are also included in quantitative measurements at their stated original 7M pixel scale and ISO 1000. All patches containing pure black pixels were excluded; original JPEG quantization/sampling for these PNGs is unknown and approximated by the ISO 1000 laboratory JPEG.
- Additional mixed-ISO reference set: four ISO 320 flash 5M JPEGs, one ISO 640 non-flash 3M JPEG, and two ISO 800 non-flash 3M JPEGs. Intermediate ISO tests used interpolated noise-shape coefficients for diagnosis only; no new selectable ISO settings were added. ISO 320 results varied across photos; ISO 640 has only one reference. Neither justifies modifying other settings.
- ISO 800: 26 selected smooth patches from two real photos, and 12 from the laboratory reference. Simulated flat fields used two seeds, matching mean RGB and JPEG tables/sampling, an assumed scene LUT, and native-grid noise with output downsampling. Mean absolute log RMS error (0.15 stabilizer), averaging two chroma frequency bands, fell from 0.7474 to 0.5153 on the two real photos (31% reduction); laboratory chroma error changed from 0.1736 to 0.1752. Combined four-band error changed from 0.5134 to 0.3966 on the real photos and 0.1441 to 0.1448 on the lab reference. A stronger coefficient of 0.9 improved the real-photo score further but degraded the lab score more. Retain the conservative 0.65 coefficient (previously 0.35).
- ISO 1000 PNGs: 11 usable patches across three images; stronger chroma would improve their scores, but worsens laboratory agreement. Keep r2 coefficient 1.05. Natural texture, unknown original compression of PNGs, assumed scene LUT, small sample counts and possible related scenes limit confidence. These are development comparisons, not independent final validation or overall accuracy measures.
- Only ISO 800 chroma coefficient changed from r2; checked deterministic sensor output at all five selectable ISO settings and unchanged outputs at the four other settings; zero-noise bypass preserved. No new dependencies, source photos, or bytecode caches packaged. Native Windows and AI-enabled execution not retested.


## r4 — approximate fine chroma grain across ISO 100–1000

This experiment favors a conservative real-world approximation rather than requiring every lab sample to improve. The independent fine opponent-noise coefficient (previously 0.60 at all ISOs) is now bundled as 0.85, 0.85, 1.00, 1.00 and 1.10 for ISO 100, 200, 400, 800 and 1000 respectively. The correlated chroma coefficient, both luminance coefficients, NR algorithm, color profiles and remaining processing are unchanged. Existing custom noise gain profiles retain legacy behavior.

Candidate selection used the existing smooth-patch selector, synthetic flat fields at matched rendered levels, the existing LUT/contrast/NR/texture/sharpen stages, matching JPEG tables and output scale, and three opponent-color spatial bands (Gaussian differences 0.5–1.5, 1.5–4, 4–9 pixels). The loss is mean absolute log ratio of measured RMS with a 0.15 stabilizer. The second-seed verification below uses the actual r4 implementation on the same selected patches, not an independent scene holdout.

| ISO | Lab r3 → r4 | Real JPEG r3 → r4 | Cropped PNG r3 → r4 |
| --- | --- | --- | --- |
| 100 | 0.459 → 0.374 | 0.446 → 0.361 (54 patches) | — |
| 200 | 0.398 → 0.324 | 0.576 → 0.553 (1 patch) | — |
| 400 | 0.470 → 0.354 | — | — |
| 800 | 0.205 → 0.263 | 0.636 → 0.482 (26 patches) | — |
| 1000 | 0.302 → 0.394 | 0.809 → 0.687 (40 patches) | 1.149 → 0.935 (11 patches) |

Each lab ISO has 12 selected patches. There is limited independent evidence at ISO 200/400, PNG original compression is approximated, and natural texture contributes to measured fluctuations. At high ISO, lab error increases while real-world error falls; this is a deliberate compromise, not proof of universal accuracy. The fine chroma input coefficient is not a direct percentage of rendered noise.

Regression checks: syntax, deterministic sensor noise and seed variation at every ISO, exact zero-noise bypass, exact r3 output when the new field is absent, exact color LUTs, custom calibration compatibility, CPU render, cache equivalence, JPEG export. Native Windows and AI-enabled operation not retested. No reference images or caches included.


## r5 — reduce cloudy high-ISO luminance clumping

- This experiment targets the *spatial character* of luminance noise rather than its overall strength, reducing excessive spatial clumping.
- Only the correlated luminance component inside `sensor_noise()` changed. Instead of a single blurred random field, r5 mixes a finer and a broader blurred field, renormalizes the result, and applies a small level-dependent gain trim. This keeps correlation but breaks up the most uniform cloudy blobs. Fine luminance, chroma-noise coefficients, NR algorithm, color, optics, JPEG handling, GUI, and all ISO calibration values are unchanged.
- Limited validation: on the monkey ISO 1000 render, horizontal neighbor correlation in a smooth background crop fell slightly (approximately 0.9662 → 0.9648), and visual inspection shows a somewhat less cloudy background. Quick lab still-life checks at ISO 800 and ISO 1000 worsened only slightly on the existing four-band log-error metric (about 0.3365 → 0.3449 at ISO 800, 0.4152 → 0.4204 at ISO 1000, 14 sampled patches each).
- This is an exploratory refinement, not a fully re-fitted calibration. The complete reference battery and native Windows / AI-enabled execution were not retested.


## r6 — fine chroma residual survival

Only the fine opponent-color band in `noise_reduction()` is changed. The new bounded calibration field `chroma_tail_keep` restores a small fraction of the residual removed by the existing adaptive band filter, weighted smoothly by absolute residual / expected local noise standard deviation (transition 0.65–1.6). No independent speckle overlay, additional RNG draw, change in JPEG tables, or change in luminance filtering. Values for ISO 100/200/400/800/1000: 0.08/0.08/0.16/0.08/0.12. This is an RGB-domain approximation, not Sony's actual Clear RAW algorithm. Disabled when texture/noise amount is zero or when a legacy/custom noise-gain profile replaces bundled shape; bounded validation added.

Exploratory comparison: uniform fine residual retention, shadow-weighted retention and magnitude-weighted retention on selected 64x64 relatively smooth near-neutral patches. The latter was selected for stronger-deviation survival. 107 patches (40 lab, 62 real JPEG, 5 lossless PNG) from the reference sets, matched approximate mean RGB, output resolution, scene LUT and JPEG tables/subsampling (PNG original compression unknown, approximated with ISO 1000 lab tables). No independent holdout; verification used actual packaged function and another seed (83 vs 47). Four chroma RMS bands: residual from Gaussian 0.7, and Gaussian differences 0.5–1.5, 1.5–4, 4–9 pixels. Mean absolute log ratio with 0.15 stabilizer, lower is better. Real photo fine-band error 0.575 → 0.462 (19.7% reduction); four-band real error 0.529 → 0.481 (9.1% reduction); lab four-band 0.296 → 0.327 (10.4% increase); pooled four-band 0.442 → 0.423 (4.2% reduction). ISO 1000 real JPEG+PNG fine-band 0.912 → 0.647; ISO 1000 lab fine-band 0.388 → 0.732. The real ISO 200 image contained no eligible patches, no independent ISO 400 real reference. Natural texture and approximate LUT, compression and noise/exposure conditions limit identification of true noise. High ISO tradeoff is deliberate and significant, so r6 is an experimental alternative, not a proven universal accuracy improvement.

Regression: syntax parsed, exact sensor RNG output and seed determinism at all five ISOs relative to r5, noise=0 and NR=0 bypass behavior, exact legacy NR with no new profile, pre-color luminance agreement within 2e-6 linear RGB, all scene LUTs identical. End-to-end CPU render of the demonstration photograph at ISO 1000, requested 5M (actual 1924x2565 due no-upscale policy), cache repeat equality, adaptive JPEG encode/decode. Native Windows and AI not tested. No source photographs or bytecode in package.


## r7 — output-resolution response and processing research

### VGA final resampling (later superseded)
The 640×480 mode now uses antialiased bilinear final downsampling (only when both axes shrink). All other modes and the source-to-sensor resize retain Lanczos-3. Legacy Sharpen stays in its current place and is unchanged. The final-cache key includes the selected resampling kernel, preventing accidental reuse between output modes with the same geometry. No other processing coefficients were changed.

Test: resize the reference W55hMULTI3072F and 3072N JPEGs to the size of the real W55hMULTI0640 reference; use its quantization and sampling. Measure six selected chart edges (two bar edges and four diamond edges). Fit edge positions across scanlines, orient to dark-to-light, estimate the 10–90% transition width and normalized halo deviation from the plateaus. This is a relative resizing comparison using already-processed JPEGs, not an absolute optical MTF or a reconstruction of Sony firmware. The diamond scan widths are not corrected for edge angle; the same method is used across each compared version. Single scene, small sample, JPEG confounding. Both source versions favor bilinear over Lanczos on these edge metrics:

| Source | Mean absolute width error (output px), Lanczos → bilinear | Mean absolute halo error (percentage points), Lanczos → bilinear |
| --- | --- | --- |
| 7M Fine | 0.443 → 0.072 | 1.820 → 0.200 |
| 7M Standard | 0.546 → 0.230 | 1.825 → 0.282 |

Bicubic, box, area and Gaussian-prefiltered Lanczos were also compared; bilinear gave the smallest width error on the Fine source and the strongest combined edge match across both. A separate 12-patch flat-field check (mean absolute log ratio RMS error with 0.15 stabilizer) had mixed noise results: Fine luma 0.120→0.114/chroma 0.192→0.153, Standard luma 0.155→0.130/chroma 0.169→0.239. This is an edge-response improvement, not a guarantee of improved VGA noise or universal accuracy. Extra post-resize sharpening on other output modes was not sufficiently supported (5M/3M edge halos tended to worsen; 2M results mixed; single chart). No extra sharpening stage was added.

### Experiments not retained
- CFA-style prototype: assume an RGGB lattice, generate per-site photon/read residuals with the existing effective (not physically measured) coefficients, optionally filter same-color subgrid residuals, then bilinearly interpolate the residuals. Use the existing source color and downstream RGB stages, bypassing the existing RGB noise/NR pair for this prototype. 56 selected flat patches (20 lab, 36 real/cropped), one seed, approximate matched color and JPEG encoding. Best tested variant (0.4 same-color smoothing blend, 0.7 residual amplitude) improved the real-photo combined six-band log RMS error from 0.4614 to 0.3991 but worsened lab from 0.3347 to 0.5986 and overall from 0.4161 to 0.4704. Fine chroma also worsened overall. Do not ship a new mosaic or Clear RAW implementation from this evidence. This does not establish that the real camera's processing is inferior, only that the prototype is insufficient. Actual Sony CFA arrangement, RAW noise levels and NR/demosaicing coefficients remain unverified here.
- ISO-dependent saturation: the same-scene W55 still-life series uses the same manual white balance and aperture. Chart patch chroma shifts relative to ISO 100 grow at ISO 800/1000 (mean absolute RGB-minus-patch-mean shift about 3.87/6.58 code values). Tested selective saturation reduction after the current flat-field render, with an approximate inversion to match the ISO 100 chart. For example, 0.08 compression at ISO 800 and 0.12 at ISO 1000 reduced held-out colored-chart opponent error from 4.881 to 2.988 and 6.938 to 3.383 respectively. But seven additional same-scene fabric/thread patches worsened (2.786→3.328 and 2.646→3.539). These extra samples are affected by texture, focus and possible spatial misalignment. Not enough evidence to modify global color or AWB. Existing color LUTs and skin-tone controls remain intact.
- Dynamic range and highlight clipping: existing Headroom and Highlight Glow controls already address these effects. The new W35 published dynamic range measurements cannot uniquely determine the W55's tone curve from a rendered input. No paired RAW/exposure-bracket reference, so no change. Texture pooling and optical stages also remain unchanged.

### Regression checks
Python compilation; all five ISO sensor-noise, NR, legacy-sharpen outputs and all scene LUTs exactly equal to r6 in deterministic function tests. Full CPU render of the demonstration photograph at ISO 1000; cached VGA output and JPEG export verified; all six other output modes compared pixel-for-pixel against r6 using the same cached native rendered data; VGA crop/stretch/preserve geometry checked. Preserve mode retains the VGA pixel budget rather than a strict maximum side length. Native Windows and AI-enabled operation were not retested. No calibration reference photos are distributed.


## r8 — preserve Lanczos; independent W35 check

- The r7 VGA-specific bilinear experiment was reverted. All final output modes use the original antialiased Lanczos-3 float-channel resampler. The source-to-sensor resize was never changed by r7. Preserve all existing sliders and controls. The entire `w55_studio.py` is restored byte-for-byte from r6; all other runtime code and bundled calibration files are also identical to r6. The r7 research documentation remains as historical context, not an active rendering change. Neither Lanczos nor antialiased bilinear guarantees absence of every aliasing artifact.
- W35 validation: all seven W35 reference JPEGs carry DSC-W35 EXIF, ISO 100/200/400/800/1000 (1/2/1/1/2 images respectively). Four of seven have exact quantization table pairs AND chroma subsampling matches in the W55 JPEG reference collection; three do not. This supports overlapping encoding choices, not identical firmware.
- Independent W35 noise diagnostic: 39 selected smooth, near-neutral 64x64 patches, up to two per brightness bin per image. Synthetic flat fields at approximate matched rendered RGB levels, 144-pixel sensor-grid simulation, native-size scale and matching JPEG tables/sampling, two seeds (29 and 83). Daylight/Night scene LUTs assumed for non-flash photographs. Six-band mean absolute log RMS error (0.15 stabilizer), averaging four chroma and two luma bands: existing r6/r8 model 0.4629, prior CFA research prototype (0.4 smoothing, 0.7 amplitude) 0.5129, stronger amplitude 1.0 variant 0.5883. Both mosaic variants improve the cave and theatre photos but worsen several other references. Retain the existing model, do not transfer W35 tuning indiscriminately.
- ISO 1000 fine chroma RMS in selected cave patches: observed 5.766 vs existing model 0.778; statue: observed 0.550 vs model 0.547. ISO 800 theatre: 1.937 vs 0.750. These are output RGB-code-value spatial statistics, not pure sensor noise estimates: scene texture, illumination, white balance, processing and compression differences remain confounders. The W35 is a secondary camera reference and not a substitute for the W55.
- No other calibration changes. Verified all runtime ZIP members byte-identical to r6 and Python syntax, ZIP integrity, direct float resampling checks and a CPU render/export/cache smoke test as recorded in this revision. Native Windows and AI-enabled operation not retested. No calibration reference photographs are distributed.


## r9 — antialiased bilinear and ISO-dependent legacy acutance

In this experiment, all six explicit photographic Lanczos resampling sites used Pillow's BILINEAR kernel: imported sensor view, float-channel source-to-sensor and final crop/output resampling (shared helper), both optional preview thumbnails, source thumbnail and zoom tile display. Downsampling uses Pillow's scale-aware antialiasing; enlargement is ordinary bilinear interpolation. This positive-weight kernel does not create overshoot on bounded source values, but cannot eliminate every aliasing or stair-step artifact, and may soften fine detail compared with Lanczos. Internal analysis/statistics and optical remap/glow-field interpolation are not changed. The native-size identity path and all aspect-ratio/upscale-cap logic are retained. The change is a rendering-quality choice, not a claim that the W55 firmware uses bilinear for all sizes.

### Legacy Sharpen refinement

The existing slider, range, default and processing order are preserved. The existing sharpening amount is multiplied internally by `1 - 0.4 * (ISO - 100) / 900`, reducing the acutance strength and its correction cap progressively at higher ISO. ISO 100 and amount=0 remain exactly unchanged within this stage. No additional sharpening or blur stage is introduced. Existing Compact Texture, NR, sensor noise, tone, optical, color and JPEG profiles remain unchanged.

Research: native ISO 100 Fine and Standard W55 resolution-chart edge profiles show genuine small halos (roughly 4–7% of step contrast on three selected long bar edges), distinct from resampling ringing. Ideal step/blur/sharpen fits were not reliable enough to recalibrate the low-ISO stage (unknown optics, edge phase, JPEG effects, unreliable diagonal profiles). Keep ISO 100 unchanged.

For high ISO, compare coherent luminance detail in repeated W55 still-life exposures. 22 manually located fabric/thread/label/other patches per ISO; affine registration at reduced scale, integer patch extraction, local phase correlation and Fourier subpixel translation to avoid the extra blur from bilinear registration. Regress the registered higher-ISO band on corresponding ISO 100 band; normalize by coarse (Gaussian 5–12 px) transfer. Three evaluated bands: raw minus Gaussian 0.85, Gaussian 0.85 minus 2, Gaussian 2 minus 5. Use processed ISO 100 luminance as a surrogate input (not clean RAW), compare simulated ISO 100 and target ISO outputs from the same patch with native-scale sensor noise/NR/Compact Texture/Legacy Sharpen and reference JPEG tables and subsampling; no additional optical or color transform in this luminance-stage diagnostic. Metric: mean absolute log ratio of predicted and observed normalized transfer, stabilized by 0.03. Earlier bilinear-registration experiment exaggerated fine-detail loss; corrected Fourier alignment retained the direction of result. Candidate sweep compared lower and higher sharpening, and stronger texture pooling. More texture pooling also helped some regions but did not justify adding a second change. Chose conservative 0.4 ISO-dependent sharpening attenuation rather than the more aggressive 0.7 candidate. No claim of original Sony gain values.

Verification used 22 separately located patches per target ISO and two new seeds (117 and 313), comparing the actual r8 and r9 sharpening functions. These are separate patch samples within the same lab scene, not an independent scene validation; some patches may overlap. The experiment is grayscale only, is sensitive to registration and JPEG compression, and reprocesses a processed low-ISO image; it does not measure absolute MTF or sensor response. Values rounded to 3 decimals:

| ISO | r8 error | r9 error |
| --- | ---: | ---: |
| 200 | 0.181 | 0.181 |
| 400 | 0.249 | 0.240 |
| 800 | 0.366 | 0.345 |
| 1000 | 0.296 | 0.277 |

Flat-patch guard test: 71 patches from W55 laboratory references and real JPEGs/crops at ISO 200/400/800/1000; seed 317; matched levels, assumed scene LUTs, reference JPEG tables and target scaling (bilinear in both candidates). The six-band mean absolute log RMS error (0.15 stabilizer) changes 0.496882 → 0.498276; fine-chroma error 0.573218 → 0.573362; four chroma bands 0.525560 → 0.525820; two luma bands 0.439525 → 0.443188. Thus noise metrics are nearly unchanged, not improved; a slight luma regression is accepted for the modest coherent-detail improvement. Total output noise can still change with resampling, which was deliberately held fixed in this isolated sharpening comparison. Real scene validation of sharpening remains limited by absence of paired clean sources.

### Regression checks

- Exact equality of r8/r9 sensor noise, noise reduction and color LUT outputs at all ISO settings on test arrays; Compact Texture exact. Sharpen zero bypass and ISO-specific scaling match expected r8 function output.
- Float-channel bilinear enlargement, reduction and mixed-axis resampling match Pillow exactly on a step field; no overshoot; exact same-size bypass. This is not a guarantee of no aliasing or halos elsewhere in the pipeline.
- CPU full sensor-grid render of the demonstration photograph at ISO 1000; all seven output modes, JPEG decoding and dimensions, cached output equivalence, crop/stretch/preserve geometry and no-upscale cap passed. Syntax and archive integrity checked. Native Windows and AI-enabled operation not retested.
- Further sensor-mosaic/NR, ISO-dependent color, headroom, highlight glow, optics and source de-sharpening changes deferred; no new evidence from this revision sufficient to justify modifying these. Existing r7/r8 experiments remain recorded above. Calibration reference photographs, caches and model files are not distributed. ## r10 — direction-dependent resampling and portable preferences

This experiment adopted Lanczos for actual enlargement and antialiased bilinear for reduction, independently of the export-upscaling option. Direction-aware helper covers source-to-sensor, float final output and preview zoom; thumbnails still use bilinear. Mixed stretches reduce the shrinking axis first, enlarge the other axis second. The existing sensor grid may internally enlarge a small input even when output enlargement is off; output size caps remain unchanged. No noise, color, optics, NR, sharpening or calibration values were changed.
Preferences are now installation-local (preferences.json next to w55_studio.py). Old external settings are not imported or deleted. Upscaling remains a session preference (including Auto and batch) but is not saved or restored.

Verified: exact Pillow filter comparisons for enlargement, reduction, crop enlargement, mixed-axis scaling and unchanged dimensions; local preference path, stale upscaling preference ignored and not saved; native-grid CPU render/export/cache off-on-off (320x240, 640x480, 320x240); identical sensor noise and Legacy Sharpen at all five ISO settings. Native Windows GUI and AI-enabled operation not retested.


## r11 — ISO 1000 residual noise spectrum

To reduce residual blotchiness, this experiment tested alternative reductions of low-frequency content in the generated luminance and chroma fields, using 77 smooth patches (10 W55 lab, 39 W55 original JPEG, 14 lossless W55 PNG crops, 14 W35 JPEG). The simulations used matched mean color, estimated scene LUT, reference JPEG tables and output scale; PNG original compression is approximated. Natural texture remains a confounder.

Retained a modest experimental ISO 1000-only change: subtract 12% of the Gaussian-smoothed luminance noise and 22% of the Gaussian-smoothed chroma noise (sigma 2.4 native pixels), then apply respective gains 1.08 and 1.15. This operates on generated noise only, before existing NR. It does not smooth the source or change the NR algorithm. In the second exploratory sweep (seed 83), the six-band mean log RMS error changed from 0.589 to 0.529 on original W55 JPEGs, 0.584 to 0.524 on PNG crops, 0.554 to 0.549 on W35, and 0.394 to 0.421 on the lab reference. This is candidate selection on the same scenes, not independent validation.

Full 3072x2304 renders of a Canon EOS 600D ISO 100 test image, processed at simulated ISO 1000, Daylight, source soften 0.4, fixed bundled Standard JPEG, two seeds 55/91. Difference divided by sqrt(2) isolates seed-dependent fluctuations in a selected sky crop. Fine/broad luma RMS changed 3.279/1.343 to 3.860/1.379; fine/broad chroma RMS changed 1.972/1.735 to 2.885/1.676. The broad luma RMS slightly increased, so this is not a universal reduction of all blotches; the fine-to-broad balance improves.

Verified deterministic sensor output, exact zero-noise bypass, exact legacy behavior without the bundled noise shape and exact sensor output at ISO 100/200/400/800. Both revisions rendered and encoded full-size JPEGs at two seeds. No other code or calibration settings changed. Native Windows and AI operation not retested. No reference photos or cache files distributed.

## r12 — ISO 1000 channel-dependent shadow noise

No changes were made to ISO 100, 200, 400 or 800. All reference JPEGs are already processed by the camera, including in-camera NR, demosaicing, color/tone and JPEG encoding. Cropped PNGs retain original decoded pixels but cannot recover RAW or the original quantization tables. Use them as residual-noise targets, not sensor measurements. The painted area was excluded by rejecting patches with pure-black pixels.

Tested several variants of blue-opponent residual noise after r11's spectrum shaping, before existing NR. Unbounded amplification caused substantial local mean blue lift; a strong signal/noise headroom gate suppressed almost all benefit on cropped references. The retained approximation adds a smooth, shadow-dependent increase to existing B-Y noise, with an additional fine-frequency component and a small noise-dependent black-level compensation. It fades out at the black floor and in brighter areas. No new random draws or postprocessing overlays; generated blue noise only, with existing green-channel luminance reconstruction. This does not claim to implement Sony's WB or clamp circuitry. Gains .35 (existing field), .25 (fine residual), .075 (bias correction scaled by sigma and blue headroom), and smooth gates .018–.12 in linear luma and .12–.8 in blue/green signal-to-effective-noise ratio. Calibration profile unchanged. Custom/legacy profile without noise_shape bypasses this correction, as before.

Validation: 71 selected 64x64 relatively smooth patches, 32 W55 originals, 18 lossless PNG derivatives, 13 W35 originals, 8 W55 ISO 1000 lab patches. Match patch mean RGB approximately using scene LUT (Night assumed for everyday shots, Tungsten for laboratory), simulate flat fields through sensor noise, NR, compact texture, LUT, contrast, sharpening and size-appropriate resampling/JPEG. PNG tables approximated with lab JPEG. Three Gaussian-difference bands (.5–1.5, 1.5–4, 4–9 pixels) for R-Y and B-Y, plus two luma bands (pixel minus Gaussian .9, Gaussian .9 minus Gaussian 2.5). Loss = mean absolute log ratio of measured RMS with .15 stabilizer. Candidate selection and compensation test use seeds 117 and 313, not independently held-out scenes. Earlier variants tested seeds 29/83. On selected patches, final candidate:

| Reference | Patches | r11 combined | r12 combined | r11 fine blue | r12 fine blue |
| --- | ---: | ---: | ---: | ---: | ---: |
| W55 originals | 32 | .501 | .463 | .735 | .477 |
| W55 lossless PNG | 18 | .585 | .529 | .778 | .476 |
| W35 originals | 13 | .613 | .593 | .915 | .809 |
| W55 lab | 8 | .606 | .686 | .924 | 1.287 |

Lab agreement worsens, deliberately accepting a conservative real-world-oriented tradeoff to improve agreement with everyday ISO 1000 references. This is not a universal camera accuracy increase. Mean RGB code-value shift across all patches approximately (+.05,+.20,0.00), maximum absolute blue shift across individual patches approximately 2.69. Mean compensation is approximate and does not guarantee no tint on arbitrary inputs. Natural textures, JPEG quantization, uncertain scene WB, and non-independent patches limit inference. Fine blue remains below some references, and broad noise is not removed altogether.

Regression verified on actual implementation: exact deterministic sensor noise at all five ISO settings, differing seeds, exact zero-noise bypass, exact r11 results at ISO 100–800 and with no bundled noise_shape, exact r11 results for black and bright test fields. Native 3072x2304 synthetic shadow-chart CPU render, bundled Standard JPEG encoding/decoding and cache equivalence passed. Native Windows and AI operation not retested. No calibration reference photographs are distributed.


## r13 — ISO 1000 tonal response and dynamic range investigation

- The 60 dB Jenoptik ICX629 module figure (approximately 9.97 stops) is NOT a measured W55 JPEG dynamic range. Reviewed's W35 chart test reported about 7 EV at ISO 100 and 6 EV at ISO 200; different noise thresholds and acquisition conditions make these numbers unsuitable as a fixed hard limit. Source photographs are already rendered, so the input RGB values cannot be treated as true scene exposures.
- Registered the five original W55 lab still-life photographs to ISO 100 using translation ECC (all correlations >0.9994). Exposure products ISO × shutter time were constant, aperture f/5.0. Neutral chart samples show a small ISO 1000 reduction in upper-mid/highlight brightness but a rise in the darkest patch. Other tonal differences and small registration/lighting differences remain possible.
- Selected 119 smooth, approximately neutral non-chart patches across brightness bands, split by spatial blocks. Numerically inverted the deterministic ISO 100 tone response to estimate the matching input RGB. Then compared ISO 1000 candidates with the real ISO 1000 patch medians, using actual noise, NR, compact texture, color LUT, contrast, sharpen and matching reference JPEG tables/sampling. Flat fields approximate the signal statistics, not the underlying subject texture. At the second pair of seeds, 47 and 97, held-out RGB median absolute error (mean of channel absolute errors, 0–255 scale) decreased from 3.461 to 3.092 (10.7%); training error 3.218 to 2.739. In an additional deterministic check on 12 non-neutral patches, the selected small correction reduced RGB MAE from 6.059 to 5.986 and luma MAE from 2.379 to 1.880; a larger correction regressed RGB MAE. These are same-scene patch tests, not independent camera-wide validation.
- Retained correction: at ISO 1000 only, limited_headroom() includes a small attenuation of middle and upper tones, gated away from very dark shadows. At the default 0.9 setting the maximum additional linear-light attenuation is 2.5%; zero DR loss bypasses the entire stage. It works before saturation, noise, NR and the existing post-capture contrast, without changing their implementations or the slider ranges. No changes to ISO 100–800 headroom or any sensor noise coefficients. Actual ISO 1000 noise can still respond to the slightly different signal levels.
- Dynamic-range development probe: independent 96x96 linear RGB flat fields from 1 down to 2^-12, quarter-stop steps, two seeds, simulated sensor grid scale 1, daylight color, default controls, generic quality-94 4:2:2 JPEG. The largest contiguous interval with mean >1 code, fewer than 2% luma codes >=250, local mean slope >=1 code/stop, and noise std <= local slope yielded 9.5, 8.25, 8.0, 7.5 and 7.0 stops at ISO 100, 200, 400, 800 and 1000 respectively. This is a synthetic low-quality discernibility proxy, not an Imatest/EMVA result, not a sensor measurement, and not directly comparable to the W35 review. In ISO 1000 tests, HDR rollback .5 changed the proxy to 6.25, adding +.5 EV to 6.5; adding contrast .5 gave 6.5; disabling DR loss with default other controls gave 7.5. No artificial cap or new slider implemented.
- Regression checks: exact equality of sensor_noise outputs at all five ISOs and of headroom at ISO 100–800; zero headroom bypass at all ISOs. Neutral capture tone and contrast were finite, black-preserving and monotonic across 405 combinations of ISO, HDR, midtone EV, DR loss and contrast (noise and LUT excluded from monotonicity check). Actual full-resolution 3072x2304 ISO 1000 render of Canon example with HDR .5, EV +.5, DR .9 and contrast +.5 passed matching cached render and JPEG decode. Native Windows and AI-enabled operation not retested.


## r14 — scene-dependent ISO 1000 blue shadow grain

- Reopened the original W55 and W35 reference archives. Nested EXIF gives LightSource=1 (daylight) for the W55 still-life, and LightSource=3 (tungsten) for the indoor portrait. These are capture/WB hints, not spectrometer measurements. Earlier still-life noise simulations assumed Tungsten; this experiment tests Daylight as well. Most everyday references report unknown illuminant/auto WB, so their true illumination and Sony NR settings remain unresolved. The W35 outdoor statue is treated as daylight based on scene content, not a confirmed illuminant tag.
- Tested scaling only the r12 empirical extra blue-opponent shadow noise and its compensating offset, without changing the existing base blue noise, red noise, luma generation, NR or tonal processing. Initial comparison used 77 unique patches (85 patch/LUT cases because the 8 lab patches were evaluated twice) from 12 photographs/crops, two seeds 193/347; the full boost was generally better for the W55 everyday pictures and tungsten portrait, whereas reducing it was better for the daylight still-life and W35 outdoor statue. PNG original JPEG tables approximated. Initial tone inversion did not include headroom, so the follow-up corrected that approximation.
- Follow-up used 31 non-overlapping 64x64 patches on a shifted grid within three previously used scenes, three different seeds 271/419/523, matched mean RGB with approximate deterministic headroom and LUT inversion, then applied the real noise/NR/texture/color/contrast/sharpen, resolution and JPEG pipeline. Eight-band mean absolute log RMS error (0.15 stabilizer):

| Reference | Patches | Full r13 boost | Half boost |
| --- | ---: | ---: | ---: |
| W55 daylight still-life | 12 | 0.805 | 0.778 |
| W35 outdoor statue | 9 | 0.328 | 0.300 |
| W55 tungsten indoor portrait | 10 | 0.401 | 0.407 |

- Fine blue error on the daylight still-life fell 1.399 -> 1.268 and on the statue 0.402 -> 0.267. The still-life remains substantially overpredicted in blue noise; the adjustment is modest, not a complete solution. The indoor portrait combined blue-band error rose 0.383 -> 0.402 if its boost was reduced. The two daylight scenes and one tungsten scene are too few to establish a universal illuminant/noise law; these are spatial holdouts, not new independent scenes. Reference texture and assumed white balance, tone inversion and JPEG processing limit identification of sensor noise. Do not equate program scene labels with measured illuminant.
- Retain half of the extra r12 blue-shadow correction at ISO 1000 in the existing Daylight mode only. All other scene modes, including Night and Tungsten, preserve r13. Auto uses the selected scene from the existing detector, with no change to scene selection. No new controls. Capture-stage cache key includes the selected correction scale, so changes of scene cannot reuse an incompatible capture. Legacy/custom profile without bundled noise shape remains unchanged.
- Regression checks: exact equality with r13 sensor output at all five ISOs when correction scale=1, exact equality for lower ISOs even with scale=.5, zero-noise and legacy bypass, deterministic noise. Actual 3072x2304 Canon render, repeat cached render, Daylight/Night/Daylight cache invalidation and return to pixel-identical Daylight output, bundled Standard JPEG encoding and decoding passed. Native Windows and AI-enabled execution not retested. No reference photos, caches or model files included. ## r15 — scene fallback improvement and processing cross-check

- The original CLIP detector was retained because the statistical fallback had not been shown to match it. CLIP model, prompts, confidence thresholds, metadata precedence, AI installation/repair launcher, saved AI preference and default (enabled when available) are unchanged from r14. No additional ML model or dependency. The existing --skip option still allows startup without AI. No claim that the heuristic matches CLIP.
- Refined only `heuristic_scene`: require stronger evidence for Overcast, recognize a large bright blue upper region as Daylight, and recognize shaded vegetation even when sky is absent. Existing night and tungsten criteria, EXIF flash/tungsten precedence, all manual scene profiles and high-confidence CLIP decisions unchanged. An exploratory fill-flash exception was rejected because bright blue images alone do not establish ambient/flash contribution.
- Visually labeled 26 reference/source JPEGs with broad acceptable profile families (e.g. Daylight or Overcast for outdoor daylight). Excluded ambiguous blurry/painted images, duplicate portrait exposure, and chart series. Match count 17/26 -> 20/26; W55 house, W35 cat and rock carving moved from Indoor daylight to Daylight; one W55 outdoor portrait moved from Overcast to Daylight (both counted acceptable). These are subjective scene-family labels, same-set exploratory tuning, not measured white balance or independent classification accuracy. No real CLIP execution available for comparison. Remaining six mismatches illustrate why replacing CLIP is not justified.
- Broader processing test: 36 128x128 texture patches per target ISO, stratified brightness and spatial blocks, from the controlled W55 still-life series. Global translation ECC and local phase correlation/Fourier alignment, three spatial detail bands normalized by coarse transfer, processed ISO100 luma surrogate, actual noise/NR/texture/sharpen/JPEG stages, two random seeds per spatial group. Tested ISO-scaled increases of Compact Texture (20% and 50% at ISO1000), NR +/-10%. On the second spatial group, the current -> stronger NR normalized detail error was 0.0650 -> 0.0645 (ISO200), 0.0855 -> 0.0780 (ISO400), 0.2029 -> 0.1826 (ISO800), 0.1498 -> 0.1271 (ISO1000). Stronger texture pooling had little benefit (ISO1000 0.1498 -> 0.1465). This grayscale diagnostic does not establish absolute optics or true scene detail.
- Cross-check on 114 selected smooth patches from ISO800/1000 W55/W35 JPEGs, two seeds, matching approximate mean color, resolution and JPEG tables/sampling, existing scene profiles. Eight noise bands, mean absolute log RMS error with 0.15 stabilizer (lower better):

| Reference group | Current | NR +10% at ISO1000 | Compact Texture +50% at ISO1000 |
| --- | ---: | ---: | ---: |
| W55 laboratory still-lifes (20) | 0.4775 | 0.4567 | 0.4786 |
| W55 indoor portrait (8) | 0.4914 | 0.4838 | 0.4947 |
| Real W55/W35 JPEGs (86) | 0.5398 | 0.5701 | 0.5431 |

- Stronger NR raises real-world fine-luminance error 0.5500 -> 0.6315 and fine-chroma error 0.7081 -> 0.7536, indicating excessive fine-grain suppression. Do not retain either processing candidate. Natural texture, approximate scene profiles, registration and non-independent patches limit interpretation. Optics, glow and source softening reviewed; no new identifiable calibration supported by existing processed JPEGs. No changes to any sliders, rendering stages, sensor noise, tone curves, or calibration data. Manual processing is unchanged.
- Regression: exact equality of audited rendering functions and calibration data; actual native-grid ISO1000 manual render to VGA compared pixel-for-pixel with r14 and repeated with cache, adaptive JPEG decoded correctly. Seed determinism, finite NR and zero-effect bypass checked across all five ISOs. Local preferences preserve AI selection and ignore previous upscaling preference on startup. Actual CLIP inference and native Windows untested. Model files, calibration reference photographs and caches are not distributed.


## r16 — scale-adaptive non-ringing photographic downsampling

To reduce aliasing across output sizes, this experiment replaced the previous standalone Pillow bilinear reduction with a positive separable Gaussian prefilter followed by Pillow's existing antialiased bilinear resize. Gaussian sigma is 0.28 * sqrt(max(0, ratio^2 - 1)) in input pixels, calculated separately for each reducing axis; negligible kernels are skipped. No negative-lobe filter is used on reducing axes. Actual enlargement (including internal sensor-grid enlargement and display zoom) retains Lanczos; mixed-axis stretches reduce before enlarging. Full-size uncropped images are not resampled. The same helper handles source import, float sensor preparation, final export and photographic thumbnails/preview tiles. Internal analysis/AI-model preprocessing and algorithm-specific interpolation in effects are intentionally unchanged. Existing source dimensions, crop and export upscaling preference behavior remain unchanged.

Synthetic sinusoidal grating validation used 384-pixel float inputs, four orientations, frequencies 0.15–2.0 cycles per output pixel, omitting gratings beyond the input Nyquist limit along either axis, and excluding six output border pixels. Mean-square-root residual amplitude on gratings exceeding the output Nyquist limit along either axis was compared with old Pillow bilinear. Results (ratio, old RMS, new RMS, relative reduction): 1.185x 0.3492 / 0.3492 (0%); 1.5x 0.2340 / 0.2287 (2.3%); 1.882x 0.2210 / 0.1781 (19.4%); 2x 0.1720 / 0.1310 (23.8%); 3x 0.2019 / 0.1272 (37.0%); 4.8x 0.1628 / 0.0999 (38.6%); 8x 0.1602 / 0.0968 (39.6%). These are synthetic alias-amplitude measurements, not universal image-quality scores. All tested step edges showed no new overshoot within numerical tolerance. At 4.8x mean in-band amplitude decreased from 0.6039 to 0.5041 and the 10–90% step-edge width increased from 1.35 to 1.73 output pixels: stronger antialiasing trades off sharpness and may also reduce visible output grain. Does not eliminate all aliasing or halos already present in the input, added by sharpening, or introduced on enlarging axes.

Regression tests: same-size and pure Lanczos enlargement exactly match the old resize for RGB and float inputs; mixed-axis and fractional crop geometry; photographic thumbnail bounds; all seven output modes rendered and exported, with cached repeat renders and decoded preview sizes checked; verified import and float sensor preparation on larger and smaller source images. Native Windows and real CLIP execution not retested. No noise/calibration/profile changes, new controls or dependencies. The new shared filter is an image-quality choice, not a claim that the W55 uses this precise algorithm.


## r17 — nondestructive input crop with mouse controls

- Crop mode now extracts the selected integer-pixel rectangle from the untouched oriented original before source analysis, input de-sharpening, proportional native sensor-grid resize and all camera effects. It no longer crops the already-processed sensor image. Crop mode caps export dimensions to the cropped input when upscaling is disabled. Preserve and Stretch keep their existing framing. The original comparison image remains uncropped.
- Mouse-wheel zoom (1–16× relative to maximum crop, anchored near pointer), drag repositioning, reset, cancel and apply. Store normalized center and zoom, never overwrite the original. Aspect-ratio changes recalculate from the original, preserve the requested center as far as boundaries allow, and are reversible; same-ratio modes retain exactly the same rectangle. Portrait orientation is automatic. New input resets the crop, batch applies relative framing after confirmation, and explicit Auto analyzes the crop. Manual effect settings are preserved during ordinary crop edits. Crop identity invalidates source/analysis/render caches. CLI supports --crop-view while keeping --crop-position.
- Validation: 147 geometry combinations (seven sizes, seven input shapes, three crop states), exact integer aspect where representable, cap and upscale geometry; full native-budget ISO 1000 render matches independently cropped input pixel-for-pixel and cached JPEG preview decodes identically to export. The longer repeated full-grid test timed out after these checks; a reduced-grid run passed aspect-change cache invalidation and return-to-original-crop identity. Linux virtual-display test (reduced grid, AI unavailable) exercised file import, scroll-wheel zoom, mouse drag, crop acceptance and 16:9 mode switching. Native Windows, installed CLIP inference and native drag-and-drop were not tested. No image-processing coefficients, AI model or resizing algorithms changed.


## r18 — Lanczos-3 with strengthened adaptive antialiasing

Design objective: suppress aliasing and moiré while accepting limited ringing. Compared Pillow Lanczos-3, mathematical normalized separable Lanczos-2 and Lanczos-4 prototypes, and the actual r17 Gaussian + bilinear implementation on sinusoidal test patterns and hard edges. Plain Lanczos-4 had lower residual alias amplitude than plain Lanczos-3 in the sampled 1D stopband, but stronger enlargement ringing, and plain Lanczos-3/4 both had higher alias amplitude than r17 at large reductions. Retained the existing Pillow dependency and Lanczos-3 with a stronger scale-dependent prefilter, rather than a new custom Lanczos kernel.

The prefilter uses sigma=max(0.40*sqrt(max(0,ratio^2-1)), 0.40*min(1,max(0,ratio-1)/0.15)) in source pixels for each reducing axis, with the existing near-identity bypass. Same-size full-frame and enlargement-only results unchanged. All photographic resize paths use the shared helper; numerical processing maps and scene-analysis sampling retain their own filters.

Two-dimensional synthetic grating validation on actual r17/r18 helpers (six orientations, 15 stopband frequencies, six passband frequencies per orientation, interior RMS amplitudes; only sample frequencies with at least one component exceeding destination Nyquist in the stopband). Passband amplitude averaged over 10–85% of directional destination Nyquist. Edge overshoot is maximum excursion above or below a unit hard step over ten offsets; float planes before clipping. These are exploratory tests used to select the filter, not an independent validation of physical camera accuracy.

| Ratio | Alias RMS r17 → r18 | Mean passband amplitude r17 → r18 | r18 maximum step overshoot |
| --- | --- | --- | --- |
| 1.18 | 0.3320 → 0.2758 | 0.7617 → 0.8777 | 7.60% |
| 1.5 | 0.1883 → 0.1481 | 0.7464 → 0.8646 | 5.72% |
| 2 | 0.0905 → 0.0706 | 0.6946 → 0.7904 | 3.47% |
| 3 | 0.0838 → 0.0514 | 0.7112 → 0.7661 | 3.28% |
| 4.8 | 0.0712 → 0.0481 | 0.6902 → 0.7553 | 2.98% |
| 8 | 0.0696 → 0.0469 | 0.6873 → 0.7510 | 2.86% |

The r17 positive kernel had zero synthetic step overshoot. r18 trades some ringing for sharper in-band detail and less aliasing in this suite; arbitrary content, crop offsets and output sizes can behave differently. Visual check used the original W55 7 MP resolution-chart JPEG reduced to VGA, alongside the separate original camera VGA capture (not a registered pixel-wise target). No reference pixels shipped with the program.

Regression tests: exact r17 enlargement in RGB and float RGB, same-size identity, fractional crop/mixed-axis geometry, full sensor-grid ISO 1000 render of the demonstration photograph with all seven presets in Preserve framing, cached JPEG byte equality and decoded dimensions, reduced-grid crop-first equivalence and reversible 4:3/16:9 cache switching. No rerun of native Windows GUI or CLIP inference. No changes to calibration profiles or processing stages outside photographic resampling. Downsampling can change apparent grain and scene-analysis statistics. No new dependencies.


## r19 — crop comparison registration and high-ISO NR spatial refinement

GUI: compare the actual original input crop from the render metadata, not the full original against a cropped output. Match the displayed screen footprint in normal click-to-switch mode even when output and crop dimensions differ; use common normalized focal coordinates and both horizontal/vertical scales for zoom, pan, clamping and sampling. Matched-size side-by-side uses the same geometry. For Stretch, keep r18's native aspect-ratio and size preference calculations; the common focal point is preserved when toggling, allowing the stretch to remain visible. No export geometry changes. Before the NR modification, nine reduced-grid crop/stretch/preserve renders were pixel-identical and decoded JPEG pixels matched r18. Raw JPEG bytes can differ between module imports because of generated ICC profile metadata; cache byte identity within a run was checked. Actual Linux virtual-display GUI exercised crop, zoom, drag, click toggle, 100%, 16:9, quality, Stretch both match-size preferences, Preserve and side-by-side, with a reduced sensor grid. Native Windows and native drag/drop or CLIP unavailable in this environment.

NR: r18's two-scale adaptive shrinkage keeps the broadest Gaussian band unattenuated. Tested narrower second-band radii, weak extra broad-band attenuation, fine residual survival and combinations at high ISO. The narrower radius alone was the most consistent conservative correction. Retain `smear_scale = 1 - .20 * (ISO-100)/900` for bundled ISO 800 and 1000 when simulated noise is nonzero (15.56% and 20% smaller second Gaussian radii); leave first Gaussian, adaptive shrinkage thresholds, chroma-tail survival, generated noise, Compact Texture and all other stages unchanged. Do not apply to ISO 100–400, custom legacy noise gains, or zero simulated noise. The NR slider and exact zero-NR bypass are preserved.

Exploratory candidate sweep: 122 non-overlapping 64px smooth-ish patches selected on a 96px grid, grouped by luminance and low-frequency smoothness, from W55/W35 JPEGs and lossless crops. Simulated 128px flat fields at approximately matched RGB, assumed scene LUT, actual noise/NR/texture/color/sharpen/resampling and matched JPEG sampling/tables, except cropped PNGs use approximate lab JPEG parameters. Six RMS spatial bands: luma fine/mid/broad and chroma fine/mid/broad. Error = mean absolute log ratio with 0.15 code-level stabilizer. Candidate verification on 109 different selected patches (ranks 3–4 in each brightness bucket, not independent photographs) and seed 91 rather than 47:

| ISO and reference | r18 | r19 candidate |
| --- | ---: | ---: |
| 800 W55 real JPEG (18) | 0.4755 | 0.4245 |
| 800 W35 (6) | 0.3873 | 0.3456 |
| 800 W55 lab (9) | 0.2985 | 0.3098 |
| 1000 W55 real JPEG (34) | 0.4496 | 0.3909 |
| 1000 W55 lossless PNG (14) | 0.4864 | 0.4287 |
| 1000 W35 (14) | 0.4723 | 0.4483 |
| 1000 W55 indoor lab portrait (6) | 0.4414 | 0.3835 |
| 1000 W55 lab still-life (8) | 0.4100 | 0.4515 |

Additional detail check: 24 textured 128px patches per ISO from the ISO 100 still-life compared with globally translation-registered ISO 800/1000 JPEGs (ECC, bilinear warp); ISO 100 luma surrogate, mean brightness matched, same noise/NR/texture/LUT/sharpen/JPEG path with two seeds. Error of fine/mid coherent detail transfer relative to coarse transfer: ISO 800 0.1990 → 0.1886; ISO 1000 0.1552 → 0.1391. Registration interpolation, unknown original scene, processed input and natural texture bias the absolute values. This supports a modest correction rather than stronger smoothing; it does not prove a specific Sony kernel. Smooth still-life noise worsens, while everyday noise and this detail proxy improve. These are exploratory development comparisons, not independent camera-accuracy percentages.

Final regression: deterministic finite NR outputs at every ISO, exact ISO 100/200/400 output of NR relative to r18, legacy calibration and zero simulated noise unchanged, zero-NR bypass; full native 3072x2304 crop-first ISO 1000 render with Canon source, cached repeat pixel equality and JPEG export dimension/cache check. Only GUI and NR functions changed in runtime source, no new dependencies or profile edits. No actual Windows or CLIP inference validation. No reference pixels included.
