# CI install locks (#634)

Every package CI installs from PyPI comes from one of these files, installed
with `pip install --require-hashes`, so a compromised CA, mirror or index
cannot swap a package into a run that release.yml gates on.

- `build.txt` - the build env for `python -m build --no-isolation` (build_pack).
- `ci.txt` - runtime deps of the pack, test tools, twine, pip-audit, setuptools.
- `desk.txt` - the released desk client (`--no-deps`); kept for desk installs, no workflow uses it now that the copilot setup workflow is gone.
- `ci-windows.txt` - the same pins as `ci.txt` for the Windows job
  (Python 3.13, `x86_64-pc-windows-msvc`). uvloop is Unix-only, so
  the Windows lock omits it (`--no-emit-package uvloop`), and uvicorn
  falls back to asyncio there. Compile with the command in the
  `ci-windows.txt` header (`--no-upgrade` from `ci.txt`).
- `ci-macos.txt` - the same pins as `ci.txt` for the macOS job
  (Python 3.13, `aarch64-apple-darwin`), compiled the same way.

The local `dist/` files install with `--no-deps --no-build-isolation`, then
`pip check` proves ci.txt satisfies the pack's own requirements.

Regenerate after editing a `.in` file. `ci.txt` and `build.txt` are
pip-compile files (pip-tools, Python 3.12), because Dependabot refreshes
them with pip-compile and must start from the same layout. Run from this
directory; `.pip-tools.toml` supplies `--allow-unsafe` and `--strip-extras`
and the header records them. `-P NAME==VERSION` bumps one pin; without it
the existing pins are kept:

    cd tools/ci-lock
    pip-compile --allow-unsafe --generate-hashes --strip-extras --output-file=ci.txt ci.in
    pip-compile --allow-unsafe --generate-hashes --strip-extras --output-file=build.txt build.in

`setuptools` and `pip` sit in the "unsafe packages" section at the end of
those two files. Keep it: Dependabot deletes that section from its output
when the lock it started from has none, which drops setuptools and breaks
the `--no-build-isolation` sdist install.

`ci-windows.txt`, `ci-macos.txt`, `desk.txt` and `rco.txt` come from uv,
with the command in their headers; compile `ci-windows.txt` and
`ci-macos.txt` after `ci.txt` changes:

    uv pip compile --no-upgrade --generate-hashes --python-version 3.13 --python-platform x86_64-pc-windows-msvc --no-emit-package uvloop tools/ci-lock/ci.txt -o tools/ci-lock/ci-windows.txt
    uv pip compile --no-upgrade --generate-hashes --python-version 3.13 --python-platform aarch64-apple-darwin tools/ci-lock/ci.txt -o tools/ci-lock/ci-macos.txt

`ci.in` starts with the `[project] dependencies` lines of pyproject.toml,
verbatim; tests/install/test_github_workflows.py fails when they drift.
Dependabot refreshes the pins weekly.
