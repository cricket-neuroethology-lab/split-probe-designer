# Corresponding Source

For each published SPD or PPLD object-code asset, the release must identify the
immutable source commit/archive used to build it and provide checksums binding
the artifacts.

The application Corresponding Source includes the complete tracked application
source, `pyproject.toml`, environment and lock definitions, installer and
launcher source, package data and schemas, build/install scripts and
instructions, and license/notice files. Generated-source inputs and
release-specific patches must be included if introduced.

Qualified thin installers do not embed Python, Conda packages, Qt/PyQt,
primer3-py, scientific executables, or another third-party runtime. Those
external packages are not represented as application-owned Corresponding
Source. If a future artifact embeds third-party object code, that artifact
requires a new inventory and fulfillment of the applicable source and notice
obligations.
