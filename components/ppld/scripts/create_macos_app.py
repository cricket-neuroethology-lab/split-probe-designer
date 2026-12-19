#!/usr/bin/env python3
"""Create a launcher for an independently installed Python environment.

Does not install packages or change any existing application. Destination must
not exist; the explicit interpreter must already import the new package.
"""
from pathlib import Path
import argparse
import plistlib
import shutil
import tempfile
import subprocess


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--python', required=True, help='Absolute interpreter of installed PPLD environment')
    parser.add_argument('--destination', required=True, help='New .app bundle path')
    parser.add_argument('--portable', action='store_true',
                        help='Do not embed the build-machine interpreter path; resolve a user installation at launch')
    args = parser.parse_args()
    python = Path(args.python).absolute()
    dest = Path(args.destination).absolute()
    if not python.is_file() or dest.suffix != '.app' or dest.exists():
        parser.error('Require an existing interpreter and a new .app destination')
    subprocess.run([str(python), '-B', '-c', 'import probe_plate_layout.gui'], check=True)
    version = subprocess.check_output(
        [str(python), '-B', '-c', 'import probe_plate_layout; print(probe_plate_layout.__version__)'],
        text=True,
    ).strip()
    with tempfile.TemporaryDirectory(prefix='.ppld-launcher-', dir=dest.parent) as temporary:
        bundle = Path(temporary) / dest.name
        (bundle / 'Contents/MacOS').mkdir(parents=True)
        (bundle / 'Contents/Resources').mkdir()
        executable = bundle / 'Contents/MacOS/probe-plate-layout-designer'
        subprocess.run(['/usr/bin/clang', '-Wall', '-Wextra', '-Werror', '-O2',
                        str(Path(__file__).with_name('macos_launcher.c')), '-o', str(executable)], check=True)
        if not args.portable:
            (bundle / 'Contents/Resources/python_path.txt').write_text(str(python) + '\n')
        icon_name = 'PPLD.icns'
        icon_source = Path(__file__).resolve().parents[1] / 'assets' / icon_name
        if not icon_source.is_file():
            raise FileNotFoundError(f'Approved PPLD icon is missing: {icon_source}')
        shutil.copy2(icon_source, bundle / 'Contents/Resources' / icon_name)
        info = {'CFBundleName': 'Probe Plate Layout Designer', 'CFBundleDisplayName': 'Probe Plate Layout Designer',
                'CFBundleIdentifier': 'org.probe-plate-layout.designer', 'CFBundleExecutable': executable.name,
                'CFBundlePackageType': 'APPL', 'CFBundleVersion': version, 'CFBundleShortVersionString': version,
                'CFBundleIconFile': 'PPLD', 'NSHighResolutionCapable': True}
        with (bundle / 'Contents/Info.plist').open('wb') as handle:
            plistlib.dump(info, handle)
        # Exclusive reservation: never replace an existing app bundle.
        dest.mkdir()
        try:
            shutil.move(str(bundle / 'Contents'), dest / 'Contents')
        except Exception:
            dest.rmdir()
            raise
    print(dest)


if __name__ == '__main__':
    main()
