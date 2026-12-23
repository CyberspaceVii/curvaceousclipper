# Curvaceous Clipper

**[Download ZIP](https://github.com/CyberspaceVii/curvaceousclipper/releases/latest/download/curvaceousclipper.zip) · [Download tar.gz](https://github.com/CyberspaceVii/curvaceousclipper/releases/latest/download/curvaceousclipper.tar.gz) · [All releases](https://github.com/CyberspaceVii/curvaceousclipper/releases)**

Remove the background or subject from a photograph or illustration in GIMP.
Curvaceous Clipper uses local AI to create an editable layer mask. You can
correct the cutout with a brush, check its edges against different backgrounds
and apply it without losing the original image pixels.

## Requirements

- GIMP 3.x, installed as a native desktop application.
- 64-bit Python 3.11 or newer (3.12 or 3.13 recommended).
- Internet access to install the AI runtime and download a model on first use.
  Allow about 2 GB of free disk space, with more if you download several models.

The plug-in has been tested on Linux with GIMP 3.2. The installer also supports
the standard Windows and macOS GIMP profile locations. Those platforms and
sandboxed distributions such as Flatpak and Snap have yet to be validated.

## Install

1. Download either the [ZIP](https://github.com/CyberspaceVii/curvaceousclipper/releases/latest/download/curvaceousclipper.zip)
   or [tar.gz](https://github.com/CyberspaceVii/curvaceousclipper/releases/latest/download/curvaceousclipper.tar.gz)
   archive and extract it into a folder.
2. Install [Python](https://www.python.org/downloads/) if you need it. On
   Linux, install Python's virtual environment package as well (for example,
   `python3-venv` on Debian and Ubuntu).
3. Open GIMP once, then close it. Open a terminal or command prompt in the
   extracted folder and run the installer.

   Linux and macOS:

   ```sh
   python3 install.py
   ```

   Windows:

   ```bat
   py -3 install.py
   ```

4. Start GIMP, open an image, select a layer and choose
   **Filters → c7 → Curvaceous Clipper → Remove Background or Subject**.

The installer creates a separate Python environment and downloads the required
libraries. It installs the plug-in in your user profile, so administrator
access is unnecessary. If GIMP uses a custom profile, pass its folder (the one
containing `plug-ins`) with `--gimp-dir`. See `python3 install.py --help`
for other options.

## Use

1. Choose whether to remove the background or the subject. Leave quality on
   **Automatic** to let the plug-in select a model, or choose Fast, Detailed
   edges or High resolution.
2. Review the cutout. Paint with **Restore** to recover missing parts or
   **Erase** to remove unwanted areas. Enable **Follow color edges** to limit
   brush edits to similar colors.
3. Use **Invert mask** to swap visible and transparent areas. The preview menu
   lets you compare the original image, the mask and the result against a solid
   color or transparency.
4. Select **Apply Mask**. You can continue editing the layer mask with GIMP's
   own brushes or reopen it from **Filters → c7 → Curvaceous Clipper → Refine Mask**.

The original layer is preserved. Export as PNG if you want to save the
transparent result.

## Models and privacy

Everything runs on your device. Images are never uploaded. The first time you
use a model it downloads from its upstream source and verifies its SHA-256
checksum. Subsequent runs use the local copy. Advanced settings can restrict
processing to downloaded models only.

| Quality | Model | Download |
| --- | --- | ---: |
| Fast | [BiRefNet Lite](https://huggingface.co/ZhengPeng7/BiRefNet_lite) | 224 MB |
| Detailed edges | [BiRefNet Matting](https://huggingface.co/ZhengPeng7/BiRefNet-matting) | 941 MB |
| High resolution | [BiRefNet HR Matting](https://huggingface.co/ZhengPeng7/BiRefNet_HR-matting) | 1.1 GB |

Higher quality settings need more time and memory. Use the Fast model on
lower-powered computers.

## Update or uninstall

To update, extract the new release and run its installer again with GIMP
closed. The downloaded models are reused.

To uninstall, close GIMP and remove the `gimp-background-remover` folder from
your GIMP plug-ins directory. GIMP lists that directory under
**Edit → Preferences → Folders → Plug-ins**. You may also remove the separate
Python environment and model cache if you no longer need them.

## License

GPL-3.0-or-later. See [LICENSE](LICENSE). The background removal models are
based on [BiRefNet](https://github.com/ZhengPeng7/BiRefNet) and downloaded
separately under their upstream licenses.

[cyberspace7.org](https://cyberspace7.org)
