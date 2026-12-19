# Corresponding Source for SPD v2.1.0

For every published SPD v2.1.0 wheel or native launcher/installer asset, the
same GitHub Release must identify an immutable complete-source archive and the
exact Git commit used to build it. The release checksum manifest binds source
and binary assets together.

The SPD Corresponding Source set consists of:

- the complete tracked source tree for the release commit;
- `pyproject.toml`, `environment.yml`, `requirements.txt`, and build metadata;
- launcher and installer source under `scripts/` and `launcher/`;
- package data and schemas used at runtime;
- build, installation, and test instructions;
- license-scope and third-party notices;
- any release-specific patches or generated-source inputs, if introduced.

The Python source distribution (`.tar.gz` produced by the Python build backend)
is a package-installation artifact. It is not, by itself, the complete
Corresponding Source for the product because it does not contain every tracked
installer, component, document, and test input. The separately identified
complete-source archive is made from the full tracked release commit and is the
authoritative Corresponding Source artifact.

The SPD wheel and thin launcher installers do not contain primer3-py,
ViennaRNA/RNAfold, or RNAstructure. These are acquired separately by the user
and retain their upstream licenses. Their source is therefore not represented
as SPD's own Corresponding Source. If a future offline bundle, container, or
native application embeds any third-party package, that artifact requires a
new inventory and fulfillment of the embedded component's source obligations.

Release publication procedure:

1. Build all assets from one approved release commit in a clean environment.
2. Verify the wheel `RECORD` and scan every asset for unexpected dependencies.
3. Generate SHA-256 checksums for source and binary assets.
4. Attach or link the immutable source archive beside the object-code asset.
5. Keep the source and license notices available for as long as the release is
   distributed and for any longer period required by the applicable license.
